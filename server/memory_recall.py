"""Bounded, per-turn retrieval of the home's shared native long-term memory."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
from html import escape
import json
from math import isfinite, sqrt
from time import monotonic

from server.context_projection import estimate_text_tokens
from server.reading import _search_terms, _term_score


DEFAULT_RECALL_SETTINGS = {
    "enabled": False,
    "scope": "global",
    "candidate_count": 12,
    "min_relevance": 0.58,
    "token_budget": 650,
    "timeout_ms": 1200,
    "cooldown_seconds": 30,
    "embedding": None,
    "reranker": None,
}


def recall_settings(storage) -> dict:
    return {**DEFAULT_RECALL_SETTINGS, **storage.get_memory_recall_settings()}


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


def _keywords(text: str, terms: list[str]) -> float:
    score = min(1.0, _term_score(text, terms) / 10)
    normalized = text.lower()
    return max(score, .65) if any(len(term) >= 4 and term in normalized for term in terms) else score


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
        "content": text,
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


def _keyword_candidates(rows: list[dict], request: str, recent: list[str], follow_up: bool):
    terms = _search_terms(request)
    history_terms = _search_terms("\n".join(recent))
    keyword = {}
    for row in rows:
        content = row["content"]
        anchor = _keywords(content, terms)
        context = _keywords(content, history_terms)
        keyword[row["id"]] = max(anchor, context) if follow_up else min(1.0, anchor * (1 + .16 * context))
    return sorted(rows, key=lambda row: keyword[row["id"]], reverse=True), keyword


def _hybrid_scores(rows, keyword, vectors, anchor_vector, query_vector, follow_up):
    scores = {}
    for row in rows:
        memory_id = row["id"]
        vector = vectors.get(memory_id) or (json.loads(row["vector"]) if row["vector"] else None)
        lexical = keyword[memory_id]
        semantic = _cosine(query_vector, vector) if vector else 0.0
        if vector and not follow_up:
            semantic = min(semantic, _cosine(anchor_vector, vector))
        scores[memory_id] = min(1.0, max(lexical, semantic) + .08 * min(lexical, semantic))
    return scores


class MemoryRecall:
    def __init__(self, storage, *, model=None, index_key=None):
        self.storage = storage
        self.model = model
        self.index_key = index_key
        self._recent = OrderedDict()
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
                     follow_up: bool = False, excluded_sources: set[str] | None = None) -> list[dict]:
        started = monotonic()
        loop = asyncio.get_running_loop()
        try:
            options = await self._by(loop.time() + 1, asyncio.to_thread, recall_settings, self.storage)
        except Exception as error:
            return [recall_diagnostic("failed", round((monotonic() - started) * 1000), [type(error).__name__])]
        if not options["enabled"] or not request.strip():
            return []
        deadline = loop.time() + max(0, options["timeout_ms"] / 1000 - (monotonic() - started))
        recent = [line.strip()[-350:] for line in recent[-6:] if line.strip()]
        request = request.strip()[-600:]
        query = "\n".join([*recent, request])
        topic = " ".join((query if follow_up else request).casefold().split())
        previous = self._recent.get(conversation_id)
        now = monotonic()
        cooldown = options["cooldown_seconds"]
        cooling = previous and now - previous[0] < cooldown
        recent_ids = {key: time for key, time in previous[2].items() if now - time < cooldown} if previous else {}
        if cooling and previous[1] == topic:
            return [{**recall_diagnostic("not_requested", round((monotonic() - started) * 1000), []),
                     "title": "小家长期记忆召回（冷却中）"}]
        excluded_sources = excluded_sources or set()
        errors: list[str] = []
        scope = options["scope"]
        limit = options["candidate_count"]
        minimum = options["min_relevance"]
        embedding = options["embedding"]
        key, generation = "", 0
        if embedding and self.index_key:
            try:
                key, generation = await self._by(deadline, asyncio.to_thread, self._index_identity, embedding)
            except Exception as error:
                errors.append(f"向量配置：{type(error).__name__}")
        try:
            rows = await self._by(deadline, asyncio.to_thread, self.storage.recall_memory_rows,
                                  conversation_id, scope, key)
        except Exception as error:
            return [recall_diagnostic("timeout" if isinstance(error, TimeoutError) else "failed",
                                round((monotonic() - started) * 1000), ["读取索引：" + type(error).__name__])]

        try:
            rows, keyword = await self._by(deadline, asyncio.to_thread, _keyword_candidates,
                                           rows, request, recent, follow_up)
        except TimeoutError:
            return [recall_diagnostic("timeout", round((monotonic() - started) * 1000), ["关键词超时"])]
        anchor_vector, query_vector, vectors = [], [], {}
        # Leave room for version verification and the final selection even if a model stalls.
        model_deadline = deadline - .05
        if key and rows and self.model:
            try:
                anchor_vector, query_vector, vectors = await self._vectors(
                    embedding, key, generation, rows, request, query, limit, model_deadline,
                )
            except Exception as error:
                errors.append("向量超时" if isinstance(error, TimeoutError) else f"向量失败：{type(error).__name__}")

        scores = keyword
        if query_vector:
            try:
                scores = await self._by(
                    model_deadline, asyncio.to_thread, _hybrid_scores, rows, keyword,
                    vectors, anchor_vector, query_vector, follow_up,
                )
            except Exception as error:
                errors.append("向量排序超时" if isinstance(error, TimeoutError) else f"向量排序失败：{type(error).__name__}")
        ranked = sorted(
            (row for row in rows if scores[row["id"]] >= minimum),
            key=lambda row: (scores[row["id"]], row["source_conversation_id"] == conversation_id),
            reverse=True,
        )
        candidates = []
        seen = set()
        for row in ranked:
            content_key = "".join(row["content"].casefold().split())
            sources = {str(row["source_message_id"]), *(str(value) for value in json.loads(row["linked_source_ids"]))}
            if content_key in seen or sources & excluded_sources or row["id"] in recent_ids:
                continue
            seen.add(content_key)
            candidates.append(row)
            if len(candidates) == limit:
                break

        reranker = options["reranker"]
        if reranker and candidates and self.model and loop.time() < model_deadline:
            try:
                raw = await self._by(
                    model_deadline, self.model, reranker, "rerank",
                    {"query": query, "documents": [row["content"] for row in candidates]},
                    max(.01, model_deadline - loop.time()),
                )
                reranked = {}
                for item in raw["results"]:
                    index, score = int(item["index"]), float(item["relevance_score"])
                    if index in reranked or not 0 <= index < len(candidates) or not 0 <= score <= 1:
                        raise ValueError("invalid rerank result")
                    reranked[index] = score
                if not reranked:
                    raise ValueError("empty rerank result")
                candidates = [candidates[index] for index in sorted(reranked, key=reranked.get, reverse=True)
                              if reranked[index] >= minimum]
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
        selected_ids = set()
        for row in candidates:
            if versions.get(row["id"]) != row["updated_at"]:
                continue
            text = _fit(row, budget)
            injected = _memory_item(row, text) if text else ""
            if injected:
                budget -= estimate_text_tokens(injected) + 2  # newline between items
                selected_ids.add(row["id"])
            items.append({
                "classification": "native_long_term_memory",
                "source_type": "sqlite_long_term_memory",
                "source_id": str(row["id"]),
                "source_version": row["updated_at"],
                "title": f"小家长期记忆 #{row['id']} · {row['source_space'] or '共享'}",
                "retrieval_status": "succeeded",
                "selection_status": "selected" if injected else "not_selected",
                "original_text": row["content"],
                "injected_text": injected,
                "was_truncated": bool(text and text != row["content"]),
            })
        if cooldown:
            now = monotonic()
            recent_ids.update(dict.fromkeys(selected_ids, now))
            self._recent[conversation_id] = (now, topic, recent_ids)
            self._recent.move_to_end(conversation_id)
            if len(self._recent) > 256:
                self._recent.popitem(last=False)
        if errors:
            status = "partial" if items else "timeout" if any("超时" in error for error in errors) else "failed"
        else:
            status = "succeeded" if items else "empty"
        return [recall_diagnostic(status, round((monotonic() - started) * 1000), errors), *items]
