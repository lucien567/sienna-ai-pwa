"""Local records of model attempts and background connection pauses."""
import asyncio
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead
import json
import logging
import os
import re
import socket
from time import monotonic
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from uuid import uuid4

from server.provider_usage import normalize_codex_usage, normalize_usage

_LOG = logging.getLogger(__name__)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_call_attempts (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, source TEXT NOT NULL,
    conversation_id TEXT, message_id INTEGER, related_id TEXT,
    provider_id TEXT NOT NULL, model_id TEXT NOT NULL, profile_id TEXT NOT NULL,
    connection_id TEXT NOT NULL, connection_name TEXT NOT NULL, destination_fingerprint TEXT NOT NULL,
    started_at TEXT NOT NULL, finished_at TEXT, submission_status TEXT NOT NULL,
    status TEXT NOT NULL, error_reason TEXT, transport_retries INTEGER NOT NULL DEFAULT 0,
    raw_usage TEXT, input_tokens INTEGER, cached_input_tokens INTEGER,
    cache_creation_input_tokens INTEGER, output_tokens INTEGER, total_tokens INTEGER,
    elapsed_ms INTEGER, automatic INTEGER NOT NULL DEFAULT 0, continuation_reservations INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS model_call_attempts_by_time ON model_call_attempts(started_at);
CREATE INDEX IF NOT EXISTS model_call_attempts_by_task ON model_call_attempts(task_id, source);
CREATE INDEX IF NOT EXISTS model_call_attempts_by_related ON model_call_attempts(source, related_id);
CREATE TABLE IF NOT EXISTS model_call_metric_links (
    assistant_message_id INTEGER PRIMARY KEY REFERENCES reply_metrics(assistant_message_id) ON DELETE CASCADE,
    task_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_call_pauses (
    provider_id TEXT NOT NULL, connection_id TEXT NOT NULL, destination_fingerprint TEXT NOT NULL,
    reason TEXT NOT NULL, PRIMARY KEY(provider_id, connection_id, destination_fingerprint)
);
"""


def utc_stamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def expire_interrupted_attempts(db):
    now = datetime.now(timezone.utc)
    # A different server worker can still own a live turn.
    limit = max(600, float(os.environ.get("CODEX_TURN_TIMEOUT_SECONDS", "600")))
    cutoff = (now - timedelta(seconds=limit + 300)).isoformat().replace("+00:00", "Z")
    if db.execute("SELECT 1 FROM model_call_attempts WHERE status='running' AND started_at<? LIMIT 1",
                  (cutoff,)).fetchone():
        db.execute("""UPDATE model_call_attempts SET status='interrupted', error_reason='attempt_interrupted',
            finished_at=? WHERE status='running' AND started_at<?""", (utc_stamp(), cutoff))


def background_state_from_db(db):
    row = db.execute("SELECT value FROM app_preferences WHERE key='background_model_calls'").fetchone()
    return json.loads(row[0]) if row else {"enabled": True, "resumed_at": None}


def background_state(storage):
    storage.initialize()
    with storage._database() as db:
        return background_state_from_db(db)


def paused_connections(storage):
    storage.initialize()
    with storage._database() as db:
        return [dict(row) for row in db.execute(
            "SELECT provider_id, connection_id, reason FROM model_call_pauses ORDER BY provider_id, connection_id"
        )]


def connection_pause_reason(storage, route):
    storage.initialize()
    with storage._database() as db:
        row = db.execute("""SELECT reason FROM model_call_pauses
            WHERE provider_id=? AND connection_id=? AND destination_fingerprint=?""",
                         connection_identity(route)).fetchone()
        return row[0] if row else None


def connection_identity(route):
    return (route.get("provider_id", ""), route.get("connection_id") or route.get("profile_id", ""),
            route.get("destination_fingerprint", ""))


def set_background_enabled(storage, enabled):
    storage.initialize()
    with storage._database() as db:
        db.execute("BEGIN IMMEDIATE")
        state = background_state_from_db(db)
        if state["enabled"] != enabled:
            state = {"enabled": enabled, "resumed_at": utc_stamp() if enabled else state["resumed_at"]}
            db.execute("""INSERT INTO app_preferences VALUES('background_model_calls', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (json.dumps(state),))
        return state


@dataclass(frozen=True)
class CallScope:
    source: str
    conversation_id: str | None = None
    message_id: int | None = None
    task_id: str = ""
    related_id: str | None = None
    automatic: bool = False
    deadline: float | None = None
    eligible_at: str | None = None
    storage: object = None
    observe_capability: Callable[[str, str], None] | None = None
    observe_sources: Callable[[list[dict[str, str]]], None] | None = None
    diagnostics: list | None = None


current_call = ContextVar("model_call_scope", default=None)
transport_attempt = ContextVar("model_transport_attempt", default=None)
model_call_deadline = ContextVar("model_call_deadline", default=None)


@contextmanager
def call_scope(source, conversation_id=None, message_id=None, *, task_id=None, related_id=None,
               automatic=False, deadline=None, eligible_at=None, storage=None, observe_capability=None,
               observe_sources=None, diagnostics=None):
    scope = CallScope(source, conversation_id, message_id, task_id or uuid4().hex,
                      str(related_id) if related_id is not None else None, automatic, deadline, eligible_at, storage,
                      observe_capability, observe_sources, diagnostics)
    token = current_call.set(scope)
    try:
        yield scope
    finally:
        current_call.reset(token)


@asynccontextmanager
async def model_timeout(*, seconds=None, deadline=None):
    timer = asyncio.timeout(seconds) if deadline is None else asyncio.timeout_at(deadline)
    async with timer:
        token = model_call_deadline.set(timer.when())
        try:
            yield
        finally:
            model_call_deadline.reset(token)


class BackgroundCallBlocked(RuntimeError):
    pass


class EmbeddingRequestBusy(BackgroundCallBlocked):
    pass


class UpstreamModelError(RuntimeError):
    def __init__(self, error):
        fields = error if isinstance(error, dict) else {}
        code = fields.get("code") or fields.get("type")
        self.reason = code if isinstance(code, str) and code in _HARD_ERROR_CODES else "provider_error"
        if self.reason == "provider_error" and isinstance(error, str):
            reason, hard = error_details(RuntimeError(error))
            if hard:
                self.reason = reason
        self.hard_pause = self.reason != "provider_error"
        super().__init__(self.reason)


_HARD_ERROR_CODES = {
    "insufficient_quota", "insufficient_balance", "billing_hard_limit_reached",
    "invalid_api_key", "authentication_error", "permission_error", "permission_denied", "credit_balance_too_low",
}


def observe_stream_usage(raw, model=None):
    if attempt := transport_attempt.get():
        attempt.observe_usage(raw if raw else None, model)


def error_details(error):
    if isinstance(error, HTTPError):
        if not hasattr(error, "model_call_classification"):
            error.model_call_classification = _error_details(error)
        return error.model_call_classification
    return _error_details(error)


def _error_details(error):
    """Store error classifications without storing response bodies or credentials."""
    while error is not None:
        if isinstance(error, BackgroundCallBlocked):
            return str(error), False
        if isinstance(error, UpstreamModelError):
            return error.reason, error.hard_pause
        if isinstance(error, HTTPError):
            if error.code in {401, 403, 402}:
                return f"HTTP {error.code}", True
            if error.code in {400, 429} and error.fp is not None:
                embedding_http = getattr(error, "embedding_http", None)
                try:
                    data = error.read(8192)
                    if embedding_http is not None:
                        embedding_http["received_bytes"] = len(data)
                    body = json.loads(data)
                    detail = body.get("error", {})
                    code = (detail.get("code") or detail.get("type")) if isinstance(detail, dict) else None
                    if isinstance(code, str) and code in _HARD_ERROR_CODES:
                        return f"HTTP {error.code} ({code})", True
                except IncompleteRead as read_error:
                    if embedding_http is not None:
                        embedding_http["received_bytes"] = len(read_error.partial)
                except (ValueError, OSError, AttributeError):
                    pass
            return f"HTTP {error.code}", False
        if isinstance(error, URLError):
            return error_details(error.reason) if isinstance(error.reason, BaseException) else ("connection_error", False)
        reason = str(error).lower()
        for label, pattern in (
            ("authentication", r"unauthorized|invalid api key|not logged in|authentication failed|run /login|(?:http|status code)\s*401"),
            ("permission", r"permission denied|(?:http|status code)\s*403"),
            ("billing", r"insufficient[_ ](?:quota|balance|credits)|credit balance is too low|billing hard limit|hit your usage limit|(?:http|status code)\s*402"),
        ):
            if re.search(pattern, reason):
                return label, True
        if error.__cause__ is None:
            for label, phrase in (
                ("TimeoutError", "timed out"),
                ("missing_provider_configuration", "missing required config"),
                ("profile_not_found", "saved configuration not found"),
                ("invalid_response", "invalid json"),
                ("incomplete_response", "without completion"),
                ("empty_response", "returned no"),
            ):
                if phrase in reason:
                    return label, False
            return type(error).__name__, False
        error = error.__cause__


def hook_request_usage(db, settings, at, decision_id=None, *, source="hook"):
    from zoneinfo import ZoneInfo
    cutoff = at.astimezone(ZoneInfo(settings["timezone"])).replace(hour=0, minute=0, second=0, microsecond=0)
    where = "source=? AND submission_status!='not_submitted'"
    if decision_id is None:
        where += " AND started_at>=? AND started_at<?"
        args = [source] + [x.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") for x in (cutoff, cutoff+timedelta(days=1))]
    else:
        where += " AND related_id=?"
        args = [source, str(decision_id)]
    return dict(db.execute(f"""SELECT count(*) AS requests,
        COALESCE(sum(continuation_reservations),0) AS continuation_reservations,
        count(CASE WHEN provider_id IN ('codex','claude_code_cli') THEN 1 END) AS cli_turns,
        sum(input_tokens) AS input_tokens, sum(cached_input_tokens) AS cached_input_tokens,
        sum(cache_creation_input_tokens) AS cache_creation_input_tokens, sum(output_tokens) AS output_tokens,
        sum(total_tokens) AS total_tokens
        FROM model_call_attempts WHERE {where}""", args).fetchone())


def hook_remaining(db, settings, at, decision_id, *, source="hook"):
    limits = []
    for key, target in (("request_limit", decision_id), ("daily_request_limit", None)):
        if source == "appointment":
            key = "appointment_" + key
        if settings[key] and (target is not None or key == "daily_request_limit"):
            usage = hook_request_usage(db, settings, at, target, source=source)
            limits.append(settings[key] - usage["requests"] - usage["continuation_reservations"])
    return max(0, min(limits)) if limits else None


def reserve_hook_continuation(storage, scope, *, reserve=True):
    # Codex owns its internal request loop. Reserve a unit before releasing a
    # tool result; reservations are separate from measured API requests.
    from server.inner_actions import config, authorized_actions
    with storage._database() as db:
        db.execute("BEGIN IMMEDIATE")
        settings = config(db)
        state = background_state_from_db(db)
        if not settings["appointment_enabled" if scope.source == "appointment" else "enabled"] or not state["enabled"] or not authorized_actions(settings):
            raise BackgroundCallBlocked("自主行动已关闭")
        if state["resumed_at"] and scope.eligible_at and state["resumed_at"] > scope.eligible_at:
            raise BackgroundCallBlocked("后台已重新开启，跳过此前领取的任务")
        if db.execute("""SELECT 1 FROM model_call_attempts a JOIN model_call_pauses p
            ON a.provider_id=p.provider_id AND a.connection_id=p.connection_id AND a.destination_fingerprint=p.destination_fingerprint
            WHERE a.task_id=? AND a.status='running'""", (scope.task_id,)).fetchone():
            raise BackgroundCallBlocked("后台模型连接已暂停")
        if not reserve:
            return
        if hook_remaining(db, settings, datetime.now(timezone.utc), scope.related_id, source=scope.source) == 0:
            raise BackgroundCallBlocked("自主行动模型请求预算已用完")
        db.execute("""UPDATE model_call_attempts SET continuation_reservations=continuation_reservations+1
            WHERE task_id=? AND source=? AND status='running'""", (scope.task_id, scope.source))


def background_usage(db, settings, at):
    from zoneinfo import ZoneInfo
    start = at.astimezone(ZoneInfo(settings["timezone"])).replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    rows = db.execute("""SELECT provider_id,raw_usage FROM model_call_attempts
        WHERE started_at>=? AND submission_status!='not_submitted' AND
        (automatic=1 OR source IN ('hook','dream_auto','memory_auto','reading_auto','reading_reconcile','embedding_index'))""", (cutoff,)).fetchall()
    costs = []
    for row in rows:
        raw = json.loads(row['raw_usage'] or '{}')
        cost = raw.get('total_cost_usd', raw.get('cost_usd'))
        if type(cost) in (float, int) and 0 <= cost < float('inf'):
            costs.append(cost)
    return {"requests": len(rows), "subscription_requests": sum(row["provider_id"] == "siwc" for row in rows), "cli_turns": sum(row['provider_id'] in ('codex','claude_code_cli') for row in rows),
            "reported_cost_usd": sum(costs) if costs else None, "cost_reported": len(costs),
            "hook": hook_request_usage(db, settings, at), "appointment": hook_request_usage(db, settings, at, source="appointment")}


def codex_network_stage(detail):
    # Keep only the category. Provider errors may contain private URLs.
    text = str(detail).lower()
    if "dns" in text or "name resolution" in text:
        return "dns"
    if "websocket" in text:
        return "websocket"
    if "stream" in text and any(word in text for word in ("disconnect", "interrupt", "error", "failed")):
        return "stream"
    if "connection reset" in text or "connection closed" in text:
        return "disconnect"
    if text.startswith("reconnecting"):
        return "reconnect"
    return None


def network_stage(error):
    cause = error.reason if isinstance(error, URLError) else error
    if isinstance(cause, socket.gaierror):
        return "dns"
    if isinstance(cause, ConnectionRefusedError):
        return "connect"
    if isinstance(cause, IncompleteRead):
        return "stream"
    if isinstance(cause, ConnectionError):
        return "disconnect"
    return None


async def wait_for_network(endpoint):
    """Probe only the destination socket. Never send headers, prompts or credentials."""
    target = urlsplit(endpoint)
    for delay in (1, 3, 6):
        await asyncio.sleep(delay)
        try:
            async with asyncio.timeout(3):
                _, writer = await asyncio.open_connection(
                    target.hostname, target.port or (443 if target.scheme == "https" else 80))
                writer.close()
                return True
        except OSError:
            continue
    return False


class ModelAttempt:
    def __init__(self, storage, route):
        self.storage = storage
        self.route = route
        self.scope = current_call.get()
        self.deadline = model_call_deadline.get()
        if self.scope and self.scope.deadline is not None:
            self.deadline = min(self.deadline, self.scope.deadline) if self.deadline is not None else self.scope.deadline
        self.id = None
        self.raw = None
        self.retries = 0
        self.background_network = bool(self.scope and self.scope.automatic and
                                       self.scope.source in {"hook", "dream_auto"})
        self.network = {}
        self.probe_task = None
        self.submission = "not_submitted"
        self.model = route.get("model", "")
        self.returned = False

    @property
    def connection(self):
        return connection_identity(self.route)

    def __enter__(self):
        self.started = monotonic()
        self.wall_start = datetime.now(timezone.utc)
        if self.scope is None:
            return self
        try:
            self.storage.initialize()
            with self.storage._database() as db:
                self.id = db.execute("""
                    INSERT INTO model_call_attempts(task_id, source, conversation_id, message_id, related_id,
                        provider_id, model_id, profile_id, connection_id, connection_name, destination_fingerprint,
                        started_at, submission_status, status, automatic)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?)
                """, (self.scope.task_id, self.scope.source, self.scope.conversation_id,
                      self.scope.message_id, self.scope.related_id, self.connection[0], self.model,
                      self.route.get("profile_id", ""), self.connection[1],
                      self.route.get("connection_name", ""), self.connection[2],
                      utc_stamp(), self.submission, int(self.scope.automatic))).lastrowid
        except Exception:
            _LOG.warning("Could not start model attempt record", exc_info=True)
        return self

    def check_background(self):
        if self.scope and self.scope.automatic:
            with self.storage._database() as db:
                state = background_state_from_db(db)
                if not state["enabled"]:
                    raise BackgroundCallBlocked("后台模型调用已关闭")
                if self.scope.source in {"hook", "appointment"}:
                    from server.inner_actions import authorized_actions, config
                    settings = config(db)
                    if not settings["appointment_enabled" if self.scope.source == "appointment" else "enabled"] or not authorized_actions(settings):
                        raise BackgroundCallBlocked("自主行动已关闭")
                if state["resumed_at"] and self.scope.eligible_at and state["resumed_at"] > self.scope.eligible_at:
                    raise BackgroundCallBlocked("后台已重新开启，跳过此前领取的任务")
                if db.execute("SELECT 1 FROM model_call_pauses WHERE provider_id=? AND connection_id=? AND destination_fingerprint=?",
                              self.connection).fetchone():
                    raise BackgroundCallBlocked("后台模型连接已暂停")

    def submitted(self, status="attempted"):
        self.check_background()
        if self.scope and self.scope.source in {"hook", "appointment"} and self.submission == "not_submitted":
            from server.inner_actions import config
            with self.storage._database() as db:
                db.execute("BEGIN IMMEDIATE")
                if self.id is None or hook_remaining(db, config(db), datetime.now(timezone.utc), self.scope.related_id, source=self.scope.source) == 0:
                    raise BackgroundCallBlocked("自主行动模型请求预算已用完或无法记录请求")
                db.execute("UPDATE model_call_attempts SET submission_status=? WHERE id=?", (status, self.id))
        self.submission = status
        self._checkpoint()

    def accepted(self):
        self.submission = "accepted"
        self._checkpoint()

    def _checkpoint(self):
        if self.id is not None:
            try:
                with self.storage._database() as db:
                    db.execute("UPDATE model_call_attempts SET submission_status=?, transport_retries=? WHERE id=?",
                               (self.submission, self.retries, self.id))
            except Exception:
                _LOG.warning("Could not update model attempt record", exc_info=True)

    def reconnect(self):
        self.retries += 1
        self._checkpoint()

    def observe_codex_reconnect(self, stage, official):
        # The CLI owns retries. Keep draining events even while the network is down.
        self.network["stage"] = stage or self.network.get("stage", "reconnect")
        if stage and official and not self.probe_task:
            self.probe_task = asyncio.create_task(self.recover_network("https://chatgpt.com", stage))

    async def recover_network(self, endpoint, stage):
        self.network.update(stage=stage, probe="pending")
        reachable = await wait_for_network(endpoint)
        self.network["probe"] = "reachable" if reachable else "unreachable"
        return reachable

    async def request(self, send, *, endpoint=None):
        """Only retry pre-connection failures here, where no provider accepted the payload."""
        self.submitted()
        for delay in (1, 3, None):
            token = transport_attempt.set(self)
            try:
                return await send()
            except HTTPError as error:
                if self.scope:
                    await asyncio.to_thread(error_details, error)
                raise
            except OSError as error:
                cause = error.reason if isinstance(error, URLError) else error
                retryable = isinstance(cause, ConnectionRefusedError) or (
                    isinstance(cause, socket.gaierror) and cause.errno == socket.EAI_AGAIN
                )
                if self.background_network and (stage := network_stage(error)):
                    self.network["stage"] = stage
                if not self.scope or not self.scope.automatic or not retryable or delay is None:
                    raise
                if self.background_network and endpoint:
                    if not await self.recover_network(endpoint, stage):
                        raise
                else:
                    await asyncio.sleep(delay)
                # A blocked retry never enters the transport.
                self.submitted()
                self.reconnect()
            finally:
                transport_attempt.reset(token)

    def previous_thread(self):
        if not self.id:
            return ""
        try:
            with self.storage._database() as db:
                row = db.execute("""SELECT json_extract(raw_usage, '$.home_thread.id')
                    FROM model_call_attempts WHERE conversation_id=? AND provider_id='codex'
                    AND source='chat' AND json_extract(raw_usage, '$.home_thread.id') IS NOT NULL
                    ORDER BY id DESC LIMIT 1""", (self.scope.conversation_id,)).fetchone()
                return row[0] if row else ""
        except Exception:
            _LOG.warning("Could not read previous Codex thread")
            return ""

    def record_thread(self, trace):
        self.thread_trace = trace
        if self.id:
            try:
                with self.storage._database() as db:
                    db.execute("UPDATE model_call_attempts SET raw_usage=? WHERE id=?",
                               (json.dumps({"home_thread": trace}), self.id))
            except Exception:
                _LOG.warning("Could not record Codex thread")

    def observe_usage(self, raw=None, model=None):
        if isinstance(raw, dict) and (raw or self.raw is None):
            self.raw = dict(raw)
        if isinstance(model, str) and model:
            self.model = model

    def response(self, raw=None, model=None):
        self.returned = True
        if self.submission == "attempted":
            self.submission = "accepted"
        self.observe_usage(raw, model)

    def __exit__(self, kind, error, traceback):
        if self.probe_task and not self.probe_task.done():
            self.probe_task.cancel()
        if self.id is None:
            return
        reason, pause = error_details(error) if error is not None else (None, False)
        status = "succeeded" if self.returned else "incomplete"
        if isinstance(error, BackgroundCallBlocked):
            status, reason = "blocked", str(error)
        elif isinstance(error, TimeoutError) or reason in {"TimeoutError", "CodexTurnTimeout", "inference_timeout"}:
            status = "timeout"
        elif isinstance(error, (asyncio.CancelledError, GeneratorExit)):
            status = ("timeout" if isinstance(error, asyncio.CancelledError) and self.deadline is not None
                      and asyncio.get_running_loop().time() >= self.deadline else "interrupted")
        elif error is not None:
            status = "failed"
        elapsed = round((monotonic() - self.started) * 1000)
        if self.background_network:
            if error and self.connection[0] == "codex" and (stage := codex_network_stage(error)):
                self.network["stage"] = stage
            wall = round((datetime.now(timezone.utc) - self.wall_start).total_seconds() * 1000)
            diagnostic = dict(wall_ms=wall, elapsed_ms=elapsed, gap_ms=wall-elapsed,
                              retries=self.retries, status=status, **self.network)
            if self.scope.diagnostics is not None:
                self.scope.diagnostics.append(diagnostic)
            if self.network or wall - elapsed > 5000:
                _LOG.warning("Background model attempt %s %s %s", self.id, self.scope.source, diagnostic)
        provider = self.connection[0]
        if trace := getattr(self, "thread_trace", None):
            self.raw = {**(self.raw or {}), "home_thread": trace}
        usage = (normalize_codex_usage(self.raw or {}) if provider == "codex" else
                 normalize_usage(self.raw, anthropic=provider in {"anthropic_compatible", "claude_code_cli"}))
        try:
            with self.storage._database() as db:
                db.execute("""UPDATE model_call_attempts SET finished_at=?, submission_status=?,
                    status=?, error_reason=?, transport_retries=?, raw_usage=?, model_id=?, elapsed_ms=?,
                    input_tokens=?, cached_input_tokens=?, cache_creation_input_tokens=?, output_tokens=?,
                    total_tokens=? WHERE id=?""",
                           (utc_stamp(), self.submission, status, reason, self.retries,
                            json.dumps(self.raw, separators=(",", ":")) if self.raw is not None else None,
                            self.model, elapsed, *usage.values(), self.id))
                if pause and self.submission != "not_submitted":
                    db.execute("""INSERT INTO model_call_pauses VALUES (?, ?, ?, ?)
                        ON CONFLICT(provider_id, connection_id, destination_fingerprint)
                        DO UPDATE SET reason=excluded.reason""", (*self.connection, reason))
                elif status == "succeeded" and not self.scope.automatic:
                    db.execute("DELETE FROM model_call_pauses WHERE provider_id=? AND connection_id=? AND destination_fingerprint=?",
                               self.connection)
        except Exception:
            _LOG.warning("Could not finish model attempt record", exc_info=True)
