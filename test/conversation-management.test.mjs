import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { createRelay } from "../backend/server.mjs";
import { createTestEvents } from "./helpers/events.mjs";
import { createTestStorage } from "./helpers/sqlite-storage.mjs";

test("titles survive restart and replies; deletion isolates rows, threads, and shared attachments", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-conversations-"));
  const dbPath = join(dir, "relay.db");
  const headers = { Authorization: "Bearer test-secret", "Content-Type": "application/json" };
  const calls = [];
  let finishReply;
  let server;
  let base;
  const start = async () => {
    server = createRelay({
      secret: "test-secret", dbPath, uploadDir: join(dir, "uploads"),
      storage: createTestStorage(dbPath),
      events: createTestEvents(),
      reply: async (text, threadId, _memory, _ob, _files, _shared, { conversationId }) => {
        calls.push({ conversationId, threadId });
        if (text === "hold") await new Promise(resolve => { finishReply = resolve; });
        return { text: "ok", threadId: threadId || `thread:${conversationId}` };
      },
    });
    await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
    base = `http://127.0.0.1:${server.address().port}`;
  };
  const request = (path, method = "GET", body) => fetch(`${base}/relay/app/${path}`, {
    method, headers, ...(body ? { body: JSON.stringify(body) } : {}),
  });
  const list = async () => (await (await request("conversations")).json()).conversations;
  const history = async id => (await (await request(`history?conversation_id=${id}`)).json());
  const send = async (id, text, attachments = []) => {
    const before = (await history(id)).messages.length;
    assert.equal((await request("send", "POST", { conversation_id: id, text, attachments })).status, 202);
    for (let i = 0; i < 100; i++) {
      if ((await history(id)).messages.length === before + 2) return;
      await new Promise(resolve => setTimeout(resolve, 10));
    }
    assert.fail("reply did not finish");
  };
  const upload = async name => (await fetch(`${base}/relay/app/upload?name=${name}`, {
    method: "POST", headers, body: "test attachment",
  })).json();
  try {
    await start();
    const exclusive = await upload("exclusive.txt");
    const shared = await upload("shared.txt");
    await send("A", "default A", [exclusive, shared]);
    await send("B", "default B", [shared]);
    await send("main", "main stays");
    assert.equal((await list()).find(item => item.id === "A").title, "default A");
    assert.equal((await request("conversations/A", "PATCH", { title: " " })).status, 400);
    const db = new DatabaseSync(dbPath);
    const beforeRename = { ...db.prepare("SELECT * FROM conversations WHERE id = 'A'").get() };
    assert.equal((await request("conversations/A", "PATCH", { title: "自定义名称" })).status, 200);
    assert.deepEqual({ ...db.prepare("SELECT * FROM conversations WHERE id = 'A'").get() }, { ...beforeRename, title: "自定义名称" });
    db.close();
    await new Promise(resolve => server.close(resolve));
    await start();
    assert.equal((await list()).find(item => item.id === "A").title, "自定义名称");
    await send("A", "continue");
    assert.equal(calls.at(-1).threadId, "thread:A");
    assert.equal((await list()).find(item => item.id === "A").title, "自定义名称");

    assert.equal((await request("conversations/main", "DELETE")).status, 409);
    const controller = new AbortController();
    const stream = await fetch(`${base}/relay/app/stream?conversation_id=A`, { headers, signal: controller.signal });
    const frames = stream.text();
    assert.equal((await request("conversations/A", "DELETE")).status, 200);
    assert.match(await frames, /event: conversation_deleted/);
    controller.abort();
    assert.equal((await history("A")).messages.length, 0);
    assert.equal((await history("A")).conversation, null);
    assert.ok(!(await list()).some(item => item.id === "A"));
    assert.equal((await fetch(base + exclusive.url, { headers })).status, 404);
    assert.equal((await fetch(base + shared.url, { headers })).status, 200);
    await send("B", "continue B");
    assert.equal(calls.at(-1).threadId, "thread:B");
    assert.equal((await history("B")).messages.length, 4);
    assert.equal((await request("conversations/missing", "DELETE")).status, 404);
    assert.equal((await fetch(`${base}/relay/app/conversations/B`, { method: "DELETE" })).status, 401);

    await request("send", "POST", { conversation_id: "B", text: "hold" });
    for (let i = 0; !finishReply && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 10));
    assert.equal((await request("conversations/B", "DELETE")).status, 409);
    finishReply();
    for (let i = 0; i < 100 && (await history("B")).messages.length < 6; i++) await new Promise(resolve => setTimeout(resolve, 10));
    assert.equal((await request("conversations/B", "DELETE")).status, 200);
    assert.equal((await fetch(base + shared.url, { headers })).status, 404);
    assert.deepEqual((await list()).map(item => item.id), ["main"]);
  } finally {
    finishReply?.();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});
