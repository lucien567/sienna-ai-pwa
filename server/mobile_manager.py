"""Independent loopback manager for mobile code deployments and service recovery."""

from __future__ import annotations

import asyncio
from http.cookiejar import CookieJar
from contextlib import closing, contextmanager, suppress
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode
import uuid

from fastapi import APIRouter, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field


MANAGER_PORT = 18789
HISTORY_LIMIT = 100
BACKUP_LIMIT = 5
_BACKUP_NAME = re.compile(r"relay-[0-9A-Za-z_-]{1,64}\.sqlite3")
_LOCAL_SESSION_ID = re.compile(r"^[0-9a-f]{32}$")
_HASH = re.compile(r"^[0-9a-f]{40,64}$")
_WORKSPACE_DIRTY = "开发工作区有未提交修改，无法切换或清理："
_DEPLOY_STAGES = {
    "queued": "接收任务", "preflight": "检查", "fetch": "获取版本",
    "database_backup": "备份数据库", "service_stop": "停止服务",
    "checkout": "更新代码", "dependencies": "准备依赖", "service_start": "重启服务",
    "health": "验证健康", "restoring": "恢复旧版本",
}
_MERGE_DETAILS_TIMEOUT = 45
_MERGE_WRITE_TIMEOUT = 60
_MERGE_STAGES = {"check": "核对 PR", "merge": "合并并确认"}
_SYNC_STAGES = {"check": "检查", "fetch": "获取 main", "sync": "同步", "verify": "验证"}
_CLEANUP_STAGES = {"check": "核对", "clean": "清理并核验分支"}
_CLEANUP_REMOTE_TIMEOUT = 120
_CLEANUP_PULL_TIMEOUT = 180
_GITHUB_RETRY_DELAYS = (3, 10)
# Allow for the local origin lookup, the bounded GitHub calls, and response overhead.
_MERGE_REQUEST_TIMEOUT = (
    42 + _MERGE_DETAILS_TIMEOUT * (1 + len(_GITHUB_RETRY_DELAYS))
    + sum(_GITHUB_RETRY_DELAYS) + _MERGE_WRITE_TIMEOUT
)

_PREVIEW_PHASES = {
    "check": ("正在检查预览条件…", "无法检查预览条件"),
    "fetch": ("正在解析所选版本并检查是否需要拉取 Git 提交…", "无法读取所选 Git 版本，请检查网络、GitHub 登录和版本是否仍存在"),
    "prepare": ("正在准备隔离工作区和测试数据目录…", "无法准备隔离工作区，请检查存储空间和目录权限"),
    "stop": ("正在关闭旧预览…", "无法关闭旧预览"),
    "start": ("正在启动隔离预览服务…", "无法启动隔离预览服务，请检查预览环境依赖"),
    "health": ("正在等待预览服务通过健康检查…", "预览健康检查失败"),
}


def validate_target(value: dict) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Invalid deployment target")
    kind = value.get("kind")
    if kind == "branch":
        name = value.get("name")
        if not isinstance(name, str) or not name or len(name) > 255:
            raise ValueError("Invalid branch name")
        checked = subprocess.run(
            ["git", "check-ref-format", "--branch", name],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        if name.startswith("-") or checked.returncode:
            raise ValueError("Invalid branch name")
        return {"kind": "branch", "name": name}
    if kind == "pr":
        number = value.get("number")
        if isinstance(number, bool) or not isinstance(number, int) or number <= 0 or number > 2**31 - 1:
            raise ValueError("Invalid pull request number")
        return {"kind": "pr", "number": number}
    if kind == "local":
        session_id = value.get("session_id")
        if not isinstance(session_id, str) or not _LOCAL_SESSION_ID.fullmatch(session_id):
            raise ValueError("Invalid local workroom session")
        return {"kind": "local", "session_id": session_id}
    raise ValueError("Choose a branch, pull request, or local workroom source")


def manager_authorized(supplied: str, expected: str) -> bool:
    return bool(supplied and expected and hmac.compare_digest(supplied, expected))


def _reconcile_job(value: dict) -> dict:
    result = dict(value)
    if result.get("status") == "running":
        result["status"] = "recovery_required"
        phase = result.get("phase")
        if phase in _DEPLOY_STAGES and "stages" in result:
            result["stages"] = {**result["stages"], phase: "failed"}
            if not result.get("failed_stage"):
                result.update(failed_stage=phase, failure="管理进程在此阶段重启")
        result["message"] = "管理进程重启时部署未完成，需要恢复检查。"
        result["updated_at"] = _now()
    return result


def _interrupt_cleanup_rows(feedback):
    for branch in feedback.get("branches", ()):
        status = branch["status"]
        if status in {"waiting", "running"}:
            branch["status"] = "interrupted"
            branch.setdefault("message", "清理结果待核对" if status == "running" else "未执行清理")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _validate_data_paths(app_root, data_dir, db_path):
    root = Path(app_root).resolve()
    data = Path(data_dir).resolve()
    database = Path(db_path).resolve()
    if root == data or _inside(data, root) or _inside(root, data):
        raise ValueError("Formal data directory must be separate from the application checkout")
    if _inside(database, root) or not _inside(database, data):
        raise ValueError("Formal database path must remain inside the separate data directory")
    return root, data, database


def _managed_backup(path: Path) -> bool:
    return bool(_BACKUP_NAME.fullmatch(path.name)) and not path.is_symlink() and path.is_file()


def valid_database_backup(path: Path) -> bool:
    if not _managed_backup(path):
        return False
    try:
        if path.stat().st_size < 512:
            return False
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as database:
            return database.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    except (OSError, sqlite3.Error, ValueError):
        return False


def prune_database_backups(folder: Path, *, retain=BACKUP_LIMIT):
    backups = sorted(
        (path for path in folder.glob("relay-*.sqlite3") if _managed_backup(path)),
        key=lambda path: path.name, reverse=True,
    )
    limit = max(1, int(retain))
    if len(backups) > limit:
        backups.sort(key=valid_database_backup, reverse=True)
        for old in backups[limit:]:
            old.unlink()


def backup_database(database, backup_dir, *, timestamp=None, retain=BACKUP_LIMIT):
    source = Path(database)
    folder = Path(backup_dir)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    stamp = timestamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    if not re.fullmatch(r"[0-9A-Za-z_-]{1,64}", stamp):
        raise ValueError("Invalid backup timestamp")
    target = folder / f"relay-{stamp}.sqlite3"
    descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    os.close(descriptor)
    try:
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as source_db, sqlite3.connect(target) as target_db:
            source_db.backup(target_db)
        os.chmod(target, 0o600)
    except Exception:
        with suppress(OSError):
            target.unlink()
        raise
    prune_database_backups(folder, retain=retain)
    return target


def restore_database_backup(database, backup, backup_dir):
    target = Path(database)
    source = Path(backup)
    folder = Path(backup_dir).resolve()
    if not source.is_absolute():
        source = folder / source.name
    if source.parent.resolve() != folder or not source.is_file():
        raise RuntimeError("正式数据库安全备份不可用，已停止自动恢复以保护数据")
    temporary = target.with_name(target.name + ".restore")
    shutil.copyfile(source, temporary)
    os.chmod(temporary, 0o600)
    os.replace(temporary, target)


def checkout_is_clean(root) -> bool:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"], cwd=root,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
    )
    return result.returncode == 0 and not result.stdout


def _atomic_write(path: Path, value: dict):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    temporary = path.with_name(path.name + ".tmp-" + secrets.token_hex(5))
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        with suppress(OSError):
            temporary.unlink()


def ensure_manager_token(path: Path) -> str:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        token = path.read_text(encoding="ascii").strip()
        if token:
            os.chmod(path, 0o600)
            return token
        path.unlink()
        return ensure_manager_token(path)
    token = secrets.token_urlsafe(32)
    with os.fdopen(descriptor, "w", encoding="ascii") as stream:
        stream.write(token + "\n")
    return token


def build_preview_environment(source, preview_root, data_root, port, relay_secret, reading_token):
    root = Path(preview_root)
    isolated_home = root / "home"
    isolated_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    activity = Path(data_root) / "preview-activity"
    activity.touch(mode=0o600, exist_ok=True)
    return {
        **{key: value for key, value in source.items() if key in {"PATH", "LANG", "TZ"}},
        "HOME": str(isolated_home), "SIENNA_MANAGER_APP_ROOT": str(root / "code"),
        "SIENNA_MOBILE_HOME": str(root), "SIENNA_DATA_DIR": str(data_root),
        "SIENNA_DB_PATH": str(Path(data_root) / "relay.db"),
        "SIENNA_MOBILE_LOCAL_PORT": str(port),
        "RELAY_SECRET": relay_secret, "READING_MCP_TOKEN": reading_token,
        "SIENNA_PREVIEW_ACTIVITY_FILE": str(activity),
    }


def _health_probe(url):
    cookies = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))
    headers = {"Origin": url, "Sec-Fetch-Site": "same-origin"}
    health = urllib.request.Request(url + "/relay/healthz", headers=headers)
    try:
        with opener.open(health, timeout=3) as response:
            return response.status == 200
    except urllib.error.HTTPError as error:
        if error.code != 401:
            return False
    except (OSError, urllib.error.URLError, TimeoutError):
        return False

    # Rollback and preview can still target releases that mint a local cookie.
    try:
        create = urllib.request.Request(url + "/relay/app/session", data=b"", method="POST", headers=headers)
        with opener.open(create, timeout=3) as response:
            if response.status != 200:
                return False
        with opener.open(health, timeout=3) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError, TimeoutError):
        return False


class ManagerConfig(BaseModel):
    kind: str = Field(min_length=1, max_length=20)
    name: str | None = Field(default=None, max_length=255)
    number: int | None = None
    session_id: str | None = Field(default=None, max_length=64)
    source_path: str | None = Field(default=None, max_length=4096)


class PreviewStartRequest(ManagerConfig):
    request_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class PullVersionRequest(BaseModel):
    number: int = Field(gt=0, le=2**31 - 1)
    expected: str = Field(min_length=40, max_length=64)


class SharedWorkspaceRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=4096)


class CleanupPullRequest(PullVersionRequest, SharedWorkspaceRequest):
    pass


class CleanupConfirmation(BaseModel):
    plan_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class WorkspaceCleanupConfirmation(CleanupConfirmation, SharedWorkspaceRequest):
    pass


class RollbackRequest(BaseModel):
    commit: str = Field(min_length=40, max_length=64)


