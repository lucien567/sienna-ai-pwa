"""Install or roll back the narrow reliable-retrieval overlay on OB 3.6.14."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys

from atomic_install import TransactionError, apply_transaction, recover_pending


BASELINE = {
    "server.py": "c1c161dee6270782bde97b5fc27a3942b2a817261229543b0be83da58918a3f2",
    "tools/breath/evidence.py": "bd2a6fcd3fd89dc331d84f4e6982b5a666527fdc49d030a017877fd9800056c6",
    "tools/breath/search.py": "f1b0b2f5f746ddcc493ff21bd920e3cc1ddde03ada93ac5f1085734570f80ed5",
    "tools/breath/__init__.py": "4f22c2285bfbbc0ed19c08762eed5d9b3ebb6951634429131d42c65948dab955",
    "tools/diary.py": "1dacceb4c767a587b91b8f330bb33d8b354f41b45730a0f6f78efcf7c514ebaa",
}
RELATION_DIARY_SHA256 = "6ece1f7788b67dd794c9b0ad6b8419d7cc2c8d0effaf64bfa004893acbf52607"
RELIABLE_V1_SHA256 = "68fa1915b5407030af1d9efa0159b6ba5ffd8e894ba92799329255366a425233"
ANCHOR = "@mcp.tool()\nasync def breath_advanced("
STRICT_ANCHOR = '    "breath_search",\n    "breath_advanced",'
STRICT_PATCHED = '    "breath_search",\n    "breath_reliable",\n    "breath_advanced",'
REGISTRATION = '''@mcp.tool()
async def breath_reliable(query: str, max_results: Optional[int] = 5) -> str:
    """Return schema-1 JSON for automatic evidence-gated recall.
    Admission proves query relevance only, never historical truth.
    No random drift, importance-only, recency-only or emotion-only admission.
    """
    from tools.breath.reliable import dispatch
    # Machine callers require pure JSON. The general wrapper may prepend a
    # deletion notice or append a warning, which would invalidate the contract.
    return await dispatch(query=query, max_results=max_results)


'''


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_version(root: Path) -> None:
    version = (root.parent / "VERSION").read_text(encoding="utf-8").strip()
    if version != "3.6.14":
        raise SystemExit(f"Unsupported OB version {version!r}; expected 3.6.14")


def runtime_text(value: str, source: str) -> str:
    return value.replace("\n", "\r\n") if "\r\n" in source else value


def verify_dependencies(root: Path) -> None:
    for name, expected in BASELINE.items():
        if name == "server.py":
            continue
        allowed = {expected, RELATION_DIARY_SHA256} if name == "tools/diary.py" else {expected}
        if digest(root / name) not in allowed:
            raise SystemExit(f"Unrecognized OB baseline: {name}; do not overwrite")


def patched_server(value: bytes) -> bytes:
    server = value.decode("utf-8")
    anchor = runtime_text(ANCHOR, server)
    registration = runtime_text(REGISTRATION, server)
    strict_anchor = runtime_text(STRICT_ANCHOR, server)
    strict_patched = runtime_text(STRICT_PATCHED, server)
    if (
        server.count(anchor) != 1
        or server.count(strict_anchor) != 1
        or strict_patched in server
        or "async def breath_reliable(" in server
    ):
        raise SystemExit("OB server registration anchor is not safe to patch")
    patched = server.replace(anchor, registration + anchor)
    patched = patched.replace(strict_anchor, strict_patched)
    return patched.encode("utf-8")


def restored_server(value: bytes) -> bytes:
    server = value.decode("utf-8")
    registration = runtime_text(REGISTRATION, server)
    strict_anchor = runtime_text(STRICT_ANCHOR, server)
    strict_patched = runtime_text(STRICT_PATCHED, server)
    if (
        server.count(registration) != 1
        or server.count(strict_patched) != 1
        or strict_anchor in server
    ):
        raise SystemExit("Reliable retrieval overlay is incomplete; refusing rollback")
    restored = server.replace(registration, "")
    restored = restored.replace(strict_patched, strict_anchor)
    restored_bytes = restored.encode("utf-8")
    if hashlib.sha256(restored_bytes).hexdigest() != BASELINE["server.py"]:
        raise SystemExit("Rollback would not restore the verified server.py baseline")
    return restored_bytes


def current_state(root: Path) -> tuple[str, bytes]:
    server_path = root / "server.py"
    target = root / "tools/breath/reliable.py"
    server = server_path.read_bytes()
    package_module = Path(__file__).with_name("reliable.py")
    if digest(server_path) == BASELINE["server.py"] and not target.exists():
        return "baseline", patched_server(server)
    if not target.is_file() or digest(target) not in {digest(package_module), RELIABLE_V1_SHA256}:
        raise SystemExit("OB reliable retrieval state is incomplete or unrecognized")
    restored = restored_server(server)
    if hashlib.sha256(restored).hexdigest() != BASELINE["server.py"]:
        raise SystemExit("OB reliable retrieval state is incomplete or unrecognized")
    return ("installed" if digest(target) == digest(package_module) else "upgrade"), restored


def install(root: Path) -> None:
    verify_version(root)
    recovered = recover_pending(root)
    verify_dependencies(root)
    state, desired_server = current_state(root)
    if state == "installed":
        if recovered != "none":
            print(f"Recovered prior OB transaction: {recovered}")
        print("OB reliable retrieval v1 overlay already installed")
        return
    if state == "upgrade":
        changes = [(root / "tools/breath/reliable.py", Path(__file__).with_name("reliable.py").read_bytes())]
    else:
        changes = [
            (root / "server.py", desired_server),
            (root / "tools/breath/reliable.py", Path(__file__).with_name("reliable.py").read_bytes()),
        ]
    apply_transaction(
        root,
        "OB reliable retrieval install",
        changes,
    )
    if current_state(root)[0] != "installed":
        raise TransactionError("OB install committed but final state is invalid")
    if recovered != "none":
        print(f"Recovered prior OB transaction: {recovered}")
    print("OB reliable retrieval v1 overlay installed")


def rollback(root: Path) -> None:
    verify_version(root)
    recovered = recover_pending(root)
    verify_dependencies(root)
    state, desired_server = current_state(root)
    if state == "baseline":
        if recovered != "none":
            print(f"Recovered prior OB transaction: {recovered}")
        print("OB reliable retrieval v1 overlay already rolled back")
        return
    apply_transaction(
        root,
        "OB reliable retrieval rollback",
        [
            (root / "server.py", desired_server),
            (root / "tools/breath/reliable.py", None),
        ],
    )
    if current_state(root)[0] != "baseline":
        raise TransactionError("OB rollback committed but final state is invalid")
    if recovered != "none":
        print(f"Recovered prior OB transaction: {recovered}")
    print("OB reliable retrieval v1 overlay rolled back")


def restore_previous(root: Path, backup: Path) -> None:
    """Restore the exact pre-upgrade module while keeping the live tool registration."""
    verify_version(root)
    recover_pending(root)
    verify_dependencies(root)
    if not backup.is_file() or digest(backup) != RELIABLE_V1_SHA256:
        raise SystemExit("Previous reliable.py backup hash is invalid; refusing restore")
    state, _ = current_state(root)
    if state == "upgrade":
        print("OB previous reliable retrieval overlay already restored")
        return
    if state != "installed":
        raise SystemExit("OB reliable retrieval state is not an installed upgrade")
    apply_transaction(
        root, "OB reliable retrieval restore previous",
        [(root / "tools/breath/reliable.py", backup.read_bytes())],
    )
    if current_state(root)[0] != "upgrade":
        raise TransactionError("OB previous overlay restore committed but final state is invalid")
    print("OB previous reliable retrieval overlay restored")


if __name__ == "__main__":
    if not (
        len(sys.argv) == 2
        or (len(sys.argv) == 3 and sys.argv[2] == "--rollback")
        or (len(sys.argv) == 4 and sys.argv[2] == "--restore-v1")
    ):
        raise SystemExit("usage: install.py <ob-runtime-src> [--rollback | --restore-v1 <backup-reliable.py>]")
    source_root = Path(sys.argv[1]).resolve()
    try:
        if len(sys.argv) == 4:
            restore_previous(source_root, Path(sys.argv[3]).resolve())
        elif len(sys.argv) == 3:
            rollback(source_root)
        else:
            install(source_root)
    except TransactionError as exc:
        raise SystemExit(str(exc)) from None
