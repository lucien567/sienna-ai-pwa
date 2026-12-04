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

from server.context_projection import estimate_text_tokens


RECALL_POOL_PER_ROUTE = 24
RRF_RANK_CONSTANT = 60
LEXICAL_MIN_RELEVANCE = 0.75
RERANK_MIN_RELEVANCE = 0.75

DEFAULT_RECALL_SETTINGS = {
    "enabled": True,
    "scope": "global",
    "candidate_count": 5,
    "min_relevance": 0.75,
    "token_budget": 1600,
    "timeout_ms": 1200,
    "cooldown_seconds": 1800,
    "embedding": None,
    "reranker": None,
}


def recall_settings(storage) -> dict:
    fixed = ("candidate_count", "cooldown_seconds")
    return {**DEFAULT_RECALL_SETTINGS, **storage.get_memory_recall_settings(),
            **{key: DEFAULT_RECALL_SETTINGS[key] for key in fixed}}


def _unit_vector(value) -> list[float]:
    if not isinstance(value, list) or not 1 <= len(value) <= 8192:
        raise ValueError("invalid embedding dimensions")
    vector = [float(number) for number in value]
    norm = sqrt(sum(number * number for number in vector))
    if not isfinite(norm) or norm == 0:
        raise ValueError("invalid embedding")
    return [number / norm for number in vector]


def _model_text(content: str, limit: int = 6000) -> str:
    # Imported diaries stay whole in storage. Keep retrieval requests bounded.
    half = limit // 2
    return content if len(content) <= limit else content[:half] + "\n…\n" + content[-half:]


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
        "source_message_ids": row["source_message_ids"],
        "source_conversation_id": row["source_conversation_id"],
        "source_space": row["source_space"],
        "occurred_at": row["occurred_at"],
        "memory_type": row.get("memory_type", "memory"),
        "mood": row.get("mood"),
        "intensity": row.get("intensity"),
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

def _rank_adjustment(row: dict, now: datetime, cooldown_seconds: int) -> float:
    weight = row.get("weight")
    importance = .5 if weight is None else weight
    last = _date(row.get("last_surfaced_at"))
    cooldown = cooldown_seconds * (4 if row.get("memory_type") == "dream" else 1)
    cooldown *= min(3, 1 + .1 * max(0, row.get("surface_count") or 0))
    remaining = 0.0
    if last and cooldown:
        elapsed = max(0.0, (now - last).total_seconds())
        remaining = max(0.0, 1 - elapsed / cooldown)
    return 1 + .02 * importance + (.01 if row.get("pinned") else 0) - .04 * remaining


