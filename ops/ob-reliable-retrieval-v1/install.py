"""Install or roll back the narrow reliable-retrieval overlay on OB 3.6.14."""

from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import sys


BASELINE = {
    "server.py": "c1c161dee6270782bde97b5fc27a3942b2a817261229543b0be83da58918a3f2",
    "tools/breath/evidence.py": "bd2a6fcd3fd89dc331d84f4e6982b5a666527fdc49d030a017877fd9800056c6",
    "tools/breath/search.py": "f1b0b2f5f746ddcc493ff21bd920e3cc1ddde03ada93ac5f1085734570f80ed5",
    "tools/breath/__init__.py": "4f22c2285bfbbc0ed19c08762eed5d9b3ebb6951634429131d42c65948dab955",
    "tools/diary.py": "1dacceb4c767a587b91b8f330bb33d8b354f41b45730a0f6f78efcf7c514ebaa",
}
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


def install(root: Path) -> None:
    verify_version(root)
    for name, expected in BASELINE.items():
        if digest(root / name) != expected:
            raise SystemExit(f"Unrecognized OB baseline: {name}; do not overwrite")
    server_path = root / "server.py"
    server = server_path.read_bytes().decode("utf-8")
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
    target = root / "tools/breath/reliable.py"
    if target.exists():
        raise SystemExit("Reliable retrieval module already exists; refusing to overwrite")
    patched = server.replace(anchor, registration + anchor)
    patched = patched.replace(strict_anchor, strict_patched)
    server_path.write_bytes(patched.encode("utf-8"))
    shutil.copyfile(Path(__file__).with_name("reliable.py"), target)
    print("OB reliable retrieval v1 overlay installed")


def rollback(root: Path) -> None:
    verify_version(root)
    server_path = root / "server.py"
    server = server_path.read_bytes().decode("utf-8")
    registration = runtime_text(REGISTRATION, server)
    strict_anchor = runtime_text(STRICT_ANCHOR, server)
    strict_patched = runtime_text(STRICT_PATCHED, server)
    target = root / "tools/breath/reliable.py"
    if (
        server.count(registration) != 1
        or server.count(strict_patched) != 1
        or strict_anchor in server
        or not target.is_file()
    ):
        raise SystemExit("Reliable retrieval overlay is incomplete; refusing rollback")
    if digest(target) != digest(Path(__file__).with_name("reliable.py")):
        raise SystemExit("Installed reliable.py differs from this package; refusing rollback")
    restored = server.replace(registration, "")
    restored = restored.replace(strict_patched, strict_anchor)
    restored_bytes = restored.encode("utf-8")
    if hashlib.sha256(restored_bytes).hexdigest() != BASELINE["server.py"]:
        raise SystemExit("Rollback would not restore the verified server.py baseline")
    server_path.write_bytes(restored_bytes)
    target.unlink()
    print("OB reliable retrieval v1 overlay rolled back")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != "--rollback"):
        raise SystemExit("usage: install.py <ob-runtime-src> [--rollback]")
    source_root = Path(sys.argv[1]).resolve()
    rollback(source_root) if len(sys.argv) == 3 else install(source_root)
