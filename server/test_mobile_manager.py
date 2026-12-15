import os
import sqlite3
import subprocess
import sys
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
    def test_manager_update_saves_completed_deployment_before_reexec(self):
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "code" / "server" / "mobile_manager.py"
            source.parent.mkdir(parents=True)
            source.write_text("old manager", encoding="utf-8")
            manager = MobileManager(root / "code", root / "data", root / "data" / "relay.db", root,
                                    reload_manager=True)
            manager.state["job"] = {"id": "published", "status": "completed"}
            manager._record_history(manager.state["job"])
            source.write_text("new manager", encoding="utf-8")
            manager._run = Mock()
            manager.state["job"]["manager_update"] = manager._prepare_manager_update()
            manager._save_state()

            def attempt_reexec(*args):
                job = manager._read_json(manager.state_path, {})["job"]
                self.assertEqual(job["status"], "completed")
                self.assertEqual(job["manager_update"]["status"], "restarting")
                raise OSError("reexec failed")

            with patch("server.mobile_manager.os.execv", side_effect=attempt_reexec) as reexec:
                manager.state["job"]["status"] = "failed"
                manager._reload_after_deploy("published")
                reexec.assert_not_called()
                manager.state["job"]["status"] = "completed"
                manager._reload_after_deploy("published")
            reexec.assert_called_once()
            manager._run.assert_called_once()
            self.assertEqual(manager.state["job"]["status"], "completed")
            self.assertEqual(manager.state["job"]["manager_update"]["status"], "failed")

    def test_restarted_manager_acknowledges_loaded_version(self):
        import hashlib
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "code" / "server" / "mobile_manager.py"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"new manager")
            manager = MobileManager(root / "code", root / "data", root / "data" / "relay.db", root,
                                    reload_manager=True)
            manager.state["job"] = {
                "id": "published", "status": "completed",
                "manager_update": {
                    "status": "restarting", "digest": hashlib.sha256(b"new manager").hexdigest(),
                },
            }
            manager._record_history(manager.state["job"])
            manager._finish_manager_update()
            self.assertEqual(manager.state["job"]["manager_update"]["status"], "completed")
            self.assertEqual(manager.history[-1]["manager_update"]["status"], "completed")

    def test_stop_failure_does_not_restore_a_database_before_checkout(self):
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manager = MobileManager(root / "code", root / "data", root / "data" / "relay.db", root)
            manager.state["job"] = {"id": "test"}
            manager._head = Mock(return_value="a" * 40)
            manager._resolve_target = Mock(return_value="b" * 40)
            manager._stop_service = Mock(side_effect=RuntimeError("小家服务未能安全停止"))
            manager._restore = Mock()
            with patch("server.mobile_manager.checkout_is_clean", return_value=True):
                manager._deploy("test", {"kind": "pr", "number": 100}, None)
            manager._restore.assert_not_called()
            job = manager.state["job"]
            self.assertEqual(job["phase"], "failed")
            self.assertEqual(job["failed_stage"], "service_stop")
            self.assertEqual(job["stages"]["fetch"], "completed")
            self.assertEqual(job["stages"]["service_stop"], "failed")
            self.assertNotIn("checkout", job["stages"])

    def test_restore_requires_service_to_stop_before_checkout(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager._set_phase = Mock()
        manager._stop_service = Mock(side_effect=RuntimeError("小家服务未能安全停止"))
        manager._git = Mock()
        manager._install_dependencies = Mock()
        manager._start_service = Mock()
        manager._wait_health = Mock(return_value=True)
        with self.assertRaisesRegex(RuntimeError, "小家服务未能安全停止"):
            manager._restore("test", "a" * 40, None)
        manager._git.assert_not_called()

    def test_unhealthy_deployment_rolls_back_after_stopping_the_new_service(self):
        from contextlib import closing
        from unittest.mock import Mock, call, patch
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            data.mkdir()
            database = data / "relay.db"
            settings = data / "provider-settings.json"
            settings.write_bytes(b'{"fixture": true}')
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute("CREATE TABLE fixture (value TEXT)")
                connection.execute("INSERT INTO fixture VALUES ('before')")

            previous, target = "a" * 40, "b" * 40
            manager = MobileManager(root / "code", data, database, root)
            manager.state["job"] = {"id": "test"}
            manager._head = Mock(return_value=previous)
            manager._resolve_target = Mock(return_value=target)
            lifecycle = Mock()
            manager._stop_service = lifecycle.stop
            manager._git = lifecycle.git
            manager._install_dependencies = lifecycle.install
            manager._start_service = lifecycle.start

            def check_new_service():
                with closing(sqlite3.connect(database)) as connection, connection:
                    connection.execute("UPDATE fixture SET value='after'")
                return False

            manager._wait_health = Mock(side_effect=[False, True])
            lifecycle.start.side_effect = [check_new_service, lambda: None]
            with patch("server.mobile_manager.checkout_is_clean", return_value=True):
                manager._deploy("test", {"kind": "pr", "number": 100}, None)

            self.assertEqual(lifecycle.mock_calls, [
                call.stop(), call.git("checkout", "--detach", target, timeout=60),
                call.install(), call.start(),
                call.stop(), call.git("checkout", "--detach", previous, timeout=60),
                call.install(), call.start(),
            ])
            self.assertEqual(manager.state["job"]["phase"], "restored")
            self.assertEqual(manager.state["job"]["stages"]["health"], "failed")
            self.assertEqual(manager.state["job"]["stages"]["restoring"], "completed")
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute("SELECT value FROM fixture").fetchone(), ("before",))
            self.assertEqual(settings.read_bytes(), b'{"fixture": true}')

    def test_formal_start_preserves_android_runtime_without_widening_preview_environment(self):
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manager = MobileManager.__new__(MobileManager)
            manager.root = root
            manager.state_dir = root
            manager._env = Mock(return_value={"PATH": "/usr/bin"})
            with (
                patch.dict(os.environ, {"ANDROID_ART_ROOT": "/apex/com.android.art", "BOOTCLASSPATH": "platform.jar"}),
                patch("server.mobile_manager.subprocess.Popen") as spawn,
            ):
                manager._start_service()
            env = spawn.call_args.kwargs["env"]
            self.assertEqual(env["ANDROID_ART_ROOT"], "/apex/com.android.art")
            self.assertEqual(env["BOOTCLASSPATH"], "platform.jar")

    def test_formal_service_restarts_against_same_model_library_after_code_switch(self):
        from unittest.mock import patch
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "home" / "data"
            data.mkdir(parents=True)
            settings = data / "provider-settings.json"
            original = b'{"openai_compatible":{"profiles":[{"id":"saved-model"}],"active_profile_id":""}}'
            settings.write_bytes(original)
            with patch("server.mobile_manager.subprocess.Popen") as spawn:
                for version in ("old-code", "new-code"):
                    checkout = root / version
                    checkout.mkdir()
                    manager = MobileManager(checkout, data, data / "relay.db", data.parent)
                    manager._start_service()
                    env = spawn.call_args.kwargs["env"]
                    self.assertEqual(spawn.call_args.kwargs["cwd"], checkout)
                    self.assertEqual((Path(env["SIENNA_DATA_DIR"]) / settings.name).read_bytes(), original)

    def test_importing_router_does_not_open_manager_state(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            subprocess.run(
                [sys.executable, "-c", "from server.mobile_manager import mobile_manager_router"],
                env={**os.environ, "SIENNA_MOBILE_HOME": str(home)},
                check=True,
            )
            self.assertFalse((home / "run").exists())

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
            self.assertTrue(all(path.exists() for path in backups[-5:]))
            self.assertEqual(len(list(backup_dir.glob("relay-*.sqlite3"))), 5)
            self.assertEqual(backups[-1].stat().st_mode & 0o777, 0o600)
            with sqlite3.connect(database) as connection:
                self.assertEqual(connection.execute("SELECT value FROM fixture").fetchone()[0], "preserved")

    def test_pruning_prefers_valid_backups_and_leaves_unmanaged_paths(self):
        from server.mobile_manager import prune_database_backups

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "relay.db"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE fixture (value TEXT)")
            folder = root / "backups"
            valid = [backup_database(database, folder, timestamp=f"valid-{index}")
                     for index in range(5)]
            corrupt = folder / "relay-z-corrupt.sqlite3"
            corrupt.touch()
            link = folder / "relay-z-link.sqlite3"
            link.symlink_to(database)

            prune_database_backups(folder)

            self.assertTrue(all(path.is_file() for path in valid))
            self.assertFalse(corrupt.exists())
            self.assertTrue(link.is_symlink())

    def test_history_offers_only_previous_versions_with_available_backups(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            database = data / "relay.db"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE fixture (value TEXT)")
            folder = data / "deploy-backups"
            first = backup_database(database, folder, timestamp="a")
            second = backup_database(database, folder, timestamp="b")
            first.unlink()
            manager = MobileManager.__new__(MobileManager)
            manager.data_dir = data
            manager.state = {}
            manager.history = [
                {"previous_commit": "a" * 40, "deployed_commit": "b" * 40, "database_backup": first.name},
                {"previous_commit": "b" * 40, "deployed_commit": "c" * 40, "database_backup": second.name},
            ]
            manager._head = Mock(return_value="c" * 40)
            manager._branch = Mock(return_value="main")
            manager._git = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=b""))
            manager._enqueue_commit = Mock()

            history = manager.status()["history"]

            self.assertIsNone(history[0]["rollback_commit"])
            self.assertEqual(history[1]["rollback_commit"], "b" * 40)
            self.assertNotIn("rollback_commit", manager.history[1])
            with self.assertRaises(ValueError):
                manager.enqueue_rollback("a" * 40)
            manager.enqueue_rollback("b" * 40)
            manager._enqueue_commit.assert_called_once_with("b" * 40)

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


