import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from server.mobile_manager import (
    _reconcile_job,
    _validate_data_paths,
    backup_database,
    build_preview_environment,
    manager_authorized,
    restore_database_backup,
    validate_target,
)


class MobileManagerSafetyTest(unittest.TestCase):
    def test_preview_environment_excludes_production_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "preview"
            data = root / "data"
            data.mkdir(parents=True)
            environment = build_preview_environment(
                {"PATH": "/bin", "HOME": "/production", "GH_CONFIG_DIR": "/private/gh",
                 "RELAY_SECRET": "production-secret", "MODEL_API_KEY": "private-key"},
                root, data, 19001, "preview-secret", "preview-mcp-token",
            )
            self.assertEqual(environment["HOME"], str(root / "home"))
            self.assertEqual(environment["SIENNA_DB_PATH"], str(data / "relay.db"))
            self.assertEqual(environment["RELAY_SECRET"], "preview-secret")
            self.assertNotIn("GH_CONFIG_DIR", environment)
            self.assertNotIn("MODEL_API_KEY", environment)
            self.assertNotIn("production-secret", environment.values())

    def test_target_validation_accepts_only_branch_pr_or_local_source(self):
        self.assertEqual(validate_target({"kind": "branch", "name": "development"}),
                         {"kind": "branch", "name": "development"})
        self.assertEqual(validate_target({"kind": "pr", "number": 89}),
                         {"kind": "pr", "number": 89})
        self.assertEqual(validate_target({"kind": "local", "session_id": "a" * 32}),
                         {"kind": "local", "session_id": "a" * 32})
        for target in (
            {"kind": "branch", "name": "--upload-pack=evil"},
            {"kind": "branch", "name": "main; touch bad"},
            {"kind": "pr", "number": 0},
            {"kind": "local", "session_id": "../outside"},
        ):
            with self.subTest(target=target), self.assertRaises(ValueError):
                validate_target(target)

    def test_manager_authentication_uses_constant_time_match(self):
        self.assertTrue(manager_authorized("private-manager-token", "private-manager-token"))
        self.assertFalse(manager_authorized("wrong-token", "private-manager-token"))
        self.assertFalse(manager_authorized("", "private-manager-token"))

    def test_interrupted_running_job_is_not_marked_successful(self):
        state = {"id": "job-1", "status": "running", "previous_commit": "abc123"}
        result = _reconcile_job(state)
        self.assertEqual(result["status"], "recovery_required")
        self.assertEqual(result["previous_commit"], "abc123")

    def test_data_paths_must_remain_outside_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "checkout"
            data = Path(directory) / "data"
            root.mkdir()
            data.mkdir()
            self.assertEqual(_validate_data_paths(root, data, data / "relay.db"),
                             (root.resolve(), data.resolve(), (data / "relay.db").resolve()))
            with self.assertRaises(ValueError):
                _validate_data_paths(root, root / "backend", root / "backend/relay.db")

    def test_database_backup_is_separate_private_and_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "relay.db"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE fixture (value TEXT)")
                connection.execute("INSERT INTO fixture VALUES ('preserved')")
            backup_dir = root / "data" / "deploy-backups"
            backups = [backup_database(database, backup_dir, timestamp=f"20261130T0000{i:02d}")
                       for i in range(12)]
            self.assertTrue(all(path.exists() for path in backups[-10:]))
            self.assertEqual(len(list(backup_dir.glob("relay-*.sqlite3"))), 10)
            self.assertEqual(backups[-1].stat().st_mode & 0o777, 0o600)
            with sqlite3.connect(database) as connection:
                self.assertEqual(connection.execute("SELECT value FROM fixture").fetchone()[0], "preserved")

    def test_failed_deployment_database_restore_uses_only_managed_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "data" / "relay.db"
            backup_dir = root / "data" / "deploy-backups"
            database.parent.mkdir()
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE fixture (value TEXT)")
                connection.execute("INSERT INTO fixture VALUES ('before')")
            backup = backup_database(database, backup_dir, timestamp="restore-test")
            with sqlite3.connect(database) as connection:
                connection.execute("UPDATE fixture SET value='after'")
            restore_database_backup(database, backup.name, backup_dir)
            with sqlite3.connect(database) as connection:
                self.assertEqual(connection.execute("SELECT value FROM fixture").fetchone()[0], "before")
            with self.assertRaises(RuntimeError):
                restore_database_backup(database, root / "outside.sqlite3", backup_dir)


class MobileCheckoutTest(unittest.TestCase):
    def test_dirty_checkout_is_rejected_without_modifying_files(self):
        from server.mobile_manager import checkout_is_clean

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "tracked.txt").write_text("initial")
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "add", "tracked.txt"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit", "-qm", "initial"], cwd=root, check=True)
            self.assertTrue(checkout_is_clean(root))
            (root / "tracked.txt").write_text("working change")
            self.assertFalse(checkout_is_clean(root))
            self.assertEqual((root / "tracked.txt").read_text(), "working change")