class MobileManager:
    def __init__(self, app_root, data_dir, db_path, home_dir, *, port=18788, python=None,
                 project_root=None, command_runner=subprocess.run, service_timeout=90, reload_manager=False):
        self.root, self.data_dir, self.db_path = _validate_data_paths(app_root, data_dir, db_path)
        self.home = Path(home_dir).resolve()
        self.state_dir = self.home / "run"
        self.token_path = self.state_dir / "manager-token"
        self.history_path = self.state_dir / "deployment-history.json"
        self.state_path = self.state_dir / "deployment-state.json"
        self.port = int(port)
        self.python = str(python or (self.root / ".venv-reading" / "bin" / "python"))
        self.project_root = project_root
        self.command_runner = command_runner
        self.service_timeout = service_timeout
        self.reload_manager = reload_manager
        self.manager_digest = self._manager_digest() if reload_manager else None
        self.lock = threading.RLock()
        self.job_lock = threading.RLock()
        self.maintenance_active = False
        self.cleanup_confirmation = None
        self.tasks = set()
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o700)
        self.token = ensure_manager_token(self.token_path)
        self.state = self._read_json(self.state_path, {"job": None})
        self.history = self._read_json(self.history_path, {"deployments": []}).get("deployments", [])
        self.preview_process: subprocess.Popen | None = None
        self.preview_start_progress: dict = {}
        self.preview_path = self.state_dir / "preview.json"
        self.preview = self._read_json(self.preview_path, {"id": None, "status": "stopped"})
        old_job = self.state.get("job")
        update = self.state.get("update") or {}
        queued_update = (old_job and update.get("id") == old_job.get("id")
                         and old_job.get("phase") == "queued")
        if old_job and old_job.get("status") == "running" and not queued_update:
            self.state["job"] = _reconcile_job(old_job)
            self._save_state()
        interrupted = self.state.get("maintenance")
        if interrupted and interrupted.get("status") == "running":
            interrupted.update(status="interrupted", message="管理进程已重启，请刷新并确认操作结果。")
            if interrupted.get("phase"):
                interrupted["stages"][interrupted["phase"]] = "failed"
            _interrupt_cleanup_rows(interrupted)
            if interrupted.get("cleanup_id"):
                self.state["cleanup"] = interrupted
            if interrupted.get("kind"):
                self.state.setdefault("operations", {})[interrupted["kind"]] = interrupted
            self._save_state()
        cleanup = self.state.get("operations", {}).get("cleanup", {})
        if cleanup.get("status") == "confirm" and not cleanup.get("update_id"):
            cleanup.update(status="interrupted", message="管理进程已重启，请重新核对清理清单。")
            self._save_state()
        self._start_preview_watchdog()

    def _save_preview(self):
        _atomic_write(self.preview_path, self.preview)

    def _start_preview_watchdog(self):
        def watch():
            while True:
                time.sleep(60)
                preview = self.preview
                if preview.get("status") != "running":
                    continue
                activity = Path(preview.get("activity_file", ""))
                try:
                    last = activity.stat().st_mtime
                except OSError:
                    last = time.time()
                if time.time() - last > 1800:
                    self.stop_preview(preview.get("id"), automatic=True)
        threading.Thread(target=watch, name="sienna-preview-idle", daemon=True).start()

    def preview_status(self):
        with self.lock:
            if self.preview.get("status") == "running":
                if not _health_probe(self.preview["url"]):
                    return self.stop_preview(self.preview.get("id"), automatic=True)
            return self._preview_info()

    def _preview_info(self):
        return {key: self.preview.get(key) for key in ("id", "status", "url", "message", "updated_at")}

    def _resolve_preview_target(self, target, source):
        cached = self.preview.get("commit")
        if target["kind"] == "pr" and self.preview.get("target") == target and cached:
            try:
                repo = self._github_repo()
                head = self._run(
                    ["gh", "api", f"repos/{repo}/pulls/{target['number']}", "--jq", ".head.sha"],
                    timeout=8,
                ).stdout.decode("ascii").strip()
                if head == cached:
                    result = self._git("cat-file", "-e", f"{head}^{{commit}}", allow_failure=True)
                    if result.returncode == 0:
                        return head
            except (RuntimeError, UnicodeError):
                pass
        return self._resolve_target(target, source)

    def preview_progress(self, request_id):
        # The startup lock is held throughout the operation. Publish whole snapshots for polling.
        progress = self.preview_start_progress
        return progress if progress.get("request_id") == request_id else {}

    def _preview_phase(self, phase):
        self.preview_start_progress = {
            **self.preview_start_progress, "phase": phase, "message": _PREVIEW_PHASES[phase][0],
        }

    def start_preview(self, target, source=None, request_id=None):
        with self.lock:
            self.preview_start_progress = {"request_id": request_id}
            self._preview_phase("check")
            try:
                return self._start_preview(validate_target(target), source)
            except (RuntimeError, OSError) as error:
                phase = self.preview_start_progress["phase"]
                reason = _PREVIEW_PHASES[phase][1]
                if isinstance(error.__cause__, subprocess.TimeoutExpired):
                    reason = f"{_PREVIEW_PHASES[phase][0].removeprefix('正在').rstrip('…')}超时"
                elif isinstance(error, RuntimeError) and str(error) not in {
                    "运行环境不可用或操作超时", "Git 或部署命令失败",
                }:
                    reason = str(error)
                raise RuntimeError(reason) from error
            finally:
                self.preview_start_progress = {}

    def _start_preview(self, normalized, source):
        if not checkout_is_clean(self.root):
            raise RuntimeError("正式代码目录有未提交改动；为保护文件，无法准备预览")
        self._preview_phase("fetch")
        commit = self._resolve_preview_target(normalized, source)
        tree = self._git("rev-parse", f"{commit}^{{tree}}").stdout.decode("ascii").strip()
        same_target = self.preview.get("target") == normalized
        if same_target and self.preview.get("tree") == tree:
            lease = self.preview_status()
            if lease["status"] == "running":
                return lease
        self._preview_phase("prepare")
        preview_id = uuid.uuid4().hex
        preview_root = (
            Path(self.preview["data_root"]).parent
            if same_target else self.home / "previews" / preview_id
        )
        preview_parent = preview_root.parent
        code_root = preview_root / "code"
        data_root = preview_root / "data"
        if _inside(preview_root.resolve(), self.root) or _inside(preview_root.resolve(), self.data_dir):
            raise RuntimeError("预览目录与正式代码或数据路径冲突")
        preview_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(preview_parent, 0o700)
        os.chmod(preview_root, 0o700)
        data_root.mkdir(mode=0o700, exist_ok=True)
        os.chmod(data_root, 0o700)
        port_socket = socket.socket()
        try:
            port_socket.bind(("127.0.0.1", 0))
            preview_port = port_socket.getsockname()[1]
        finally:
            port_socket.close()
        if self.preview.get("status") == "running":
            self._preview_phase("stop")
            self.stop_preview(self.preview["id"])
            self._preview_phase("prepare")
        self._git("worktree", "add", "--detach", str(code_root), commit, timeout=120)
        secret_file = data_root / "preview-secret"
        secret_file.write_text(secrets.token_urlsafe(32), encoding="ascii")
        os.chmod(secret_file, 0o600)
        (preview_root / "projects").mkdir(mode=0o700, exist_ok=True)
        env = build_preview_environment(
            os.environ, preview_root, data_root, preview_port,
            secret_file.read_text(encoding="ascii"), secrets.token_urlsafe(32),
        )
        activity = Path(env["SIENNA_PREVIEW_ACTIVITY_FILE"])
        python = self.python
        log_path = preview_root / "preview.log"
        self._preview_phase("start")
        with log_path.open("ab") as output:
            process = subprocess.Popen(
                [python, "-c", "import runpy, sys; runpy.run_path(sys.argv[1], run_name='__main__')",
                 str(self.root / "server" / "mobile_preview.py"), str(preview_port)], cwd=code_root, env=env,
                stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True, close_fds=True,
            )
        self.preview_process = process
        self.preview = {
            "id": preview_id, "status": "running", "commit": commit, "tree": tree, "target": normalized,
            "url": f"http://127.0.0.1:{preview_port}", "port": preview_port,
            "pid": process.pid, "process_group": process.pid, "code_root": str(code_root),
            "data_root": str(data_root), "activity_file": str(activity),
            "message": "开发版本预览已启动。测试数据与正式小家隔离。", "updated_at": _now(),
        }
        self._save_preview()
        self._preview_phase("health")
        failure = self._wait_preview_health(self.preview["url"], 60, process)
        if failure:
            self.stop_preview(preview_id)
            raise RuntimeError(failure)
        return self._preview_info()

    @staticmethod
    def _wait_preview_health(url, timeout, process):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if (exit_code := process.poll()) is not None:
                return f"预览服务在就绪前退出（退出码 {exit_code}），请检查预览环境依赖或启动日志"
            if _health_probe(url):
                return ""
            time.sleep(0.5)
        return f"预览健康检查超时（{timeout} 秒），服务未能通过本地会话和健康接口检查"

    def stop_preview(self, preview_id=None, automatic=False):
        with self.lock:
            return self._stop_preview(preview_id, automatic)

    def _stop_preview(self, preview_id, automatic):
        preview = self.preview
        if preview.get("status") != "running":
            return self.preview_status()
        if preview_id and preview.get("id") != preview_id:
            if automatic:
                return {"id": preview_id, "status": "stopped"}
            raise ValueError("预览会话已过期")
        try:
            pid = int(preview["pid"])
            process_group = int(preview["process_group"])
            cwd = Path(os.readlink(f"/proc/{pid}/cwd")).resolve()
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
            if os.getpgid(pid) == process_group and cwd == Path(preview["code_root"]).resolve() \
                    and (b"uvicorn server.main:app" in cmdline or b"/server/mobile_preview.py " in cmdline) \
                    and str(preview["port"]).encode() in cmdline:
                os.killpg(process_group, 15)
                deadline = time.monotonic() + 5
                process = self.preview_process
                while time.monotonic() < deadline:
                    if process is not None and process.pid == pid:
                        process.poll()  # Reap our child so its zombie no longer keeps the group alive.
                    try:
                        os.killpg(process_group, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.1)
                else:
                    os.killpg(process_group, 9)
        except (OSError, KeyError, ValueError, ProcessLookupError):
            pass
        if self.preview_process is not None:
            self.preview_process.poll()
            self.preview_process = None
        code_root = Path(preview.get("code_root", ""))
        if code_root and _inside(code_root.resolve(), self.home / "previews"):
            self._git("worktree", "remove", "--force", str(code_root), allow_failure=True)
        preview.update(status="stopped", message="预览已因闲置自动关闭。" if automatic else "预览已关闭。", updated_at=_now())
        self._save_preview()
        return self.preview_status()

    @staticmethod
    def _read_json(path, fallback):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else fallback
        except (OSError, ValueError):
            return fallback

    def _save_state(self):
        with self.job_lock:
            _atomic_write(self.state_path, self.state)

    def _save_history(self):
        self.history = self.history[-HISTORY_LIMIT:]
        _atomic_write(self.history_path, {"deployments": self.history})

    def _env(self):
        env = {key: value for key, value in os.environ.items()
               if key in {"PATH", "LANG", "TZ", "HOME", "USERPROFILE", "SystemRoot", "PATHEXT"}}
        env.update(GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")
        env.update(
            SIENNA_MOBILE_HOME=str(self.home),
            SIENNA_MOBILE_LOCAL_PORT=str(self.port),
            SIENNA_DATA_DIR=str(self.data_dir),
            SIENNA_DB_PATH=str(self.db_path),
        )
        gh_config = os.environ.get("GH_CONFIG_DIR", "").strip()
        if not gh_config and (termux_info := shutil.which("termux-info")):
            candidate = Path(termux_info).resolve().parent.parent.parent / "home" / ".config" / "gh"
            if candidate.is_dir():
                gh_config = str(candidate)
        if gh_config:
            env["GH_CONFIG_DIR"] = gh_config
        return env

    def _run(self, args, *, timeout=30, cwd=None, allow_failure=False, stderr=subprocess.PIPE):
        try:
            result = self.command_runner(
                args, cwd=cwd or self.root, env=self._env(), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=stderr, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"{Path(args[0]).name} 命令超过 {timeout} 秒") from error
        except (OSError, ValueError) as error:
            raise RuntimeError(f"无法启动 {Path(args[0]).name}（{getattr(error, 'strerror', None) or type(error).__name__}）") from error
        if result.returncode and not allow_failure:
            output = (result.stderr or b"").decode("utf-8", errors="replace").lower()
            causes = (
                (("could not resolve", "name resolution"), "DNS 无法解析主机"),
                (("certificate", "ssl", "tls"), "TLS 连接或证书校验失败"),
                (("authentication failed", "could not read username", "http 401", "http 403", "permission denied"), "身份验证或访问权限失败"),
                (("couldn't find remote ref", "repository not found", "http 404"), "远程仓库或版本不存在"),
                (("connection reset", "failed to connect", "timed out"), "到远程主机的连接失败"),
                (("no space left",), "存储空间不足"),
                (("used by worktree", "checked out at"), "分支正被工作树使用"),
                (("not fully merged",), "Git 无法确认本地分支已合并"),
                (("stale info", "failed to push some refs"), "远程拒绝更新，请检查分支提交及保护规则"),
            )
            reason = next((label for patterns, label in causes if any(item in output for item in patterns)), "命令返回错误")
            error = RuntimeError(f"{Path(args[0]).name}：{reason}（退出码 {result.returncode}）")
            # Classify errors for callers that explicitly opt into retries.
            error.github_transient = reason in {"DNS 无法解析主机", "到远程主机的连接失败"} or (
                reason == "命令返回错误" and any(marker in output for marker in (
                    "connection refused", "connection closed", "unexpected eof", "early eof",
                    "remote end hung up", "network is unreachable", "temporary failure",
                    "i/o timeout", "tls handshake timeout", "http 502", "http 503", "http 504",
                    "http/2 stream", "recv failure",
                ))
            )
            raise error
        return result

    def _git(self, *args, timeout=30, allow_failure=False, cwd=None):
        return self._run(["git", "-c", "credential.helper=", "-c",
                          "credential.helper=!gh auth git-credential", *args],
                         timeout=timeout, allow_failure=allow_failure, cwd=cwd)

    def _head(self):
        return self._git("rev-parse", "HEAD").stdout.decode("ascii").strip()

    def _branch(self):
        result = self._git("symbolic-ref", "--quiet", "--short", "HEAD", allow_failure=True)
        return result.stdout.decode("utf-8", errors="replace").strip() if result.returncode == 0 else "(detached)"

    def _remote_branches(self, *, timeout=30):
        result = self._git("ls-remote", "--heads", "origin", timeout=timeout)
        names = []
        main_commit = None
        for line in result.stdout.decode("utf-8", errors="replace").splitlines():
            commit, _, ref = line.partition("\t")
            if ref == "refs/heads/main" and _HASH.fullmatch(commit):
                main_commit = commit
            if ref.startswith("refs/heads/"):
                names.append(ref.removeprefix("refs/heads/"))
        return sorted(set(names), key=str.casefold), main_commit

    def _rollback_commit(self, entry):
        commit = entry.get("previous_commit")
        name = entry.get("database_backup")
        if not isinstance(commit, str) or not _HASH.fullmatch(commit):
            return None
        if not isinstance(name, str) or not _BACKUP_NAME.fullmatch(name):
            return None
        if not valid_database_backup(self.data_dir / "deploy-backups" / name):
            return None
        if self._git("cat-file", "-e", f"{commit}^{{commit}}", allow_failure=True).returncode:
            return None
        return commit

    def status(self):
        history = [dict(item, rollback_commit=self._rollback_commit(item)) for item in self.history[-20:]]
        maintenance = self.state.get("maintenance")
        if maintenance and maintenance.get("status") == "failed" and maintenance.get("workspace"):
            previous, marker, _ = str(maintenance.get("message") or "").partition(_WORKSPACE_DIRTY)
            if marker and self.project_root:
                try:
                    changed = self._workspace_changes(self.local_source(self.project_root))
                except (OSError, ValueError, RuntimeError):
                    pass
                else:
                    message = previous + marker + "\n" + changed if changed else (
                        "上次操作因未提交修改中止。当前工作区已干净，可以重新同步。"
                    )
                    maintenance = {**maintenance, "message": message}
        progress = self.progress()
        if maintenance and maintenance.get("kind") and maintenance.get("id") == (
            progress["operations"].get(maintenance["kind"], {}).get("id")
        ):
            progress["operations"] = {**progress["operations"], maintenance["kind"]: maintenance}
        return {
            "version": self._head(), "branch": self._branch(),
            "recent_commits": self._git("log", "-8", "--format=%H%x09%s").stdout.decode("utf-8", errors="replace").splitlines(),
            "history": history, "manager": "ready", "maintenance": maintenance,
            "cleanup": self.state.get("cleanup"),
            **progress,
        }

    def progress(self):
        state = self._read_json(self.state_path, {}) if hasattr(self, "state_path") else self.state
        return {
            "job": state.get("job"), "operations": state.get("operations", {}),
            "update": state.get("update"), "main_commit": state.get("main_commit"),
            "main_checked_at": state.get("main_checked_at"),
        }

    def _remember_main(self, commit):
        self.state.update(main_commit=commit, main_checked_at=_now())
        self._save_state()

    def targets(self):
        def read_github(read):
            # Both reads share the relay's response window. Bound the retry per read.
            deadline = time.monotonic() + 30
            try:
                return read(timeout=20)
            except RuntimeError:
                remaining = int(deadline - time.monotonic())
                if remaining <= 0:
                    raise
                return read(timeout=remaining)

        def read_pulls(*, timeout):
            args = [
                "gh", "pr", "list", "--repo", self._github_repo(), "--state", "all",
                "--json", "number,title,state,headRefName,headRefOid,baseRefName,isDraft,url", "--limit", "50",
            ]
            result = self._run(args, timeout=timeout)
            prs = json.loads(result.stdout)
            if not isinstance(prs, list):
                raise ValueError("Invalid GitHub PR response")
            return prs

        targets = {"branches": [], "pull_requests": [], "target_errors": []}
        with ThreadPoolExecutor(max_workers=2) as readers:
            branches = readers.submit(read_github, self._remote_branches)
            pulls = readers.submit(read_github, read_pulls)
            try:
                targets["branches"], targets["main_commit"] = branches.result()
            except RuntimeError as error:
                targets["target_errors"].append(f"GitHub 分支读取失败：{error}")
            try:
                targets["pull_requests"] = pulls.result()
            except (RuntimeError, ValueError) as error:
                reason = str(error) if isinstance(error, RuntimeError) else "GitHub 返回的数据无法读取"
                targets["target_errors"].append(f"GitHub PR 读取失败：{reason}")
        return targets

    def _github_repo(self, cwd=None, *, push=False):
        args = ("remote", "get-url", "--push", "origin") if push else ("remote", "get-url", "origin")
        result = self._git(*args, allow_failure=True, cwd=cwd)
        remote = result.stdout.decode("utf-8", errors="replace").strip()
        match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)", remote)
        if not match:
            raise RuntimeError("应用仓库没有有效的 GitHub origin")
        return match.group(1).removesuffix(".git")

    @staticmethod
    def _deploy_busy(job):
        return job.get("status") == "running" or (job.get("manager_update") or {}).get("status") == "restarting"

    def _update_active(self):
        return (self.state.get("update") or {}).get("status") in {"running", "confirm"}

    def _begin_maintenance(self, label, *, kind=None, update_id=None, **fields):
        with self.job_lock:
            if (self.maintenance_active or self._deploy_busy(self.state.get("job") or {})
                    or (self._update_active() and update_id != self.state["update"]["id"])):
                raise RuntimeError("已有版本管理任务正在运行，请稍后重试")
            feedback = {"status": "running", "message": f"正在{label}…", **fields}
            if kind:
                feedback.update(id=uuid.uuid4().hex, kind=kind, update_id=update_id, stages={})
                self.state.setdefault("operations", {})[kind] = feedback
            self.state["maintenance"] = feedback
            if feedback.get("cleanup_id"):
                self.state["cleanup"] = feedback
            self._save_state()
            self.maintenance_active = True
            return feedback

    @contextmanager
    def _version_maintenance(self, label, *, feedback=None, workspace=False, kind=None, update_id=None):
        if feedback is None:
            feedback = self._begin_maintenance(label, workspace=workspace, kind=kind, update_id=update_id)
        try:
            # A preview can hold this lock while doing network and startup work.
            if not self.lock.acquire(timeout=5):
                raise RuntimeError("预览正在启动或关闭，请稍后再试")
            try:
                yield feedback
            finally:
                self.lock.release()
            feedback.setdefault("result", "completed")
            feedback["status"] = feedback["result"]
            self._finish_operation_stage(feedback, feedback["status"])
        except Exception as error:
            feedback.update(status="failed", message=f"{label}失败：{error}" if isinstance(error, (RuntimeError, ValueError)) else f"{label}失败")
            self._finish_operation_stage(feedback, "failed")
            _interrupt_cleanup_rows(feedback)
            raise
        finally:
            with self.job_lock:
                self.maintenance_active = False
                self._save_state()

    @staticmethod
    def _finish_operation_stage(feedback, result):
        phase = feedback.get("phase")
        if phase and feedback["stages"][phase] == "running":
            feedback["stages"][phase] = "failed" if result == "failed" else "completed"

    def _operation_phase(self, feedback, labels, phase):
        self._finish_operation_stage(feedback, "completed")
        feedback.update(phase=phase, stage_labels=labels)
        feedback.setdefault("stages", {})[phase] = "running"
        self._save_state()

    def _pull_details(self, number, expected, *, retry_feedback=None):
        number = validate_target({"kind": "pr", "number": number})["number"]
        if not isinstance(expected, str) or not _HASH.fullmatch(expected):
            raise ValueError("请刷新 GitHub 后重新选择 PR")
        repo = self._github_repo()
        path = f"repos/{repo}/pulls/{number}"
        args = ["gh", "api", path]
        if retry_feedback is None:
            result = self._run(args)
        else:
            result = self._retry_github_read(
                lambda: self._run(args, timeout=_MERGE_DETAILS_TIMEOUT),
                f"读取 PR #{number} 详情失败", retry_feedback,
            )
        pr = json.loads(result.stdout)
        if pr.get("base", {}).get("ref") != "main":
            raise RuntimeError("只支持以 main 为目标的 PR")
        if pr.get("head", {}).get("sha") != expected:
            raise RuntimeError("PR 已更新，请重新预览验收并确认")
        return repo, path, pr

    def merge_pull(self, number, expected):
        with self._version_maintenance("合并 PR", kind="merge") as feedback:
            self._operation_phase(feedback, _MERGE_STAGES, "check")
            _, path, pr = self._pull_details(number, expected, retry_feedback=feedback)
            if pr.get("state") != "open" or pr.get("draft"):
                raise RuntimeError("只能合并已准备好且仍开放的 PR")
            if pr.get("mergeable") is not True or pr.get("mergeable_state") != "clean":
                raise RuntimeError("GitHub 尚未确认可合并，可能有冲突、检查未通过或权限限制；请刷新重试或交给 Agent 处理")
            self._operation_phase(feedback, _MERGE_STAGES, "merge")
            result = self._run(["gh", "api", "--method", "PUT", path + "/merge",
                                "-f", f"sha={expected}", "-f", "merge_method=merge"], timeout=_MERGE_WRITE_TIMEOUT)
            merged = json.loads(result.stdout)
            if merged.get("merged") is not True:
                raise RuntimeError("GitHub 未确认合并成功，请刷新 PR 状态")
            result = {"ok": True, "commit": merged.get("sha"), "message": f"PR #{number} 已在 GitHub 合并；正式小家尚未部署。"}
            feedback.update(message=result["message"], number=number)
            self._remember_main(result["commit"])
            return result

    def _workspace_changes(self, source):
        result = self._git("--no-optional-locks", "-c", "core.quotePath=false", "status",
                           "--porcelain=v1", "--untracked-files=all", cwd=source)
        return result.stdout.decode("utf-8", errors="replace").rstrip()

    def _shared_checkout(self, source_path):
        source = self.local_source(source_path)
        root = self._git("rev-parse", "--show-toplevel", cwd=source).stdout.decode().strip()
        if Path(root).resolve() != source or self._github_repo(cwd=source).lower() != self._github_repo().lower():
            raise RuntimeError("默认开发项目不是小家的同一 GitHub 仓库")
        changed = self._workspace_changes(source)
        if changed:
            raise RuntimeError(f"{_WORKSPACE_DIRTY}\n{changed}")
        for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer"):
            path = Path(self._git("rev-parse", "--git-path", name, cwd=source).stdout.decode().strip())
            if (source / path).exists():
                raise RuntimeError("开发工作区有未完成的 Git 操作，请先处理")
        return source

    def _fetch_main(self, source):
        ref = "refs/heads/main"
        remote = self._git("ls-remote", "--exit-code", "--heads", "origin", ref, cwd=source).stdout.decode("ascii").strip()
        main, _, name = remote.partition("\t")
        if name != ref or not _HASH.fullmatch(main):
            raise RuntimeError("GitHub 未返回有效的 main 提交")
        if any(self._has_commit(main, cwd=checkout) for checkout in (source, self.root)):
            self._import_workspace_main(source, main)
            return main
        self._git("fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main", cwd=source, timeout=120)
        return self._git("rev-parse", "refs/remotes/origin/main", cwd=source).stdout.decode("ascii").strip()

    def _has_commit(self, main, *, cwd):
        return self._git("cat-file", "-e", f"{main}^{{commit}}", cwd=cwd, allow_failure=True).returncode == 0

    def _import_workspace_main(self, source, main):
        tracking = "refs/remotes/origin/main"
        old = self._git("rev-parse", "--verify", tracking, cwd=source, allow_failure=True).stdout.decode("ascii").strip()
        if old == main:
            return
        if not self._has_commit(main, cwd=source):
            self._git("fetch", "--no-tags", "--no-write-fetch-head", str(self.root), main, cwd=source, timeout=120)
        if old and not self._is_ancestor(source, old, main):
            raise RuntimeError("开发工作区已看到不同的 GitHub main，请重新获取最新版本")
        self._git("update-ref", tracking, main, old or "0" * len(main), cwd=source)

    def _is_ancestor(self, source, revision, main):
        return self._git("merge-base", "--is-ancestor", revision, main, cwd=source, allow_failure=True).returncode == 0

    def sync_workspace(self, source_path, *, main=None, update_id=None, feedback=None):
        with self._version_maintenance("同步开发工作区", workspace=True, kind="sync",
                                       update_id=update_id, feedback=feedback) as feedback:
            self._operation_phase(feedback, _SYNC_STAGES, "check")
            if update_id and (self._head() != main or not self._wait_health()
                              or (self._frontend_build() and not self._running_release_matches(main))):
                raise RuntimeError("无法确认正式服务运行在本次部署的 main")
            source = self._shared_checkout(source_path)
            self._operation_phase(feedback, _SYNC_STAGES, "fetch")
            if main is None:
                main = self._fetch_main(source)
                self._remember_main(main)
            else:
                self._import_workspace_main(source, main)
            self._operation_phase(feedback, _SYNC_STAGES, "sync")
            changed = self._workspace_changes(source)
            if changed:
                raise RuntimeError(f"{_WORKSPACE_DIRTY}\n{changed}")
            head_branch = self._git("symbolic-ref", "--quiet", "HEAD", cwd=source, allow_failure=True)
            if head_branch.returncode not in (0, 1):
                raise RuntimeError("无法确认当前开发分支")
            if head_branch.returncode == 1 and not self._is_ancestor(source, "HEAD", main):
                raise RuntimeError("当前处于游离 HEAD，且有独立提交。请先为这些提交创建分支。")
            local_main = self._git("show-ref", "--verify", "--quiet", "refs/heads/main", cwd=source, allow_failure=True)
            actual = self._git("rev-parse", "HEAD", cwd=source).stdout.decode("ascii").strip()
            if head_branch.stdout.strip() == b"refs/heads/main" and actual == main:
                feedback.update(result="skipped", message=f"开发工作区已是 main {main[:12]}。")
            elif local_main.returncode == 0:
                if not self._is_ancestor(source, "refs/heads/main", main):
                    raise RuntimeError("本地 main 存在独立提交，已保留")
                self._git("checkout", "--no-overwrite-ignore", "main", cwd=source)
                self._git("merge", "--ff-only", "--no-overwrite-ignore", main, cwd=source)
            elif local_main.returncode == 1:
                self._git("checkout", "--no-overwrite-ignore", "-b", "main", main, cwd=source)
            else:
                raise RuntimeError("无法确认本地 main 状态")
            self._operation_phase(feedback, _SYNC_STAGES, "verify")
            actual = self._git("rev-parse", "HEAD", cwd=source).stdout.decode("ascii").strip()
            branch = self._git("symbolic-ref", "--quiet", "HEAD", cwd=source, allow_failure=True)
            if actual != main or branch.stdout.strip() != b"refs/heads/main" or not checkout_is_clean(source):
                raise RuntimeError("开发工作区同步未通过验证")
            if feedback.get("result") != "skipped":
                feedback["message"] = f"开发工作区已同步 main {main[:12]}。"
            return {"ok": True, "commit": main, "message": feedback["message"]}

    def cleanup_pull(self, number, expected, source_path):
        with self._version_maintenance("清理已合并分支", workspace=True) as feedback:
            repo, _, pr = self._pull_details(number, expected)
            head = pr.get("head", {})
            name = head.get("ref")
            if not pr.get("merged") or (head.get("repo") or {}).get("full_name", "").lower() != repo.lower():
                raise RuntimeError("只清理已合并且属于小家仓库的 PR 分支")
            name = validate_target({"kind": "branch", "name": name})["name"]
            if name.lower() in {"main", "master"}:
                raise RuntimeError("不允许清理主分支")
            source = self._shared_checkout(source_path)
            if self._github_repo(cwd=source, push=True).lower() != repo.lower():
                raise RuntimeError("开发项目的推送仓库与小家不一致")
            main = self._fetch_main(source)
            actual = self._git("rev-parse", "HEAD", cwd=source).stdout.decode("ascii").strip()
            branch = self._git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=source, allow_failure=True)
            if actual != main or branch.stdout.strip() != b"main" or self._head() != main or not _health_probe(f"http://127.0.0.1:{self.port}"):
                raise RuntimeError("请先部署最新 main、同步开发工作区并确认正式服务正常")
            if not self._is_ancestor(source, expected, main):
                raise RuntimeError("PR 提交未包含于当前 main，保留分支")
            remote_ref = f"refs/heads/{name}"
            remote = self._git("ls-remote", "--heads", "origin", remote_ref, cwd=source).stdout.decode().strip()
            if remote and remote != f"{expected}\t{remote_ref}":
                raise RuntimeError("远程分支已有新的提交，已保留")
            opened = json.loads(self._run(["gh", "pr", "list", "--repo", repo, "--state", "open",
                                           "--head", name, "--json", "number", "--limit", "1"]).stdout)
            if opened:
                raise RuntimeError("该分支仍有开放 PR，已保留")
            local = self._git("show-ref", "--verify", "--quiet", remote_ref, cwd=source, allow_failure=True)
            if local.returncode not in (0, 1):
                raise RuntimeError("无法确认本地分支状态")
            if local.returncode == 0:
                if not self._is_ancestor(source, remote_ref, main):
                    raise RuntimeError("本地分支存在独立提交，已保留")
                # -d also refuses any branch checked out in another worktree.
                self._git("branch", "-d", "--", name, cwd=source)
            if remote:
                # Delete only the reviewed remote revision; a concurrent push makes the lease fail.
                result = self._git("push", f"--force-with-lease={remote_ref}:{expected}", "origin",
                                   f":{remote_ref}", cwd=source, timeout=60, allow_failure=True)
                if result.returncode:
                    raise RuntimeError("远程分支清理未确认；本地已合并分支可能已删除，请刷新 GitHub 检查")
            result = {"ok": True, "message": f"已清理或确认不存在分支 {name}；其他分支和工作区未改动。"}
            feedback["message"] = result["message"]
            return result

    @staticmethod
    def _github_retryable(error):
        return isinstance(error.__cause__, subprocess.TimeoutExpired) or bool(
            getattr(error, "github_transient", False)
        )

    def _maintenance_message(self, feedback, message):
        if feedback is not None:
            feedback["message"] = message
            self._save_state()

    def _retry_github_read(self, read, label, feedback):
        """Retry only transient errors on read-only GitHub operations."""
        for attempt in range(len(_GITHUB_RETRY_DELAYS) + 1):
            try:
                return read()
            except RuntimeError as error:
                if not self._github_retryable(error) or attempt >= len(_GITHUB_RETRY_DELAYS):
                    raise
                delay = _GITHUB_RETRY_DELAYS[attempt]
                self._maintenance_message(
                    feedback, f"{label}：{error}；{delay} 秒后重试（第 {attempt + 2}/{len(_GITHUB_RETRY_DELAYS) + 1} 次）",
                )
                time.sleep(delay)

    def _cleanup_branch_pulls(self, repo, name, state, feedback):
        query = urlencode({"state": state, "head": f"{repo.split('/', 1)[0]}:{name}", "per_page": 100})
        result = self._retry_github_read(
            lambda: self._run([
                "gh", "api", "--paginate", "--slurp", f"repos/{repo}/pulls?{query}",
            ], timeout=_CLEANUP_PULL_TIMEOUT),
            f"查询 {name} 的 PR 失败", feedback,
        )
        invalid_response = "GitHub PR 响应格式异常"
        try:
            pages = json.loads(result.stdout)
        except ValueError as error:
            raise RuntimeError(invalid_response) from error
        if not isinstance(pages, list) or not pages or any(not isinstance(page, list) for page in pages):
            raise RuntimeError(invalid_response)

        pulls = []
        for page in pages:
            for pr in page:
                head = pr.get("head") if isinstance(pr, dict) else None
                if not isinstance(head, dict) or not isinstance(head.get("ref"), str) or "repo" not in head:
                    raise RuntimeError(invalid_response)
                head_repo = head["repo"]
                if head_repo is None:  # GitHub can retain a PR from a deleted fork.
                    continue
                if not isinstance(head_repo, dict) or not isinstance(head_repo.get("full_name"), str):
                    raise RuntimeError(invalid_response)
                if head["ref"] != name or head_repo["full_name"].lower() != repo.lower():
                    continue
                if pr.get("state") not in ("open", "closed") or (
                    pr.get("merged_at") and not isinstance(pr.get("base"), dict)
                ):
                    raise RuntimeError(invalid_response)
                pulls.append(pr)
        return pulls

    def _cleanup_candidates(self, source_path, *, confirmed=None, feedback=None):
        source = self._shared_checkout(source_path)
        repo = self._github_repo()
        if self._github_repo(cwd=source, push=True).lower() != repo.lower():
            raise RuntimeError("开发项目的推送仓库与小家不一致")
        self._maintenance_message(feedback, "正在核对 GitHub 远程分支…")
        remote_result = self._retry_github_read(
            lambda: self._git("ls-remote", "--heads", "origin", cwd=source, timeout=_CLEANUP_REMOTE_TIMEOUT),
            "读取远程分支失败", feedback,
        )
        remote = dict((ref, sha) for sha, ref in
                      (line.split("\t") for line in remote_result.stdout.decode().splitlines()))
        main = remote.get("refs/heads/main")
        branch = self._git("symbolic-ref", "--quiet", "HEAD", cwd=source, allow_failure=True)
        actual = self._git("rev-parse", "HEAD", cwd=source).stdout.decode().strip()
        if not main or branch.stdout.strip() != b"refs/heads/main" or actual != main or self._head() != main:
            raise RuntimeError("请先部署最新 main 并同步开发工作区")
        if not _health_probe(f"http://127.0.0.1:{self.port}") or (
            self._frontend_build() and not self._running_release_matches(main)
        ):
            raise RuntimeError("正式服务健康检查未通过")
        local = dict(
            (ref, sha) for ref, sha in (line.split() for line in self._git(
                "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", cwd=source,
            ).stdout.decode().splitlines())
        )
        occupied = {
            line.removeprefix("branch ") for line in self._git("worktree", "list", "--porcelain", cwd=source)
            .stdout.decode().splitlines() if line.startswith("branch ")
        }
        existing_refs = local.keys() | remote.keys()
        eligible_refs = {
            ref for ref in existing_refs - occupied
            if ref.lower() not in {"refs/heads/main", "refs/heads/master"}
            and all(self._is_ancestor(source, sha, main) for sha in {local.get(ref), remote.get(ref)} if sha)
        }
        reviewed_heads = {}
        if confirmed is not None:
            reviewed_heads = {f"refs/heads/{branch['name']}": branch.get("merged_head") for branch in confirmed}
            eligible_refs &= reviewed_heads.keys()

        candidates = []
        for ref in sorted(eligible_refs):
            name = ref.removeprefix("refs/heads/")
            # Confirmation reuses the reviewed merge evidence and checks for a live PR.
            reviewed_head = reviewed_heads.get(ref)
            state = "open" if reviewed_head else "all"
            self._maintenance_message(feedback, f"正在核对 {name} 的 GitHub PR…")
            try:
                pulls = self._cleanup_branch_pulls(repo, name, state, feedback)
            except RuntimeError as error:
                logging.getLogger(__name__).warning("保留分支 %s：%s", name, error)
                continue
            if any(pr["state"] == "open" for pr in pulls):
                continue

            merged_heads = [reviewed_head] if reviewed_head else [
                pr["head"].get("sha") for pr in pulls if pr.get("merged_at") and pr["base"].get("ref") == "main"
            ]
            for sha in merged_heads:
                if (not isinstance(sha, str) or not _HASH.fullmatch(sha)
                        or remote.get(ref, sha) != sha
                        or (sha not in {local.get(ref), remote.get(ref)} and not self._is_ancestor(source, sha, main))):
                    continue
                candidates.append({"name": name, "local": local.get(ref), "remote": remote.get(ref), "merged_head": sha})
                break
        return source, candidates, existing_refs

    def plan_cleanup(self, source_path, *, update_id=None):
        with self._version_maintenance("核对已合并分支", kind="cleanup", workspace=True,
                                       update_id=update_id) as feedback:
            self._operation_phase(feedback, _CLEANUP_STAGES, "check")
            source, branches, _ = self._cleanup_candidates(source_path, feedback=feedback)
            plan = {"plan_id": uuid.uuid4().hex, "branches": branches}
            if branches:
                feedback.update(result="confirm", message="等待确认清理清单。")
                if update_id is None:
                    with self.job_lock:
                        self.cleanup_confirmation = (source, time.monotonic() + 300, plan)
            else:
                feedback.update(result="skipped", message="没有符合清理条件的分支。")
        return plan

    def enqueue_cleanup(self, source_path, plan_id):
        with self.job_lock:
            confirmation = self.cleanup_confirmation
            if (not confirmation or confirmation[0] != Path(source_path).resolve()
                    or confirmation[1] < time.monotonic() or confirmation[2]["plan_id"] != plan_id):
                raise RuntimeError("清理清单已失效，请重新检查")
            _, _, plan = confirmation
            if not plan["branches"]:
                raise RuntimeError("没有符合条件的分支")
            feedback = self._begin_cleanup(plan)
            self.cleanup_confirmation = None
        task = self._schedule_deployment(self._cleanup_confirmed, source_path, plan["branches"], feedback)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return {"message": "已接受清理任务，正在重新检查确认清单。", "cleanup_id": plan_id}

    def cancel_cleanup(self, plan_id):
        with self.job_lock:
            confirmation = self.cleanup_confirmation
            if confirmation and confirmation[2]["plan_id"] == plan_id:
                self.cleanup_confirmation = None
                feedback = self.state.get("operations", {}).get("cleanup", {})
                if feedback.get("status") == "confirm" and not feedback.get("update_id"):
                    feedback.update(status="skipped", message="已取消清理。")
                    self._save_state()
        return {"message": "已取消清理。"}

    def _begin_cleanup(self, plan, *, update_id=None):
        return self._begin_maintenance(
            "清理已合并分支", kind="cleanup", update_id=update_id, workspace=True, cleanup_id=plan["plan_id"],
            branches=[{"name": branch["name"], "status": "waiting"} for branch in plan["branches"]],
        )

    def _cleanup_delete_remote(self, source, reviewed, remaining, feedback):
        """Never repeat a delete until the reviewed revision is revalidated."""
        name = reviewed["name"]
        ref = f"refs/heads/{name}"
        for attempt in range(len(_GITHUB_RETRY_DELAYS) + 1):
            try:
                self._git("push", f"--force-with-lease={ref}:{remaining['remote']}", "origin",
                          f":{ref}", cwd=source, timeout=_CLEANUP_REMOTE_TIMEOUT)
                return remaining
            except RuntimeError as error:
                if not self._github_retryable(error):
                    raise
                # A timeout can happen after the server accepted the deletion.
                # Revalidate current main, worktrees, ancestry, and open PRs,
                # and restrict any retry to this exact confirmed branch/SHA.
                self._maintenance_message(feedback, f"{name} 删除响应异常：{error}；重新核对远程状态…")
                if attempt < len(_GITHUB_RETRY_DELAYS):
                    time.sleep(_GITHUB_RETRY_DELAYS[attempt])
                _, eligible, existing = self._cleanup_candidates(
                    source, confirmed=[reviewed], feedback=feedback,
                )
                fresh = next((item for item in eligible if item["name"] == name), None)
                if ref not in existing:
                    fresh = {"local": None, "remote": None}
                if fresh is None or any(fresh[side] not in (None, reviewed[side]) for side in ("local", "remote")):
                    raise RuntimeError("分支状态已改变或已不符合清理条件") from error
                if not fresh["remote"]:
                    return fresh
                if attempt >= len(_GITHUB_RETRY_DELAYS):
                    raise
                remaining = fresh
                self._maintenance_message(feedback, f"正在重新删除 {name}（第 {attempt + 2}/3 次）…")

    def _cleanup_confirmed(self, source_path, confirmed, feedback):
        try:
            with self._version_maintenance("清理已合并分支", feedback=feedback):
                self._operation_phase(feedback, _CLEANUP_STAGES, "check")
                source, eligible, existing_refs = self._cleanup_candidates(source_path, confirmed=confirmed, feedback=feedback)
                current = {item["name"]: item for item in eligible}
                self._operation_phase(feedback, _CLEANUP_STAGES, "clean")
                completed = 0
                for reviewed, row in zip(confirmed, feedback["branches"]):
                    name = reviewed["name"]
                    row["status"] = "running"
                    feedback["message"] = f"正在清理 {name}…"
                    self._save_state()
                    outcomes = []
                    try:
                        ref = f"refs/heads/{name}"
                        remaining = current.get(name) if ref in existing_refs else {"local": None, "remote": None}
                        if remaining is None or any(remaining[side] not in (None, reviewed[side]) for side in ("local", "remote")):
                            raise RuntimeError("分支状态已改变或已不符合清理条件")
                        if reviewed["remote"] and not remaining["remote"]:
                            outcomes.append("远程分支已不存在")
                        if remaining["remote"]:
                            remaining = self._cleanup_delete_remote(source, reviewed, remaining, feedback)
                            outcomes.append("已删除远程分支")
                            row["message"] = outcomes[-1]
                            self._save_state()
                        if reviewed["local"] and not remaining["local"]:
                            outcomes.append("本地分支已不存在")
                        if remaining["local"]:
                            actual = self._git("rev-parse", "--verify", ref, cwd=source).stdout.decode().strip()
                            if actual != remaining["local"]:
                                raise RuntimeError("本地分支提交已变化")
                            # Use the checked-out main as Git's merge reference.
                            # A stale tracking branch can otherwise block safe deletion.
                            self._git("-c", f"branch.{name}.remote=sienna-cleanup-no-upstream",
                                      "branch", "-d", "--", name, cwd=source)
                            outcomes.append("已删除本地分支")
                        row.update(status="completed", message="；".join(outcomes))
                        completed += 1
                    except RuntimeError as error:
                        row.update(status="failed", message="；".join([*outcomes, str(error)]))
                    self._save_state()
                failed = len(confirmed) - completed
                feedback.update(result="failed" if failed else "completed",
                                message=f"清理结束：完成 {completed} 个，未完成 {failed} 个。")
        except Exception:
            logging.getLogger(__name__).exception("Confirmed branch cleanup failed")

    @staticmethod
    def _schedule_deployment(operation, *args, **kwargs):
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mobile-deploy")
        task = loop.run_in_executor(executor, lambda: operation(*args, **kwargs))
        task.add_done_callback(lambda _: executor.shutdown(wait=False))
        return task

    def _track_deployment(self, task, job_id):
        self.tasks.add(task)

        def on_finished(finished):
            self.tasks.discard(finished)
            if not finished.cancelled() and finished.exception() is None:
                self._reload_after_deploy(job_id)

        task.add_done_callback(on_finished)

    def enqueue_sync(self, source_path):
        feedback = self._begin_maintenance("同步开发工作区", kind="sync", workspace=True)
        def sync():
            try:
                self.sync_workspace(source_path, feedback=feedback)
            except Exception:
                logging.getLogger(__name__).exception("Workspace synchronization failed")

        task = self._schedule_deployment(sync)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return {"message": feedback["message"]}

    def enqueue_main_update(self, source_path):
        source = self.local_source(source_path)
        with self.job_lock:
            if self._update_active() or self.maintenance_active or self._deploy_busy(self.state.get("job") or {}):
                raise RuntimeError("已有版本管理任务正在运行")
            job = self._new_deployment({"kind": "branch", "name": "main"}, "正在获取最新 main。")
            update = {"id": job["id"], "source": str(source), "status": "running", "phase": "deploy"}
            operations = self.state.setdefault("operations", {})
            operations.pop("sync", None)
            operations.pop("cleanup", None)
            self.state.pop("cleanup", None)
            self.cleanup_confirmation = None
            self.state.update(job=job, update=update)
            self._save_state()
        self.resume_main_update()
        return {"message": job["message"]}

    def resume_main_update(self):
        update = self.state.get("update") or {}
        if update.get("status") != "running":
            return
        task = self._schedule_deployment(self._run_main_update, update)
        self._track_deployment(task, update["id"])

    def _run_main_update(self, update):
        try:
            if update["phase"] == "deploy":
                job = self.state["job"]
                if job["id"] != update["id"]:
                    raise RuntimeError("无法确认本次更新的部署结果")
                if job["status"] == "running" and job["phase"] == "queued":
                    with self.lock:
                        self._deploy(job["id"], job["target"], None)
                reload_status = (job.get("manager_update") or {}).get("status")
                if reload_status == "restarting":
                    return  # The completion callback reloads the manager before synchronization.
                if reload_status == "failed":
                    raise RuntimeError(job["manager_update"]["message"])
                if job["status"] not in {"completed", "skipped"}:
                    raise RuntimeError(job["message"])
                update.update(phase="sync", main=job["target_commit"])
                self._save_state()
            if update["phase"] == "sync":
                synced = self.state.get("operations", {}).get("sync", {})
                if synced.get("update_id") != update["id"] or synced["status"] not in {"completed", "skipped"}:
                    self.sync_workspace(update["source"], main=update["main"], update_id=update["id"])
                update["phase"] = "plan"
                self._save_state()
            if update["phase"] == "plan":
                plan = self.plan_cleanup(update["source"], update_id=update["id"])
                if plan["branches"]:
                    update.update(status="confirm", plan=plan)
                else:
                    update.update(status="completed")
            elif update["phase"] == "clean":
                feedback = self.state.get("cleanup") or {}
                if feedback.get("cleanup_id") != update["plan"]["plan_id"] or feedback.get("status") != "completed":
                    raise RuntimeError(feedback.get("message") or "清理中断，请重新核对分支清单")
                update.update(status="completed")
        except Exception as error:
            message = str(error) if isinstance(error, (RuntimeError, ValueError)) else "版本管理任务遇到未预期错误"
            update.update(status="failed", message=message)
            logging.getLogger(__name__).exception("Main update failed during %s", update["phase"])
        finally:
            self._save_state()

    def decide_main_cleanup(self, source_path, plan_id, *, confirm):
        with self.job_lock:
            update = self.state.get("update") or {}
            plan = update.get("plan") or {}
            if update.get("status") != "confirm" or plan_id != plan.get("plan_id"):
                raise RuntimeError("清理清单已失效，请刷新任务状态")
            if confirm:
                if str(self.local_source(source_path)) != update["source"]:
                    raise RuntimeError("开发工作区配置已变化，请取消本次清理")
                feedback = self._begin_cleanup(plan, update_id=update["id"])
                update.update(status="running", phase="clean")
            else:
                self.state["operations"]["cleanup"].update(status="skipped", message="已取消清理。")
                update.update(status="cancelled", phase="plan")
            self._save_state()
        if confirm:
            def clean():
                self._cleanup_confirmed(source_path, plan["branches"], feedback)
                self._run_main_update(update)

            task = self._schedule_deployment(clean)
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
        return {"message": feedback["message"] if confirm else "已取消清理。"}

    @staticmethod
    def _new_deployment(target, message):
        return {
            "id": uuid.uuid4().hex, "status": "running", "phase": "queued", "message": message,
            "target": target, "started_at": _now(), "updated_at": _now(), "stages": {"queued": "running"},
            "stage_labels": {key: label for key, label in _DEPLOY_STAGES.items() if key != "restoring"},
        }

    def enqueue(self, target: dict):
        normalized = validate_target(target)
        with self.job_lock:
            current = self.state.get("job") or {}
            if self._update_active() or self.maintenance_active or self._deploy_busy(current):
                raise RuntimeError("已有版本管理任务正在运行")
            job = self._new_deployment(normalized, "部署任务已排队。")
            self.state["job"] = job
            self._save_state()
            task = self._schedule_deployment(self._deploy, job["id"], normalized, None)
            self._track_deployment(task, job["id"])
            return dict(job)

    def local_source(self, source_path):
        candidate = Path(source_path)
        source = candidate.resolve()
        protected = (self.root, self.data_dir, (self.home / "previews").resolve())
        if any(_inside(source, path) or _inside(path, source) for path in protected):
            raise ValueError("工作间项目与正式运行目录、数据目录或预览目录重叠")
        from server.workroom import development_project
        if development_project(candidate, protected) != source or development_project(self.project_root, protected) != source:
            raise ValueError("本地项目必须是配置的 sienna-home-dev 工作树")
        return source

    def _local_deploy_base(self, previous, source):
        last_deployment = next(
            (item for item in reversed(self.history) if item.get("deployed_commit") == previous), {}
        )
        baseline = last_deployment.get("local_base_commit") or previous
        source_head = self._git("rev-parse", "HEAD", cwd=source).stdout.decode("ascii").strip()
        if not _HASH.fullmatch(source_head):
            raise RuntimeError("无法读取本地项目版本")
        result = self._git("merge-base", "--is-ancestor", baseline, source_head, allow_failure=True)
        if result.returncode:
            raise RuntimeError("本地项目未包含正式运行版本，请先保留未提交改动并更新项目基线，再部署")
        return source_head

    def enqueue_local(self, session_id: str, source_path: str):
        normalized = validate_target({"kind": "local", "session_id": session_id})
        source = self.local_source(source_path)
        with self.job_lock:
            current = self.state.get("job") or {}
            if self._update_active() or self.maintenance_active or self._deploy_busy(current):
                raise RuntimeError("已有版本管理任务正在运行")
            job = {
                "id": uuid.uuid4().hex, "status": "running", "phase": "queued",
                "message": "本地部署任务已排队。", "target": normalized,
                "started_at": _now(), "updated_at": _now(),
            }
            job.update(stages={"queued": "running"},
                       stage_labels={key: label for key, label in _DEPLOY_STAGES.items() if key != "restoring"})
            self.state["job"] = job
            self._save_state()
            task = self._schedule_deployment(self._deploy, job["id"], normalized, source)
            self._track_deployment(task, job["id"])
            return dict(job)

    def _update_job(self, job_id, **changes):
        with self.job_lock:
            job = self.state.get("job") or {}
            if job.get("id") != job_id:
                return
            job.update(changes, updated_at=_now())
            self._save_state()

    def _resolve_target(self, target, source):
        if target["kind"] == "commit":
            commit = target["commit"]
            if not _HASH.fullmatch(commit) or self._git("cat-file", "-e", f"{commit}^{{commit}}", allow_failure=True).returncode:
                raise RuntimeError("目标提交不存在")
            return commit
        if target["kind"] == "branch":
            name = target["name"]
            self._git("fetch", "--no-tags", "origin", f"+refs/heads/{name}:refs/sienna/deploy/branch/{name}", timeout=120)
            ref = f"refs/sienna/deploy/branch/{name}"
        elif target["kind"] == "pr":
            number = target["number"]
            self._git("fetch", "--no-tags", "origin", f"+refs/pull/{number}/head:refs/sienna/deploy/pr/{number}", timeout=120)
            ref = f"refs/sienna/deploy/pr/{number}"
        else:
            if source is None:
                raise RuntimeError("本地工作区路径不可用")
            commit = self._snapshot_local(source)
            self._git("fetch", "--no-tags", str(source), commit, timeout=120)
            ref = commit
        result = self._git("rev-parse", "--verify", ref)
        commit = result.stdout.decode("ascii").strip()
        if not _HASH.fullmatch(commit):
            raise RuntimeError("未能解析部署提交")
        return commit

    def _snapshot_local(self, source):
        from server.workroom_git import _changes, _github_origin

        current_remote = self._github_repo()
        source_remote = _github_origin(source)
        if not source_remote or source_remote != current_remote:
            raise RuntimeError("本地项目必须来自同一个 GitHub 仓库")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=source, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=False).stdout.decode("ascii").strip()
        if not _HASH.fullmatch(head):
            raise RuntimeError("本地项目没有有效的 Git 提交")
        changes = _changes(source, lambda path: path.is_symlink())
        if not changes:
            return head
        with tempfile.TemporaryDirectory(prefix="sienna-deploy-index-") as temporary:
            index = Path(temporary) / "index"
            env = self._env()
            env["GIT_INDEX_FILE"] = str(index)
            def git_source(*args):
                result = subprocess.run(["git", "--literal-pathspecs", *args], cwd=source, env=env,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, check=False)
                if result.returncode:
                    raise RuntimeError("无法创建本地部署快照")
                return result.stdout
            git_source("read-tree", head)
            git_source("add", "--", *(item["path"] for item in changes))
            tree = git_source("write-tree").decode("ascii").strip()
            commit_env = {**env, "GIT_AUTHOR_NAME": "Sienna Workroom", "GIT_AUTHOR_EMAIL": "sienna@localhost",
                          "GIT_COMMITTER_NAME": "Sienna Workroom", "GIT_COMMITTER_EMAIL": "sienna@localhost"}
            result = subprocess.run(["git", "-c", "credential.helper=", "commit-tree", tree, "-p", head,
                                     "-m", "Local workroom deployment"], cwd=source, env=commit_env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    check=False)
            if result.returncode:
                raise RuntimeError("无法创建本地部署快照")
            return result.stdout.decode("ascii").strip()

    def _set_phase(self, job_id, phase, message):
        job = self.state.get("job") or {}
        stages = dict(job.get("stages") or {})
        previous = job.get("phase")
        if stages.get(previous) == "running":
            stages[previous] = "completed"
        if phase in _DEPLOY_STAGES:
            stages[phase] = "running"
        self._update_job(job_id, phase=phase, message=message, stages=stages,
                         stage_labels={key: label for key, label in _DEPLOY_STAGES.items()
                                       if key != "restoring" or phase == "restoring" or key in stages})

    def _stop_service(self):
        result = self._run(
            ["sh", str(self.root / "scripts" / "stop-reading-mobile.sh")],
            timeout=30, allow_failure=True, stderr=subprocess.PIPE,
        )
        if result.returncode:
            logging.getLogger(__name__).error(
                "Mobile service stop failed (exit %d): %s",
                result.returncode, result.stderr.decode("utf-8", errors="replace").strip(),
            )
            detail = result.stderr.decode("utf-8", errors="replace")
            if "Service has not stopped" in detail:
                raise RuntimeError("等待小家服务释放运行锁超时（10 秒）")
            if "Service is starting or stopping" in detail:
                raise RuntimeError("服务正在启动或停止，未能取得有效的监督进程号")
            raise RuntimeError(f"小家服务未能安全停止（退出码 {result.returncode}）")

    def _start_service(self):
        script = self.root / "scripts" / "start-reading-mobile.sh"
        log = self.state_dir / "supervisor.log"
        env = self._env()
        # Android's Termux:API helper needs the host runtime when launched from PRoot.
        for key in ("ANDROID_ROOT", "ANDROID_DATA", "ANDROID_ART_ROOT", "ANDROID_I18N_ROOT",
                    "ANDROID_TZDATA_ROOT", "BOOTCLASSPATH", "DEX2OATBOOTCLASSPATH"):
            if value := os.environ.get(key):
                env[key] = value
        with log.open("ab") as output:
            self.service_process = subprocess.Popen(["sh", str(script)], cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                             stdout=output, stderr=output, start_new_session=True, close_fds=True)

    def _wait_health(self):
        url = f"http://127.0.0.1:{self.port}"
        deadline = time.monotonic() + self.service_timeout
        while time.monotonic() < deadline:
            process = getattr(self, "service_process", None)
            if process is not None and (code := process.poll()) is not None:
                raise RuntimeError(f"小家启动进程已退出（退出码 {code}），请查看 supervisor.log")
            if _health_probe(url):
                return True
            time.sleep(0.5)
        return False

    def _install_dependencies(self):
        self._run([self.python, "-m", "pip", "install", "--no-deps", "http-ece==1.2.1"], timeout=600)
        self._run([self.python, "-m", "pip", "install", "--only-binary=:all:", "-r",
                   str(self.root / "requirements.txt"), "-r", str(self.root / "requirements-reading-mcp.txt")],
                  timeout=900)
        installer = self.root / "scripts" / "install-siwc.sh"
        if installer.is_file():
            self._run(["sh", str(installer)], timeout=600)

    def _frontend_build(self):
        entry = self.root / "web" / "index.html"
        if entry.is_file():
            return re.search(r'<meta name="sienna-frontend" content="(\d+)">', entry.read_text(encoding="utf-8"))
        return None

    def _running_release_matches(self, commit):
        build = self._frontend_build()
        if not build:
            return _health_probe(f"http://127.0.0.1:{self.port}")
        url = f"http://127.0.0.1:{self.port}"
        request = urllib.request.Request(url + "/relay/app/frontend-version", headers={"Sec-Fetch-Site": "same-origin"})
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                release = json.load(response)
                return release == {"frontend": build[1], "backend": commit}
        except (OSError, ValueError):
            return False

    def _record_history(self, job):
        entry = {key: job.get(key) for key in (
            "id", "status", "target", "previous_commit", "deployed_commit", "database_backup", "local_base_commit",
            "started_at", "updated_at", "message", "stages", "stage_labels", "failed_stage", "failure",
            "manager_update",
        ) if job.get(key) is not None}
        self.history.append(entry)
        self._save_history()

    def _manager_digest(self):
        source = self.root / "server" / "mobile_manager.py"
        return hashlib.sha256(source.read_bytes()).hexdigest()

    def _prepare_manager_update(self):
        if not self.reload_manager:
            return None
        try:
            digest = self._manager_digest()
            if digest == self.manager_digest:
                return None
            # Imports don't start the app or open its persisted state.
            self._run([
                self.python, "-B", "-c",
                "from server.mobile_manager import MobileManager; "
                "assert callable(MobileManager._finish_manager_update)",
            ], timeout=15)
        except (OSError, RuntimeError):
            return {"status": "failed", "message": "新版版本管理服务未通过启动前检查，当前服务仍在线。"}
        return {"status": "restarting", "digest": digest, "message": "正在更新版本管理服务…"}

    def _set_manager_update_result(self, job, status, message):
        result = {"status": status, "message": message}
        job["manager_update"] = result
        if self.history and self.history[-1]["id"] == job["id"]:
            self.history[-1]["manager_update"] = result
            self._save_history()
        self._save_state()

    def _finish_manager_update(self):
        job = self.state.get("job") or {}
        update = job.get("manager_update") or {}
        if update.get("status") != "restarting":
            return
        if self.manager_digest and update.get("digest") == self.manager_digest:
            self._set_manager_update_result(job, "completed", "版本管理服务已更新。")
        else:
            self._set_manager_update_result(job, "failed", "版本管理服务未加载预期版本。")

    def _reload_after_deploy(self, job_id):
        with self.job_lock:
            job = self.state.get("job") or {}
            if (
                job.get("id") != job_id or job.get("status") not in {"completed", "skipped"}
                or (job.get("manager_update") or {}).get("status") != "restarting"
            ):
                return
            if not self.lock.acquire(blocking=False):
                self._set_manager_update_result(job, "failed", "预览操作仍在运行，版本管理服务暂未更新。")
                self.resume_main_update()
                return
            try:
                # Keep the PID and the PRoot session that owns the PWA supervisor.
                os.execv(self.python, [
                    self.python, "-m", "uvicorn", "server.mobile_manager:app",
                    "--host", "127.0.0.1", "--port", str(MANAGER_PORT), "--no-proxy-headers",
                ])
            except OSError:
                self._set_manager_update_result(job, "failed", "版本管理服务重启失败，当前服务仍在线。")
                self.resume_main_update()
            finally:
                self.lock.release()

    def _restore(self, job_id, previous, backup):
        self._set_phase(job_id, "restoring", "部署失败，正在恢复之前的代码版本。")
        self._stop_service()
        self._git("checkout", "--detach", previous, timeout=60)
        if backup:
            backup_path = self.data_dir / "deploy-backups" / backup
            restore_database_backup(self.db_path, backup_path, self.data_dir / "deploy-backups")
        self._install_dependencies()
        self._start_service()
        if not self._wait_health():
            raise RuntimeError("旧版本已恢复，但服务健康检查未通过")

    def _deploy(self, job_id, target, source):
        previous = ""
        backup = None
        stage = "preflight"
        try:
            self._set_phase(job_id, stage, "正在检查发布条件。")
            if not checkout_is_clean(self.root):
                raise RuntimeError("正式代码目录有未提交改动；为保护文件，已取消部署")
            previous = self._head()
            job = self.state.get("job") or {}
            self._update_job(job_id, previous_commit=previous)
            stage = "fetch"
            self._set_phase(job_id, stage, "正在读取目标版本。")
            target_commit = self._resolve_target(target, source)
            self._update_job(job_id, target_commit=target_commit)
            if target == {"kind": "branch", "name": "main"}:
                self._remember_main(target_commit)
                if previous == target_commit and _health_probe(f"http://127.0.0.1:{self.port}") and (
                    not self._frontend_build() or self._running_release_matches(target_commit)
                ):
                    self._set_phase(job_id, "complete", "正式服务已是最新 main。")
                    update = self._prepare_manager_update()
                    if update:
                        job["manager_update"] = update
                    self._update_job(job_id, status="skipped", deployed_commit=target_commit)
                    return
            if target["kind"] == "local":
                base = self._local_deploy_base(previous, source)
                if self._git("merge-base", "--is-ancestor", base, target_commit, allow_failure=True).returncode:
                    raise RuntimeError("本地项目版本在生成快照期间发生变化，请重试")
                self._update_job(job_id, local_base_commit=base)
            stage = "database_backup"
            self._set_phase(job_id, stage, "正在检查数据库并创建安全备份。")
            if self.db_path.is_file():
                backup = backup_database(self.db_path, self.data_dir / "deploy-backups")
                self._update_job(job_id, database_backup=backup.name)
            if self.preview.get("status") == "running":
                self.stop_preview(self.preview.get("id"))
            stage = "service_stop"
            self._set_phase(job_id, stage, "正在停止小家服务。")
            self._stop_service()
            stage = "checkout"
            self._set_phase(job_id, stage, "正在切换代码版本。")
            self._git("checkout", "--detach", target_commit, timeout=60)
            if self._frontend_build():
                try:
                    self._run([self.python, "scripts/build_web_app.py", "--check"], timeout=30)
                except RuntimeError as error:
                    raise RuntimeError(f"前端构建和缓存版本校验未通过：{error}") from error
            stage = "dependencies"
            self._set_phase(job_id, stage, "正在准备 Python 依赖。")
            self._install_dependencies()
            stage = "service_start"
            self._set_phase(job_id, stage, "正在启动并检查新版本。")
            self._start_service()
            stage = "health"
            self._set_phase(job_id, stage, "正在检查新版本服务。")
            if not self._wait_health():
                raise RuntimeError(f"新版本在 {self.service_timeout} 秒内未通过健康检查")
            if self._frontend_build() and not self._running_release_matches(target_commit):
                raise RuntimeError("正式服务返回的前端构建和后端提交与部署目标不一致")
            self._set_phase(job_id, "complete", "部署完成。")
            update = self._prepare_manager_update()
            job = self.state["job"]
            if update:
                job["manager_update"] = update
            job.update(status="completed", phase="complete", message="部署完成。",
                       deployed_commit=target_commit, updated_at=_now())
            self._record_history(job)
            self._save_state()
        except Exception as error:
            job = self.state.get("job") or {}
            job.pop("manager_update", None)
            safe_message = str(error) if isinstance(error, RuntimeError) else "部署过程遇到未预期错误"
            self._update_job(job_id, failed_stage=stage, failure=safe_message,
                             stages={**job.get("stages", {}), stage: "failed"})
            if previous and stage not in {"preflight", "fetch", "database_backup", "service_stop"}:
                try:
                    self._restore(job_id, previous, backup)
                    job = self.state["job"]
                    self._set_phase(job_id, "restored", "已恢复之前的版本。")
                    job.update(status="failed", phase="restored", message=f"{safe_message}；已恢复之前的版本。",
                               updated_at=_now())
                except Exception:
                    job = self.state["job"]
                    job["stages"] = {**job.get("stages", {}), "restoring": "failed"}
                    job.update(status="recovery_required", phase="recovery_required",
                               message="部署失败且自动恢复未完成，请使用 Termux 应急启动命令检查服务。",
                               updated_at=_now())
            else:
                job.update(status="failed", phase="failed", message=safe_message, updated_at=_now())
            self._record_history(job)
            self._save_state()

    def enqueue_rollback(self, commit):
        if not _HASH.fullmatch(commit):
            raise ValueError("无效的回退提交")
        if not any(item.get("previous_commit") == commit and self._rollback_commit(item)
                   for item in self.history[-20:]):
            raise ValueError("目标版本没有可用的回退备份")
        return self._enqueue_commit(commit)

    def _enqueue_commit(self, commit):
        with self.job_lock:
            current = self.state.get("job") or {}
            if self._update_active() or self.maintenance_active or self._deploy_busy(current):
                raise RuntimeError("已有版本管理任务正在运行")
            job = {"id": uuid.uuid4().hex, "status": "running", "phase": "queued",
                   "message": "版本回退任务已排队。", "target": {"kind": "rollback", "commit": commit},
                   "started_at": _now(), "updated_at": _now()}
            job.update(stages={"queued": "running"},
                       stage_labels={key: label for key, label in _DEPLOY_STAGES.items() if key != "restoring"})
            self.state["job"] = job
            self._save_state()
            task = self._schedule_deployment(self._deploy_commit, job["id"], commit)
            self._track_deployment(task, job["id"])
            return dict(job)

    def _deploy_commit(self, job_id, commit):
        self._deploy(job_id, {"kind": "commit", "commit": commit}, None)

    def job(self, job_id):
        job = self.state.get("job") or {}
        if job.get("id") != job_id:
            for item in reversed(self.history):
                if item.get("id") == job_id:
                    return item
            raise KeyError("Deployment job not found")
        return dict(job)


