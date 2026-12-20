#!/usr/bin/env python3
"""Build the browser bundle and fingerprint the PWA shell from its content."""

from hashlib import sha256
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
SOURCE = WEB / "src"
PARTS = (
    "00-bootstrap.js",
    "10-navigation.js",
    "20-memory-center.js",
    "30-settings.js",
    "34-capabilities.js",
    "35-usage-statistics.js",
    "40-conversations.js",
    "50-message-rendering.js",
    "60-chat-history.js",
    "70-uploads-and-push.js",
    "75-home-music-box.js",
    "76-collection.js",
    "80-events-and-startup.js",
)
ASSET_VERSION = re.compile(r'(\b[\w./-]+\.(?:js|mjs|css|webmanifest)\?v=)[\w.]+')
META_VERSION = re.compile(r'(<meta name="sienna-frontend" content=")[\w.]+')
CACHE_VERSION = re.compile(r'(const CACHE = "sienna-lucien-home-shell-v)[\w.]+')


def with_version(pattern, text, version):
    return pattern.sub(lambda match: match[1] + version, text)


def build_outputs():
    bundle = "".join((SOURCE / part).read_text(encoding="utf-8") for part in PARTS)
    html = (WEB / "index.html").read_text(encoding="utf-8")
    worker = (WEB / "sw.js").read_text(encoding="utf-8")
    templates = {
        "app.js": with_version(ASSET_VERSION, bundle, "BUILD"),
        "index.html": with_version(META_VERSION, with_version(ASSET_VERSION, html, "BUILD"), "BUILD"),
        "sw.js": with_version(CACHE_VERSION, with_version(ASSET_VERSION, worker, "BUILD"), "BUILD"),
    }
    digest = sha256()
    for name, source in templates.items():
        digest.update(name.encode() + b"\0" + source.encode() + b"\0")
    for path in sorted(WEB.rglob("*"), key=lambda item: item.relative_to(WEB).as_posix()):
        relative = path.relative_to(WEB)
        if (not path.is_file() or relative.parts[0] == "src" or relative.as_posix() in templates
                or path.name.startswith("test_")
                or path.suffix not in {".js", ".mjs", ".css", ".html", ".png", ".svg", ".webmanifest"}):
            continue
        content = path.read_bytes()
        if path.suffix != ".png":
            content = content.replace(b"\r\n", b"\n")
        digest.update(relative.as_posix().encode() + b"\0" + sha256(content).digest())
    version = str(int(digest.hexdigest()[:16], 16))
    return {
        "app.js": f'const FRONTEND_BUILD = "{version}";\n' + with_version(ASSET_VERSION, templates["app.js"], version),
        "index.html": with_version(META_VERSION, with_version(ASSET_VERSION, templates["index.html"], version), version),
        "sw.js": with_version(CACHE_VERSION, with_version(ASSET_VERSION, templates["sw.js"], version), version),
    }


def build_text() -> str:
    return build_outputs()["app.js"]


def main() -> int:
    if sys.argv[1:] not in ([], ["--check"]):
        print("Usage: python scripts/build_web_app.py [--check]")
        return 2
    stale = []
    for filename, generated in build_outputs().items():
        path = WEB / filename
        if "--check" in sys.argv:
            if not path.is_file() or path.read_text(encoding="utf-8") != generated:
                stale.append(filename)
        else:
            path.write_text(generated, encoding="utf-8", newline="")
    if stale:
        print(f"Stale frontend files: {', '.join(stale)}. Run: python scripts/build_web_app.py")
        return 1
    print("Frontend bundle and PWA shell versions match" if "--check" in sys.argv else "Rebuilt frontend bundle and PWA shell")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
