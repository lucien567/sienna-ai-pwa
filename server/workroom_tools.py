"""Project-scoped filesystem and explicitly approved shell tools for Codex."""

import asyncio
from contextlib import suppress
import os
from pathlib import Path
import re
import signal
import shlex
import stat
import tempfile

_LIMIT = 128 * 1024

# Limit session grants to fixed argv forms. Commands that compare the working
# tree (including git status) may invoke repository-configured clean filters.
_SESSION_GIT_READS = (
    "git diff --cached", "git diff --cached --stat", "git diff --cached --name-only",
    "git log -1 --oneline", "git branch --show-current", "git rev-parse HEAD", "git ls-files",
)
COMMAND_APPROVAL_DESCRIPTION = (
    "Run a shell command in the project with explicit user approval. The user can approve these "
    "Git inspections for the current session: " + ", ".join(_SESSION_GIT_READS) + ". "
    "Separate commands are required for session grants. Other commands require approval each time."
)


def _command_environment(home):
    env = {name: value for name, value in os.environ.items() if name in {"PATH", "LANG", "TZ"}}
    env["HOME"] = str(home)
    gh_config = os.environ.get("GH_CONFIG_DIR", "").strip()
    if gh_config:
        env["GH_CONFIG_DIR"] = gh_config
        env.update(
            GIT_CONFIG_COUNT="2",
            GIT_CONFIG_KEY_0="credential.helper",
            GIT_CONFIG_VALUE_0="",
            GIT_CONFIG_KEY_1="credential.helper",
            GIT_CONFIG_VALUE_1="!gh auth git-credential",
        )
    return env

TOOLS = [
    {
        "name": "workroom_file",
        "description": "Read or write a UTF-8 file relative to the selected project. To list files, use the workroom command tool.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {"enum": ["read", "write"]},
                "path": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["operation", "path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "workroom_command",
        "description": COMMAND_APPROVAL_DESCRIPTION,
        "inputSchema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
            "additionalProperties": False,
        },
    },
]


def _command_words(command):
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        return []
    if any(word and set(word) <= set("();<>|&") for word in words):
        return []
    return words


def session_command(command):
    command = re.sub(r"[ \t]+", " ", command.strip(" \t"))
    if command not in _SESSION_GIT_READS:
        return None
    _, subcommand, *args = command.split()
    if subcommand == "diff":
        args.extend(("--no-ext-diff", "--no-textconv", "--ignore-submodules=all"))
    elif subcommand == "log":
        args.append("--no-show-signature")
    return ("git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", subcommand, *args)


async def stop_process(process, *, graceful=False):
    def signal_group(sig):
        with suppress(ProcessLookupError):
            os.killpg(process.pid, sig)

    # Drain stdout while waiting: asyncio may wait for pipe EOF after the child
    # exits, even when the child has already been killed.
    signal_group(signal.SIGTERM if graceful else signal.SIGKILL)

    async def drain():
        while await process.stdout.read(65536):
            pass

    cleanup = asyncio.gather(drain(), process.wait())
    try:
        if graceful:
            try:
                await asyncio.wait_for(asyncio.shield(cleanup), 2)
                return
            except TimeoutError:
                signal_group(signal.SIGKILL)
        await asyncio.wait_for(asyncio.shield(cleanup), 2)
    except TimeoutError:
        # A detached descendant can keep the pipe open after the group exits.
        process._transport.close()
        await asyncio.wait_for(cleanup, 1)
    finally:
        signal_group(signal.SIGKILL)
        if not cleanup.done():
            cleanup.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup


def test_command_name(command):
    words = _command_words(command)
    if not words:
        return ""
    program = Path(words[0]).name
    args = words[1:]
    if program == "pytest" or (program == "uv" and args[:2] == ["run", "pytest"]):
        return "pytest"
    if program in {"python", "python3"} and args[:1] == ["-m"] and args[1:2] in (["unittest"], ["pytest"]):
        return args[1]
    if program == "node" and args[:1] == ["--test"]:
        return "node --test"
    if program in {"npm", "pnpm", "yarn", "cargo", "go"} and (
        args[:1] == ["test"] or args[:2] == ["run", "test"]
    ):
        return f"{program} test"
    return ""


