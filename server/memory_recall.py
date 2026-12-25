"""Bounded, per-turn retrieval of the home's shared native long-term memory."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape
from http.client import IncompleteRead
import json
from math import ceil, isfinite, log, sqrt
from statistics import median
from time import monotonic
import re
from uuid import uuid4
from urllib.error import HTTPError, URLError
from server.memory_tags import near_duplicate
from server.memory_segments import is_long_memory, memory_segments, segment_text

from server.model_calls import (
    BackgroundCallBlocked, EmbeddingRequestBusy, background_state, call_scope, error_details, model_timeout,
)
from server.context_projection import estimate_text_tokens


RECALL_POOL_PER_ROUTE = 24
RRF_RANK_CONSTANT = 60
LEXICAL_MIN_RELEVANCE = 0.75
RERANK_MIN_RELEVANCE = 0.75
INDEX_RETRY_DELAYS = (15, 30, 60, 120, 240)
CHAT_VECTOR_FAILURE_LIMIT = 3
CHAT_VECTOR_COOLDOWN_SECONDS = 30
MAX_RECALL_TIMEOUT_MS = 8000


@dataclass
class ChatVectorCircuit:
    failures: int = 0
    retry_at: float = 0.
    probing: bool = False


def _query_transport_failure(error):
    if isinstance(error, HTTPError):
        return False
    return isinstance(error, (TimeoutError, IncompleteRead, ConnectionError, URLError))


@dataclass
class IndexRun:
    key: str
    task_id: str = field(default_factory=lambda: uuid4().hex)
    batch_size: int = 24
    failures: int = 0
    retry_at: datetime | None = None
    error: str | None = None
    hard_pause: bool = False
    last_success_at: str | None = None
    prefer_history: bool = False
    progress_start: int | None = None
    progress_done: bool = False


def index_error(error) -> tuple[str, bool]:
    reason, hard_pause = error_details(error)
    if isinstance(error, BackgroundCallBlocked):
        return str(error), False
    if hard_pause:
        return f"{reason}：向量连接已暂停", False
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}：服务商拒绝向量请求", error.code in {429, 500, 502, 503, 504}
    if isinstance(error, URLError):
        if isinstance(error.reason, (TimeoutError, IncompleteRead)):
            error = error.reason
        else:
            return "向量连接暂时失败", True
    if isinstance(error, IncompleteRead):
        return "IncompleteRead：服务商响应读取不完整", True
    if isinstance(error, TimeoutError):
        return "TimeoutError：向量请求超时", True
    return f"{type(error).__name__}：向量请求或索引写入失败", False

DEFAULT_RECALL_SETTINGS = {
    "enabled": True,
    "scope": "global",
    "candidate_count": 5,
    "min_relevance": 0.65,
    "history_min_relevance": 0.75,
    "relative_enabled": True,
    "relative_margin": 0.05,
    "token_budget": 1600,
    "timeout_ms": 1200,
    "cooldown_seconds": 1800,
    "embedding": None,
    "reranker": None,
}


def recall_settings(storage) -> dict:
    fixed = ("candidate_count", "cooldown_seconds")
    saved = storage.get_memory_recall_settings()
    # Retain the threshold previously used by history even when Breath is adjusted.
    history_minimum = saved.get("history_min_relevance", saved.get("min_relevance", .75))
    return {**DEFAULT_RECALL_SETTINGS, **saved, "history_min_relevance": history_minimum,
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


def recall_diagnostic(status: str, elapsed: int, errors: list[str], semantic=None) -> dict:
    return {
        "classification": "native_memory_recall",
        "source_type": "sqlite_memory_recall",
        "title": "小家长期记忆召回",
        "retrieval_status": status,
        "selection_status": "not_selected",
        "retrieval_ms": elapsed,
        "last_error": "；".join(errors),
        **({"original_text": json.dumps(semantic, ensure_ascii=False, separators=(",", ":"))} if semantic is not None else {}),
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
    text = row.get("recall_content", row["content"])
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

def lexical_weights(terms, corpus):
    # Very small libraries cannot estimate common vocabulary reliably.
    denominator = max(100, len(corpus))
    weights = {}
    for term in terms:
        frequency = sum(term in text for text in corpus) / denominator
        weights[term] = .25 if frequency >= .25 else .60 if frequency >= .10 else .85 if frequency >= .03 else 1.
    return weights


def overlapping_term_weight(terms, hits, weights):
    total = group = 0.
    previous = ""
    for term in terms:
        if term in hits:
            if len(previous) == len(term) == 2 and previous[-1] == term[0]:
                group += weights[term]
            else:
                total += min(1.5, group)
                group = weights[term]
            previous = term
        else:
            total += min(1.5, group)
            group = 0.
            previous = ""
    return total + min(1.5, group)


def partially_repeated_text(text, reference, corpus):
    terms = set(breath_terms(text))
    common = terms & set(breath_terms(reference))
    if len(common) < 8:
        return False
    weights = {term: log((len(corpus) + 1) / (1 + sum(term in content for content in corpus)))
               for term in terms}
    total = sum(weights.values())
    return bool(total and sum(weights[term] for term in common) / total >= .35)


def partial_context_overlap(row, history, summary, summary_ids, corpus):
    if row.get("memory_type", "memory") != "memory" or row.get("kind") == "state":
        return False
    sources = set(row.get("source_message_ids") or ())
    if sources & history.keys():
        evidence = "\n".join(history[source] for source in sorted(sources & history.keys()))
        if partially_repeated_text(row["content"], evidence, corpus):
            return True
    return bool(sources & summary_ids and any(
        partially_repeated_text(row["content"], paragraph, corpus)
        for paragraph in summary.split("\n\n")
    ))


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
    return 1 + .02 * importance + (.01 if row.get("pinned") else 0) - .10 * remaining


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


def _content_units(text: str) -> tuple[str, ...]:
    # Compare complete sentences/lines without altering the injected text.
    return tuple(" ".join(part.split()) for part in re.split(r"(?<=[。！？!?])|\n+", text) if part.strip())


def fully_repeated_text(text: str, reference: str) -> bool:
    units, evidence = _content_units(text), _content_units(reference)
    return bool(units) and any(evidence[i:i + len(units)] == units
                               for i in range(len(evidence) - len(units) + 1))


def _repeated_in_context(row, history: dict[int, str], summary: str, summary_ids: set[int]) -> bool:
    # Feelings, dreams, knowledge and state records can add information even
    # when their source wording is familiar.
    if row.get("memory_type", "memory") != "memory" or row.get("kind") == "state":
        return False
    sources = set(row.get("source_message_ids") or ())
    if not sources or not sources <= (history.keys() | summary_ids):
        return False
    evidence = "\n".join(history[source] for source in sorted(sources & history.keys()))
    if sources & summary_ids:
        evidence = "\n".join(filter(None, (summary, evidence)))
    return fully_repeated_text(row["content"], evidence)


def _repeated_memory(row, other) -> bool:
    if any(row.get(key) != other.get(key) for key in ("memory_type", "kind", "mood", "intensity", "title")):
        return False
    sources = set(row.get("source_message_ids") or ())
    other_sources = set(other.get("source_message_ids") or ())
    if _content_units(row["content"]) == _content_units(other["content"]):
        return sources <= other_sources
    return (bool(sources) and sources <= other_sources
            and near_duplicate(row["content"], other["content"])
            and fully_repeated_text(row["content"], other["content"]))


def deduplicate_recall_candidates(rows, *, loaded_history=None, summary_text="", summary_ids=()):
    """Leave uncertain or independently valuable records in their existing rank order."""
    history = loaded_history or {}
    summary_ids = set(summary_ids)
    candidates = []
    for row in rows:
        if _repeated_in_context(row, history, summary_text, summary_ids):
            continue
        if any(_repeated_memory(row, other) for other in candidates):
            continue
        # If a later candidate includes a previously seen record in full,
        # prefer the complete record without discarding its extra information.
        candidates = [other for other in candidates if not _repeated_memory(other, row)]
        candidates.append(row)
    return candidates



class MemoryRecall:
    def __init__(self, storage, *, model=None, index_key=None, index_pause_reason=None):
        self.storage = storage
        self.model = model
        self.index_key = index_key
        self.index_pause_reason = index_pause_reason
        self._index_lock = asyncio.Lock()
        self._index_running = None
        self._index_run = None
        self._manual_index_task = None
        self._chat_vector_circuits: dict[str, ChatVectorCircuit] = {}

    @staticmethod
    async def _by(deadline, function, *args, **kwargs):
        async with model_timeout(deadline=deadline):
            return await function(*args, **kwargs)

    async def _vectors(self, route, request, query, deadline, diagnostics):
        queries = [request, query] if request != query else [request]
        started = monotonic()
        try:
            raw = await self._by(deadline, self.model, route, "embeddings", {"input": queries},
                                 max(.01, deadline - asyncio.get_running_loop().time()))
        finally:
            diagnostics["api_ms"] = round((monotonic() - started) * 1000)
        return raw, len(queries)

    def _index_identity(self, route) -> tuple[str, int]:
        generation = self.storage.memory_index_generation()
        key = self.index_key(route)
        return (f"{key}:{generation}" if generation else key), generation

    async def _index_configuration(self):
        route = (await asyncio.to_thread(recall_settings, self.storage))["embedding"]
        if not route:
            return None, None, 0, None
        try:
            key, generation = await asyncio.to_thread(self._index_identity, route)
            return route, key, generation, None
        except Exception as error:
            return route, None, 0, f"无法读取向量连接（{type(error).__name__}）"

    async def index_status(self) -> dict:
        route, key, _, error = await self._index_configuration()
        counts, history = await asyncio.gather(
            asyncio.to_thread(self.storage.memory_index_counts, key),
            asyncio.to_thread(self.storage.history_index_counts, key),
        )
        run = self._index_run if self._index_run and self._index_run.key == key else None
        retry_at = run.retry_at if run else None
        error = error or (run.error if run else None)
        status = "unconfigured"
        if route:
            if key and self.index_pause_reason and not self._manual_index_task:
                error = await asyncio.to_thread(self.index_pause_reason, route) or error
            enabled = (await asyncio.to_thread(background_state, self.storage))["enabled"]
            status = ("running" if key and self._index_running == key else "waiting_retry" if retry_at else "failed" if error
                      else "paused" if not enabled and not self._manual_index_task and (counts["pending"] or counts["segments"]["pending"] or history["pending"] or history["preparing"])
                      else "pending" if counts["pending"] or counts["segments"]["pending"] or history["pending"] or history["preparing"]
                      else "ready")
        pending = counts["pending"] + counts["segments"]["old_available"] + history["pending"]
        completed = counts["indexed"] - counts["segments"]["old_available"] + history["indexed"]
        progress = None
        if run and run.progress_start is not None:
            done = max(0, completed - run.progress_start)
            if status == "ready":
                run.progress_done = True
            progress = {"completed": done, "total": done + pending,
                        "active": not run.progress_done and status in ("running", "pending")}
        return {**counts, "history": history, "status": status, "error": error,
                "maintenance_pending": pending, "progress": progress,
                "manual_queued": bool(self._manual_index_task),
                "model": route.get("model") if route else None,
                "retry_at": retry_at.isoformat() if retry_at else None,
                "last_success_at": run.last_success_at if run else None}

    async def index_listing(self, kind, page, *, query="", status="", conversation_id="", memory_filter=""):
        route, key, _, _ = await self._index_configuration()
        if kind == "breath":
            listing = await asyncio.to_thread(self.storage.memory_index_listing, key, bool(route), query, status, page, memory_filter)
            counts = await asyncio.to_thread(self.storage.memory_index_counts, key)
            listing["counts"] = {"all": counts["total"], "long": counts["segments"]["total"],
                                 "pending": counts["pending"] + counts["segments"]["old_available"]}
            return listing
        listing = await asyncio.to_thread(self.storage.history_index_listing, key, bool(route), conversation_id, page)
        if conversation_id:
            for item in listing["items"]:
                item["reply_ids"] = json.loads(item["reply_ids"])
        return listing

    def retry_index(self) -> None:
        self._manual_index_task = uuid4().hex
        if self._index_run is not None:
            self._index_run.failures = 0
            self._index_run.hard_pause = False
            self._index_run.retry_at = self._index_run.error = None

    async def rebuild_index(self) -> None:
        await asyncio.to_thread(self.storage.reset_memory_index)
        self._index_run = None
        self.retry_index()

    async def refresh_index(self) -> int:
        if self._index_lock.locked():
            return 0
        async with self._index_lock:
            route, key, generation, _ = await self._index_configuration()
            eligible_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            enabled = (await asyncio.to_thread(background_state, self.storage))["enabled"]
            manual_task = self._manual_index_task
            if not route:
                self._index_run = None
            if not key or self.model is None or (not enabled and not manual_task):
                await asyncio.to_thread(self.storage.refresh_history_segments)
                if not key and manual_task == self._manual_index_task:
                    self._manual_index_task = None
                return 0
            run = self._index_run
            if run is None or run.key != key:
                run = self._index_run = IndexRun(key)
            if self.index_pause_reason and not manual_task:
                pause = await asyncio.to_thread(self.index_pause_reason, route)
                if pause:
                    return 0
                if run.hard_pause:
                    run.hard_pause = False
                    run.error = None
            if run.error and (not run.retry_at or datetime.now(timezone.utc) < run.retry_at):
                return 0
            size = run.batch_size
            self._index_running = key
            try:
                pending, history = await asyncio.gather(
                    asyncio.to_thread(self.storage.pending_memory_vectors, key, (size + 1) // 2),
                    asyncio.to_thread(self.storage.pending_history_vectors, key, max(1, size // 2)),
                )
                segments = await asyncio.to_thread(self.storage.pending_memory_segments, key, max(0, (size + 1) // 2 - len(pending)))
                if size == 1 and (pending or segments) and history:
                    if run.prefer_history:
                        pending = segments = []
                    else:
                        history = []
                    run.prefer_history = not run.prefer_history
                batch = pending + segments + history
                size = len(batch)
                if batch:
                    if run.progress_start is None or run.progress_done:
                        counts, history_counts = await asyncio.gather(
                            asyncio.to_thread(self.storage.memory_index_counts, key),
                            asyncio.to_thread(self.storage.history_index_counts, key),
                        )
                        run.progress_start = counts["indexed"] - counts["segments"]["old_available"] + history_counts["indexed"]
                        run.progress_done = False
                    async with asyncio.timeout(22) as timer:
                        with call_scope("embedding_index_manual" if manual_task else "embedding_index",
                                        task_id=manual_task or run.task_id, related_id=key,
                                        automatic=not manual_task, deadline=timer.when(), eligible_at=eligible_at):
                            raw = await self.model(route, "embeddings", {
                                "input": [_model_text(row["content"]) for row in batch],
                            }, 20)
                    vectors = _response_vectors(raw, size)
                    if pending:
                        await asyncio.to_thread(self.storage.save_memory_vectors, key, [
                            (row["id"], row["updated_at"], row["content"], vectors[index])
                            for index, row in enumerate(pending)
                        ], generation)
                    if segments:
                        await asyncio.to_thread(self.storage.save_memory_segment_vectors, key,
                            [(row, vectors[len(pending) + index]) for index, row in enumerate(segments)], generation)
                    if history:
                        await asyncio.to_thread(
                            self.storage.save_history_vectors, key,
                            [(row, vectors[len(pending) + len(segments) + index]) for index, row in enumerate(history)], generation,
                        )
                    run.last_success_at = datetime.now(timezone.utc).isoformat()
                    run.task_id = uuid4().hex
                else:
                    if manual_task == self._manual_index_task:
                        self._manual_index_task = None
                    if run.progress_start is not None:
                        run.progress_done = True
                run.failures = 0
                run.error = run.retry_at = None
                return size
            except BackgroundCallBlocked:
                return 0
            except Exception as error:
                run.error, transient = index_error(error)
                run.hard_pause = error_details(error)[1] and not manual_task
                run.retry_at = None
                if transient:
                    run.batch_size = max(1, size // 2)
                    if run.failures < len(INDEX_RETRY_DELAYS):
                        run.retry_at = datetime.now(timezone.utc) + timedelta(seconds=INDEX_RETRY_DELAYS[run.failures])
                        run.failures += 1
                        return 0
                if manual_task == self._manual_index_task:
                    self._manual_index_task = None
                raise
            finally:
                self._index_running = None

    def _history_matches(self, key, generation, message_id, current, contextual, minimum, excluded, as_of):
        ranked = []
        for row in self.storage.history_vector_rows(key, generation, message_id, as_of=as_of):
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

    async def test_recall(self, conversation_id: str, query: str, *, history_matches=None, as_of=None) -> dict:
        preview = {}
        diagnostics, *_ = await self.recall(conversation_id, query, [], preview=preview, history_matches=history_matches,
                                            history_as_of=as_of)
        return {"status": diagnostics["retrieval_status"], "error": diagnostics["last_error"],
                "elapsed_ms": diagnostics["retrieval_ms"], **preview}

    async def recall(self, conversation_id: str, request: str, recent: list[str], *,
                     history_message_id=None, history_matches=None, history_excluded=(), preview=None,
                     history_as_of=None, local_only=False, loaded_history=None,
                     summary_text="", summary_ids=(), vector_recent=None, related_history=None, dedup_context=None) -> list[dict]:
        started = monotonic()
        loop = asyncio.get_running_loop()
        try:
            options = await self._by(loop.time() + 1, asyncio.to_thread, recall_settings, self.storage)
        except Exception as error:
            return [recall_diagnostic("failed", round((monotonic() - started) * 1000), [type(error).__name__])]
        if not options["enabled"] and preview is None:
            return []
        timeout = options["timeout_ms"] / 1000
        deadline = loop.time() + max(0, timeout - (monotonic() - started))
        model_deadline = deadline - min(.15, timeout / 4)  # reserve time to verify current versions
        reranker = options["reranker"] if self.model and not local_only else None
        search_deadline = model_deadline - (min(.30, timeout / 3) if reranker else 0)
        # Keep time for local memory/history scoring even after a slow response.
        vector_deadline = search_deadline - min(.75, timeout / 6)
        recent = [line.strip()[-350:] for line in recent[-6:] if line.strip()]
        request = request.strip()[-600:]
        query = "\n".join([*recent, request]).strip()
        vector_context = recent[-3:] if vector_recent is None else vector_recent
        vector_query = "\n".join([*(line.strip()[-180:] for line in vector_context if line.strip()), request]).strip()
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
        embedding = None if local_only else options["embedding"]
        vector_minimum = options["min_relevance"]
        preview_similarities = {}
        matched_segments = {}
        segment_scores = {}
        semantic_diagnostics = {"configured": bool(embedding), "absolute_threshold": vector_minimum, "median_similarity": None,
                                "effective_threshold": vector_minimum, "relative_filtered": 0,
                                "relative_enabled": options["relative_enabled"], "relative_margin": options["relative_margin"],
                                "history_threshold": options["history_min_relevance"], "errors": [],
                                "scored_count": 0, "selected_count": 0, "p90_similarity": None,
                                "max_similarity": None}
        search_history = history_message_id is not None or history_as_of is not None

        def keyword_scores(rows):
            corpus = [row["content"].casefold() for row in rows]
            weights = lexical_weights(terms, corpus)
            matches = {}
            for row, content in zip(rows, corpus):
                current_hits = {term for term in current_terms if term in content}
                context_hits = {term for term in context_terms if term in content}
                current_score = .95 * min(1, sum(weights[term] for term in current_hits) / min(4, len(current_terms) or 1))
                if row.get("memory_type") == "dream":
                    if current_score >= .85:
                        matches[row["id"]] = (current_score, len(current_hits))
                    continue
                score = max(
                    current_score,
                    .80 * min(1, overlapping_term_weight(context_terms, context_hits, weights) / min(4, len(context_terms) or 1)),
                )
                if current_hits or context_hits:
                    matches[row["id"]] = (score + (.02 if current_hits and context_hits else 0),
                                          len(current_hits) + len(context_hits))
            return matches

        async def full_text_matches():
            try:
                if preview is not None or local_only:
                    return await self._by(search_deadline, asyncio.to_thread, self.storage.breath_lexical_hits,
                                          terms, read_only=True)
                return await self._by(search_deadline, asyncio.to_thread, self.storage.breath_lexical_hits, terms)
            except Exception as error:
                errors.append("全文索引：" + type(error).__name__)
                return {}

        def circuit_paused(circuit):
            if circuit is None:
                return False
            now = loop.time()
            if circuit.retry_at <= now and not circuit.probing:
                return False
            semantic_diagnostics["errors"].append({"stage": "circuit", "type": "CircuitOpen"})
            semantic_diagnostics["cooldown_remaining_ms"] = round(max(0, circuit.retry_at - now) * 1000)
            errors.append("向量连接冷却中，使用词法检索")
            return True

        async def semantic_matches(key, generation, rows, circuit):
            if not key or (not rows and not search_history) or circuit_paused(circuit):
                return {}
            if loop.time() >= vector_deadline:
                semantic_diagnostics["errors"].append({"stage": "api", "type": "BudgetExhausted"})
                errors.append("向量请求预算已用完，使用词法检索")
                return {}
            probing = bool(circuit and circuit.retry_at)
            if probing:
                circuit.probing = True
            stage = "api"
            calculation_started = None
            try:
                raw, query_count = await self._vectors(embedding, request or vector_query, vector_query,
                                                       vector_deadline, semantic_diagnostics)
                if circuit is not None:
                    circuit.failures = 0
                    circuit.retry_at = 0.
                stage = "response_validation"
                calculation_started = monotonic()
                vectors = _response_vectors(raw, query_count)
                request_vector, query_vector = vectors[0], vectors[query_count - 1]
                stage = "memory_scoring"
                scores = {}
                dream_scores = {}
                for row in rows:
                    if loop.time() >= search_deadline:
                        raise TimeoutError("memory scoring exceeded recall deadline")
                    parts = row.get("segments", []) if is_long_memory(row) else []
                    try:
                        whole = json.loads(row["vector"]) if row["vector"] else None
                    except (ValueError, TypeError):
                        whole = None
                    # Keep the whole-memory index in use until this memory's new
                    # segments are complete. New long memories can use available parts.
                    if parts and len(parts) != parts[0]["part_count"] and whole:
                        if (not isinstance(whole, list) or len(whole) != len(request_vector) or not any(whole)
                                or any(not isinstance(value, (int, float)) or not isfinite(value) for value in whole)):
                            whole = None
                    use_parts = parts and (not whole or len(parts) == parts[0]["part_count"])
                    candidates = [(part, part["vector"]) for part in parts] if use_parts else [(None, whole)]
                    best = None
                    dream_best = None
                    for part, vector in candidates:
                        try:
                            if part is not None:
                                vector = json.loads(vector)
                            if not isinstance(vector, list) or len(vector) != len(request_vector) or not any(vector):
                                continue
                            current = sum(a * b for a,b in zip(request_vector, vector))
                            contextual = sum(a * b for a,b in zip(query_vector, vector))
                        except (TypeError, ValueError):
                            continue
                        if not isfinite(current) or not isfinite(contextual):
                            continue
                        current = max(0., min(1., current))
                        contextual = max(0., min(1., contextual))
                        similarity = max(current, .9 * contextual + .1 * current)
                        if row.get("memory_type") == "dream" and request and (
                            dream_best is None or current > dream_best[0]
                        ):
                            dream_best = current, part
                        if preview is not None and part is not None:
                            segment_scores.setdefault(row["id"], []).append({"part": part["part"] + 1,
                                "start": part["start_offset"], "end": part["end_offset"], "similarity": similarity})
                        if best is None or similarity > best[0]:
                            best = similarity, part
                    if best is None:
                        continue
                    similarity, part = best
                    scores[row["id"]] = similarity
                    if row.get("memory_type") == "dream":
                        dream_scores[row["id"]] = dream_best[0] if dream_best else 0
                        if dream_best:
                            similarity, part = dream_best
                    if part is not None:
                        text = segment_text(row["content"], part["start_offset"], part["end_offset"])
                        matched_segments[row["id"]] = {"part": part["part"] + 1, "total": part["part_count"],
                            "start": part["start_offset"], "end": part["end_offset"], "content": text,
                            "similarity": similarity}
                middle = median(scores.values()) if scores else None
                threshold = max(vector_minimum, middle + options["relative_margin"]) if middle is not None and options["relative_enabled"] else vector_minimum
                ordered = sorted(scores.values())
                semantic_diagnostics.update(median_similarity=middle, effective_threshold=threshold,
                    relative_threshold=middle + options["relative_margin"] if middle is not None and options["relative_enabled"] else None,
                    p90_similarity=ordered[ceil(.9 * len(ordered)) - 1] if ordered else None,
                    max_similarity=ordered[-1] if ordered else None, scored_count=len(ordered),
                    missing_or_invalid_count=len(rows) - len(ordered),
                    absolute_filtered=sum(score < vector_minimum for score in ordered),
                    relative_filtered=sum(vector_minimum <= score < threshold for score in ordered),
                    memory_scoring_ms=round((monotonic() - calculation_started) * 1000))
                preview_similarities.update(scores)
                matches = {memory_id: score for memory_id, score in scores.items() if score >= threshold}
                for memory_id, score in dream_scores.items():
                    if score >= max(.85, threshold):
                        matches[memory_id] = score
                    else:
                        matches.pop(memory_id, None)
                if preview is not None:
                    for memory_id, part in matched_segments.items():
                        part["matched_parts"] = sorted((item for item in segment_scores[memory_id] if item["similarity"] >= threshold),
                                                       key=lambda item: (-item["similarity"], item["part"]))
                if search_history and history_matches is not None:
                    history_started = monotonic()
                    try:
                        history_matches.update(await self._by(
                            search_deadline, asyncio.to_thread, self._history_matches,
                            key, generation, history_message_id, request_vector, query_vector,
                            options["history_min_relevance"], history_excluded, history_as_of,
                        ))
                        semantic_diagnostics["history_candidate_count"] = len(history_matches)
                    except Exception as error:
                        errors.append("历史向量：" + type(error).__name__)
                        semantic_diagnostics["errors"].append({"stage": "history_scoring", "type": type(error).__name__})
                    finally:
                        semantic_diagnostics["history_scoring_ms"] = round((monotonic() - history_started) * 1000)
                return matches
            except EmbeddingRequestBusy:
                semantic_diagnostics.pop("api_ms", None)
                semantic_diagnostics["errors"].append({"stage": "circuit", "type": "EmbeddingRequestBusy"})
                errors.append("前一次向量请求仍在结束，使用词法检索")
                return {}
            except Exception as error:
                if circuit is not None and stage == "api":
                    if _query_transport_failure(error):
                        circuit.failures += 1
                        if circuit.failures >= CHAT_VECTOR_FAILURE_LIMIT or probing:
                            circuit.retry_at = loop.time() + CHAT_VECTOR_COOLDOWN_SECONDS
                    elif not isinstance(error, BackgroundCallBlocked):
                        circuit.failures = 0
                        circuit.retry_at = 0.
                semantic_diagnostics["errors"].append({"stage": stage, "type": type(error).__name__})
                if calculation_started is not None:
                    semantic_diagnostics["memory_scoring_ms"] = round((monotonic() - calculation_started) * 1000)
                errors.append("向量超时" if isinstance(error, TimeoutError) else "向量失败：" + type(error).__name__)
                return {}
            finally:
                if probing:
                    circuit.probing = False

        async def search_rows():
            key, generation = "", 0
            circuit = None
            if embedding and self.index_key and self.model:
                try:
                    config_deadline = min(search_deadline, loop.time() + timeout / 3)
                    key, generation = await self._by(config_deadline, asyncio.to_thread, self._index_identity, embedding)
                except Exception as error:
                    errors.append(f"向量配置：{type(error).__name__}")
                    semantic_diagnostics["errors"].append({"stage": "index_config", "type": type(error).__name__})
            if key and preview is None and not conversation_id.startswith("reading-"):
                circuit = self._chat_vector_circuits.setdefault(key, ChatVectorCircuit())
                if circuit_paused(circuit):
                    key = ""
            index_started = monotonic()
            try:
                rows = await self._by(search_deadline, asyncio.to_thread, self.storage.recall_memory_rows,
                                      conversation_id, options["scope"], key)
                for row in rows:
                    source_ids = [row["source_message_id"], *json.loads(row["linked_source_ids"])]
                    row["source_message_ids"] = list(dict.fromkeys(value for value in source_ids if value is not None))
                rows = [row for row in rows if not row["archived"]]
            except Exception as error:
                errors.append("读取索引：" + type(error).__name__)
                semantic_diagnostics["errors"].append({"stage": "index_read", "type": type(error).__name__})
                return [], {}, {}
            finally:
                semantic_diagnostics["index_read_ms"] = round((monotonic() - index_started) * 1000)

            async def keywords():
                try:
                    return await self._by(search_deadline, asyncio.to_thread, keyword_scores, rows)
                except TimeoutError:
                    errors.append("关键词超时")
                    return {}

            literal, semantic = await asyncio.gather(keywords(), semantic_matches(key, generation, rows, circuit))
            return rows, literal, semantic

        (rows, literal, semantic), full_text = await asyncio.gather(search_rows(), full_text_matches())
        lexical = {}
        for row in rows:
            memory_id = row["id"]
            keyword_score, hits = literal.get(memory_id, (0, 0))
            fts_hit = bool(full_text.get(memory_id))
            score = keyword_score + (.02 if hits and fts_hit else 0)
            if score >= LEXICAL_MIN_RELEVANCE:
                lexical[memory_id] = score

        ranking_started = monotonic()
        corpus = [row["content"].casefold() for row in rows]
        if dedup_context is not None:
            dedup_context["corpus"] = corpus
        history_evidence = {**(loaded_history or {}), **(related_history or {})}
        covered_summary = set(summary_ids)
        now = datetime.now(timezone.utc)
        cooling_dreams = {row["id"] for row in rows if row.get("memory_type") == "dream"
                          and (last := _date(row.get("last_surfaced_at"))) is not None
                          and (now-last).total_seconds() < 6*3600}
        for memory_id in cooling_dreams:
            lexical.pop(memory_id, None)
            semantic.pop(memory_id, None)
        adjustments = {
            row["id"]: _rank_adjustment(row, now, options["cooldown_seconds"]) *
            (.9 if partial_context_overlap(row, history_evidence, summary_text, covered_summary, corpus) else 1.)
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

        candidates = deduplicate_recall_candidates(
            sorted((row for row in rows if row["id"] in ranking),
                   key=lambda row: (-ranking[row["id"]], row["content"], row["id"])),
            loaded_history=history_evidence, summary_text=summary_text, summary_ids=covered_summary,
        )

        for row in candidates:
            if not is_long_memory(row):
                continue
            match = matched_segments.get(row["id"]) if row["id"] in semantic else None
            if match is None:
                # Lexical recall remains available even before fragment indexing.
                parts = memory_segments(row["content"])
                if parts and terms:
                    rank = lambda bounds: (sum(term in row["content"][bounds[0]:bounds[1]].casefold() for term in current_terms),
                                           sum(term in row["content"][bounds[0]:bounds[1]].casefold() for term in context_terms))
                    start, end = max(parts, key=rank)
                    if any(rank((start, end))):
                        match = {"part": parts.index((start, end)) + 1, "total": len(parts), "start": start, "end": end,
                                 "content": segment_text(row["content"], start, end), "similarity": None}
            if match is not None:
                row["recall_content"] = ("…\n" if match["start"] else "") + match["content"] + ("\n…" if match["end"] < len(row["content"]) else "")
                row["recall_segment"] = match

        recalled = candidates
        dedup_ids = {row["id"] for row in candidates}
        semantic_diagnostics.update(lexical_eligible_count=len(lexical), eligible_count=len(semantic),
                                    pool_count=len(semantic_ranks), after_dedup_count=len(semantic.keys() & dedup_ids),
                                    ranking_ms=round((monotonic() - ranking_started) * 1000))
        rerank_scores = {}
        if reranker and candidates:
            try:
                raw = await self._by(
                    model_deadline, self.model, reranker, "rerank",
                    {"query": "\n".join(filter(None, [request, *recent])),
                     "documents": [_model_text(row.get("recall_content", row["content"]), 2000) for row in candidates],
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

        candidate_ids = {row["id"] for row in candidates}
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
        selected_ids = {int(item["source_id"]) for item in items if item["selection_status"] == "selected"}
        eligible_ids = set(semantic)
        ranked_ids = set(ranking)
        version_ids = {row["id"] for row in candidates if versions.get(row["id"]) == row["updated_at"]}
        semantic_diagnostics.update(selected_count=len(eligible_ids & selected_ids),
                                    after_rerank_count=len(eligible_ids & candidate_ids),
                                    excluded={
                                        "route_pool": len(eligible_ids - ranked_ids),
                                        "duplicate": len((eligible_ids & ranked_ids) - dedup_ids),
                                        "rerank": len((eligible_ids & dedup_ids) - candidate_ids),
                                        "version": len((eligible_ids & candidate_ids) - version_ids),
                                        "capacity_or_budget": len((eligible_ids & version_ids) - selected_ids),
                                    })
        if preview is not None:
            selection = {int(item["source_id"]): rank for rank, item in enumerate(
                (item for item in items if item["selection_status"] == "selected"), start=1)}
            preview.update(scope=options["scope"], semantic=semantic_diagnostics, items=[{
                "id": row["id"], "content": row["content"], "title": row["title"],
                "source_space": row["source_space"], "source_conversation_id": row["source_conversation_id"],
                "source_message_ids": row["source_message_ids"], "occurred_at": row["occurred_at"],
                "vector_similarity": preview_similarities.get(row["id"]),
                "segment": row.get("recall_segment") or matched_segments.get(row["id"]),
                "rerank_score": rerank_scores.get(row["id"]), "selected_rank": selection.get(row["id"]),
            } for row in recalled])
        if errors:
            status = "partial" if items else "timeout" if any("超时" in error or error.endswith("TimeoutError") for error in errors) else "failed"
        else:
            status = "succeeded" if items else "empty"
        return [recall_diagnostic(status, round((monotonic() - started) * 1000), errors, semantic_diagnostics), *items]
