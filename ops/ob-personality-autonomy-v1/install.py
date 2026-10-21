"""Add a read-only machine inspection contract to OB 3.6.14 native I.

This overlay starts from the already deployed native-lifecycle overlay and never
touches bucket data. Candidate creation and promotion remain OB's native paths.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ob-reliable-retrieval-v1"))
from atomic_install import TransactionError, apply_transaction, recover_pending  # noqa: E402


BASELINE = {
    "server.py": "aedabd16c5355aa2e7d4cf971d14b89fef48986e4958c03a6ea9399aa13ed108",
    "tools/i/core.py": "872bf6dfd0af2e051b6c1a1d217d2131d780e39cc2329c53bf579b8c70b3800c",
}
INSTALLED = {
    "server.py": "95fe32e6b234d0dc5fdc5a2c7f0b6143da667e5e37f62588afbe29490181f16d",
    "tools/i/core.py": "f5552cfe94dbfe257e795bc2e9c4eaa9c322507486d58deef1e6cc1f77fbec4d",
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError(f"OB 3.6.14 autonomy patch anchor count={source.count(old)}: {old[:75]!r}")
    return source.replace(old, new)


def patched(name: str, original: bytes) -> bytes:
    if digest(original) != BASELINE[name]:
        raise ValueError(f"Unrecognized OB native-lifecycle baseline: {name}")
    newline = "\r\n" if b"\r\n" in original else "\n"
    text = original.decode("utf-8").replace("\r\n", "\n")
    if name == "server.py":
        text = replace_once(
            text,
            '    supersedes: Optional[str] = "",\n) -> str:',
            '    supersedes: Optional[str] = "",\n    inspect: Optional[str] = "",\n) -> str:',
        )
        text = replace_once(
            text,
            '    return await _with_notice(\n        _t_i.dispatch(\n'
            '            content=content, aspect=aspect, read=read, limit=limit,\n'
            '            promote=promote, supersedes=supersedes,\n'
            '        ),',
            '    if inspect:\n'
            '        return await _t_i.dispatch(\n'
            '            content=content, aspect=aspect, read=read, limit=limit,\n'
            '            promote=promote, supersedes=supersedes, inspect=inspect,\n'
            '        )\n'
            '    return await _with_notice(\n        _t_i.dispatch(\n'
            '            content=content, aspect=aspect, read=read, limit=limit,\n'
            '            promote=promote, supersedes=supersedes, inspect=inspect,\n'
            '        ),',
        )
        text = replace_once(
            text,
            '            "limit": limit, "promote": promote, "supersedes": supersedes,\n',
            '            "limit": limit, "promote": promote, "supersedes": supersedes,\n'
            '            "inspect": inspect,\n',
        )
    else:
        text = replace_once(text, "from datetime import datetime\n", "from datetime import datetime\nimport json\n")
        text = replace_once(
            text,
            '    supersedes: Optional[str] = "",\n) -> str:',
            '    supersedes: Optional[str] = "",\n    inspect: Optional[str] = "",\n) -> str:',
        )
        text = replace_once(
            text,
            '    supersedes = "" if supersedes is None else str(supersedes).strip()\n',
            '    supersedes = "" if supersedes is None else str(supersedes).strip()\n'
            '    inspect = "" if inspect is None else str(inspect).strip()\n',
        )
        text = replace_once(
            text,
            '        aspect=aspect, promote=promote, supersedes=supersedes\n',
            '        aspect=aspect, promote=promote, supersedes=supersedes, inspect=inspect\n',
        )
        text = replace_once(
            text,
            '    await rt.decay_engine.ensure_started()\n\n    if promote:',
            '    await rt.decay_engine.ensure_started()\n\n'
            '    if inspect:\n'
            '        if content.strip() or promote or supersedes or read:\n'
            '            raise ToolInputError("inspect cannot be combined with I read or write arguments")\n'
            '        return await _inspect_candidate(inspect)\n\n'
            '    if promote:',
        )
        helper = '''async def _inspect_candidate(bucket_id: str) -> str:
    try:
        bucket = await rt.bucket_mgr.get(bucket_id)
    except Exception as e:
        raise ToolInputError(f"读取失败: {safe_error_detail(e)}")
    if not bucket:
        raise ToolInputError(f"找不到候选 {bucket_id}。")
    meta = bucket.get("metadata") or {}
    stage = str(meta.get("i_stage") or "")
    if stage not in {"candidate", "promoted"} or I_CANDIDATE_TAG not in (meta.get("tags") or []):
        raise ToolInputError(f"{bucket_id} 不是 I 候选。")
    dates = dream_dates(meta)
    return json.dumps({
        "schema": 1,
        "tool": "I",
        "operation": "inspect_candidate",
        "bucket_id": bucket_id,
        "stage": stage,
        "aspect": _aspect_of(meta),
        "dream_dates": dates,
        "promotion_threshold": I_PROMOTE_THRESHOLD,
        "promotion_ready": stage == "candidate" and len(dates) >= I_PROMOTE_THRESHOLD,
        "promoted_to": str(meta.get("i_promoted_to") or ""),
        "supersedes": str(meta.get("i_supersedes") or ""),
    }, ensure_ascii=False)


'''
        text = replace_once(text, "async def _read_i(limit: int) -> str:\n", helper + "async def _read_i(limit: int) -> str:\n")
    return text.replace("\n", newline).encode("utf-8")


def main(root: Path, rollback_root: Path | None = None) -> None:
    root = root.resolve()
    if (root.parent / "VERSION").read_text(encoding="utf-8").strip() != "3.6.14":
        raise SystemExit("Unsupported OB version")
    recover_pending(root)
    hashes = {name: digest((root / name).read_bytes()) for name in BASELINE}
    if hashes == BASELINE:
        state = "baseline"
    elif hashes == INSTALLED:
        state = "installed"
    else:
        raise SystemExit("Mixed or unrecognized OB personality autonomy state; refusing to overwrite")
    if rollback_root is None:
        if state == "installed":
            print("OB personality autonomy already installed")
            return
        changes = [(root / name, patched(name, (root / name).read_bytes())) for name in BASELINE]
        desired = INSTALLED
    else:
        if state == "baseline":
            print("OB personality autonomy already rolled back")
            return
        rollback_root = rollback_root.resolve()
        originals = {name: (rollback_root / name).read_bytes() for name in BASELINE}
        if {name: digest(value) for name, value in originals.items()} != BASELINE:
            raise SystemExit("Rollback source is not the verified native-lifecycle baseline")
        changes = [(root / name, originals[name]) for name in BASELINE]
        desired = BASELINE
    if {str(path.relative_to(root)).replace("\\", "/"): digest(value)
        for path, value in changes} != desired:
        raise SystemExit("Prepared OB personality autonomy hashes mismatch")
    apply_transaction(root, "OB personality autonomy rollback" if rollback_root else
                      "OB personality autonomy install", changes)
    if {name: digest((root / name).read_bytes()) for name in BASELINE} != desired:
        raise TransactionError("OB personality autonomy final hashes mismatch")
    print("OB personality autonomy " + ("rolled back" if rollback_root else "installed"))


if __name__ == "__main__":
    if not (len(sys.argv) == 2 or (len(sys.argv) == 4 and sys.argv[2] == "--rollback-from")):
        raise SystemExit("usage: install.py <ob-runtime-src> [--rollback-from <verified-native-src>]")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[3]) if len(sys.argv) == 4 else None)
    except (TransactionError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
