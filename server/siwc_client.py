"""Local SIWC SDK bridge. No credential is passed in argv, HTTP responses or logs."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess

from server.model_calls import UpstreamModelError, observe_stream_usage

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
        self.args = (f"ChatGPT 订阅授权：{code}。请在渠道设置检查授权及用量。",)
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
        result = None
        with subprocess.Popen(self.command(operation), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, env=self.environment()) as process:
            try:
                input_failed = False
                try:
                    process.stdin.write(json.dumps(body or {}, ensure_ascii=False))
                except BrokenPipeError:
                    input_failed = True
                finally:
                    try:
                        process.stdin.close()
                    except BrokenPipeError:
                        input_failed = True
                # A bridge can reject before reading stdin (for example ELOCKED).
                # Read its structured error instead of misreporting a pipe as HTTPS.
                for line in process.stdout:
                    event = json.loads(line)
                    if "usage" in event:
                        observe_stream_usage(event["usage"], event.get("model"))
                    if "delta" in event and on_delta:
                        on_delta(event["delta"])
                    if "error" in event:
                        details = event["error"]
                        _LOG.warning("siwc_bridge_error operation=%s code=%s status=%s type=%s cause=%s",
                                     operation, details.get("code"), details.get("status"),
                                     details.get("type"), details.get("cause_code"))
                        raise SIWCError(event["error"]["code"])
                    if "result" in event:
                        result = event["result"]
                code = process.wait(timeout=5)
                if input_failed or code or result is None:
                    raise SIWCError("sdk_process_failed")
                return result
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()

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
            return await asyncio.to_thread(self.run, "logout")
