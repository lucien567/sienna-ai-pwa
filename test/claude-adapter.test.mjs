import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import test from "node:test";
import { createClaudeAdapter } from "../backend/server.mjs";

test("Claude CLI provider starts and resumes one Claude Code session", async () => {
  const calls = [];
  const spawnProcess = (command, args, options) => {
    calls.push({ command, args, options });
    const child = new EventEmitter();
    child.stdout = new PassThrough();
    child.stderr = new PassThrough();
    child.kill = () => {};
    queueMicrotask(() => {
      child.stdout.end(JSON.stringify({
        result: calls.length === 1 ? "第一条回复" : "第二条回复",
        session_id: "claude-session-1",
      }));
      child.emit("close", 0);
    });
    return child;
  };
  const adapter = createClaudeAdapter({
    provider: "cli",
    bin: "claude-test",
    model: "sonnet",
  }, { spawnProcess });

  const first = await adapter.reply("第一条", null, true, "PRIVATE", [], "SHARED");
  const second = await adapter.reply("第二条", first.threadId, false);

  assert.deepEqual(first, { text: "第一条回复", threadId: "claude-session-1" });
  assert.deepEqual(second, { text: "第二条回复", threadId: "claude-session-1" });
  assert.equal(calls[0].command, "claude-test");
  assert.ok(calls[0].args.includes("--output-format"));
  assert.ok(calls[0].args.includes("--append-system-prompt"));
  assert.match(calls[0].args.at(-2), /PRIVATE/);
  assert.match(calls[0].args.at(-2), /SHARED/);
  assert.equal(calls[0].args.at(-1), "第一条");
  assert.deepEqual(calls[1].args.slice(calls[1].args.indexOf("--resume"), -1), ["--resume", "claude-session-1"]);
  assert.equal(calls[1].args.at(-1), "第二条");
});

test("Claude API provider uses configured endpoint, key, model, and history", async () => {
  let request;
  const fetchImpl = async (url, options) => {
    request = { url, options, body: JSON.parse(options.body) };
    return new Response(JSON.stringify({
      content: [{ type: "text", text: "API 回复" }],
    }), { status: 200, headers: { "content-type": "application/json" } });
  };
  const adapter = createClaudeAdapter({
    provider: "api",
    baseUrl: "https://gateway.example.test/anthropic/v1/",
    apiKey: "private-test-key",
    model: "third-party-claude-model",
  }, { fetchImpl });

  const result = await adapter.reply("现在的问题", null, true, "PRIVATE", [], "SHARED", {
    conversationId: "api-chat",
    history: [
      { from: "human", text: "之前的问题" },
      { from: "ai", text: "之前的回答" },
    ],
  });

  assert.equal(adapter.memoryPerReply, true);
  assert.deepEqual(result, { text: "API 回复", threadId: "claude-api:api-chat" });
  assert.equal(request.url, "https://gateway.example.test/anthropic/v1/messages");
  assert.equal(request.options.headers.Authorization, "Bearer private-test-key");
  assert.equal(request.options.headers["x-api-key"], "private-test-key");
  assert.equal(request.body.model, "third-party-claude-model");
  assert.match(request.body.system, /PRIVATE/);
  assert.match(request.body.system, /SHARED/);
  assert.deepEqual(request.body.messages, [
    { role: "user", content: "之前的问题" },
    { role: "assistant", content: "之前的回答" },
    { role: "user", content: "现在的问题" },
  ]);
});

test("Claude API provider requires explicit base URL, key, and model", () => {
  assert.throws(
    () => createClaudeAdapter({ provider: "api", apiKey: "key", model: "model" }),
    /requires baseUrl, apiKey, and model/,
  );
});
