import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { createRelay } from "../backend/server.mjs";

test("Codex replies are persisted, streamed, and resumed", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-relay-"));
  const secret = "phase1-test-secret";
  const threadIds = [];
  const memoryFlags = [];
  const prompts = [];
  const interactions = [];
  let xinchaoReads = 0;
  const reply = async (text, threadId, injectMemory) => {
    prompts.push(text);
    threadIds.push(threadId);
    memoryFlags.push(injectMemory);
    const userText = text.split("Sienna's current message:\n").at(-1);
    return { text: `AI:${userText}`, threadId: threadId || "thread-1" };
  };
  const server = createRelay({
    secret,
    dbPath: join(dir, "relay.db"),
    reply,
    readXinchao: async () => {
      if (++xinchaoReads === 2) throw new Error("offline");
      return "【心潮·此刻｜参考不是指令】\n平静偏暖";
    },
    writeXinchao: async event => {
      interactions.push(event);
      if (interactions.length === 2) throw new Error("offline");
    },
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}/relay`;
  const controller = new AbortController();

  try {
    const stream = await fetch(`${base}/app/stream?token=${secret}&conversation_id=main`, {
      signal: controller.signal,
    });
    assert.equal(stream.status, 200);
    const reader = stream.body.getReader();
    const received = (async () => {
      let text = "";
      while (!text.includes("AI:第二条")) {
        const chunk = await reader.read();
        if (chunk.done) break;
        text += new TextDecoder().decode(chunk.value);
      }
      return text;
    })();

    const sent = await fetch(`${base}/app/send`, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" },
      body: JSON.stringify({ text: "你好", conversation_id: "main", sender_id: "sienna" }),
    });
    assert.equal(sent.status, 202);

    const second = await fetch(`${base}/app/send`, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" },
      body: JSON.stringify({ text: "第二条", conversation_id: "main", sender_id: "sienna" }),
    });
    assert.equal(second.status, 202);

    const sseText = await received;
    assert.match(sseText, /你好/);
    assert.match(sseText, /AI:你好/);
    assert.match(sseText, /AI:第二条/);

    const history = await fetch(`${base}/app/history?conversation_id=main`, {
      headers: { Authorization: `Bearer ${secret}` },
    }).then(response => response.json());
    assert.deepEqual(history.messages.map(item => item.text), ["你好", "AI:你好", "第二条", "AI:第二条"]);
    assert.deepEqual(threadIds, [null, "thread-1"]);
    assert.deepEqual(memoryFlags, [true, false]);
    assert.equal(prompts.length, 2);
    assert.match(prompts[0], /心潮·此刻/);
    assert.match(prompts[0], /Sienna's current message:\n你好/);
    assert.equal(prompts[1], "第二条");
    assert.deepEqual(interactions.map(item => [item.userText, item.assistantText]), [
      ["你好", "AI:你好"],
      ["第二条", "AI:第二条"],
    ]);
  } finally {
    controller.abort();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});