def _manager_from_environment():
    root = Path(os.environ.get("SIENNA_MANAGER_APP_ROOT") or Path(__file__).resolve().parents[1])
    home = Path(os.environ.get("SIENNA_MOBILE_HOME") or Path.home() / ".local/share/sienna-home")
    data = Path(os.environ.get("SIENNA_DATA_DIR") or home / "data")
    db_path = Path(os.environ.get("SIENNA_DB_PATH") or data / "relay.db")
    project = os.environ.get("WORKROOM_PROJECT_ROOT", "").strip()
    return MobileManager(root, data, db_path, home,
                         port=int(os.environ.get("SIENNA_MOBILE_LOCAL_PORT", "18788")),
                         python=os.environ.get("SIENNA_MANAGER_PYTHON") or root / ".venv-reading/bin/python",
                         project_root=project, reload_manager=bool(os.environ.get("SIENNA_MANAGER_APP_ROOT")))


manager: MobileManager | None = None
app = FastAPI(title="Sienna Mobile Manager")


@app.middleware("http")
async def require_manager_token(request, call_next):
    if request.url.path == "/health":
        supplied = request.headers.get("x-sienna-manager-token", "")
        if manager_authorized(supplied, manager.token):
            return await call_next(request)
        from starlette.responses import JSONResponse
        return JSONResponse({"detail": "Unavailable"}, status_code=404)
    supplied = request.headers.get("x-sienna-manager-token", "")
    if not manager_authorized(supplied, manager.token):
        from starlette.responses import JSONResponse
        return JSONResponse({"detail": "Unavailable"}, status_code=404)
    return await call_next(request)


