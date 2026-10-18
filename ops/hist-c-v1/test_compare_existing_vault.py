from __future__ import annotations

import subprocess
import sys
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parent / "compare_existing_vault.py"


class CompareExistingVaultTest(unittest.TestCase):
    def test_only_named_bucket_may_change(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before = root / "before"
            current = root / "current"
            for base in (before, current):
                (base / "dynamic").mkdir(parents=True)
                (base / "_sources").mkdir()
                (base / "dynamic" / "story_keep.md").write_text("same", encoding="utf-8")
                (base / "_sources" / "src_keep.source").write_text("source", encoding="utf-8")
            (before / "dynamic" / "story_fix.md").write_text("before", encoding="utf-8")
            (current / "dynamic" / "story_fix.md").write_text("after", encoding="utf-8")
            (current / "dynamic" / "story_new.md").write_text("new", encoding="utf-8")
            output = root / "result.json"
            process = subprocess.run([
                sys.executable, str(SCRIPT), "--before", str(before), "--current", str(current),
                "--output", str(output), "--allow-changed-bucket-id", "fix",
            ], capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stderr)

    def test_other_existing_change_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before = root / "before" / "dynamic"
            current = root / "current" / "dynamic"
            before.mkdir(parents=True)
            current.mkdir(parents=True)
            (before / "story_other.md").write_text("before", encoding="utf-8")
            (current / "story_other.md").write_text("after", encoding="utf-8")
            process = subprocess.run([
                sys.executable, str(SCRIPT), "--before", str(root / "before"),
                "--current", str(root / "current"), "--output", str(root / "result.json"),
                "--allow-changed-bucket-id", "fix",
            ], capture_output=True, text=True)
            self.assertEqual(process.returncode, 1)


if __name__ == "__main__":
    unittest.main()
