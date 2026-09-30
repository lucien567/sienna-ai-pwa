import assert from "node:assert/strict";
import { readFile, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { createFastApiReplies, createRelay } from "../backend/server.mjs";
import { createTestEvents } from "./helpers/events.mjs";
import { createTestStorage } from "./helpers/sqlite-storage.mjs";

test("public send and conversation mutations are auth-only FastAPI proxies", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-replies-"));
  const calls = [];
  const fakeFetch = async (url, options = {}) => {
    calls.push({ url, options });
    if (url.endsWith("/busy")) return Response.json({ busy: false });
    return Response.json(url.endsWith("/send") ? { id: 17 } : { ok: true }, {
      status: url.endsWith("/send") ? 202 : 200,
    });
  };
  const replies = createFastApiReplies("http://127.0.0.1:8091/internal/replies", fakeFetch);
  const server = createRelay({
    secret: "proxy-secret",
    dbPath: join(dir, "relay.db"),
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
    replies,
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}/relay/app`;
  const headers = { Authorization: "Bearer proxy-secret", "Content-Type": "application/json" };

  try {
    const body = { conversation_id: "main", text: "hello", provider_id: "codex" };
    const sent = await fetch(`${base}/send`, { method: "POST", headers, body: JSON.stringify(body) });
    assert.equal(sent.status, 202);
    assert.deepEqual(await sent.json(), { id: 17 });
    assert.deepEqual(JSON.parse(calls[0].options.body), body);

    assert.equal((await fetch(`${base}/conversations/main`, {
      method: "PATCH", headers, body: JSON.stringify({ provider_id: "anthropic_compatible" }),
    })).status, 200);
    assert.equal((await fetch(`${base}/conversations/old`, { method: "DELETE", headers })).status, 200);
    assert.match(calls[1].url, /conversations\/main$/);
    assert.match(calls[2].url, /conversations\/old$/);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test("upload limits remain enforced at the public Node edge", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-upload-"));
  const server = createRelay({
    secret: "upload-secret",
    dbPath: join(dir, "relay.db"),
    maxUploadBytes: 4,
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
    replies: { busy: async () => ({ busy: false }) },
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  try {
    const response = await fetch(
      `http://127.0.0.1:${server.address().port}/relay/app/upload?name=large.txt`,
      {
        method: "POST",
        headers: { Authorization: "Bearer upload-secret", "Content-Type": "text/plain" },
        body: "12345",
      },
    );
    assert.equal(response.status, 413);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test("internal provider endpoint executes only the explicitly named job", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-executor-"));
  const jobs = [];
  const pushes = [];
  const adapter = {
    stateKey: "anthropic_compatible",
    async reply(text, threadId, includeMemory, obMemory, attachments, sharedMemory, context) {
      jobs.push({ text, threadId, includeMemory, obMemory, attachments, sharedMemory, context });
      return { text: "executed", threadId: "next-thread" };
    },
  };
  const server = createRelay({
    secret: "public-secret",
    internalSecret: "internal-secret",
    dbPath: join(dir, "relay.db"),
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
    replies: { busy: async () => ({ busy: false }) },
    agents: { claude: { providers: { anthropic_compatible: adapter } } },
    pushPublicKey: "public-key",
    sendPush: async (_subscription, payload) => pushes.push(payload),
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  const job = {
    conversation_id: "main",
    current_message_id: 4,
    agent_id: "claude",
    provider_id: "anthropic_compatible",
    text: "already prepared",
    thread_id: "old-thread",
    include_memory: true,
    home_memory: "HOME",
    ob_memory: "OB",
    shared_memory: "SHARED",
    history: [],
    attachments: [],
  };

  try {
    assert.equal((await fetch(`${base}/internal/providers`)).status, 401);
    const headers = { "X-Sienna-Internal": "internal-secret", "Content-Type": "application/json" };
    const providers = await fetch(`${base}/internal/providers`, { headers }).then(response => response.json());
    assert.deepEqual(providers.providers, ["anthropic_compatible"]);
    const response = await fetch(`${base}/internal/provider/reply`, {
      method: "POST", headers, body: JSON.stringify(job),
    });
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), { text: "executed", thread_id: "next-thread" });
    assert.equal(jobs.length, 1);
    assert.equal(jobs[0].text, "already prepared");
    assert.equal(jobs[0].context.homeMemory, "HOME");

    const subscription = {
      endpoint: "https://push.example.test/subscription-1",
      keys: { p256dh: "p256dh", auth: "auth" },
    };
    assert.equal((await fetch(`${base}/relay/app/subscribe`, {
      method: "POST",
      headers: { Authorization: "Bearer public-secret", "Content-Type": "application/json" },
      body: JSON.stringify(subscription),
    })).status, 200);
    const pushed = await fetch(`${base}/internal/push/reply`, {
      method: "POST",
      headers,
      body: JSON.stringify({ message_id: 42 }),
    });
    assert.equal(pushed.status, 200);
    assert.deepEqual(pushes, [{ title: "Lucien", body: "Lucien 发来一条新消息", url: "/", id: 42 }]);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test("Node contains no reply queue or temporary FastAPI publication path", async () => {
  const source = await readFile(new URL("../backend/server.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(source, /const pending = new Map|function enqueueReply|publishMessage|publishDeletion|function broadcast|createMindAdapter|loadMemory|\/internal\/events\/publish/);
});