@app.on_event("startup")
async def recover_if_needed():
    global manager
    manager = _manager_from_environment()
    manager._finish_manager_update()
    job = manager.state.get("job") or {}
    if job.get("status") != "recovery_required":
        manager.resume_main_update()
        return
    if not job.get("previous_commit") or job.get("phase") in {"queued", "preflight", "fetch", "database_backup"}:
        job.update(status="failed", message="管理进程重启，发布中断。", updated_at=_now())
        manager._record_history(job)
        manager._save_state()
        manager.resume_main_update()
        return

    def recover():
        try:
            manager._restore(job["id"], job["previous_commit"], job.get("database_backup"))
            manager._set_phase(job["id"], "restored", "管理进程重启后已恢复之前的版本。")
            job.update(status="failed", phase="restored", updated_at=_now())
        except Exception:
            job.update(status="recovery_required", phase="recovery_required",
                       stages={**job.get("stages", {}), "restoring": "failed"},
                       message="自动恢复未完成，请使用 Termux 应急启动命令检查服务。", updated_at=_now())
        manager._record_history(job)
        manager._save_state()

    job["status"] = "running"
    manager._set_phase(job["id"], "restoring", "正在恢复管理进程重启前的版本。")
    task = manager._schedule_deployment(recover)
    manager.tasks.add(task)
    task.add_done_callback(manager.tasks.discard)
    task.add_done_callback(lambda _: manager.resume_main_update())


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/status")
async def status():
    try:
        return await asyncio.to_thread(manager.status)
    except (OSError, RuntimeError):
        raise HTTPException(503, "无法读取当前应用版本") from None


