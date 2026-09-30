import assert from "node:assert/strict";
import { createServer } from "node:http";
import test from "node:test";

import { createFastApiStorage, runCodex, runFastApiCodex } from "../backend/server.mjs";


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

  const payload = {
    conversation_id: "main",
    current_message_id: 7,
    home_memory: "home",
    ob_memory: "OB",
    shared_memory: "shared",
    request_context: "weather",
  };
  const reply = await runFastApiCodex(payload, "http://127.0.0.1:8091/api/chat/stream", 1000, fakeFetch);

  assert.equal(reply, "你好");
  assert.equal(requests.length, 1);
  assert.deepEqual(JSON.parse(requests[0].options.body), payload);
});

test("FastAPI chat bridge rejects an incomplete stream", async () => {
  const fakeFetch = async () => new Response(
    'data: {"type":"chunk","content":"半句话"}\n\n' +
    'data: {"type":"done","ok":false}\n\n',
    { status: 200 },
  );

  await assert.rejects(
    runFastApiCodex({ conversation_id: "main" }, "http://127.0.0.1:8091/api/chat/stream", 1000, fakeFetch),
    /no complete reply/,
  );
});

test("FastAPI Codex route forwards only structured request fields", async () => {
  let received;
  const server = createServer(async (request, response) => {
    let body = "";
    for await (const chunk of request) body += chunk;
    received = JSON.parse(body);
    response.writeHead(200, { "Content-Type": "text/event-stream" });
    response.end('data: {"type":"chunk","content":"好"}\n\ndata: {"type":"done","ok":true}\n\n');
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const endpoint = `http://127.0.0.1:${server.address().port}/api/chat/stream`;
  const previousEndpoint = process.env.SIENNA_PYTHON_CHAT_URL;
  process.env.SIENNA_PYTHON_CHAT_URL = endpoint;

  try {
    const result = await runCodex(
      "node-built prompt must not cross",
      null,
      true,
      "OB secret",
      [],
      "shared secret",
      {
        conversationId: "main",
        currentMessageId: 17,
        homeMemory: "home secret",
        requestContext: "weather secret",
        history: [{ text: "history must not cross" }],
      },
      1000,
    );

    assert.deepEqual(result, { text: "好", threadId: "" });
    assert.deepEqual(received, {
      conversation_id: "main",
      current_message_id: 17,
      home_memory: "home secret",
      ob_memory: "OB secret",
      shared_memory: "shared secret",
      request_context: "weather secret",
    });
  } finally {
    if (previousEndpoint === undefined) delete process.env.SIENNA_PYTHON_CHAT_URL;
    else process.env.SIENNA_PYTHON_CHAT_URL = previousEndpoint;
    await new Promise(resolve => server.close(resolve));
  }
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

test("FastAPI storage bridge proxies attachment bytes and resolution", async () => {
  const requests = [];
  const uploaded = { url: "/relay/uploads/file.txt", name: "file.txt", size: 4, mime: "text/plain", kind: "file" };
  const fakeFetch = async (url, options = {}) => {
    requests.push({ url, options });
    if (url.endsWith("/files/file.txt")) {
      return new Response("data", { status: 200, headers: { "Content-Type": "text/plain" } });
    }
    return new Response(JSON.stringify(url.endsWith("/resolve") ? [{ ...uploaded, path: "D:\\uploads\\file.txt" }] : uploaded), {
      status: url.includes("/upload?") ? 201 : 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  const storage = createFastApiStorage("http://127.0.0.1:8091/internal/storage", fakeFetch);

  assert.deepEqual(await storage.uploadAttachment("file.txt", "text/plain", Buffer.from("data")), uploaded);
  const downloaded = await storage.downloadAttachment("file.txt");
  assert.equal(downloaded.data.toString(), "data");
  assert.equal(downloaded.contentType, "text/plain");
  assert.equal((await storage.resolveAttachments([uploaded]))[0].path, "D:\\uploads\\file.txt");

  assert.equal(requests[0].url, "http://127.0.0.1:8091/internal/attachments/upload?name=file.txt");
  assert.equal(requests[0].options.body.toString(), "data");
  assert.equal(requests[2].url, "http://127.0.0.1:8091/internal/attachments/resolve");
});
