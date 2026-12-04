"""Bounded, per-turn retrieval of the home's shared native long-term memory."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from html import escape
import json
from math import isfinite, sqrt
from time import monotonic
import re
from server.memory_tags import near_duplicate
from server.drives import DriveEngine

from server.context_projection import estimate_text_tokens


DEFAULT_RECALL_SETTINGS = {
    "enabled": True,
    "scope": "global",
    "candidate_count": 5,
    "min_relevance": 0.75,
    "token_budget": 1600,
    "timeout_ms": 1200,
    "cooldown_seconds": 0,
    "embedding": None,
    "reranker": None,
}


def recall_settings(storage) -> dict:
    return {**DEFAULT_RECALL_SETTINGS, **storage.get_memory_recall_settings(),
            "candidate_count": 5, "min_relevance": 0.75, "cooldown_seconds": 0, "reranker": None}


def _unit_vector(value) -> list[float]:
    if not isinstance(value, list) or not 1 <= len(value) <= 8192:
        raise ValueError("invalid embedding dimensions")
    vector = [float(number) for number in value]
    norm = sqrt(sum(number * number for number in vector))
    if not isfinite(norm) or norm == 0:
        raise ValueError("invalid embedding")
    return [number / norm for number in vector]


def _embedding_text(content: str) -> str:
    # Imported diaries stay whole in storage. Keep embedding requests bounded.
    return content if len(content) <= 6000 else content[:3000] + "\n…\n" + content[-3000:]


def _response_vectors(raw, size: int) -> dict[int, list[float]]:
    data = raw["data"]
    vectors = {int(item["index"]): _unit_vector(item["embedding"]) for item in data}
    if len(data) != size or set(vectors) != set(range(size)) or len({len(v) for v in vectors.values()}) != 1:
        raise ValueError("invalid embedding response")
    return vectors


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        return 0.0
    return max(0.0, min(1.0, sum(a * b for a, b in zip(left, right))))


def recall_diagnostic(status: str, elapsed: int, errors: list[str]) -> dict:
    return {
        "classification": "native_memory_recall",
        "source_type": "sqlite_memory_recall",
        "title": "小家长期记忆召回",
        "retrieval_status": status,
        "selection_status": "not_selected",
        "retrieval_ms": elapsed,
        "last_error": "；".join(errors),
    }


def _memory_item(row: dict, text: str) -> str:
    return escape(json.dumps({
        "memory_id": row["id"],
        "source_message_id": row["source_message_id"],
        "source_conversation_id": row["source_conversation_id"],
        "source_space": row["source_space"],
        "occurred_at": row["occurred_at"],
        "memory_type": row.get("memory_type", "memory"),
        "mood": row.get("mood"),
        "content": text,
        **({"fictional": True, "note": "梦境是想象，不是实际发生的共同经历"} if row.get("memory_type") == "dream" else {}),
    }, ensure_ascii=False, separators=(",", ":")), quote=False)


def _fit(row: dict, budget: int) -> str:
    text = row["content"]
    if estimate_text_tokens(_memory_item(row, text)) <= budget:
        return text
    low, high = 0, len(text) - 1
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_text_tokens(_memory_item(row, text[:middle] + "…")) <= budget:
            low = middle
        else:
            high = middle - 1
    return text[:low] + "…" if low >= min(24, len(text)) else ""


STOP = frozenset("什么 时候 早上 晚上 记得 怎么 怎样 这个 那个 现在 今天 昨天 明天 我们 你们 他们 可以 还是 就是 真的 一下 一起 然后 因为 所以 有没有 是不是 说过 知道 觉得 好的 the and you that this with for what when".split())
HOT = {"fire", "ache", "jolt", "yearn"}
WRITING = re.compile(r"写作|写诗|写文|小说|随笔|文风|创作|润色|措辞|拐杖|堆砌")
RELATION = re.compile(r"初识|相识|第一次见|纪念日|在一起多久|关系史|相爱|确定关系|时间线")
EMOTION = re.compile(r"想你|想我|想念|委屈|难过|伤心|生气|心动|害怕|抱抱|爱你|争吵|吵架|惊讶|舍不得")
EXPLICIT = re.compile(r"还记得|你记得|记不记得|回忆一下|想起来|以前.*(说|聊|约定)|找.*记忆|查.*记忆")

def breath_terms(text):
    terms = []
    for word in re.findall(r"[A-Za-z0-9]{3,}|[\u3400-\u9fff]{2,}", text.casefold()[-600:]):
        candidates = [word] if word.isascii() else [word[i:i+2] for i in range(len(word)-1)]
        for term in candidates:
            if term not in STOP and term not in terms:
                terms.append(term)
    return terms[:64]

def _date(value):
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None

def _eligible(row, query, terms, semantic, explicit, hot=HOT):
    content = row["content"]
    if row.get("archived"):
        return False
    if WRITING.search(content) and not WRITING.search(query) and row.get("memory_type") == "feel":
        return False
    if RELATION.search(content) and not RELATION.search(query) and not explicit:
        return False
    hits = sum(term in content.casefold() for term in terms)
    if row.get("memory_type") == "dream" and not row.get("pinned") and not explicit and (row.get("weight") or 0) < .25 and hits < 3 and semantic < .85:
        return False
    if row.get("mood") in hot and not EMOTION.search(query) and hits < 3 and semantic < .85:
        return False
    return True

def _same_hour_duplicate(left, right):
    a, b = _date(left.get("created_at")), _date(right.get("created_at"))
    return bool(a and b and abs((a-b).total_seconds()) < 3600 and near_duplicate(left["content"], right["content"]))



class MemoryRecall:
    def __init__(self, storage, *, model=None, index_key=None):
        self.storage = storage
        self.model = model
        self.index_key = index_key
        self._index_running = None
        self._index_failure = None
        self._index_last_success = None

    @staticmethod
    async def _by(deadline, function, *args):
        async with asyncio.timeout_at(deadline):
            return await function(*args)

    async def _vectors(self, route, key, generation, rows, request, query, limit, deadline):
        cached = {}
        missing = [row for row in rows if not row["vector"]][:min(24, limit)]
        queries = [request, query] if request != query else [request]
        payload = {"input": [*queries, *(_embedding_text(row["content"]) for row in missing)]}
        raw = await self._by(deadline, self.model, route, "embeddings", payload,
                             max(.01, deadline - asyncio.get_running_loop().time()))
        vectors = _response_vectors(raw, len(payload["input"]))
        entries = []
        for index, row in enumerate(missing, start=len(queries)):
            vector = vectors[index]
            cached[row["id"]] = vector
            entries.append((row["id"], row["updated_at"], row["content"], vector))
        if entries:
            await self._by(deadline, asyncio.to_thread, self.storage.save_memory_vectors, key, entries, generation)
        return vectors[0], vectors[len(queries) - 1], cached

    def _index_identity(self, route) -> tuple[str, int]:
        generation = self.storage.memory_index_generation()
        key = self.index_key(route)
        return (f"{key}:{generation}" if generation else key), generation

    async def index_status(self) -> dict:
        route = (await asyncio.to_thread(recall_settings, self.storage))["embedding"]
        key = error = None
        if route:
            try:
                key, _ = await asyncio.to_thread(self._index_identity, route)
            except Exception as exc:
                error = f"无法读取向量连接（{type(exc).__name__}）"
        counts = await asyncio.to_thread(self.storage.memory_index_counts, key)
        if self._index_failure and self._index_failure[0] == key:
            error = self._index_failure[1]
        status = "unconfigured"
        if route:
            status = ("running" if key and self._index_running == key else "failed" if error
                      else "pending" if counts["pending"] else "ready")
        last_success = self._index_last_success
        return {**counts, "status": status, "error": error,
                "model": route["model"] if route else None,
                "last_success_at": last_success[1] if last_success and last_success[0] == key else None}

    async def rebuild_index(self) -> None:
        await asyncio.to_thread(self.storage.reset_memory_index)
        self._index_failure = self._index_last_success = None

    async def refresh_index(self) -> int:
        route = (await asyncio.to_thread(recall_settings, self.storage))["embedding"]
        if not route or self.index_key is None or self.model is None:
            return 0
        key, generation = await asyncio.to_thread(self._index_identity, route)
        self._index_running = key
        try:
            pending = await asyncio.to_thread(self.storage.pending_memory_vectors, key, 12)
            if pending:
                raw = await self.model(route, "embeddings", {"input": [_embedding_text(row["content"]) for row in pending]}, 20)
                vectors = _response_vectors(raw, len(pending))
                await asyncio.to_thread(self.storage.save_memory_vectors, key, [
                    (row["id"], row["updated_at"], row["content"], vectors[i]) for i, row in enumerate(pending)
                ], generation)
                self._index_last_success = (key, datetime.now(timezone.utc).isoformat())
            self._index_failure = None
            return len(pending)
        except asyncio.CancelledError:
            self._index_failure = (key, "向量索引任务超时或中断")
            raise
        except Exception as error:
            self._index_failure = (key, f"向量索引失败（{type(error).__name__}）")
            raise
        finally:
            self._index_running = None

    async def recall(self, conversation_id: str, request: str, recent: list[str], *,
                     excluded_sources: set[str] | None = None) -> list[dict]:
        started = monotonic()
        loop = asyncio.get_running_loop()
        try:
            options = await self._by(loop.time() + 1, asyncio.to_thread, recall_settings, self.storage)
        except Exception as error:
            return [recall_diagnostic("failed", round((monotonic() - started) * 1000), [type(error).__name__])]
        if not options["enabled"]:
            return []
        timeout = options["timeout_ms"] / 1000
        deadline = loop.time() + max(0, timeout - (monotonic() - started))
        search_deadline = deadline - min(.15, timeout / 4)  # leave time to verify current versions
        recent = [line.strip()[-350:] for line in recent[-6:] if line.strip()]
        request = request.strip()[-600:]
        query = "\n".join([*recent, request]).strip()
        if not query:
            return [recall_diagnostic("empty", round((monotonic() - started) * 1000), [])]
        current_terms = breath_terms(request)
        single_character = re.fullmatch(r"([\u3400-\u9fff])[？?。！!：:]*", request)
        if single_character and single_character[1] not in "嗯啊哦呃唔诶欸哈呀喔":
            current_terms = [single_character[1]]
        context_terms = list(dict.fromkeys(
            term for line in reversed(recent) for term in breath_terms(line)
            if term not in current_terms
        ))[:64]
        terms = current_terms + context_terms
        excluded_sources = excluded_sources or set()
        errors: list[str] = []
        embedding = options["embedding"]
        explicit = bool(EXPLICIT.search(request))
        minimum = options["min_relevance"]

        def keyword_scores(rows):
            matches = {}
            for row in rows:
                content = row["content"].casefold()
                current_hits = sum(term in content for term in current_terms)
                context_hits = sum(term in content for term in context_terms)
                # Recent turns can supply the topic, with priority given to the current message.
                score = max(
                    .95 * min(1, current_hits / min(4, len(current_terms) or 1)),
                    .80 * min(1, context_hits / min(4, len(context_terms) or 1)),
                )
                if current_hits or context_hits:
                    if current_hits and context_hits:
                        score += .02
                    matches[row["id"]] = (score, current_hits + context_hits)
            return matches

        async def full_text_matches():
            try:
                return await self._by(search_deadline, asyncio.to_thread, self.storage.breath_lexical_hits, terms)
            except Exception as error:
                errors.append("全文索引：" + type(error).__name__)
                return {}

        async def semantic_matches(key, generation, rows):
            if not key or not rows:
                return {}
            try:
                request_vector, query_vector, vectors = await self._vectors(
                    embedding, key, generation, rows, request if current_terms else query, query, 24, search_deadline,
                )
                matches = {}
                for row in rows:
                    vector = vectors.get(row["id"]) or (json.loads(row["vector"]) if row["vector"] else None)
                    if vector:
                        similarity = max(_cosine(query_vector, vector), _cosine(request_vector, vector))
                        if similarity >= minimum:
                            matches[row["id"]] = similarity
                return matches
            except Exception as error:
                errors.append("向量超时" if isinstance(error, TimeoutError) else "向量失败：" + type(error).__name__)
                return {}

        async def search_rows():
            key, generation = "", 0
            if embedding and self.index_key and self.model:
                try:
                    config_deadline = min(search_deadline, loop.time() + timeout / 3)
                    key, generation = await self._by(config_deadline, asyncio.to_thread, self._index_identity, embedding)
                except Exception as error:
                    errors.append(f"向量配置：{type(error).__name__}")
            try:
                rows = await self._by(search_deadline, asyncio.to_thread, self.storage.recall_memory_rows,
                                      conversation_id, options["scope"], key)
                rows = [
                    row for row in rows
                    if not ({str(row["source_message_id"]), *(str(value) for value in json.loads(row["linked_source_ids"]))}
                            & excluded_sources)
                ]
            except Exception as error:
                errors.append("读取索引：" + type(error).__name__)
                return [], {}, {}

            async def keywords():
                try:
                    return await self._by(search_deadline, asyncio.to_thread, keyword_scores, rows)
                except TimeoutError:
                    errors.append("关键词超时")
                    return {}

            literal, semantic = await asyncio.gather(keywords(), semantic_matches(key, generation, rows))
            return rows, literal, semantic

        async def hot_moods():
            try:
                registry = await self._by(search_deadline, asyncio.to_thread, DriveEngine(self.storage).config)
                return {key for key, mood in registry["moods"].items() if mood["hot"]}
            except Exception:
                return HOT

        (rows, literal, semantic), full_text, hot = await asyncio.gather(
            search_rows(), full_text_matches(), hot_moods(),
        )
        ranked = []
        match_reasons = {}
        for row in rows:
            memory_id = row["id"]
            keyword_score, hits = literal.get(memory_id, (0, 0))
            similarity = semantic.get(memory_id, 0)
            fts_hit = bool(full_text.get(memory_id, 0))
            # FTS phrase matches corroborate keyword hits and can supply standalone candidates.
            literal_score = max(keyword_score + (.02 if hits and fts_hit else 0), minimum if fts_hit else 0)
            score = max(literal_score, similarity)
            if score < minimum or not _eligible(row, query, terms, similarity, explicit, hot):
                continue
            if literal_score and similarity:
                score += .05
            if row.get("memory_type") == "dream" and not row.get("pinned") and not explicit:
                score *= max(.15, row.get("weight") or 0)
            ranked.append((score, bool(row.get("pinned")), row.get("weight") or 0, row))
            match_reasons[memory_id] = " · ".join(filter(None, (
                f"文字命中 {hits} 项" if hits else "",
                "全文索引" if fts_hit else "",
                f"向量相似度 {similarity:.2f}" if similarity else "",
            )))

        candidates = []
        for _, _, _, row in sorted(ranked, key=lambda item: item[:3], reverse=True):
            if any(other["content"] == row["content"] or _same_hour_duplicate(row, other) for other in candidates):
                continue
            candidates.append(row)
            if len(candidates) >= options["candidate_count"]:
                break

        try:
            versions = await self._by(deadline, asyncio.to_thread, self.storage.current_memory_versions,
                                      [row["id"] for row in candidates]) if candidates else {}
        except Exception as error:
            versions = {}
            errors.append("索引核对：" + type(error).__name__)

        items = []
        budget = options["token_budget"] - 32  # enclosing reference block
        for row in candidates:
            if versions.get(row["id"]) != row["updated_at"]:
                continue
            text = _fit(row, budget)
            injected = _memory_item(row, text) if text else ""
            if injected:
                budget -= estimate_text_tokens(injected) + 2  # newline between items
            items.append({
                "classification": "native_long_term_memory",
                "source_type": "sqlite_long_term_memory",
                "source_id": str(row["id"]),
                "source_version": row["updated_at"],
                "title": f"记忆 #{row['id']} · {match_reasons[row['id']]}",
                "retrieval_status": "succeeded",
                "selection_status": "selected" if injected else "not_selected",
                "original_text": row["content"],
                "injected_text": injected,
                "was_truncated": bool(text and text != row["content"]),
            })
        if errors:
            status = "partial" if items else "timeout" if any("超时" in error for error in errors) else "failed"
        else:
            status = "succeeded" if items else "empty"
        return [recall_diagnostic(status, round((monotonic() - started) * 1000), errors), *items]
