import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server.xinchao_bridge_runner import native_bridge_command, run_native_bridge


class NativeBridgeCommandTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        cli = self.root / "vendor" / "xinchao-nian" / "bridge" / "src" / "cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// upstream bridge entry", encoding="utf-8")
        self.env = {
            "XINCHAO_BRIDGE_MACHINE_TOKEN": "m" * 32,
            "XINCHAO_BRIDGE_WEBHOOK_TOKEN": "w" * 32,
            "XINCHAO_URL": "http://127.0.0.1:18110",
            "RELAY_PORT": "8787",
        }

    def test_reuses_original_cli_and_native_webhook_transport(self):
        command = native_bridge_command(self.root, self.env, node="node")
        self.assertIsNotNone(command)
        args, child_env, cwd = command
        self.assertEqual(args, ["node", str(self.root / "vendor/xinchao-nian/bridge/src/cli.js"), "run"])
        self.assertEqual(cwd, self.root / "vendor/xinchao-nian/bridge")
        self.assertEqual(child_env["XINCHAO_BRIDGE_INJECTOR_MODE"], "webhook")
        self.assertEqual(child_env["XINCHAO_BRIDGE_WEBHOOK_URL"], "http://127.0.0.1:8787/xinchao/wake")
        self.assertEqual(child_env["XINCHAO_BRIDGE_ACCEPT_SELF_SIGNALS"], "true")
        self.assertEqual(child_env["XINCHAO_BRIDGE_MACHINE_TOKEN"], "m" * 32)
        self.assertEqual(child_env["XINCHAO_BRIDGE_WEBHOOK_TOKEN"], "w" * 32)

    def test_no_worker_when_disabled_or_credentials_are_missing(self):
        self.assertIsNone(native_bridge_command(self.root, {}, node="node"))
        self.assertIsNone(native_bridge_command(
            self.root, {**self.env, "XINCHAO_BRIDGE_AUTOSTART": "false"}, node="node",
        ))
        self.assertIsNone(native_bridge_command(
            self.root, {**self.env, "XINCHAO_BRIDGE_WEBHOOK_TOKEN": "m" * 32}, node="node",
        ))


class NativeBridgeLifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_cancellation_stops_upstream_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli = root / "vendor" / "xinchao-nian" / "bridge" / "src" / "cli.js"
            cli.parent.mkdir(parents=True)
            cli.write_text("// upstream bridge entry", encoding="utf-8")
            env = {
                "XINCHAO_BRIDGE_MACHINE_TOKEN": "m" * 32,
                "XINCHAO_BRIDGE_WEBHOOK_TOKEN": "w" * 32,
            }
            started = asyncio.Event()

            class FakeProcess:
                pid = 123
                returncode = None

                def __init__(self):
                    self.done = asyncio.Event()
                    self.terminated = False

                async def wait(self):
                    await self.done.wait()
                    return self.returncode

                def terminate(self):
                    self.terminated = True
                    self.returncode = 0
                    self.done.set()

                def kill(self):
                    self.terminate()

            proc = FakeProcess()

            async def launch(*_args, **_kwargs):
                started.set()
                return proc

            with (
                patch("server.xinchao_bridge_runner.shutil.which", return_value="node"),
                patch("server.xinchao_bridge_runner.asyncio.create_subprocess_exec", side_effect=launch),
            ):
                task = asyncio.create_task(run_native_bridge(root, env))
                await asyncio.wait_for(started.wait(), timeout=1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertTrue(proc.terminated)


if __name__ == "__main__":
    unittest.main()
