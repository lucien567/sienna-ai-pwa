"""Local SIWC SDK bridge. No credential is passed in argv, HTTP responses or logs."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path
import shutil
import time

from server.model_calls import UpstreamModelError, observe_stream_usage, current_call, model_call_deadline

_LOG = logging.getLogger(__name__)


class SIWCError(UpstreamModelError):
    def __init__(self, code):
        super().__init__({"code": code})
        self.code = code
        self.reason = code
        self.hard_pause = code in {
            "sign_in_required", "invalid_token", "invalid_api_key", "invalid_client", "invalid_grant", "invalid_refresh_token",
            "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused",
            "invalid_id_token", "account_mismatch", "chatpass_v2_invalid_authorization_context",
            "permission_denied", "token_expired",
            "subscription_sharing_usage_limit_exceeded", "subscription_sharing_user_not_eligible",
            "chatpass_v2_scope_not_authorized",
        }
        if code.startswith("UND_ERR_") or code in {"connection_error", "network_error", "ECONNRESET", "ECONNREFUSED", "EPIPE", "ENOTFOUND", "EAI_AGAIN", "ETIMEDOUT"}:
            message = "ChatGPT 订阅网络连接中断；授权未因此判定失效。"
        elif code in {"subscription_sharing_usage_limit_exceeded", "insufficient_quota", "quota_exceeded"}:
            message = "ChatGPT 订阅调用额度不足，请检查订阅用量及应用限额。"
        elif code in {"model_not_found", "model_not_available", "model_access_denied"}:
            message = "当前 ChatGPT 连接无法使用此模型，请检查模型权限或选择可用模型。"
        elif code in {"permission_denied", "chatpass_v2_scope_not_authorized", "chatpass_v2_invalid_authorization_context", "subscription_sharing_user_not_eligible", "http_403"}:
            message = "ChatGPT 拒绝了当前权限、账号资格或访问策略，请检查连接权限。"
        elif self.hard_pause or code == "http_401":
            message = "ChatGPT 授权凭证或身份校验失败，请检查连接授权状态。"
        elif code in {"http_429", "rate_limit_exceeded"}:
            message = "ChatGPT 请求频率受限，请稍后再试。"
        else:
            message = "ChatGPT 订阅调用失败。"
        self.args = (f"{message}（{code}）",)
        if code == "inference_timeout":
            self.args = ("ChatGPT 订阅推理超时，尚未收到完整回复；授权状态未因此失效。",)
        elif code == "stream_interrupted":
            self.args = ("ChatGPT 订阅回复流提前结束，未收到完成事件；授权状态未因此失效。",)


class SIWCClient:
    def __init__(self, directory: Path):
        self.directory = directory
        self.bridge = Path(__file__).parent / "siwc" / "bridge.mjs"
        self.login_task = None
        self.login_process = None
        self.authorization_url = None
        self.login_error = None
        self.login_lock = asyncio.Lock()

    def command(self, operation):
        # Prefer the native Android runtime used by the verified SIWC experiment.
        # Debian's Node uses a different network stack even inside the same PRoot.
        native = Path("/data/data/com.termux/files/usr/bin/node")
        node = os.environ.get("SIWC_NODE_BIN") or (
            str(native) if native.is_file() else shutil.which("node")
        )
        if not node or not (self.bridge.parent / "node_modules" / "openai").is_dir():
            raise SIWCError("sdk_not_installed")
        return [node, str(self.bridge), str(self.directory.resolve()), operation]

    def _read(self, name, default):
        try:
            return json.loads((self.directory / name).read_text())
        except FileNotFoundError:
            return default

    def status(self):
        c = self._read("connection.json", {})
        return {"status": "connecting" if self.login_task and not self.login_task.done() else c.get("status", "disconnected"),
                "sharing": c.get("status") == "connected" and bool(c.get("credentials"))
                and "chatgpt.tokens.use.direct" in c.get("scopes", []),
                "error": self.login_error}

    def catalog(self):
        return self._read("models.json", [])

    def run(self, operation, body=None, on_delta=None):
        """Synchronous entry for local scripts; application calls use run_async."""
        return asyncio.run(self.run_async(operation, body, on_delta))

    async def run_async(self, operation, body=None, on_delta=None, on_phase=None):
        loop = asyncio.get_running_loop()
        started = loop.time()
        scope = current_call.get()
        deadlines = [value for value in (model_call_deadline.get(), scope.deadline if scope else None)
                     if value is not None]
        deadline = min(deadlines) if deadlines else None
        payload = dict(body or {})
        if operation == "infer" and deadline is not None:
            payload["_deadline_ms"] = round((time.time() + deadline - loop.time()) * 1000)
        process = reader = None
        result = None
        forwarding = True
        phases = {}
        sdk_error = None
        process_start_ms = None
        allowed_phases = {"lock_started", "lock_acquired", "credentials_ready", "request_submitted",
                          "response_headers", "first_event", "raw_first_text", "response_completed"}

        def consume(event):
            nonlocal result, sdk_error
            if "usage" in event:
                # The reader remains alive through shutdown, inside ModelAttempt.
                observe_stream_usage(event["usage"], event.get("model"))
            name, elapsed = event.get("phase"), event.get("elapsed_ms")
            if name in allowed_phases and type(elapsed) is int and elapsed >= 0:
                phases.setdefault(name, elapsed)
                if forwarding and on_phase:
                    on_phase({"phase": name, "elapsed_ms": elapsed})
            if not forwarding:
                return
            if "delta" in event and on_delta:
                on_delta(event["delta"])
            if "error" in event:
                details = event["error"]
                sdk_error = {key: value for key in ("code", "type", "cause_code")
                             if isinstance(value := details.get(key), str)
                             and re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", value)}
                status = details.get("status")
                if type(status) is int and 100 <= status <= 599:
                    sdk_error["status"] = status
                _LOG.warning("siwc_bridge_error operation=%s code=%s status=%s type=%s cause=%s",
                             operation, sdk_error.get("code"), sdk_error.get("status"),
                             sdk_error.get("type"), sdk_error.get("cause_code"))
                raise SIWCError(details["code"])
            if "result" in event:
                result = event["result"]

        async def read_events():
            # Usage attribution and encrypted reasoning can exceed readline's
            # default 64 KiB. Parse complete protocol lines without a size cutoff.
            pending = b""
            while chunk := await process.stdout.read(65536):
                pending += chunk
                while b"\n" in pending:
                    line, _, pending = pending.partition(b"\n")
                    if line:
                        consume(json.loads(line))
            if pending:
                consume(json.loads(pending))

        try:
            async with asyncio.timeout_at(deadline):
                process = await asyncio.create_subprocess_exec(
                    *self.command(operation), stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                    env=self.environment())
                process_start_ms = round((loop.time() - started) * 1000)
                if on_phase:
                    on_phase({"phase": "app_server_started", "elapsed_ms": process_start_ms})
                reader = asyncio.create_task(read_events())
                input_failed = False
                try:
                    process.stdin.write(json.dumps(payload, ensure_ascii=False).encode())
                    await process.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    input_failed = True
                finally:
                    process.stdin.close()
                # Shield only the reader, so cancellation can stop the process and
                # drain already received usage before the attempt is finalized.
                await asyncio.shield(reader)
                code = await process.wait()
                if input_failed or code or result is None:
                    raise SIWCError("sdk_process_failed")
                return result
        except TimeoutError as error:
            raise SIWCError("inference_timeout") from error
        finally:
            forwarding = False
            if process is not None:
                if process.returncode is None:
                    try:
                        process.terminate()
                    except ProcessLookupError:
                        pass
                if process.stdin:
                    process.stdin.close()

                async def reap():
                    if reader is not None:
                        await asyncio.gather(reader, return_exceptions=True)
                    await process.wait()

                cleanup = asyncio.create_task(reap())
                try:
                    await asyncio.wait_for(asyncio.shield(cleanup), 5)
                except (TimeoutError, asyncio.CancelledError) as error:
                    if process.returncode is None:
                        try:
                            process.kill()
                        except ProcessLookupError:
                            pass
                    await asyncio.shield(cleanup)
                    if isinstance(error, asyncio.CancelledError):
                        raise
            elapsed_ms = round((loop.time() - started) * 1000)
            diagnostic = {"phase": "transport_finished", "elapsed_ms": elapsed_ms,
                          "process_start_ms": process_start_ms, "bridge_phases_ms": phases,
                          "sdk_error": sdk_error}
            if on_phase:
                on_phase(diagnostic)
            _LOG.info("siwc_transport_timing operation=%s total_ms=%s process_start_ms=%s phases_ms=%s",
                      operation, elapsed_ms, process_start_ms, json.dumps(phases, separators=(",", ":")))

    @staticmethod
    def environment():
        return {key: value for key, value in os.environ.items()
                if not key.startswith("OPENAI_")}

    async def start_login(self):
        async with self.login_lock:
            # An explicit new attempt must not reuse a consumed browser challenge.
            await self.cancel_login()
            return await self._start_login()

    async def _start_login(self):
        self.authorization_url = None
        self.login_error = None
        ready = asyncio.Event()

        async def login():
            try:
                process = await asyncio.create_subprocess_exec(*self.command("login"), stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, env=self.environment())
                self.login_process = process
                async for line in process.stdout:
                    event = json.loads(line)
                    if "authorization_url" in event:
                        self.authorization_url = event["authorization_url"]
                        ready.set()
                    if "error" in event:
                        self.login_error = event["error"]["code"]
                if await process.wait() and not self.login_error:
                    self.login_error = "sdk_process_failed"
            except asyncio.CancelledError:
                raise
            except Exception:
                self.login_error = "sdk_unavailable"
            finally:
                self.authorization_url = None
                ready.set()

        self.command("login")  # Surface missing runtime before starting a task.
        self.login_task = asyncio.create_task(login())
        try:
            await asyncio.wait_for(ready.wait(), timeout=70)
        except TimeoutError:
            await self.cancel_login()
            raise SIWCError("login_start_timeout") from None
        return {**self.status(), "authorization_url": self.authorization_url}

    async def cancel_login(self):
        if self.login_process and self.login_process.returncode is None:
            self.login_process.terminate()
            await self.login_process.wait()
        if self.login_task and not self.login_task.done():
            self.login_task.cancel()
            await asyncio.gather(self.login_task, return_exceptions=True)
        self.authorization_url = None

    async def logout(self):
        async with self.login_lock:
            await self.cancel_login()
            return await self.run_async("logout")