def _reciprocal_ranks(scores: dict[int, float], tie_breakers: dict[int, tuple]) -> dict[int, float]:
    # Equal scores share a rank. Auxiliary factors only break ties at the pool boundary.
    ordered = sorted(scores, key=lambda memory_id: (-scores[memory_id], tie_breakers[memory_id]))
    ranks = {}
    previous = None
    for position, memory_id in enumerate(ordered[:RECALL_POOL_PER_ROUTE], 1):
        if scores[memory_id] != previous:
            rank = position
            previous = scores[memory_id]
        ranks[memory_id] = 1 / (RRF_RANK_CONSTANT + rank)
    return ranks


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

    async def _vectors(self, route, key, generation, rows, request, query, deadline):
        cached = {}
        missing = [row for row in rows if not row["vector"]][:RECALL_POOL_PER_ROUTE]
        queries = [request, query] if request != query else [request]
        payload = {"input": [*queries, *(_model_text(row["content"]) for row in missing)]}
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
        counts, history = await asyncio.gather(
            asyncio.to_thread(self.storage.memory_index_counts, key),
            asyncio.to_thread(self.storage.history_index_counts, key),
        )
        if self._index_failure and self._index_failure[0] == key:
            error = self._index_failure[1]
        status = "unconfigured"
        if route:
            status = ("running" if key and self._index_running == key else "failed" if error
                      else "pending" if counts["pending"] or history["pending"] or history["preparing"]
                      else "ready")
        last_success = self._index_last_success
        return {**counts, "history": history, "status": status, "error": error,
                "model": route["model"] if route else None,
                "last_success_at": last_success[1] if last_success and last_success[0] == key else None}

    async def rebuild_index(self) -> None:
        await asyncio.to_thread(self.storage.reset_memory_index)
        self._index_failure = self._index_last_success = None

    async def refresh_index(self) -> int:
        route = (await asyncio.to_thread(recall_settings, self.storage))["embedding"]
        if not route or self.index_key is None or self.model is None:
            await asyncio.to_thread(self.storage.discard_dirty_history_segments)
            return 0
        key, generation = await asyncio.to_thread(self._index_identity, route)
        self._index_running = key
        try:
            pending, history = await asyncio.gather(
                asyncio.to_thread(self.storage.pending_memory_vectors, key, 12),
                asyncio.to_thread(self.storage.pending_history_vectors, key, 12),
            )
            batch = pending + history
            if batch:
                raw = await self.model(route, "embeddings", {"input": [_model_text(row["content"]) for row in batch]}, 20)
                vectors = _response_vectors(raw, len(batch))
                await asyncio.to_thread(self.storage.save_memory_vectors, key, [
                    (row["id"], row["updated_at"], row["content"], vectors[i]) for i, row in enumerate(pending)
                ], generation)
                if history:
                    await asyncio.to_thread(
                        self.storage.save_history_vectors, key,
                        [(row, vectors[len(pending) + index]) for index, row in enumerate(history)], generation,
                    )
                self._index_last_success = (key, datetime.now(timezone.utc).isoformat())
            self._index_failure = None
            return len(batch)
        except asyncio.CancelledError:
            self._index_failure = (key, "向量索引任务超时或中断")
            raise
        except Exception as error:
            self._index_failure = (key, f"向量索引失败（{type(error).__name__}）")
            raise
        finally:
            self._index_running = None

    def _history_matches(self, key, generation, message_id, current, contextual, minimum, excluded):
        ranked = []
        for row in self.storage.history_vector_rows(key, generation, message_id):
            ids = [reply_id for reply_id in json.loads(row["reply_ids"]) if reply_id not in excluded]
            if not ids:
                continue
            vector = json.loads(row["vector"])
            current_score = _cosine(current, vector)
            score = max(current_score, .9 * _cosine(contextual, vector) + .1 * current_score)
            if score >= minimum:
                ranked.append((score, row["id"], ids))
        return {
            reply_id: score
            for score, _, ids in sorted(ranked, reverse=True)[:RECALL_POOL_PER_ROUTE]
            for reply_id in ids
        }

    async def recall(self, conversation_id: str, request: str, recent: list[str], *,
                     history_message_id=None, history_matches=None, history_excluded=()) -> list[dict]:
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
        model_deadline = deadline - min(.15, timeout / 4)  # reserve time to verify current versions
        reranker = options["reranker"] if self.model else None
        search_deadline = model_deadline - (min(.30, timeout / 3) if reranker else 0)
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
        errors: list[str] = []
        embedding = options["embedding"]
        vector_minimum = options["min_relevance"]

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
            if not key or (not rows and history_message_id is None):
                return {}
            try:
                request_vector, query_vector, vectors = await self._vectors(
                    embedding, key, generation, rows, request or query, query, search_deadline,
                )
                matches = {}
                for row in rows:
                    vector = vectors.get(row["id"]) or (json.loads(row["vector"]) if row["vector"] else None)
                    if vector:
                        current_similarity = _cosine(request_vector, vector)
                        contextual_similarity = _cosine(query_vector, vector)
                        similarity = max(current_similarity, .9 * contextual_similarity + .1 * current_similarity)
                        if similarity >= vector_minimum:
                            matches[row["id"]] = similarity
                if history_message_id is not None and history_matches is not None:
                    try:
                        history_matches.update(await self._by(
                            search_deadline, asyncio.to_thread, self._history_matches,
                            key, generation, history_message_id, request_vector, query_vector,
                            vector_minimum, history_excluded,
                        ))
                    except Exception as error:
                        errors.append("历史向量：" + type(error).__name__)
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
                for row in rows:
                    source_ids = [row["source_message_id"], *json.loads(row["linked_source_ids"])]
                    row["source_message_ids"] = list(dict.fromkeys(value for value in source_ids if value is not None))
                rows = [row for row in rows if not row["archived"]]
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

        (rows, literal, semantic), full_text = await asyncio.gather(search_rows(), full_text_matches())
        lexical = {}
        for row in rows:
            memory_id = row["id"]
            keyword_score, hits = literal.get(memory_id, (0, 0))
            fts_hit = bool(full_text.get(memory_id))
            score = max(keyword_score + (.02 if hits and fts_hit else 0), LEXICAL_MIN_RELEVANCE if fts_hit else 0)
            if score >= LEXICAL_MIN_RELEVANCE:
                lexical[memory_id] = score

        now = datetime.now(timezone.utc)
        adjustments = {
            row["id"]: _rank_adjustment(row, now, options["cooldown_seconds"])
            for row in rows if row["id"] in lexical or row["id"] in semantic
        }
        tie_breakers = {
            row["id"]: (-adjustments[row["id"]], row["content"])
            for row in rows if row["id"] in adjustments
        }
        lexical_ranks = _reciprocal_ranks(lexical, tie_breakers)
        semantic_ranks = _reciprocal_ranks(semantic, tie_breakers)
        ranking = {}
        for memory_id in lexical_ranks.keys() | semantic_ranks.keys():
            fused = lexical_ranks.get(memory_id, 0) + semantic_ranks.get(memory_id, 0)
            relevance = max(lexical.get(memory_id, 0), semantic.get(memory_id, 0))
            ranking[memory_id] = fused * (.8 + .2 * relevance) * adjustments[memory_id]

        candidates = []
        for row in sorted(
            (row for row in rows if row["id"] in ranking),
            key=lambda row: (-ranking[row["id"]], row["content"], row["id"]),
        ):
            if any(other["content"] == row["content"] or _same_hour_duplicate(row, other) for other in candidates):
                continue
            candidates.append(row)

        rerank_scores = {}
        if reranker and candidates:
            try:
                raw = await self._by(
                    model_deadline, self.model, reranker, "rerank",
                    {"query": "\n".join(filter(None, [request, *recent])),
                     "documents": [_model_text(row["content"], 2000) for row in candidates],
                     "top_n": len(candidates)},
                    max(.01, model_deadline - loop.time()),
                )
                scores = {}
                for item in raw["results"]:
                    index, score = int(item["index"]), float(item["relevance_score"])
                    if index in scores or not 0 <= index < len(candidates) or not 0 <= score <= 1:
                        raise ValueError("invalid rerank result")
                    scores[index] = score
                if len(scores) != len(candidates):
                    raise ValueError("incomplete rerank result")
                rerank_scores = {row["id"]: scores[index] for index, row in enumerate(candidates)}
                candidates = sorted(
                    (row for row in candidates if rerank_scores[row["id"]] >= RERANK_MIN_RELEVANCE),
                    key=lambda row: rerank_scores[row["id"]] * adjustments[row["id"]],
                    reverse=True,
                )
            except Exception as error:
                errors.append("重排超时" if isinstance(error, TimeoutError) else f"重排失败：{type(error).__name__}")

        try:
            versions = await self._by(deadline, asyncio.to_thread, self.storage.current_memory_versions,
                                      [row["id"] for row in candidates]) if candidates else {}
        except Exception as error:
            versions = {}
            errors.append("索引核对：" + type(error).__name__)

        items = []
        budget = options["token_budget"] - 32  # enclosing reference block
        selected_count = 0
        for row in candidates:
            if selected_count >= options["candidate_count"]:
                break
            if versions.get(row["id"]) != row["updated_at"]:
                continue
            separator = 2 if selected_count else 0
            text = _fit(row, budget - separator)
            injected = _memory_item(row, text) if text else ""
            if injected:
                budget -= estimate_text_tokens(injected) + separator
                selected_count += 1
            _, hits = literal.get(row["id"], (0, 0))
            similarity = semantic.get(row["id"], 0)
            reason = " · ".join(filter(None, (
                f"文字命中 {hits} 项" if hits else "",
                "全文索引" if full_text.get(row["id"]) else "",
                f"向量相似度 {similarity:.2f}" if similarity else "",
                f"模型重排 {rerank_scores[row['id']]:.2f}" if row["id"] in rerank_scores else "",
            )))
            items.append({
                "classification": "native_long_term_memory",
                "source_type": "sqlite_long_term_memory",
                "source_id": str(row["id"]),
                "source_version": row["updated_at"],
                "title": f"记忆 #{row['id']} · {reason}",
                "retrieval_status": "succeeded",
                "selection_status": "selected" if injected else "not_selected",
                "original_text": row["content"],
                "injected_text": injected,
                "was_truncated": bool(text and text != row["content"]),
            })
        if errors:
            status = "partial" if items else "timeout" if any("超时" in error or error.endswith("TimeoutError") for error in errors) else "failed"
        else:
            status = "succeeded" if items else "empty"
        return [recall_diagnostic(status, round((monotonic() - started) * 1000), errors), *items]
