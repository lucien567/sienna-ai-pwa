from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


PACKAGE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("mv2_03_install", PACKAGE / "install.py")
install = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(install)


class SimulatedPowerLoss(BaseException):
    pass


class InstallerTest(unittest.TestCase):
    def make_runtime(self, temporary: str) -> Path:
        root = Path(temporary) / "_app" / "src"
        (root / "tools").mkdir(parents=True)
        (root.parent / "VERSION").write_text("3.6.14\n", encoding="utf-8")
        baseline, _installed = install.package_files()
        (root / "tools" / "diary.py").write_bytes(baseline)
        return root

    def test_install_repeat_rollback_and_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_runtime(temporary)
            baseline, installed = install.package_files()
            install.main(root, False)
            self.assertEqual((root / "tools" / "diary.py").read_bytes(), installed)
            install.main(root, False)
            install.main(root, True)
            self.assertEqual((root / "tools" / "diary.py").read_bytes(), baseline)
            install.main(root, True)

    def test_interruption_before_replace_leaves_baseline_and_retry_succeeds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_runtime(temporary)
            baseline, installed = install.package_files()

            def stop_before_replace(_source, _target):
                raise SimulatedPowerLoss()

            with patch.object(os, "replace", stop_before_replace), self.assertRaises(SimulatedPowerLoss):
                install.main(root, False)
            self.assertEqual((root / "tools" / "diary.py").read_bytes(), baseline)
            install.main(root, False)
            self.assertEqual((root / "tools" / "diary.py").read_bytes(), installed)

    def test_interruption_after_replace_is_recognized_as_installed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_runtime(temporary)
            _baseline, installed = install.package_files()
            original = os.replace

            def stop_after_replace(source, target):
                original(source, target)
                raise SimulatedPowerLoss()

            with patch.object(os, "replace", stop_after_replace), self.assertRaises(SimulatedPowerLoss):
                install.main(root, False)
            self.assertEqual((root / "tools" / "diary.py").read_bytes(), installed)
            install.main(root, False)

    def test_unknown_target_or_stage_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_runtime(temporary)
            target = root / "tools" / "diary.py"
            target.write_text("unknown", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "Unrecognized OB diary.py"):
                install.main(root, False)

        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_runtime(temporary)
            (root / "tools" / install.STAGE_NAME).write_text("unknown", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "staging file"):
                install.main(root, False)


if __name__ == "__main__":
    unittest.main()
