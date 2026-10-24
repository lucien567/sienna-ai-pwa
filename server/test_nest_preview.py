"""Minimal protected NEST preview composition checks (stdlib only)."""

import unittest
from pathlib import Path

from server.nest_preview import BOOTSTRAP, BRIDGE_SCRIPT, MOUNT, build_private_nest_html


ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "private_vendor" / "nest"


class NestPrivatePreviewTest(unittest.TestCase):
    def test_vendor_files_are_outside_public_web_and_keep_notices(self):
        self.assertTrue((VENDOR / "index.html").is_file())
        self.assertTrue((VENDOR / "LICENSE").is_file())
        self.assertTrue((VENDOR / "THIRD_PARTY_NOTICES.md").is_file())
        self.assertTrue((VENDOR / "bridge.js").is_file())
        self.assertTrue((VENDOR / "live-chat.js").is_file())
        self.assertIn("nonchaiovo", (VENDOR / "LICENSE").read_text(encoding="utf-8"))
        self.assertNotIn(ROOT / "web", VENDOR.parents)

    def test_previews_load_bridge_and_disable_writes_without_touching_vendor(self):
        original = (VENDOR / "index.html").read_text(encoding="utf-8")
        modified = build_private_nest_html(original)
        self.assertIn(BRIDGE_SCRIPT + BOOTSTRAP, modified)
        self.assertIn("NEST_PRIVATE_BRIDGE.start({ BOOKS", modified)
        self.assertNotIn(MOUNT, modified)
        self.assertIn("NEST_PRIVATE_CHAT?.enterReader(book)", modified)
        self.assertIn("NEST_PRIVATE_CHAT?.exitReader(book.id)", modified)
        self.assertIn("NEST_PRIVATE_CHAT?.onAnchor(book, anchor)", modified)
        for name in (
            "persist", "导入", "删除书籍", "修改书名", "批注编辑",
            "删除批注", "回复", "阅读状态", "批注颜色",
        ):
            self.assertIn(name, modified)
        self.assertNotIn("NEST_PRIVATE_BRIDGE", original)
        self.assertIn(MOUNT, (VENDOR / "index.html").read_text(encoding="utf-8"))
        self.assertNotIn("NEST_PRIVATE_CHAT", original)
        app = (ROOT / "server" / "main.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/relay/app/nest-experiment/live-chat.js"', app)
        self.assertNotIn('@app.get("/nest-experiment/live-chat.js"', app)

    def test_unknown_vendor_revision_fails_closed(self):
        with self.assertRaises(ValueError):
            build_private_nest_html("<html><body>unexpected NEST version</body></html>")


if __name__ == "__main__":
    unittest.main()
