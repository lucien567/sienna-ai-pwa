import json
import os
import re
import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from server.workroom import PRIVATE_FILE, PRIVATE_NAMES


_GITHUB_ORIGIN = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)"
)
_PROTECTED_BRANCHES = {"main", "master"}


class CommitRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4096)
    paths: list[str] = Field(min_length=1, max_length=256)


class PullRequest(BaseModel):
    title: str = Field(min_length=1, max_length=256)
    body: str = Field(default="", max_length=65536)
    base: str = Field(default="main", min_length=1, max_length=255)


def _run(project, args, *, allow_failure=False, timeout=15):
    env = {key: value for key, value in os.environ.items()
           if key in {"PATH", "LANG", "TZ", "HOME", "USERPROFILE", "SystemRoot", "PATHEXT"}}
    gh_config = os.environ.get("GH_CONFIG_DIR", "").strip()
    if gh_config:
        env["GH_CONFIG_DIR"] = gh_config
    env.update(GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")
    try:
        result = subprocess.run(
            args, cwd=project, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=timeout, check=False,
        )
    except FileNotFoundError:
        raise HTTPException(503, f"{args[0]} is unavailable") from None
    except subprocess.TimeoutExpired:
        raise HTTPException(504, f"{args[0]} operation timed out") from None
    except (OSError, ValueError):
        raise HTTPException(409, f"{args[0]} operation failed") from None
    if result.returncode and not allow_failure:
        raise HTTPException(409, f"{args[0]} operation failed")
    return result


def _git(project, *args, literal=True, **options):
    return _run(project, [
        "git", *(("--literal-pathspecs",) if literal else ()),
        "-c", "core.hooksPath=" + os.devnull,
        "-c", "core.fsmonitor=false", *args,
    ], **options)


def _github_auth_error():
    return HTTPException(
        503,
        "Termux GitHub 尚未授权。请在 Termux 执行 gh auth login --hostname github.com --web，完成浏览器授权后重启小家。",
    )


def _require_github_auth(project):
    try:
        result = _run(project, ["gh", "auth", "status", "--hostname", "github.com"], allow_failure=True)
    except HTTPException as error:
        if error.status_code == 503:
            raise HTTPException(503, "找不到 GitHub CLI。请在 Termux 安装 gh 并重启小家。") from None
        raise
    if result.returncode:
        raise _github_auth_error()


def _push_args(remote, refspec):
    return [
        "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
        "-c", "remote.origin.mirror=false", "-c", "protocol.allow=never",
        "-c", "protocol.https.allow=always", "-c", "protocol.ssh.allow=always",
        "push", "--no-verify", "--no-follow-tags", "--recurse-submodules=no", remote, refspec,
    ]


def _private_path(path):
    for part in path.lower().split("/"):
        if (
            part in {
                "", ".", "..", ".git", ".agents", ".aws", ".codex", ".ssh",
                ".obsidian", "user_uploads",
                "provider-settings", "provider_settings",
            }
            or part.endswith(".git") or part in PRIVATE_NAMES
            or PRIVATE_FILE.search(part)
            or part == ".env" or part.startswith(".env.")
            or part.startswith(("provider-settings.", "provider_settings."))
        ):
            return True
    return False


def _changes(project, is_private):
    raw = _git(project, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames").stdout
    changes = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        try:
            path = entry[3:].decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not _private_path(path) and not is_private(project / path):
            changes.append({"status": entry[:2].decode("ascii"), "path": path})
    return changes


def _branch(project, *, writable=False):
    ref = _git(project, "symbolic-ref", "--quiet", "HEAD", allow_failure=True)
    try:
        name = ref.stdout.decode("utf-8").removesuffix("\n")
    except UnicodeDecodeError:
        name = ""
    prefix = "refs/heads/"
    branch = name.removeprefix(prefix) if not ref.returncode and name.startswith(prefix) else None
    if writable and (not branch or branch.lower() in _PROTECTED_BRANCHES):
        raise HTTPException(409, "Switch to a task branch for this operation")
    return branch


def _github_origin(project, *, push=False):
    args = ["remote", "get-url"]
    if push:
        args.extend(("--push", "--all"))
    result = _git(project, *args, "origin", allow_failure=True)
    match = _GITHUB_ORIGIN.fullmatch(result.stdout.decode("utf-8", errors="replace").removesuffix("\n"))
    if result.returncode or not match:
        return None
    owner, repo = match[1].split("/")
    repo = repo.removesuffix(".git")
    return f"{owner}/{repo}" if repo not in {"", ".", ".."} else None


def workroom_git_router(workroom):
    router = APIRouter(prefix="/relay/workroom")
    mutation_lock = workroom.mutation_lock

    def repository(session_id):
        project = workroom.project(session_id)
        result = _git(project, "rev-parse", "--show-toplevel", allow_failure=True)
        root = os.fsdecode(result.stdout.removesuffix(b"\n"))
        if result.returncode or not root or Path(root).resolve() != project.resolve():
            raise HTTPException(404, "This project is not a Git repository root")
        return project

    def github_repository(project):
        repo = _github_origin(project)
        if not repo:
            raise HTTPException(409, "A GitHub origin is required")
        return f"github.com/{repo}"

    def is_private(path):
        return path.is_symlink() or workroom.is_private(path)

    @router.get("/sessions/{session_id}/git")
    def status(session_id: str):
        project = repository(session_id)
        return {
            "branch": _branch(project),
            "changes": _changes(project, is_private),
            "github": _github_origin(project) is not None,
        }

    @router.post("/sessions/{session_id}/git/commit")
    def commit(session_id: str, request: CommitRequest):
        with mutation_lock:
            if workroom.workspace_busy():
                raise HTTPException(409, "开发工作间正在执行版本管理操作")
            project = repository(session_id)
            _branch(project, writable=True)
            if not request.message.strip() or "\0" in request.message:
                raise HTTPException(422, "Enter a commit message")
            if _git(project, "diff", "--cached", "--name-only", "-z").stdout:
                raise HTTPException(409, "Resolve the existing staged changes before committing")
            changes = {entry["path"] for entry in _changes(project, is_private)}
            paths = list(dict.fromkeys(request.paths))
            for path in paths:
                if path not in changes or (project / path).is_dir() or is_private(project / path):
                    raise HTTPException(422, "Select only available changed files")
                ignored = _git(project, "check-ignore", "--no-index", "--quiet", "--", f"./{path}",
                               literal=False, allow_failure=True)
                if ignored.returncode != 1:
                    raise HTTPException(422, "Select only non-ignored files")
            _git(project, "add", "--", *paths)
            staged = _git(project, "diff", "--cached", "--name-only", "-z", "--no-renames").stdout
            staged_paths = {os.fsdecode(path) for path in staged.split(b"\0") if path}
            if staged_paths != set(paths):
                raise HTTPException(409, "The staged files changed while preparing the commit")
            result = _git(project, "commit", "--only", "--no-gpg-sign", "-m", request.message,
                          "--", *paths, allow_failure=True)
            if result.returncode:
                _git(project, "reset", "--quiet", "--", *paths)
                raise HTTPException(409, "git commit failed")
            revision = _git(project, "rev-parse", "HEAD").stdout.decode("ascii").strip()
            return {"ok": True, "commit": revision}

    @router.post("/sessions/{session_id}/git/push")
    def push(session_id: str):
        with mutation_lock:
            if workroom.workspace_busy():
                raise HTTPException(409, "开发工作间正在执行版本管理操作")
            project = repository(session_id)
            branch = _branch(project, writable=True)
            origin = _github_origin(project)
            if not origin or origin != _github_origin(project, push=True):
                raise HTTPException(409, "A matching GitHub push origin is required")
            revision = _git(project, "rev-parse", f"refs/heads/{branch}").stdout.decode("ascii").strip()
            outgoing = _git(project, "log", "--format=", "--name-only", "-z",
                            "--no-renames", "--diff-filter=ACMT", "-m",
                            revision, "--not", "--remotes=origin").stdout
            for entry in set(outgoing.split(b"\0")) - {b""}:
                path = os.fsdecode(entry)
                if _private_path(path) or workroom.is_private(project / path):
                    raise HTTPException(409, "Outgoing commits include a private file")
            _require_github_auth(project)
            _git(project, *_push_args("origin", f"{revision}:refs/heads/{branch}"), timeout=60)
            return {"ok": True, "branch": branch}

    @router.get("/sessions/{session_id}/git/pulls")
    def pulls(session_id: str):
        project = repository(session_id)
        repo = github_repository(project)
        _require_github_auth(project)
        result = _run(project, [
            "gh", "pr", "list", "--repo", repo, "--state", "all",
            "--json", "number,title,state,url",
        ], timeout=30)
        try:
            return {"pulls": json.loads(result.stdout)}
        except (ValueError, UnicodeError):
            raise HTTPException(502, "GitHub returned an invalid response") from None

    @router.post("/sessions/{session_id}/git/pulls")
    def create_pull(session_id: str, request: PullRequest):
        with mutation_lock:
            if workroom.workspace_busy():
                raise HTTPException(409, "开发工作间正在执行版本管理操作")
            project = repository(session_id)
            branch = _branch(project, writable=True)
            repo = github_repository(project)
            _require_github_auth(project)
            base = request.base
            valid_base = _git(project, "check-ref-format", f"refs/heads/{base}", allow_failure=True)
            if base == branch or base.startswith("-") or valid_base.returncode or not request.title.strip():
                raise HTTPException(422, "Enter a title and a valid base branch")
            result = _run(project, [
                "gh", "pr", "create", "--repo", repo, "--draft", f"--head={branch}",
                f"--base={base}", f"--title={request.title}", f"--body={request.body}",
            ], timeout=60)
            url = result.stdout.decode("utf-8", errors="replace").strip()
            if not re.fullmatch(rf"https://{re.escape(repo)}/pull/[0-9]+", url, re.IGNORECASE):
                raise HTTPException(502, "GitHub did not return a pull request URL")
            return {"ok": True, "url": url}

    return router