@app.get("/targets")
async def targets():
    try:
        return await asyncio.to_thread(manager.targets)
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from None


@app.get("/progress")
async def progress():
    return manager.progress()


@app.post("/merge")
async def merge_pull(body: PullVersionRequest):
    try:
        return await asyncio.to_thread(manager.merge_pull, body.number, body.expected)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/workspace/sync")
async def sync_workspace(body: SharedWorkspaceRequest):
    try:
        return manager.enqueue_sync(body.source_path)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/update-main")
async def update_main(body: SharedWorkspaceRequest):
    try:
        return manager.enqueue_main_update(body.source_path)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/update-main/confirm")
async def confirm_main_cleanup(body: WorkspaceCleanupConfirmation):
    try:
        return manager.decide_main_cleanup(body.source_path, body.plan_id, confirm=True)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/update-main/cancel")
async def cancel_main_cleanup(body: CleanupConfirmation):
    try:
        return manager.decide_main_cleanup(None, body.plan_id, confirm=False)
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from None


@app.post("/workspace/cleanup")
async def cleanup_pull(body: CleanupPullRequest):
    try:
        return await asyncio.to_thread(manager.cleanup_pull, body.number, body.expected, body.source_path)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/workspace/cleanup/plan")
async def cleanup_plan(body: SharedWorkspaceRequest):
    try:
        return await asyncio.to_thread(manager.plan_cleanup, body.source_path)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/workspace/cleanup/confirm")