class MobileTargetsTest(unittest.TestCase):
    def test_git_failure_reports_authentication_without_exposing_stderr(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager.root = Path(".")
        manager._env = Mock(return_value={})
        manager.command_runner = Mock(return_value=subprocess.CompletedProcess(
            [], 128, stdout=b"", stderr=b"fatal: could not read Username for https://private-token@github.com",
        ))
        with self.assertRaisesRegex(RuntimeError, r"^git：身份验证或访问权限失败（退出码 128）$"):
            manager._git("fetch", "origin")

    def test_branch_timeout_does_not_hide_pull_requests(self):
        from subprocess import CompletedProcess
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager._remote_branches = Mock(side_effect=RuntimeError("timeout"))
        manager._github_repo = Mock(return_value="owner/repo")
        manager._run = Mock(return_value=CompletedProcess([], 0, stdout=b'[{"number": 90}]'))

        targets = manager.targets()

        self.assertEqual(targets["pull_requests"], [{"number": 90}])
        self.assertTrue(targets["target_errors"])

    def test_github_target_reads_retry_temporary_connection_failures(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        main = "a" * 40
        failed = subprocess.CompletedProcess([], 128, stdout=b"", stderr=b"connection reset by peer")
        manager = MobileManager.__new__(MobileManager)
        manager.root = Path(".")
        manager._env = Mock(return_value={})
        manager._github_repo = Mock(return_value="owner/repo")
        branches = iter([failed, subprocess.CompletedProcess([], 0, stdout=f"{main}\trefs/heads/main\n".encode())])
        pulls = iter([failed, subprocess.CompletedProcess([], 0, stdout=b'[{"number": 90}]')])
        manager.command_runner = Mock(side_effect=lambda args, **_: next(branches if args[0] == "git" else pulls))

        self.assertEqual(manager.targets(), {
            "branches": ["main"], "main_commit": main, "pull_requests": [{"number": 90}], "target_errors": [],
        })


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


class PreviewRefreshTest(unittest.TestCase):
    def test_startup_progress_is_scoped_and_git_timeout_names_the_stage(self):
        from threading import RLock
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager.lock = RLock()
        request_id = "a" * 32

        def fail(target, source):
            manager._preview_phase("fetch")
            self.assertEqual(manager.preview_progress(request_id)["phase"], "fetch")
            self.assertEqual(manager.preview_progress("b" * 32), {})
            raise RuntimeError("运行环境不可用或操作超时") from subprocess.TimeoutExpired("git", 120)

        manager._start_preview = Mock(side_effect=fail)
        with self.assertRaisesRegex(RuntimeError, "Git.*超时"):
            manager.start_preview({"kind": "pr", "number": 99}, request_id=request_id)
        self.assertEqual(manager.preview_progress(request_id), {})

    def test_startup_health_distinguishes_process_exit_and_timeout(self):
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        url = "http://127.0.0.1:19001"
        with patch("server.mobile_manager._health_probe", return_value=True) as health:
            self.assertIn("退出码 1", MobileManager._wait_preview_health(url, 60, Mock(poll=Mock(return_value=1))))
            health.assert_not_called()
            process = Mock(poll=Mock(return_value=None))
            self.assertEqual(MobileManager._wait_preview_health(url, 60, process), "")
            self.assertIn("健康检查超时", MobileManager._wait_preview_health(url, 0, process))

    def test_repeat_pr_preview_checks_remote_head_before_skipping_fetch(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        target = {"kind": "pr", "number": 99}
        cached = "a" * 40
        manager.preview = {"target": target, "commit": cached}
        manager._github_repo = Mock(return_value="owner/repo")
        manager._run = Mock(return_value=Mock(stdout=cached.encode() + b"\n"))
        manager._git = Mock(return_value=Mock(returncode=0))
        manager._resolve_target = Mock(return_value="b" * 40)

        self.assertEqual(manager._resolve_preview_target(target, None), cached)
        manager._resolve_target.assert_not_called()

        manager._run.return_value.stdout = b"b" * 40
        self.assertEqual(manager._resolve_preview_target(target, None), "b" * 40)
        manager._resolve_target.assert_called_once_with(target, None)

        manager._run.side_effect = RuntimeError("GitHub API unavailable")
        self.assertEqual(manager._resolve_preview_target(target, None), "b" * 40)
        self.assertEqual(manager._resolve_target.call_count, 2)

    def test_running_preview_resolves_latest_source_before_reusing_lease(self):
        from threading import RLock
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager.lock = RLock()
        manager.root = Path("/checkout")
        target = {"kind": "local", "session_id": "a" * 32}
        manager.preview = {"status": "running", "target": target, "commit": "old", "tree": "same-tree"}
        manager._resolve_target = Mock(return_value="new")
        manager._git = Mock(return_value=Mock(stdout=b"same-tree\n"))
        manager.preview_status = Mock(return_value={"status": "running"})
        with patch("server.mobile_manager.checkout_is_clean", return_value=True):
            self.assertEqual(manager.start_preview(target, Path("/source")), {"status": "running"})
        manager._resolve_target.assert_called_once_with(target, Path("/source"))

    def test_preview_and_formal_sessions_coexist_on_the_same_host(self):
        from fastapi import FastAPI, Request, Response
        from fastapi.testclient import TestClient
        from server.auth import RelayAuth
        from server.mobile_preview import PreviewBrowserIsolation

        def app_for(secret):
            app = FastAPI()
            auth = RelayAuth(secret)

            @app.post("/relay/session")
            def session(request: Request, response: Response):
                auth.set_session_cookie(response, request)

            @app.get("/relay/health")
            def health(request: Request):
                return auth.authorized(request)

            return app

        formal = TestClient(app_for("formal"), base_url="http://127.0.0.1:18788")
        preview = TestClient(PreviewBrowserIsolation(app_for("preview")), base_url="http://127.0.0.1:18790")
        self.assertEqual(formal.post("/relay/session").status_code, 200)
        original = formal.cookies["sienna_session"]
        preview.cookies = formal.cookies
        self.assertFalse(preview.get("/relay/health").json())
        response = preview.post("/relay/session")
        self.assertTrue(response.headers["set-cookie"].startswith("sienna_preview_session="))
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["content-security-policy"], "worker-src 'none'")
        self.assertTrue(preview.get("/relay/health").json())
        formal.cookies = preview.cookies
        self.assertEqual(formal.cookies["sienna_session"], original)
        self.assertTrue(formal.get("/relay/health").json())


class LocalDeploymentBaseTest(unittest.TestCase):
    def test_local_source_must_include_the_running_base(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        base, deployed, candidate = "a" * 40, "b" * 40, "c" * 40
        manager.history = [{"deployed_commit": deployed, "local_base_commit": base}]
        project = Path("/projects/example")
        manager._git = Mock(side_effect=[Mock(stdout=candidate.encode()), Mock(returncode=1)])
        with self.assertRaisesRegex(RuntimeError, "未包含正式运行版本"):
            manager._local_deploy_base(deployed, project)
        manager._git.assert_called_with("merge-base", "--is-ancestor", base, candidate, allow_failure=True)

        manager._git.side_effect = [Mock(stdout=candidate.encode()), Mock(returncode=0)]
        self.assertEqual(manager._local_deploy_base(deployed, project), candidate)

    def test_local_source_cannot_overlap_a_protected_directory(self):
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            manager = MobileManager.__new__(MobileManager)
            manager.home = Path(directory)
            manager.root = manager.home / "formal"
            manager.data_dir = manager.home / "data"
            for path in (manager.root, manager.data_dir, manager.home / "previews"):
                path.mkdir()
                with self.assertRaisesRegex(ValueError, "重叠"):
                    manager.local_source(path)


class NativeVersionControlTest(unittest.TestCase):
    def test_merge_requires_exact_reviewed_head_and_clean_github_state(self):
        from unittest.mock import Mock
        from subprocess import CompletedProcess
        from contextlib import nullcontext
        from server.mobile_manager import MobileManager
        import json

        manager = MobileManager.__new__(MobileManager)
        manager._version_maintenance = lambda _label, **kwargs: nullcontext({})
        manager._save_state = Mock()
        manager.state = {}
        manager._github_repo = Mock(return_value="owner/repo")
        sha = "a" * 40
        pr = {"state": "open", "draft": False, "mergeable": True, "mergeable_state": "clean",
              "base": {"ref": "main"}, "head": {"sha": sha}}
        response = lambda obj: CompletedProcess([], 0, stdout=json.dumps(obj).encode())
        manager._run = Mock(side_effect=[response(pr), response({"merged": True, "sha": "b" * 40})])
        self.assertTrue(manager.merge_pull(97, sha)["ok"])
        self.assertIn(f"sha={sha}", manager._run.call_args.args[0])
        self.assertIn("merge_method=merge", manager._run.call_args.args[0])
        for altered in ({**pr, "mergeable": False}, {**pr, "draft": True},
                        {**pr, "mergeable_state": "blocked"},
                        {**pr, "head": {"sha": "c" * 40}},
                        {**pr, "base": {"ref": "other"}}):
            manager._run = Mock(return_value=response(altered))
            with self.assertRaises(RuntimeError):
                manager.merge_pull(97, sha)
            self.assertEqual(manager._run.call_count, 1)

    def test_merge_retries_transient_detail_reads_but_never_repeats_the_write(self):
        import json
        from contextlib import nullcontext
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        sha = "a" * 40
        path = "repos/owner/repo/pulls/97"
        details = subprocess.CompletedProcess([], 0, stdout=json.dumps({
            "state": "open", "draft": False, "mergeable": True, "mergeable_state": "clean",
            "base": {"ref": "main"}, "head": {"sha": sha},
        }).encode())
        timeout = subprocess.TimeoutExpired("gh", 45)
        gateway_error = subprocess.CompletedProcess([], 1, stderr=b"gh: HTTP 503")
        denied = subprocess.CompletedProcess([], 1, stderr=b"gh: HTTP 403")
        for responses, reads, writes, delays, error in (
            ([timeout, gateway_error, details, timeout], 3, 1, [3, 10], "gh 命令超过 60 秒"),
            ([timeout, timeout, timeout], 3, 0, [3, 10], "gh 命令超过 45 秒"),
            ([denied], 1, 0, [], "身份验证或访问权限失败"),
        ):
            with self.subTest(error=error), patch("server.mobile_manager.time.sleep") as sleep:
                manager = MobileManager.__new__(MobileManager)
                manager.root = Path("/work")
                manager._version_maintenance = lambda _label, **kwargs: nullcontext({})
                manager._save_state = Mock()
                manager._env = Mock(return_value={})
                manager._github_repo = Mock(return_value="owner/repo")
                manager.command_runner = Mock(side_effect=responses)

                with self.assertRaisesRegex(RuntimeError, error):
                    manager.merge_pull(97, sha)

                self.assertEqual([call.args[0] for call in sleep.call_args_list], delays)
                self.assertEqual(
                    [(call.args[0], call.kwargs["timeout"]) for call in manager.command_runner.call_args_list],
                    [(["gh", "api", path], 45)] * reads + [
                        (["gh", "api", "--method", "PUT", f"{path}/merge",
                          "-f", f"sha={sha}", "-f", "merge_method=merge"], 60),
                    ] * writes,
                )

    def test_workspace_sync_preserves_named_branch_with_unique_commit(self):
        from unittest.mock import Mock
        from contextlib import nullcontext
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            git = lambda *args: subprocess.check_output(["git", *args], cwd=source, stderr=subprocess.DEVNULL).decode().strip()
            git("init", "-b", "main")
            git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "main")
            main = git("rev-parse", "HEAD")
            git("checkout", "-b", "development")
            git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "unique")
            unique = git("rev-parse", "HEAD")

            manager = MobileManager.__new__(MobileManager)
            manager.root = source
            manager.command_runner = subprocess.run
            manager._env = Mock(return_value=os.environ.copy())
            manager._version_maintenance = lambda _label, **kwargs: nullcontext({})
            manager._save_state = Mock()
            manager.state = {}
            manager._shared_checkout = Mock(return_value=source)
            manager._fetch_main = Mock(return_value=main)

            self.assertTrue(manager.sync_workspace(str(source))["ok"])
            self.assertEqual(git("branch", "--show-current"), "main")
            self.assertEqual(git("rev-parse", "development"), unique)

    def test_workspace_sync_reuses_latest_main_from_formal_checkout(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        main, previous = "a" * 40, "b" * 40
        manager = MobileManager.__new__(MobileManager)
        manager.root = Path("/formal")
        source = Path("/development")
        git_result = lambda output: subprocess.CompletedProcess([], 0, stdout=output.encode())
        manager._git = Mock(side_effect=[git_result(f"{main}\trefs/heads/main\n"), git_result(previous),
                                         git_result(""), git_result("")])
        manager._has_commit = Mock(side_effect=[False, True, False])
        manager._is_ancestor = Mock(return_value=True)

        self.assertEqual(manager._fetch_main(source), main)
        manager._git.assert_any_call("fetch", "--no-tags", "--no-write-fetch-head", "/formal", main,
                                     cwd=source, timeout=120)
        manager._git.assert_called_with("update-ref", "refs/remotes/origin/main", main, previous, cwd=source)

    def test_dirty_workspace_names_blocking_files(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager.local_source = Mock(return_value=Path("/work"))
        manager._github_repo = Mock(return_value="owner/repo")
        manager._git = Mock(side_effect=[
            subprocess.CompletedProcess([], 0, stdout=b"/work\n"),
            subprocess.CompletedProcess([], 0, stdout=b" M tracked.py\n?? new file.txt\n"),
        ])
        with self.assertRaisesRegex(RuntimeError, r"(?s)未提交修改.*tracked.py.*new file.txt"):
            manager._shared_checkout("/work")

    def test_status_refreshes_previous_dirty_workspace_failure(self):
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager.project_root = "/work"
        manager.local_source = Mock(return_value=Path("/work"))
        manager.history = []
        previous = {
            "status": "failed", "workspace": True,
            "message": "同步开发工作区失败：开发工作区有未提交修改，无法切换或清理：\n M old.py",
        }
        manager.state = {"maintenance": previous}
        manager._head = Mock(return_value="a" * 40)
        manager._branch = Mock(return_value="main")
        manager._git = Mock(side_effect=lambda *args, **kwargs: subprocess.CompletedProcess(
            [], 0, stdout=b" M new.py\n" if "status" in args else b"",
        ))

        message = manager.status()["maintenance"]["message"]
        self.assertIn("new.py", message)
        self.assertNotIn("old.py", message)
        manager._git.return_value = subprocess.CompletedProcess([], 0, stdout=b"")
        manager._git.side_effect = None
        self.assertIn("当前工作区已干净", manager.status()["maintenance"]["message"])
        self.assertIn("old.py", previous["message"])

    def test_batch_cleanup_plan_excludes_open_occupied_and_diverged_branches(self):
        import json
        from unittest.mock import Mock, patch
        from urllib.parse import parse_qs, urlsplit
        from server.mobile_manager import MobileManager

        main, merged, independent = ("a" * 40, "b" * 40, "c" * 40)
        manager = MobileManager.__new__(MobileManager)
        manager.root = Path("/work")
        manager._shared_checkout = Mock(return_value=Path("/work"))
        manager._github_repo = Mock(return_value="owner/repo")
        manager._head = Mock(return_value=main)
        manager.port = 18788
        manager._is_ancestor = Mock(side_effect=lambda _source, revision, _main: revision != independent)
        eligible = "feat/eligible+one"
        names = [eligible, "open", "occupied", "diverged", "a-refused", "b-malformed"]
        local_only = "z-local-only"
        outputs = [
            f"{main}\trefs/heads/main\n" + "".join(f"{merged}\trefs/heads/{name}\n" for name in names),
            "refs/heads/main\n", f"{main}\n",
            f"refs/heads/diverged {independent}\nrefs/heads/{local_only} {merged}\n",
            "branch refs/heads/occupied\n",
        ]
        manager._git = Mock(side_effect=[subprocess.CompletedProcess([], 0, stdout=out.encode()) for out in outputs * 2])
        pulls = {
            name: [{"state": "closed", "merged_at": "timestamp", "base": {"ref": "main"},
                    "head": {"ref": name, "sha": merged, "repo": {"full_name": "owner/repo"}}}]
            for name in [*names, local_only]
        }
        pulls["open"].append({**pulls["open"][0], "state": "open", "merged_at": None})
        pulls[local_only].append({
            **pulls[local_only][0], "state": "open", "merged_at": None,
            "head": {**pulls[local_only][0]["head"], "repo": {"full_name": "owner/fork"}},
        })
        requested = []

        def run(args, **kwargs):
            self.assertEqual(args[:4], ["gh", "api", "--paginate", "--slurp"])
            endpoint = urlsplit(args[-1])
            self.assertEqual(endpoint.path, "repos/owner/repo/pulls")
            query = parse_qs(endpoint.query)
            owner, name = query["head"][0].split(":", 1)
            self.assertEqual(owner, "owner")
            state = query["state"][0]
            requested.append((name, state))
            if name == "a-refused":
                raise RuntimeError("GitHub 查询失败")
            if name == "b-malformed":
                return subprocess.CompletedProcess(args, 0, stdout=b'{"unexpected":"response"}')
            pages = [[pr] for pr in pulls[name] if state == "all" or pr["state"] == state]
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(pages or [[]]).encode())

        manager._run = Mock(side_effect=run)
        with patch("server.mobile_manager._health_probe", return_value=True):
            _, plan, _ = manager._cleanup_candidates("/work")
            self.assertEqual(plan, [
                {"name": eligible, "local": None, "remote": merged, "merged_head": merged},
                {"name": local_only, "local": merged, "remote": None, "merged_head": merged},
            ])
            self.assertCountEqual(requested, [
                ("a-refused", "all"), ("b-malformed", "all"), (eligible, "all"), ("open", "all"), (local_only, "all"),
            ])
            pulls[eligible].append({**pulls[eligible][0], "state": "open", "merged_at": None})
            requested.clear()
            confirmed = [dict(plan[0], name="a-refused"), *plan]
            _, verified, existing = manager._cleanup_candidates("/work", confirmed=confirmed)
        self.assertEqual(verified, [plan[1]])
        self.assertIn("refs/heads/a-refused", existing)
        self.assertCountEqual(requested, [("a-refused", "open"), (eligible, "open"), (local_only, "open")])

    def test_batch_cleanup_reports_partial_result_and_rejects_changed_ref(self):
        from contextlib import nullcontext
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager._version_maintenance = lambda _label, **kwargs: nullcontext(kwargs["feedback"])
        manager._save_state = Mock()
        sha = "a" * 40
        old = {"name": "merged", "local": None, "remote": sha}
        changed = {"name": "changed", "local": sha, "remote": None}
        manager._cleanup_candidates = Mock(return_value=(Path("/work"), [old], {"refs/heads/merged", "refs/heads/changed"}))
        manager._git = Mock()
        feedback = {"branches": [{"name": row["name"], "status": "waiting"} for row in (old, changed)]}

        manager._cleanup_confirmed("/work", [old, changed], feedback)

        manager._git.assert_called_once_with("push", f"--force-with-lease=refs/heads/merged:{sha}",
                                             "origin", ":refs/heads/merged", cwd=Path("/work"), timeout=120)
        self.assertEqual([branch["status"] for branch in feedback["branches"]], ["completed", "failed"])
        self.assertIn("分支状态已改变", feedback["branches"][1]["message"])

    def test_cleanup_read_retries_only_transient_errors_and_reports_progress(self):
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager._save_state = Mock()
        timeout = RuntimeError("gh 命令超过 180 秒")
        timeout.__cause__ = subprocess.TimeoutExpired("gh", 180)
        read = Mock(side_effect=[timeout, timeout, "ok"])
        feedback = {}
        with patch("server.mobile_manager.time.sleep") as sleep:
            self.assertEqual(manager._retry_github_read(read, "查询 PR 记录失败", feedback), "ok")
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [3, 10])
        self.assertEqual(read.call_count, 3)
        self.assertIn("第 3/3 次", feedback["message"])
        denied = Mock(side_effect=RuntimeError("身份验证或访问权限失败"))
        with patch("server.mobile_manager.time.sleep") as sleep:
            with self.assertRaises(RuntimeError):
                manager._retry_github_read(denied, "查询 PR 记录失败", feedback)
            sleep.assert_not_called()
        self.assertEqual(denied.call_count, 1)

    def test_cleanup_remote_timeout_checks_result_before_repeating_delete(self):
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        source = Path("/work")
        ref = "refs/heads/merged"
        sha = "a" * 40
        reviewed = {"name": "merged", "local": None, "remote": sha, "merged_head": sha}
        timeout = RuntimeError("git 命令超过 120 秒")
        timeout.__cause__ = subprocess.TimeoutExpired("git", 120)
        for scenario in ("gone", "same", "changed"):
            with self.subTest(scenario=scenario), patch("server.mobile_manager.time.sleep"):
                manager = MobileManager.__new__(MobileManager)
                manager._save_state = Mock()
                manager._git = Mock(side_effect=[timeout, None])
                fresh = (source, [], set()) if scenario == "gone" else (
                    source, [reviewed] if scenario == "same" else [], {ref}
                )
                manager._cleanup_candidates = Mock(return_value=fresh)
                feedback = {}
                if scenario == "changed":
                    with self.assertRaisesRegex(RuntimeError, "分支状态已改变"):
                        manager._cleanup_delete_remote(source, reviewed, reviewed, feedback)
                else:
                    result = manager._cleanup_delete_remote(source, reviewed, reviewed, feedback)
                    self.assertEqual(result["remote"], None if scenario == "gone" else sha)
                self.assertEqual(manager._git.call_count, 2 if scenario == "same" else 1)
                manager._cleanup_candidates.assert_called_once_with(source, confirmed=[reviewed], feedback=feedback)
                for call in manager._git.call_args_list:
                    self.assertEqual(call.args, ("push", f"--force-with-lease={ref}:{sha}", "origin", f":{ref}"))
                    self.assertEqual(call.kwargs["timeout"], 120)

    def test_cleanup_deletes_unchanged_local_branch_when_approved_remote_is_already_gone(self):
        import json
        from contextlib import nullcontext
        from unittest.mock import Mock, patch
        from server.mobile_manager import MobileManager

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=source, stderr=subprocess.DEVNULL).decode().strip()

            git("init", "-b", "main")
            git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "main")
            git("branch", "merged")
            main = git("rev-parse", "HEAD")

            def run(args, **options):
                if "ls-remote" in args:
                    return subprocess.CompletedProcess(args, 0, stdout=f"{main}\trefs/heads/main\n".encode())
                if args[:2] == ["gh", "api"]:
                    return subprocess.CompletedProcess(args, 0, stdout=json.dumps([[
                        {"state": "closed", "merged_at": "timestamp", "base": {"ref": "main"},
                         "head": {"ref": "merged", "sha": main, "repo": {"full_name": "owner/repo"}}},
                    ]]).encode())
                self.assertNotIn("push", args)
                return subprocess.run(args, **options)

            manager = MobileManager.__new__(MobileManager)
            manager.root = source
            manager.port = 18788
            manager.command_runner = run
            manager._env = Mock(return_value=os.environ.copy())
            manager._github_repo = Mock(return_value="owner/repo")
            manager._shared_checkout = Mock(return_value=source)
            manager._version_maintenance = lambda _label, **kwargs: nullcontext(kwargs["feedback"])
            manager._save_state = Mock()
            confirmed = [{"name": "merged", "local": main, "remote": main},
                         {"name": "already-gone", "local": None, "remote": main}]
            feedback = {"branches": [{"name": branch["name"], "status": "waiting"} for branch in confirmed]}

            with patch("server.mobile_manager._health_probe", return_value=True):
                manager._cleanup_confirmed(str(source), confirmed, feedback)

            self.assertEqual(git("branch", "--list", "merged"), "")
            self.assertEqual([branch["status"] for branch in feedback["branches"]], ["completed", "completed"])
            self.assertIn("远程分支已不存在", feedback["branches"][0]["message"])

    def test_cleanup_stops_waiting_rows_if_confirmation_cannot_be_rechecked(self):
        from threading import RLock
        from unittest.mock import Mock
        from server.mobile_manager import MobileManager

        manager = MobileManager.__new__(MobileManager)
        manager.lock = manager.job_lock = RLock()
        manager._save_state = Mock()
        manager._cleanup_candidates = Mock(side_effect=RuntimeError("GitHub 连接失败"))
        confirmed = [{"name": "merged", "local": "a" * 40, "remote": None}]
        feedback = {"status": "running", "branches": [{"name": "merged", "status": "waiting"}]}

        with self.assertLogs("server.mobile_manager", level="ERROR"):
            manager._cleanup_confirmed("/work", confirmed, feedback)

        self.assertEqual(feedback["status"], "failed")
        self.assertIn("GitHub 连接失败", feedback["message"])
        self.assertEqual(feedback["branches"][0]["status"], "interrupted")

    def test_cleanup_refuses_nonmerged_or_cross_repository_pr(self):
        from unittest.mock import Mock
        from contextlib import nullcontext
        from server.mobile_manager import MobileManager
        manager = MobileManager.__new__(MobileManager)
        manager._version_maintenance = lambda _label, **kwargs: nullcontext({})
        manager._shared_checkout = Mock()
        for pr in ({"merged": False}, {"merged": True, "head": {"repo": {"full_name": "other/repo"}}}):
            manager._pull_details = Mock(return_value=("owner/repo", "", pr))
            with self.assertRaises(RuntimeError):
                manager.cleanup_pull(97, "a" * 40, "/example")
        manager._shared_checkout.assert_not_called()


