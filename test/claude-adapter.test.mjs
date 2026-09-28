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
    provider: "claude_code_cli",
    bin: "claude-test",
    model: "sonnet",
  }, { spawnProcess });

  const first = await adapter.reply("第一条", null, true, "PRIVATE", [], "SHARED", {
    homeMemory: "HOME",
    history: [{ from: "human", text: "旧问题" }, { from: "ai", text: "旧回答" }],
  });
  const second = await adapter.reply("第二条", first.threadId, false);

  assert.deepEqual(first, { text: "第一条回复", threadId: "claude-session-1" });
  assert.deepEqual(second, { text: "第二条回复", threadId: "claude-session-1" });
  assert.equal(calls[0].command, "claude-test");
  assert.ok(calls[0].args.includes("--output-format"));
  assert.ok(calls[0].args.includes("--append-system-prompt"));
  assert.match(calls[0].args.at(-2), /PRIVATE/);
  assert.match(calls[0].args.at(-2), /SHARED/);
  assert.match(calls[0].args.at(-2), /HOME/);
  assert.match(calls[0].args.at(-2), /You are Lucien/);
  assert.doesNotMatch(calls[0].args.at(-2), /separate AI/);
  assert.match(calls[0].args.at(-1), /Sienna: 旧问题/);
  assert.match(calls[0].args.at(-1), /Lucien: 旧回答/);
  assert.match(calls[0].args.at(-1), /Sienna's current message:\n第一条/);
  assert.deepEqual(calls[1].args.slice(calls[1].args.indexOf("--resume"), -1), ["--resume", "claude-session-1"]);
  assert.equal(calls[1].args.at(-1), "第二条");
});

test("anthropic_compatible uses configured endpoint, key, model, and history", async () => {
  let request;
  const fetchImpl = async (url, options) => {
    request = { url, options, body: JSON.parse(options.body) };
    return new Response(JSON.stringify({
      content: [{ type: "text", text: "API 回复" }],
    }), { status: 200, headers: { "content-type": "application/json" } });
  };
  const adapter = createClaudeAdapter({
    provider: "anthropic_compatible",
    baseUrl: "https://gateway.example.test/anthropic/v1/",
    apiKey: "private-test-key",
    model: "third-party-claude-model",
  }, { fetchImpl });

  const result = await adapter.reply("现在的问题", null, true, "PRIVATE", [], "SHARED", {
    conversationId: "api-chat",
    homeMemory: "HOME",
    history: [
      { from: "human", text: "之前的问题" },
      { from: "ai", text: "之前的回答" },
    ],
  });

  assert.equal(adapter.memoryPerReply, true);
  assert.equal(adapter.stateKey, "anthropic_compatible");
  assert.deepEqual(result, { text: "API 回复", threadId: "claude:anthropic_compatible:api-chat" });
  assert.equal(request.url, "https://gateway.example.test/anthropic/v1/messages");
  assert.equal(request.options.headers.Authorization, "Bearer private-test-key");
  assert.equal(request.options.headers["x-api-key"], "private-test-key");
  assert.equal(request.body.model, "third-party-claude-model");
  assert.match(request.body.system, /PRIVATE/);
  assert.match(request.body.system, /SHARED/);
  assert.match(request.body.system, /HOME/);
  assert.match(request.body.system, /You are Lucien/);
  assert.deepEqual(request.body.messages, [
    { role: "user", content: "之前的问题" },
    { role: "assistant", content: "之前的回答" },
    { role: "user", content: "现在的问题" },
  ]);
});

test("openai_compatible uses configured endpoint, key, model, and history", async () => {
  let request;
  const fetchImpl = async (url, options) => {
    request = { url, options, body: JSON.parse(options.body) };
    return new Response(JSON.stringify({
      choices: [{ message: { role: "assistant", content: "OpenAI-compatible 回复" } }],
    }), { status: 200, headers: { "content-type": "application/json" } });
  };
  const adapter = createClaudeAdapter({
    provider: "openai_compatible",
    baseUrl: "https://openai-gateway.example.test/custom/v1/",
    apiKey: "openai-compatible-key",
    model: "third-party-chat-model",
  }, { fetchImpl });

  const result = await adapter.reply("现在的问题", null, true, "PRIVATE", [], "SHARED", {
    conversationId: "openai-chat",
    homeMemory: "HOME",
    history: [{ from: "human", text: "之前的问题" }, { from: "ai", text: "之前的回答" }],
  });

  assert.equal(adapter.stateKey, "openai_compatible");
  assert.deepEqual(result, { text: "OpenAI-compatible 回复", threadId: "claude:openai_compatible:openai-chat" });
  assert.equal(request.url, "https://openai-gateway.example.test/custom/v1/chat/completions");
  assert.equal(request.options.headers.Authorization, "Bearer openai-compatible-key");
  assert.equal(request.body.model, "third-party-chat-model");
  assert.match(request.body.messages[0].content, /PRIVATE/);
  assert.match(request.body.messages[0].content, /SHARED/);
  assert.match(request.body.messages[0].content, /HOME/);
  assert.match(request.body.messages[0].content, /You are Lucien/);
  assert.deepEqual(request.body.messages.slice(1), [
    { role: "user", content: "之前的问题" },
    { role: "assistant", content: "之前的回答" },
    { role: "user", content: "现在的问题" },
  ]);
});

test("compatible providers report every missing required setting without fallback", () => {
  for (const provider of ["anthropic_compatible", "openai_compatible"]) {
    for (const [property, label] of [["baseUrl", "base_url"], ["apiKey", "api_key"], ["model", "model"]]) {
      const config = { provider, baseUrl: "https://example.test", apiKey: "key", model: "model" };
      delete config[property];
      assert.throws(() => createClaudeAdapter(config), new RegExp(`${provider}.*${label}`));
    }
  }
  assert.throws(
    () => createClaudeAdapter({ provider: "api", baseUrl: "https://example.test", apiKey: "key", model: "model" }),
    /must be claude_code_cli, anthropic_compatible, or openai_compatible/,
  );
});
