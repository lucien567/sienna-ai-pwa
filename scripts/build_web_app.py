#!/usr/bin/env python3
"""Build the browser app from ordered, small source files (no JS tooling needed)."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "web" / "src"
OUTPUT = ROOT / "web" / "app.js"
PARTS = (
    "00-bootstrap.js",
    "10-navigation.js",
    "20-memory-center.js",
    "30-settings.js",
    "35-usage-statistics.js",
    "40-conversations.js",
    "50-message-rendering.js",
    "60-chat-history.js",
    "70-uploads-and-push.js",
    "80-events-and-startup.js",
)


def build_text() -> str:
    # These are sections of one original ES module, not independently loaded scripts.
    # Concatenating preserves their shared lexical scope and execution order.
    return "".join((SOURCE / part).read_text(encoding="utf-8") for part in PARTS)


def main() -> int:
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1] != "--check"):
        print("Usage: python scripts/build_web_app.py [--check]")
        return 2

    generated = build_text()
    if len(sys.argv) == 2:
        existing = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else None
        if existing is None or existing.replace("\r\n", "\n") != generated.replace("\r\n", "\n"):
            print("web/app.js is out of date. Run: python scripts/build_web_app.py")
            return 1
        print("web/app.js matches all source parts")
        return 0

    with OUTPUT.open("w", encoding="utf-8", newline="") as stream:
        stream.write(generated)
    print(f"Rebuilt web/app.js from {len(PARTS)} source sections")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
