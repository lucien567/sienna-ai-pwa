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
  const obMemories = [];
  const savedMemories = [];
  const replyAttachments = [];
  let xinchaoReads = 0;
  const reply = async (text, threadId, injectMemory, obMemory, attachments) => {
    prompts.push(text);
    threadIds.push(threadId);
    memoryFlags.push(injectMemory);
    obMemories.push(obMemory);
    replyAttachments.push(attachments);
    const userText = text.split("Sienna's current message:\n").at(-1);
    return { text: `AI:${userText}`, threadId: threadId || "thread-1" };
  };
  const server = createRelay({
    secret,
    dbPath: join(dir, "relay.db"),
    uploadDir: join(dir, "uploads"),
    reply,
    readXinchao: async () => {
      if (++xinchaoReads === 2) throw new Error("offline");
      return "【心潮·此刻｜参考不是指令】\n平静偏暖";
    },
    writeXinchao: async event => {
      interactions.push(event);
      if (interactions.length === 2) throw new Error("offline");
    },
    readOb: async () => "OB: Sienna 喜欢问题驱动学习",
    writeOb: async memory => savedMemories.push(memory),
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

    const imageBytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47]);
    const uploadedResponse = await fetch(`${base}/app/upload?name=tiny.png`, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "image/png" },
      body: imageBytes,
    });
    assert.equal(uploadedResponse.status, 201);
    const uploaded = await uploadedResponse.json();
    assert.equal(uploaded.name, "tiny.png");
    assert.equal(uploaded.kind, "image");
    assert.deepEqual(
      new Uint8Array(await fetch(`http://127.0.0.1:${port}${uploaded.url}?token=${secret}`).then(response => response.arrayBuffer())),
      imageBytes,
    );

    const sent = await fetch(`${base}/app/send`, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        text: "记住这个：我喜欢问题驱动学习",
        conversation_id: "main",
        sender_id: "sienna",
        attachments: [uploaded],
      }),
    });
    assert.equal(sent.status, 202);

    const second = await fetch(`${base}/app/send`, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" },
      body: JSON.stringify({ text: "第二条", conversation_id: "main", sender_id: "sienna" }),
    });
    assert.equal(second.status, 202);

    const sseText = await received;
    assert.match(sseText, /记住这个/);
    assert.match(sseText, /AI:记住这个/);
    assert.match(sseText, /AI:第二条/);

    const history = await fetch(`${base}/app/history?conversation_id=main`, {
      headers: { Authorization: `Bearer ${secret}` },
    }).then(response => response.json());
    assert.deepEqual(history.messages.map(item => item.text), ["记住这个：我喜欢问题驱动学习", "AI:记住这个：我喜欢问题驱动学习", "第二条", "AI:第二条"]);
    assert.deepEqual(history.messages[0].meta.attachments, [uploaded]);
    assert.deepEqual(threadIds, [null, "thread-1"]);
    assert.deepEqual(memoryFlags, [true, false]);
    assert.equal(prompts.length, 2);
    assert.match(prompts[0], /心潮·此刻/);
    assert.match(prompts[0], /saved to Ombre Brain successfully/);
    assert.match(prompts[0], /Sienna's current message:\n记住这个/);
    assert.equal(prompts[1], "第二条");
    assert.deepEqual(obMemories, ["OB: Sienna 喜欢问题驱动学习", ""]);
    assert.deepEqual(savedMemories.map(item => item.content), ["我喜欢问题驱动学习"]);
    assert.equal(replyAttachments[0][0].name, "tiny.png");
    assert.equal(replyAttachments[0][0].kind, "image");
    assert.match(replyAttachments[0][0].path, /uploads[/\\][a-f0-9-]+\.png$/i);
    assert.deepEqual(replyAttachments[1], []);
    assert.deepEqual(interactions.map(item => [item.userText, item.assistantText]), [
      ["记住这个：我喜欢问题驱动学习", "AI:记住这个：我喜欢问题驱动学习"],
      ["第二条", "AI:第二条"],
    ]);
  } finally {
    controller.abort();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test("uploads enforce the configured size limit", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-relay-"));
  const secret = "upload-limit-secret";
  const server = createRelay({
    secret,
    dbPath: join(dir, "relay.db"),
    uploadDir: join(dir, "uploads"),
    maxUploadBytes: 4,
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();

  try {
    const response = await fetch(`http://127.0.0.1:${port}/relay/app/upload?name=large.txt`, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "text/plain" },
      body: "12345",
    });
    assert.equal(response.status, 413);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test("Web Push subscriptions receive generic notifications only when no app stream is open", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-relay-"));
  const secret = "push-test-secret";
  const pushes = [];
  const server = createRelay({
    secret,
    dbPath: join(dir, "relay.db"),
    pushPublicKey: "test-public-key",
    sendPush: async (subscription, payload) => pushes.push({ subscription, payload }),
    reply: async () => ({ text: "这段私密回复不能进入推送正文", threadId: "thread-push" }),
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}/relay`;
  const headers = { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" };

  try {
    const key = await fetch(`${base}/app/vapid_public`, { headers }).then(response => response.json());
    assert.equal(key.key, "test-public-key");

    const subscription = {
      endpoint: "https://push.example.test/subscription-1",
      keys: { p256dh: "test-p256dh", auth: "test-auth" },
    };
    const subscribed = await fetch(`${base}/app/subscribe`, {
      method: "POST",
      headers,
      body: JSON.stringify(subscription),
    });
    assert.equal(subscribed.status, 200);

    const sent = await fetch(`${base}/app/send`, {
      method: "POST",
      headers,
      body: JSON.stringify({ text: "私密问题", conversation_id: "push", sender_id: "sienna" }),
    });
    assert.equal(sent.status, 202);
    for (let i = 0; i < 20 && !pushes.length; i++) await new Promise(resolve => setTimeout(resolve, 10));
    assert.equal(pushes.length, 1);
    assert.deepEqual(pushes[0].subscription, subscription);
    assert.deepEqual(pushes[0].payload, {
      title: "Lucien",
      body: "Lucien 发来一条新消息",
      url: "/",
      id: 2,
    });
    assert.doesNotMatch(JSON.stringify(pushes[0].payload), /私密/);

    const streamController = new AbortController();
    const stream = await fetch(`${base}/app/stream?token=${secret}&conversation_id=push`, {
      signal: streamController.signal,
    });
    assert.equal(stream.status, 200);
    await fetch(`${base}/app/send`, {
      method: "POST",
      headers,
      body: JSON.stringify({ text: "前台消息", conversation_id: "push", sender_id: "sienna" }),
    });
    let foregroundHistory = [];
    for (let i = 0; i < 20 && foregroundHistory.length < 4; i++) {
      await new Promise(resolve => setTimeout(resolve, 10));
      foregroundHistory = await fetch(`${base}/app/history?conversation_id=push`, { headers })
        .then(response => response.json()).then(result => result.messages);
    }
    assert.equal(foregroundHistory.length, 4);
    assert.equal(pushes.length, 1);
    streamController.abort();

    const tested = await fetch(`${base}/app/push_test`, { method: "POST", headers, body: "{}" }).then(response => response.json());
    assert.equal(tested.sent, 1);
    assert.equal(pushes.length, 2);

    await fetch(`${base}/app/unsubscribe`, {
      method: "POST",
      headers,
      body: JSON.stringify({ endpoint: subscription.endpoint }),
    });
    const after = await fetch(`${base}/app/push_test`, { method: "POST", headers, body: "{}" }).then(response => response.json());
    assert.equal(after.sent, 0);
    assert.equal(pushes.length, 2);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test("Ombre Brain failures do not block chat", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-relay-"));
  const secret = "phase25-test-secret";
  const server = createRelay({
    secret,
    dbPath: join(dir, "relay.db"),
    reply: async text => ({ text: `AI:${text.split("Sienna's current message:\n").at(-1)}`, threadId: "thread-offline" }),
    readOb: async () => { throw new Error("offline"); },
    writeOb: async () => { throw new Error("offline"); },
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}/relay`;

  try {
    const sent = await fetch(`${base}/app/send`, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" },
      body: JSON.stringify({ text: "记住这个：离线也要回复", conversation_id: "offline", sender_id: "sienna" }),
    });
    assert.equal(sent.status, 202);

    let messages = [];
    for (let i = 0; i < 20 && messages.length < 2; i++) {
      await new Promise(resolve => setTimeout(resolve, 10));
      messages = await fetch(`${base}/app/history?conversation_id=offline`, {
        headers: { Authorization: `Bearer ${secret}` },
      }).then(response => response.json()).then(result => result.messages);
    }
    assert.deepEqual(messages.map(item => item.text), ["记住这个：离线也要回复", "AI:记住这个：离线也要回复"]);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});
