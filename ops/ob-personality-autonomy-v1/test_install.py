"""Install, rollback and runtime checks against captured OB 3.6.14 code."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SNAPSHOT = ROOT / "output" / "mv2-03-timing" / "runtime-actual-20261016"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


native = load("native_lifecycle_for_autonomy_test", HERE.parent / "ob-native-lifecycle-v1" / "install.py")
installer = load("personality_autonomy_installer", HERE / "install.py")


class InstallerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "runtime"
        shutil.copytree(SNAPSHOT / "src", self.root / "src")
        (self.root / "VERSION").write_text("3.6.14", encoding="utf-8")
        for name in native.BASELINE:
            target = self.root / "src" / name
            target.write_bytes(native.patched(name, target.read_bytes()))
        self.baseline = Path(self.temp.name) / "native-baseline"
        for name in installer.BASELINE:
            target = self.baseline / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / "src" / name, target)

    def tearDown(self):
        self.temp.cleanup()

    def test_install_runtime_repeat_rollback_and_retry(self):
        installer.main(self.root / "src")
        self.assertEqual(
            {name: installer.digest((self.root / "src" / name).read_bytes())
             for name in installer.BASELINE}, installer.INSTALLED,
        )
        for name in installer.BASELINE:
            compile((self.root / "src" / name).read_bytes(), name, "exec")
        environment = dict(os.environ, PYTHONPATH=str(self.root / "src"))
        result = subprocess.run(
            [os.fspath(Path(os.sys.executable)), os.fspath(HERE / "runtime_contract.py")],
            cwd=self.root, env=environment, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installer.main(self.root / "src")
        installer.main(self.root / "src", self.baseline)
        installer.main(self.root / "src")

    def test_wrong_version_and_partial_state_fail_closed(self):
        (self.root / "VERSION").write_text("3.6.15", encoding="utf-8")
        with self.assertRaises(SystemExit):
            installer.main(self.root / "src")
        (self.root / "VERSION").write_text("3.6.14", encoding="utf-8")
        name = next(iter(installer.BASELINE))
        target = self.root / "src" / name
        target.write_bytes(installer.patched(name, target.read_bytes()))
        with self.assertRaises(SystemExit):
            installer.main(self.root / "src")


if __name__ == "__main__":
    unittest.main()