async def cleanup_confirm(body: WorkspaceCleanupConfirmation):
    try:
        return manager.enqueue_cleanup(body.source_path, body.plan_id)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/workspace/cleanup/cancel")
async def cleanup_cancel(body: CleanupConfirmation):
    return manager.cancel_cleanup(body.plan_id)


@app.get("/preview")
async def preview_status():
    return await asyncio.to_thread(manager.preview_status)


@app.get("/preview/progress/{request_id}")
async def preview_progress(request_id: str):
    return manager.preview_progress(request_id)


@app.post("/preview/start")
async def preview_start(request: PreviewStartRequest):
    source = None
    try:
        target = validate_target(request.model_dump(exclude_none=True))
        if target["kind"] == "local":
            source = manager.local_source(request.source_path or "")
        return await asyncio.to_thread(manager.start_preview, target, source, request.request_id)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/preview/stop")
async def preview_stop(body: dict):
    preview_id = body.get("id") if isinstance(body, dict) else None
    try:
        return await asyncio.to_thread(manager.stop_preview, preview_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


@app.post("/deploy")
async def deploy(request: ManagerConfig):
    try:
        if request.kind == "local":
            raise ValueError("本地来源必须由已校验的工作间会话提交")
        return manager.enqueue(request.model_dump(exclude_none=True))
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


@app.post("/deploy/local")
async def deploy_local(body: dict):
    session_id = body.get("session_id") if isinstance(body, dict) else None
    source_path = body.get("source_path") if isinstance(body, dict) else None
    try:
        return manager.enqueue_local(session_id, source_path)
    except (ValueError, RuntimeError, TypeError) as error:
        raise HTTPException(409, str(error)) from None


@app.get("/jobs/{job_id}")
async def job_status(job_id: str):
    try:
        return manager.job(job_id)
    except KeyError:
        raise HTTPException(404, "部署任务不存在") from None


@app.post("/rollback")
async def rollback(request: RollbackRequest):
    try:
        return manager.enqueue_rollback(request.commit)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(409, str(error)) from None


def mobile_manager_router(home_dir=None, workroom=None):
    router = APIRouter(prefix="/relay/mobile-manager")
    token_path = Path(home_dir or os.environ.get("SIENNA_MOBILE_HOME") or Path.home() / ".local/share/sienna-home") / "run" / "manager-token"

    def workspace_busy():
        try:
            state = json.loads((token_path.parent / "deployment-state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        operation = state.get("maintenance") or {}
        return ((state.get("update") or {}).get("status") == "running"
                or (operation.get("workspace") and operation.get("status") == "running"))

    if workroom is not None:
        workroom.workspace_busy = workspace_busy

    async def proxy(method, path, body=None):
        try:
            token = token_path.read_text(encoding="ascii").strip()
        except OSError:
            raise HTTPException(503, "本机版本管理进程尚未启动，请重新启动小家。") from None
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{MANAGER_PORT}{path}", data=payload, method=method,
            headers={"X-Sienna-Manager-Token": token, "Content-Type": "application/json"},
        )
        try:
            def send():
                timeout = {"/targets": 65, "/preview/start": 330, "/merge": _MERGE_REQUEST_TIMEOUT,
                           "/workspace/sync": 300, "/workspace/cleanup": 360, "/workspace/cleanup/plan": 1200}.get(path, 10)
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    return json.load(response)
            return await asyncio.to_thread(send)
        except urllib.error.HTTPError as error:
            try:
                detail = json.loads(error.read()).get("detail", "版本管理请求失败");
            except (ValueError, OSError):
                detail = "版本管理请求失败"
            raise HTTPException(error.code, detail) from None
        except (OSError, urllib.error.URLError) as error:
            if path == "/preview/start" and (
                isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)
            ):
                raise HTTPException(504, "等待预览启动响应超时，请查看最后显示的启动阶段。") from None
            raise HTTPException(503, "本机版本管理进程暂不可用，请重新连接后检查操作状态。") from None

    @router.get("/status")
    async def get_status():
        if os.environ.get("SIENNA_PREVIEW_ACTIVITY_FILE"):
            root = os.environ.get("SIENNA_MANAGER_APP_ROOT")
            try:
                result = await asyncio.to_thread(
                    subprocess.check_output, ["git", "rev-parse", "HEAD"], cwd=root,
                    stderr=subprocess.DEVNULL, text=True, timeout=5,
                )
            except (OSError, subprocess.SubprocessError):
                raise HTTPException(503, "无法读取隔离预览版本。") from None
            return {"version": result.strip(), "branch": "", "history": [], "preview": True}
        return await proxy("GET", "/status")

    @router.get("/targets")
    async def get_targets():
        if os.environ.get("SIENNA_PREVIEW_ACTIVITY_FILE"):
            return {"branches": [], "pull_requests": [], "preview": True}
        return await proxy("GET", "/targets")

    @router.get("/progress")
    async def get_progress():
        require_formal_version()
        return await proxy("GET", "/progress")

    def require_formal_version():
        if os.environ.get("SIENNA_PREVIEW_ACTIVITY_FILE"):
            raise HTTPException(403, "隔离预览不能修改正式仓库")

    async def maintain_workspace(path, body):
        require_formal_version()
        if workroom is None or not workroom.single_project:
            raise HTTPException(409, "尚未配置默认开发项目，请先设置 WORKROOM_PROJECT_ROOT")
        if not workroom.mutation_lock.acquire(blocking=False):
            raise HTTPException(409, "开发工作间正在执行 Git 操作")
        try:
            if workroom.active or workspace_busy():
                raise HTTPException(409, "请先结束正在运行的开发任务或工作区操作")
            return await proxy("POST", path, {**body, "source_path": str(workroom.single_project)})
        finally:
            workroom.mutation_lock.release()

    @router.post("/merge")
    async def post_merge(body: PullVersionRequest):
        require_formal_version()
        return await proxy("POST", "/merge", body.model_dump())

    @router.post("/workspace/sync")
    async def post_workspace_sync():
        return await maintain_workspace("/workspace/sync", {})

    @router.post("/update-main")
    async def post_update_main():
        return await maintain_workspace("/update-main", {})

    @router.post("/update-main/confirm")
    async def post_confirm_main_cleanup(body: CleanupConfirmation):
        return await maintain_workspace("/update-main/confirm", body.model_dump())

    @router.post("/update-main/cancel")
    async def post_cancel_main_cleanup(body: CleanupConfirmation):
        require_formal_version()
        return await proxy("POST", "/update-main/cancel", body.model_dump())

    @router.post("/workspace/cleanup")
    async def post_workspace_cleanup(body: PullVersionRequest):
        return await maintain_workspace("/workspace/cleanup", body.model_dump())

    @router.post("/workspace/cleanup/plan")
    async def post_cleanup_plan():
        return await maintain_workspace("/workspace/cleanup/plan", {})

    @router.post("/workspace/cleanup/confirm")
    async def post_cleanup_confirm(body: CleanupConfirmation):
        return await maintain_workspace("/workspace/cleanup/confirm", body.model_dump())

    @router.post("/workspace/cleanup/cancel")
    async def post_cleanup_cancel(body: CleanupConfirmation):
        require_formal_version()
        return await proxy("POST", "/workspace/cleanup/cancel", body.model_dump())

    @router.get("/preview")
    async def get_preview_status():
        return await proxy("GET", "/preview")

    @router.get("/preview/progress/{request_id}")
    async def get_preview_progress(request_id: str):
        if not _LOCAL_SESSION_ID.fullmatch(request_id):
            raise HTTPException(404, "无效的预览请求")
        return await proxy("GET", f"/preview/progress/{request_id}")

    @router.post("/preview/start")
    async def start_preview(body: PreviewStartRequest):
        target = body.model_dump(exclude_none=True)
        if body.kind == "local":
            if workroom is None or not body.session_id:
                raise HTTPException(422, "本地预览需要工作间会话")
            source = workroom.project(body.session_id)
            target["source_path"] = str(source)
        return await proxy("POST", "/preview/start", target)

    @router.post("/preview/stop")
    async def stop_preview(body: dict):
        preview_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(preview_id, str) or not _LOCAL_SESSION_ID.fullmatch(preview_id):
            raise HTTPException(422, "无效的预览会话")
        return await proxy("POST", "/preview/stop", {"id": preview_id})

    @router.post("/deploy")
    async def post_deploy(body: ManagerConfig):
        if body.kind == "local":
            raise HTTPException(422, "本地部署需要工作间会话")
        return await proxy("POST", "/deploy", body.model_dump(exclude_none=True))

    @router.get("/jobs/{job_id}")
    async def get_job(job_id: str):
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise HTTPException(404, "部署任务不存在")
        return await proxy("GET", f"/jobs/{job_id}")

    @router.post("/rollback")
    async def post_rollback(body: RollbackRequest):
        return await proxy("POST", "/rollback", body.model_dump())

    @router.post("/deploy/local")
    async def post_local_deploy(body: dict):
        if workroom is None:
            raise HTTPException(503, "开发工作间不可用")
        session_id = body.get("session_id") if isinstance(body, dict) else None
        if not isinstance(session_id, str) or not _LOCAL_SESSION_ID.fullmatch(session_id):
            raise HTTPException(422, "无效的工作间会话")
        try:
            source = workroom.project(session_id)
        except HTTPException:
            raise
        return await proxy("POST", "/deploy/local", {"session_id": session_id, "source_path": str(source)})

    @router.get("/health")
    async def manager_health():
        return await proxy("GET", "/health")

    return router
