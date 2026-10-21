"""Install or roll back the breath_reliable allow-list change on Xinchao 3.3.9."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys

from atomic_install import TransactionError, apply_transaction, recover_pending


BASELINE = {
    "src/mcp-protocol.js": "8527cfd3537ac5c5566df5092202d63e675df271cff74d884d107239b5d6dc5f",
    "test/mcp-protocol-integration.test.js": "5dbab593e880e353a7e5e303e3a402e477ef88adab3edbeebf0d1e2e8199e3ac",
}
SOURCE_EDITS = (
    (
        "'breath', 'breath_search', 'diary_write'",
        "'breath', 'breath_search', 'breath_reliable', 'diary_write'",
    ),
    (
        "  breath_search: { title: '检索记忆', description: '只读检索相关长期记忆；可返回稳定 bucket ID，用于写入前保守查重。相似不等于同一事件，不可仅凭相似结果覆盖或合并旧记忆。' },\n",
        "  breath_search: { title: '检索记忆', description: '只读检索相关长期记忆；可返回稳定 bucket ID，用于写入前保守查重。相似不等于同一事件，不可仅凭相似结果覆盖或合并旧记忆。' },\n"
        "  breath_reliable: { title: '可靠检索记忆', description: '仅供自动召回：返回版本化机器合同，逐桶标明证据准入；语义相关只证明检索相关性，不证明历史事实。' },\n",
    ),
)
TEST_EDITS = (
    (
        "      { name: 'breath_search', description: 'search', inputSchema: { type: 'object' } },\n",
        "      { name: 'breath_search', description: 'search', inputSchema: { type: 'object' } },\n"
        "      { name: 'breath_reliable', description: 'reliable', inputSchema: { type: 'object' } },\n",
    ),
    (
        "  assert.ok(names.includes('breath_search'));\n",
        "  assert.ok(names.includes('breath_search'));\n"
        "  assert.ok(names.includes('breath_reliable'));\n",
    ),
    (
        "test('AI can submit one complete monthly personality reflection through MCP', async () => {\n",
        "test('breath_reliable forwards the machine contract unchanged', async () => {\n"
        "  const args = { query: '共同决定', max_results: 3 };\n"
        "  const contract = { schema: 1, tool: 'breath_reliable', mode: 'automatic', results: [] };\n"
        "  const receipt = { content: [{ type: 'text', text: JSON.stringify(contract) }] };\n"
        "  const result = await handleMcpMessage(request('tools/call', { name: 'breath_reliable', arguments: args }), {\n"
        "    callOb: async (name, received) => {\n"
        "      assert.equal(name, 'breath_reliable');\n"
        "      assert.deepEqual(received, args);\n"
        "      return { result: receipt };\n"
        "    },\n"
        "  });\n"
        "  assert.deepEqual(result.body.result, receipt);\n"
        "});\n\n"
        "test('AI can submit one complete monthly personality reflection through MCP', async () => {\n",
    ),
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def transform(text: str, edits: tuple[tuple[str, str], ...], reverse: bool) -> str:
    for before, after in edits:
        old, new = (after, before) if reverse else (before, after)
        if "\r\n" in text:
            old = old.replace("\n", "\r\n")
            new = new.replace("\n", "\r\n")
        if text.count(old) != 1:
            raise ValueError("Gateway patch anchor is not unique")
        text = text.replace(old, new)
    return text


def current_state(root: Path) -> tuple[str, bytes, bytes]:
    source = root / "src/mcp-protocol.js"
    tests = root / "test/mcp-protocol-integration.test.js"
    source_bytes = source.read_bytes()
    test_bytes = tests.read_bytes()
    if all(digest(root / name) == expected for name, expected in BASELINE.items()):
        try:
            desired_source = transform(source_bytes.decode("utf-8"), SOURCE_EDITS, False)
            desired_tests = transform(test_bytes.decode("utf-8"), TEST_EDITS, False)
        except (UnicodeDecodeError, ValueError) as exc:
            raise SystemExit(f"Gateway baseline cannot be patched safely: {exc}") from None
        return "baseline", desired_source.encode("utf-8"), desired_tests.encode("utf-8")
    try:
        restored_source = transform(source_bytes.decode("utf-8"), SOURCE_EDITS, True).encode("utf-8")
        restored_tests = transform(test_bytes.decode("utf-8"), TEST_EDITS, True).encode("utf-8")
    except (UnicodeDecodeError, ValueError):
        raise SystemExit("Xinchao reliable retrieval state is incomplete or unrecognized") from None
    if (
        hashlib.sha256(restored_source).hexdigest() != BASELINE["src/mcp-protocol.js"]
        or hashlib.sha256(restored_tests).hexdigest()
        != BASELINE["test/mcp-protocol-integration.test.js"]
    ):
        raise SystemExit("Xinchao reliable retrieval state is incomplete or unrecognized")
    return "installed", restored_source, restored_tests


def main(root: Path, reverse: bool) -> None:
    package = root / "package.json"
    if '"version": "3.3.9"' not in package.read_bytes().decode("utf-8"):
        raise SystemExit("Unsupported Xinchao version; expected 3.3.9")
    recovered = recover_pending(root)
    source = root / "src/mcp-protocol.js"
    tests = root / "test/mcp-protocol-integration.test.js"
    state, desired_source, desired_tests = current_state(root)
    if state == ("baseline" if reverse else "installed"):
        if recovered != "none":
            print(f"Recovered prior Xinchao transaction: {recovered}")
        print("Xinchao reliable retrieval v1 already " + ("rolled back" if reverse else "installed"))
        return
    operation = "Xinchao reliable retrieval rollback" if reverse else "Xinchao reliable retrieval install"
    apply_transaction(
        root,
        operation,
        [(source, desired_source), (tests, desired_tests)],
    )
    expected_state = "baseline" if reverse else "installed"
    if current_state(root)[0] != expected_state:
        raise TransactionError(f"{operation} committed but final state is invalid")
    if recovered != "none":
        print(f"Recovered prior Xinchao transaction: {recovered}")
    print("Xinchao reliable retrieval v1 " + ("rolled back" if reverse else "installed"))


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != "--rollback"):
        raise SystemExit("usage: install_gateway.py <xinchao-package> [--rollback]")
    try:
        main(Path(sys.argv[1]).resolve(), len(sys.argv) == 3)
    except TransactionError as exc:
        raise SystemExit(str(exc)) from None