class MainUpdateTest(unittest.TestCase):
    def manager(self, root):
        from server.mobile_manager import MobileManager

        return MobileManager(
            root / "code", root / "data", root / "data" / "relay.db", root
        )

    def test_healthy_latest_main_skips_backup_and_service_restart(self):
        from unittest.mock import Mock, patch

        with tempfile.TemporaryDirectory() as directory:
            manager = self.manager(Path(directory))
            main = "a" * 40
            target = {"kind": "branch", "name": "main"}
            job = manager._new_deployment(target, "已排队")
            manager.state["job"] = job
            manager._head = Mock(return_value=main)
            manager._resolve_target = Mock(return_value=main)
            manager._stop_service = Mock()
            with (patch("server.mobile_manager.checkout_is_clean", return_value=True),
                  patch("server.mobile_manager._health_probe", return_value=True),
                  patch("server.mobile_manager.backup_database") as backup):
                manager._deploy(job["id"], target, None)

            self.assertEqual(manager.progress()["job"]["status"], "skipped")
            self.assertEqual(manager.progress()["main_commit"], main)
            backup.assert_not_called()
            manager._stop_service.assert_not_called()

    def test_restarted_update_uses_deployed_commit_and_persists_cleanup_confirmation(self):
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = self.manager(root)
            main = "a" * 40
            target = {"kind": "branch", "name": "main"}
            job = first._new_deployment(target, "部署完成")
            job.update(status="completed", phase="complete", target_commit=main)
            first.state.update(job=job, update={
                "id": job["id"], "source": "/workspace", "status": "running", "phase": "deploy",
            })
            first._save_state()

            restarted = self.manager(root)
            restarted._deploy = Mock()
            restarted.sync_workspace = Mock()
            restarted.plan_cleanup = Mock(return_value={
                "plan_id": "plan", "branches": [{"name": "merged", "local": main, "remote": None}],
            })
            restarted._run_main_update(restarted.state["update"])

            restarted._deploy.assert_not_called()
            restarted.sync_workspace.assert_called_once_with("/workspace", main=main, update_id=job["id"])
            reopened = self.manager(root)
            self.assertEqual(reopened.progress()["update"]["status"], "confirm")
            self.assertEqual(reopened.progress()["update"]["plan"]["branches"][0]["name"], "merged")

    def test_sync_failure_keeps_deployment_and_stops_before_cleanup(self):
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as directory:
            manager = self.manager(Path(directory))
            job = manager._new_deployment({"kind": "branch", "name": "main"}, "正式服务已是最新 main")
            job.update(status="skipped", target_commit="a" * 40)
            update = {"id": job["id"], "source": "/workspace", "status": "running", "phase": "deploy"}
            manager.state.update(job=job, update=update)
            manager._deploy = Mock()
            manager.sync_workspace = Mock(side_effect=RuntimeError("工作区有未提交修改"))
            manager.plan_cleanup = Mock()
            with self.assertLogs("server.mobile_manager", level="ERROR"):
                manager._run_main_update(update)

            manager._deploy.assert_not_called()
            manager.plan_cleanup.assert_not_called()
            self.assertEqual(manager.progress()["job"]["status"], "skipped")
            self.assertEqual(manager.progress()["update"]["phase"], "sync")
            self.assertEqual(manager.progress()["update"]["status"], "failed")
