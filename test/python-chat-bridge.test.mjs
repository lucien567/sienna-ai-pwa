import assert from "node:assert/strict";
import test from "node:test";

import { createFastApiStorage, runFastApiCodex } from "../backend/server.mjs";


test("FastAPI chat bridge joins SSE chunks and requires a successful completion", async () => {
  const requests = [];
  const fakeFetch = async (url, options) => {
    requests.push({ url, options });
    return new Response([
      'data: {"type":"chunk","content":"你"}',
      'data: {"type":"chunk","content":"好"}',
      'data: {"type":"done","ok":true}',
      "",
    ].join("\n\n"), { status: 200 });
  };

  const reply = await runFastApiCodex("测试", "http://127.0.0.1:8091/api/chat/stream", 1000, fakeFetch);

  assert.equal(reply, "你好");
  assert.equal(requests.length, 1);
  assert.equal(JSON.parse(requests[0].options.body).message, "测试");
});

test("FastAPI chat bridge rejects an incomplete stream", async () => {
  const fakeFetch = async () => new Response(
    'data: {"type":"chunk","content":"半句话"}\n\n' +
    'data: {"type":"done","ok":false}\n\n',
    { status: 200 },
  );

  await assert.rejects(
    runFastApiCodex("测试", "http://127.0.0.1:8091/api/chat/stream", 1000, fakeFetch),
    /no complete reply/,
  );
});

test("FastAPI storage bridge keeps conversation ids encoded and message payloads structured", async () => {
  const requests = [];
  const fakeFetch = async (url, options = {}) => {
    requests.push({ url, options });
    return new Response(JSON.stringify(url.endsWith("/messages") ? { id: 7 } : {
      codex_thread_id: "",
      memory_loaded: 0,
      agent_id: "codex",
      provider_id: "codex",
      title: null,
    }), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  const storage = createFastApiStorage("http://127.0.0.1:8091/internal/storage/", fakeFetch);

  await storage.getConversation("带 空格");
  await storage.saveMessage("main", "sienna", "codex", "user", "你好", []);

  assert.match(requests[0].url, /conversations\/%E5%B8%A6%20%E7%A9%BA%E6%A0%BC$/);
  assert.deepEqual(JSON.parse(requests[1].options.body), {
    conversation_id: "main",
    sender_id: "sienna",
    agent_id: "codex",
    role: "user",
    text: "你好",
    attachments: [],
  });
});
