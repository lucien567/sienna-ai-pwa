from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


PACKAGE = Path(__file__).resolve().parent
sys.path.insert(0, str(PACKAGE))
import atomic_install  # noqa: E402


def load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, PACKAGE / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


ob_install = load_script("mv2_ob_install", "install.py")
gateway_install = load_script("mv2_gateway_install", "install_gateway.py")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SimulatedPowerLoss(BaseException):
    pass


class InstallerTransactionTest(unittest.TestCase):
    def make_ob(self, temporary: str) -> tuple[Path, dict[str, str]]:
        root = Path(temporary) / "_app/src"
        (root / "tools/breath").mkdir(parents=True)
        (root.parent / "VERSION").write_text("3.6.14\n", encoding="utf-8")
        server = (
            "prefix\n"
            + ob_install.ANCHOR
            + "query=None):\n    pass\n\n"
            + "for name in (\n"
            + ob_install.STRICT_ANCHOR
            + "\n):\n    pass\n"
        )
        (root / "server.py").write_text(server, encoding="utf-8", newline="")
        for relative in ob_install.BASELINE:
            path = root / relative
            if relative == "server.py":
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((relative + "\n").encode())
        return root, {name: digest(root / name) for name in ob_install.BASELINE}

    def make_gateway(self, temporary: str) -> tuple[Path, dict[str, str]]:
        root = Path(temporary) / "xinchao"
        (root / "src").mkdir(parents=True)
        (root / "test").mkdir()
        (root / "package.json").write_text('{"version": "3.3.9"}\n', encoding="utf-8")
        source = "\n".join((item[0].rstrip("\n") for item in gateway_install.SOURCE_EDITS)) + "\n"
        tests = "\n".join((item[0].rstrip("\n") for item in gateway_install.TEST_EDITS)) + "\n"
        (root / "src/mcp-protocol.js").write_text(source, encoding="utf-8", newline="")
        (root / "test/mcp-protocol-integration.test.js").write_text(
            tests, encoding="utf-8", newline=""
        )
        return root, {name: digest(root / name) for name in gateway_install.BASELINE}

    def test_ob_preparation_failure_leaves_baseline_and_retry_succeeds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, baseline = self.make_ob(temporary)
            original_write = atomic_install._write_synced
            calls = 0

            def fail_during_preparation(path, value, mode=0o644):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("simulated staging failure")
                return original_write(path, value, mode)

            with (
                patch.object(ob_install, "BASELINE", baseline),
                patch.object(atomic_install, "_write_synced", fail_during_preparation),
                self.assertRaises(OSError),
            ):
                ob_install.install(root)

            self.assertEqual(digest(root / "server.py"), baseline["server.py"])
            self.assertFalse((root / "tools/breath/reliable.py").exists())
            with patch.object(ob_install, "BASELINE", baseline):
                ob_install.install(root)
                self.assertEqual(ob_install.current_state(root)[0], "installed")

    def test_existing_reliable_overlay_upgrades_without_touching_relation_diary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, baseline = self.make_ob(temporary)
            server = root / "server.py"
            server.write_bytes(ob_install.patched_server(server.read_bytes()))
            reliable = root / "tools/breath/reliable.py"
            reliable.write_bytes(b"previous reviewed reliable overlay")
            previous_hash = digest(reliable)
            backup = Path(temporary) / "previous-reliable.py"
            backup.write_bytes(reliable.read_bytes())
            diary = root / "tools/diary.py"
            diary.write_bytes(b"current relation diary")
            diary_hash = digest(diary)
            with (
                patch.object(ob_install, "BASELINE", baseline),
                patch.object(ob_install, "RELIABLE_V1_SHA256", previous_hash),
                patch.object(ob_install, "RELATION_DIARY_SHA256", diary_hash),
            ):
                self.assertEqual(ob_install.current_state(root)[0], "upgrade")
                server_hash = digest(server)
                with (
                    patch.object(atomic_install, "_replace_target", side_effect=OSError("upgrade interrupted")),
                    self.assertRaises(atomic_install.TransactionError),
                ):
                    ob_install.install(root)
                self.assertEqual(digest(reliable), previous_hash)
                ob_install.install(root)
                ob_install.install(root)
                self.assertEqual(ob_install.current_state(root)[0], "installed")
                self.assertEqual(digest(server), server_hash)
                self.assertEqual(digest(diary), diary_hash)
                invalid = Path(temporary) / "invalid-reliable.py"
                invalid.write_bytes(b"unknown overlay")
                with self.assertRaises(SystemExit):
                    ob_install.restore_previous(root, invalid)
                self.assertEqual(ob_install.current_state(root)[0], "installed")
                ob_install.restore_previous(root, backup)
                ob_install.restore_previous(root, backup)
                self.assertEqual(ob_install.current_state(root)[0], "upgrade")
                self.assertEqual(digest(server), server_hash)
                self.assertEqual(digest(diary), diary_hash)
                ob_install.install(root)
                ob_install.rollback(root)
                self.assertEqual(ob_install.current_state(root)[0], "baseline")
                self.assertEqual(digest(diary), diary_hash)

    def test_recovery_finishes_if_cleanup_was_interrupted_after_restore(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            target = root / "target.txt"
            target.write_bytes(b"original")
            directory, journal = atomic_install._prepare_transaction(
                root, "test cleanup", [(target, b"desired")]
            )
            (directory / journal["entries"][0]["backup"]).unlink()

            self.assertEqual(atomic_install.recover_pending(root), "rolled_back")
            self.assertEqual(target.read_bytes(), b"original")
            self.assertFalse(directory.exists())

    def test_recovery_finishes_if_committed_cleanup_was_interrupted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            target = root / "target.txt"
            target.write_bytes(b"original")
            directory, journal = atomic_install._prepare_transaction(
                root, "test committed cleanup", [(target, b"desired")]
            )
            entry = journal["entries"][0]
            atomic_install._replace_target(directory, target, entry)
            journal["phase"] = "committed"
            atomic_install._write_journal(directory, journal)
            (directory / entry["backup"]).unlink()

            self.assertEqual(atomic_install.recover_pending(root), "committed")
            self.assertEqual(target.read_bytes(), b"desired")
            self.assertFalse(directory.exists())

    def test_ob_interruption_is_recovered_then_install_and_rollback_are_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, baseline = self.make_ob(temporary)
            original_replace = atomic_install._replace_target
            calls = 0

            def stop_after_first_replace(directory, target, entry):
                nonlocal calls
                original_replace(directory, target, entry)
                calls += 1
                if calls == 1:
                    raise SimulatedPowerLoss()

            with (
                patch.object(ob_install, "BASELINE", baseline),
                patch.object(atomic_install, "_replace_target", stop_after_first_replace),
                self.assertRaises(SimulatedPowerLoss),
            ):
                ob_install.install(root)

            self.assertTrue((root / atomic_install.TRANSACTION_DIR / "journal.json").is_file())
            with patch.object(ob_install, "BASELINE", baseline):
                ob_install.install(root)
                ob_install.install(root)
                self.assertEqual(ob_install.current_state(root)[0], "installed")

            rollback_calls = 0

            def stop_during_rollback(directory, target, entry):
                nonlocal rollback_calls
                original_replace(directory, target, entry)
                rollback_calls += 1
                if rollback_calls == 1:
                    raise SimulatedPowerLoss()

            with (
                patch.object(ob_install, "BASELINE", baseline),
                patch.object(atomic_install, "_replace_target", stop_during_rollback),
                self.assertRaises(SimulatedPowerLoss),
            ):
                ob_install.rollback(root)

            with patch.object(ob_install, "BASELINE", baseline):
                ob_install.rollback(root)
                ob_install.rollback(root)
                self.assertEqual(ob_install.current_state(root)[0], "baseline")

    def test_gateway_commit_failure_rolls_back_and_retry_succeeds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, baseline = self.make_gateway(temporary)
            original_replace = atomic_install._replace_target
            calls = 0

            def fail_before_second_replace(directory, target, entry):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("simulated replacement failure")
                return original_replace(directory, target, entry)

            with (
                patch.object(gateway_install, "BASELINE", baseline),
                patch.object(atomic_install, "_replace_target", fail_before_second_replace),
                self.assertRaisesRegex(atomic_install.TransactionError, "original files restored"),
            ):
                gateway_install.main(root, False)

            self.assertEqual(digest(root / "src/mcp-protocol.js"), baseline["src/mcp-protocol.js"])
            self.assertEqual(
                digest(root / "test/mcp-protocol-integration.test.js"),
                baseline["test/mcp-protocol-integration.test.js"],
            )
            with patch.object(gateway_install, "BASELINE", baseline):
                gateway_install.main(root, False)
                self.assertEqual(gateway_install.current_state(root)[0], "installed")

    def test_gateway_interruption_recovers_retry_repeat_and_rollback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, baseline = self.make_gateway(temporary)
            original_replace = atomic_install._replace_target
            calls = 0

            def stop_after_first_replace(directory, target, entry):
                nonlocal calls
                original_replace(directory, target, entry)
                calls += 1
                if calls == 1:
                    raise SimulatedPowerLoss()

            with (
                patch.object(gateway_install, "BASELINE", baseline),
                patch.object(atomic_install, "_replace_target", stop_after_first_replace),
                self.assertRaises(SimulatedPowerLoss),
            ):
                gateway_install.main(root, False)

            self.assertTrue((root / atomic_install.TRANSACTION_DIR / "journal.json").is_file())
            with patch.object(gateway_install, "BASELINE", baseline):
                gateway_install.main(root, False)
                gateway_install.main(root, False)
                self.assertEqual(gateway_install.current_state(root)[0], "installed")

            rollback_calls = 0

            def stop_during_rollback(directory, target, entry):
                nonlocal rollback_calls
                original_replace(directory, target, entry)
                rollback_calls += 1
                if rollback_calls == 1:
                    raise SimulatedPowerLoss()

            with (
                patch.object(gateway_install, "BASELINE", baseline),
                patch.object(atomic_install, "_replace_target", stop_during_rollback),
                self.assertRaises(SimulatedPowerLoss),
            ):
                gateway_install.main(root, True)

            with patch.object(gateway_install, "BASELINE", baseline):
                gateway_install.main(root, True)
                gateway_install.main(root, True)
                self.assertEqual(gateway_install.current_state(root)[0], "baseline")


if __name__ == "__main__":
    unittest.main()