def command_purpose(command):
    test = test_command_name(command)
    if test:
        return f"在当前项目中运行 {test}，检查代码是否通过测试。"
    words = _command_words(command)
    if session_command(command) or words[:2] in (["git", "status"], ["git", "diff"], ["git", "log"]):
        return "查看当前项目的 Git 状态、改动或提交记录。"
    return "在当前项目中执行代理请求的终端命令，可能读取或修改文件。请查看原始命令。"


def file_tool(project: Path, args: dict) -> tuple[bool, str]:
    from server.workroom import _private_name

    name = args.get("path")
    if not isinstance(name, str) or "\\" in name or "\0" in name:
        return False, "Invalid project file path."
    parts = name.split("/")
    if any(not part or _private_name(part) for part in parts):
        return False, "This path is outside the workroom file policy."
    operation = args.get("operation")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = file = None
    temp_name = ""
    try:
        directory = os.open(project, flags)
        for part in parts[:-1]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        try:
            file = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            if operation != "write":
                return False, "Project file not found."
        if file is not None:
            info = os.fstat(file)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return False, "Only regular project files are allowed."
        if operation == "read":
            with os.fdopen(os.dup(file), "rb") as handle:
                raw = handle.read(_LIMIT + 1)
            if len(raw) > _LIMIT or b"\0" in raw:
                return False, "File exceeds the text preview limit."
            return True, raw.decode("utf-8")
        if operation != "write" or not isinstance(args.get("text"), str):
            return False, "Write requires UTF-8 text."
        raw = args["text"].encode("utf-8")
        if len(raw) > _LIMIT:
            return False, "File exceeds the write limit."
        # The temporary name is created and replaced relative to the open directory.
        temp_name = f".sienna-write-{os.urandom(12).hex()}"
        mode = (stat.S_IMODE(info.st_mode) & 0o777) if file is not None else 0o600
        output = os.open(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode, dir_fd=directory)
        with os.fdopen(output, "wb") as handle:
            handle.write(raw)
        os.replace(temp_name, parts[-1], src_dir_fd=directory, dst_dir_fd=directory)
        return True, f"Wrote {name}."
    except (OSError, UnicodeError):
        return False, "Could not access this project file."
    finally:
        if file is not None:
            os.close(file)
        if directory is not None:
            if temp_name:
                with suppress(OSError):
                    os.unlink(temp_name, dir_fd=directory)
            os.close(directory)


async def command_tool(project: Path, args: dict, approve, stop) -> tuple[bool, str]:
    command = args.get("command")
    if not isinstance(command, str) or not 0 < len(command) <= 2000 or not approve:
        return False, "A valid command and explicit user approval are required."
    if not await approve(command) or stop.is_set():
        return False, "The user did not approve this command."
    with tempfile.TemporaryDirectory(prefix="sienna-command-") as home:
        env = _command_environment(home)
        process = await asyncio.create_subprocess_exec(
            *(session_command(command) or ("/bin/sh", "-c", command)),
            cwd=project, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True,
        )

        async def result():
            output = await process.stdout.readexactly(16001)
            return output[:16000], None

        async def capture():
            try:
                return await result()
            except asyncio.IncompleteReadError as error:
                return error.partial, await process.wait()

        run = asyncio.create_task(capture())
        cancelled = asyncio.create_task(stop.wait())
        try:
            done, _ = await asyncio.wait({run, cancelled}, timeout=90, return_when=asyncio.FIRST_COMPLETED)
            if cancelled in done:
                return False, "Command stopped."
            if run not in done:
                return False, "Command timed out."
            output, status = run.result()
            text = output.decode("utf-8", errors="replace")
            if status is None:
                return False, f"{text}\nOutput limit reached; the command was stopped."
            return status == 0, f"Exit {status}\n{text}"
        finally:
            for task in (run, cancelled):
                task.cancel()
            await asyncio.gather(run, cancelled, return_exceptions=True)
            await stop_process(process)
