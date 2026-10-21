"""Isolated gateway guard checks against the current Xinchao 3.3.9 file."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("install_gateway_guard.py")
SPEC = importlib.util.spec_from_file_location("native_gateway_guard", SCRIPT)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)
XINCHAO = Path(__file__).resolve().parents[3] / "xinchao-nian-lab" / "xinchao"


class SimulatedPowerLoss(BaseException):
    pass


@unittest.skipUnless((XINCHAO / "src/mcp-protocol.js").is_file(), "Xinchao 3.3.9 source unavailable")
class GatewayGuardTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "xinchao"
        (self.root / "src").mkdir(parents=True)
        for name in ("package.json", "src/mcp-protocol.js", "src/version.js", "src/personality-store.js"):
            shutil.copyfile(XINCHAO / name, self.root / name)
        self.target = self.root / "src/mcp-protocol.js"
        self.original = self.target.read_bytes()
        self.assertEqual(guard.digest(self.original), guard.BASELINE)

    def tearDown(self):
        self.temp.cleanup()

    def test_install_repeat_rollback_retry_and_forwarding(self):
        guard.main(self.root)
        self.assertEqual(guard.digest(self.target.read_bytes()), guard.INSTALLED)
        guard.main(self.root)
        result = subprocess.run(
            ["node", "--input-type=module", "-e", """
import assert from 'node:assert/strict';
import { handleMcpMessage } from './src/mcp-protocol.js';
const forwarded = [];
const handlers = { callOb: async (name, args) => {
  forwarded.push({ name, args });
  return { content: [{ type: 'text', text: 'ok' }] };
} };
const call = async (name, args) =>
  (await handleMcpMessage({ jsonrpc: '2.0', id: 1, method: 'tools/call',
    params: { name, arguments: args } }, handlers)).body.result;
for (const args of [{ content: 'candidate' }, { promote: 'abcdef123456' },
                   { content: 'candidate', supersedes: 'abcdef123456' }]) {
  const result = await call('I', args);
  assert.equal(result.isError, true);
}
assert.equal(forwarded.length, 0);
assert.equal((await call('I', { read: true })).isError, undefined);
assert.equal((await call('grow', { content: 'synthetic' })).isError, undefined);
assert.equal((await call('sienna_i_candidate', {
  content: '我倾向先承认不确定，再继续判断。', aspect: 'patterns', review_id: 'a'.repeat(20),
})).isError, undefined);
assert.equal((await call('sienna_i_inspect', { bucket_id: 'b'.repeat(12) })).isError, undefined);
assert.equal((await call('sienna_i_promote', {
  promote: 'b'.repeat(12), content: '我倾向先承认不确定，再继续判断。',
  supersedes: '', review_id: 'a'.repeat(20),
})).isError, undefined);
for (const [name, args] of [
  ['sienna_i_candidate', { content: 'too short', aspect: 'patterns', review_id: 'bad' }],
  ['sienna_i_candidate', { content: '我倾向先承认不确定，再继续判断。', aspect: 'patterns', review_id: 'a'.repeat(20), supersedes: 'b'.repeat(12) }],
  ['sienna_i_inspect', { bucket_id: 'wrong' }],
  ['sienna_i_promote', { promote: 'b'.repeat(12), content: '我倾向先承认不确定，再继续判断。', supersedes: 'wrong', review_id: 'a'.repeat(20) }],
]) assert.equal((await call(name, args)).isError, true);
assert.deepEqual(forwarded.map((item) => item.name), ['I', 'grow', 'I', 'I', 'I']);
assert.deepEqual(forwarded[2].args, { content: '我倾向先承认不确定，再继续判断。', aspect: 'patterns' });
assert.deepEqual(forwarded[3].args, { inspect: 'b'.repeat(12) });
assert.deepEqual(forwarded[4].args, { promote: 'b'.repeat(12), content: '我倾向先承认不确定，再继续判断。', supersedes: '' });
"""],
            cwd=self.root, capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        backup = self.root / "baseline.js"
        backup.write_bytes(self.original)
        guard.main(self.root, backup)
        self.assertEqual(self.target.read_bytes(), self.original)
        guard.main(self.root)
        self.assertEqual(guard.digest(self.target.read_bytes()), guard.INSTALLED)

    def test_wrong_version_hash_and_interruption_fail_closed(self):
        package = self.root / "package.json"
        original_package = package.read_bytes()
        package.write_text('{"version": "3.3.10"}', encoding="utf-8")
        with self.assertRaises(SystemExit):
            guard.main(self.root)
        package.write_bytes(original_package)
        self.target.write_bytes(self.original + b"\n")
        with self.assertRaises(SystemExit):
            guard.main(self.root)
        self.target.write_bytes(self.original)

        from atomic_install import _replace_target

        def interrupted(directory, target, entry):
            _replace_target(directory, target, entry)
            raise SimulatedPowerLoss()

        with patch("atomic_install._replace_target", side_effect=interrupted), self.assertRaises(SimulatedPowerLoss):
            guard.main(self.root)
        guard.main(self.root)
        self.assertEqual(guard.digest(self.target.read_bytes()), guard.INSTALLED)


if __name__ == "__main__":
    unittest.main()
