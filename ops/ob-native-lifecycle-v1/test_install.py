"""Installer checks against the captured OB 3.6.14 runtime, never production."""

from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("install.py")
SPEC = importlib.util.spec_from_file_location("native_lifecycle_installer", SCRIPT)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)
SNAPSHOT = Path(__file__).resolve().parents[2] / "output" / "mv2-03-timing" / "runtime-actual-20261016"


class InstallerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "runtime"
        (self.root / "src").mkdir(parents=True)
        (self.root / "VERSION").write_text("3.6.14", encoding="utf-8")
        for name in installer.BASELINE:
            target = self.root / "src" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SNAPSHOT / "src" / name, target)

    def tearDown(self):
        self.temp.cleanup()

    def test_install_repeat_rollback_and_retry(self):
        installer.main(self.root / "src")
        self.assertEqual(
            {name: installer.digest((self.root / "src" / name).read_bytes())
             for name in installer.BASELINE}, installer.INSTALLED,
        )
        for name in installer.BASELINE:
            compile((self.root / "src" / name).read_bytes(), name, "exec")
        installer.main(self.root / "src")
        installer.main(self.root / "src", SNAPSHOT / "src")
        installer.main(self.root / "src")

    def test_wrong_version_or_partial_state_fails_closed(self):
        (self.root / "VERSION").write_text("3.6.15", encoding="utf-8")
        with self.assertRaises(SystemExit):
            installer.main(self.root / "src")
        (self.root / "VERSION").write_text("3.6.14", encoding="utf-8")
        first = next(iter(installer.BASELINE))
        (self.root / "src" / first).write_bytes(
            installer.patched(first, (self.root / "src" / first).read_bytes())
        )
        with self.assertRaises(SystemExit):
            installer.main(self.root / "src")


if __name__ == "__main__":
    unittest.main()
