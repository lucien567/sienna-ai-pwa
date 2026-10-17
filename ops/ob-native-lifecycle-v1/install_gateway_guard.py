"""Keep OB I writes behind narrow, hidden PWA backend operations."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ob-reliable-retrieval-v1"))
from atomic_install import TransactionError, apply_transaction, recover_pending  # noqa: E402


BASELINE = "cf7f9545fdcc4046a38eef1b19e71ad86bc16f7405fe3f8aebc1cfad4ad22070"
INSTALLED = "75ec4fd51eef4ecc8dbe452acb72d35095c5e641d305d95a4f7c8502258f9a2a"
ANCHOR = "  if (OB_PROXY_SET.has(name)) {"
CONTROLLED = r"""  if (name === 'sienna_i_candidate') {
    if (!handlers.callOb) throw new Error('OB 记忆后端未接入');
    const keys = Object.keys(args ?? {}).sort().join(',');
    const content = String(args?.content ?? '').trim();
    const aspect = String(args?.aspect ?? '').trim();
    const reviewId = String(args?.review_id ?? '').trim();
    if (keys !== 'aspect,content,review_id' || content.length < 5 || content.length > 2000
        || !['nature', 'values', 'patterns', 'limits', 'becoming', 'uncertainty', 'stance'].includes(aspect)
        || !/^[0-9a-f]{20}$/.test(reviewId)) throw new Error('invalid controlled I candidate');
    const raw = await handlers.callOb('I', { content, aspect });
    const payload = raw?.result ?? raw;
    if (payload && Array.isArray(payload.content)) return payload;
    return toolText(typeof payload === 'string' ? payload : JSON.stringify(payload ?? {}));
  }
  if (name === 'sienna_i_inspect') {
    if (!handlers.callOb) throw new Error('OB 记忆后端未接入');
    const keys = Object.keys(args ?? {}).sort().join(',');
    const bucketId = String(args?.bucket_id ?? '').trim();
    if (keys !== 'bucket_id' || !/^(?:[0-9a-f]{12}|[0-9a-f]{32})$/.test(bucketId)) throw new Error('invalid I candidate inspection');
    const raw = await handlers.callOb('I', { inspect: bucketId });
    const payload = raw?.result ?? raw;
    if (payload && Array.isArray(payload.content)) return payload;
    return toolText(typeof payload === 'string' ? payload : JSON.stringify(payload ?? {}));
  }
  if (name === 'sienna_i_promote') {
    if (!handlers.callOb) throw new Error('OB 记忆后端未接入');
    const keys = Object.keys(args ?? {}).sort().join(',');
    const promote = String(args?.promote ?? '').trim();
    const content = String(args?.content ?? '').trim();
    const supersedes = String(args?.supersedes ?? '').trim();
    const reviewId = String(args?.review_id ?? '').trim();
    if (keys !== 'content,promote,review_id,supersedes' || !/^(?:[0-9a-f]{12}|[0-9a-f]{32})$/.test(promote)
        || content.length < 5 || content.length > 2000 || !/^[0-9a-f]{20}$/.test(reviewId)
        || (supersedes && !/^(?:[0-9a-f]{12}|[0-9a-f]{32})$/.test(supersedes))) throw new Error('invalid controlled I promotion');
    const raw = await handlers.callOb('I', { promote, content, supersedes });
    const payload = raw?.result ?? raw;
    if (payload && Array.isArray(payload.content)) return payload;
    return toolText(typeof payload === 'string' ? payload : JSON.stringify(payload ?? {}));
  }
""" + ANCHOR


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def patch(original: bytes) -> bytes:
    if digest(original) != BASELINE:
        raise ValueError("Xinchao gateway baseline is not the deployed 3.3.9 I guard")
    source = original.decode("utf-8")
    newline = "\r\n" if "\r\n" in source else "\n"
    anchor = ANCHOR.replace("\n", newline)
    if source.count(anchor) != 1:
        raise ValueError("Xinchao controlled I anchor is missing or ambiguous")
    return source.replace(anchor, CONTROLLED.replace("\n", newline)).encode("utf-8")


def main(root: Path, rollback_file: Path | None = None) -> None:
    root = root.resolve()
    if '"version": "3.3.9"' not in (root / "package.json").read_text(encoding="utf-8"):
        raise SystemExit("Unsupported Xinchao version")
    recover_pending(root)
    target = root / "src" / "mcp-protocol.js"
    current = target.read_bytes()
    if rollback_file:
        if digest(current) == BASELINE:
            print("Xinchao controlled I gateway already rolled back")
            return
        original = rollback_file.read_bytes()
        if digest(original) != BASELINE or digest(current) != INSTALLED or current != patch(original):
            raise SystemExit("Unrecognized Xinchao controlled I state")
        desired = original
    else:
        if digest(current) == BASELINE:
            desired = patch(current)
        elif digest(current) == INSTALLED:
            print("Xinchao controlled I gateway already installed")
            return
        else:
            raise SystemExit("Xinchao gateway baseline changed; preserve local edits and re-review")
    if digest(desired) != (BASELINE if rollback_file else INSTALLED):
        raise SystemExit("Prepared controlled I gateway hash mismatch")
    apply_transaction(root, "Xinchao controlled I rollback" if rollback_file else
                      "Xinchao controlled I install", [(target, desired)])
    if target.read_bytes() != desired:
        raise TransactionError("Xinchao controlled I final hash mismatch")
    print("Xinchao controlled I gateway " + ("rolled back" if rollback_file else "installed"))


if __name__ == "__main__":
    if not (len(sys.argv) == 2 or (len(sys.argv) == 4 and sys.argv[2] == "--rollback-from")):
        raise SystemExit("usage: install_gateway_guard.py <xinchao-package> [--rollback-from <verified-mcp-protocol.js>]")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[3]) if len(sys.argv) == 4 else None)
    except (TransactionError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
