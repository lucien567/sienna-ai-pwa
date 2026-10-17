"""Keep OB I writes behind Sienna's reviewed, direct-OB path."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ob-reliable-retrieval-v1"))
from atomic_install import TransactionError, apply_transaction, recover_pending  # noqa: E402


BASELINE = "6a32ab16d730eb3cf0135f786b1f3a1af80482b3c460f0a231a613eca59f725b"
INSTALLED = "cf7f9545fdcc4046a38eef1b19e71ad86bc16f7405fe3f8aebc1cfad4ad22070"
ANCHOR = "  if (OB_PROXY_SET.has(name)) {\n    if (!handlers.callOb)"
GUARD = (
    "  if (OB_PROXY_SET.has(name)) {\n"
    "    if (name === 'I' && ['content', 'promote', 'supersedes'].some((field) => String(args?.[field] ?? '').trim())) {\n"
    "      throw new Error('I writes require Sienna-reviewed direct OB approval');\n"
    "    }\n"
    "    if (!handlers.callOb)"
)


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def patch(original: bytes) -> bytes:
    if digest(original) != BASELINE:
        raise ValueError("Xinchao gateway baseline hash is not the reviewed 3.3.9 file")
    source = original.decode("utf-8")
    newline = "\r\n" if "\r\n" in source else "\n"
    anchor = ANCHOR.replace("\n", newline)
    if source.count(anchor) != 1:
        raise ValueError("Xinchao I proxy anchor is missing or ambiguous")
    return source.replace(anchor, GUARD.replace("\n", newline)).encode("utf-8")


def main(root: Path, rollback_file: Path | None = None) -> None:
    root = root.resolve()
    if '"version": "3.3.9"' not in (root / "package.json").read_text(encoding="utf-8"):
        raise SystemExit("Unsupported Xinchao version")
    recover_pending(root)
    target = root / "src" / "mcp-protocol.js"
    current = target.read_bytes()
    if rollback_file:
        if digest(current) == BASELINE:
            print("Xinchao I write guard already rolled back")
            return
        original = rollback_file.read_bytes()
        if digest(original) != BASELINE or digest(current) != INSTALLED or current != patch(original):
            raise SystemExit("Unrecognized Xinchao I write guard state")
        desired = original
    else:
        if digest(current) == BASELINE:
            desired = patch(current)
        elif digest(current) == INSTALLED:
            print("Xinchao I write guard already installed")
            return
        else:
            raise SystemExit("Xinchao gateway baseline changed; preserve local edits and re-review")
    if digest(desired) != (BASELINE if rollback_file else INSTALLED):
        raise SystemExit("Prepared gateway guard hash mismatch")
    apply_transaction(root, "Xinchao I write guard rollback" if rollback_file else
                      "Xinchao I write guard install", [(target, desired)])
    if target.read_bytes() != desired:
        raise TransactionError("Xinchao I write guard final hash mismatch")
    print("Xinchao I write guard " + ("rolled back" if rollback_file else "installed"))


if __name__ == "__main__":
    if not (len(sys.argv) == 2 or (len(sys.argv) == 4 and sys.argv[2] == "--rollback-from")):
        raise SystemExit("usage: install_gateway_guard.py <xinchao-package> [--rollback-from <verified-mcp-protocol.js>]")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[3]) if len(sys.argv) == 4 else None)
    except (TransactionError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
