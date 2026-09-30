import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { DatabaseSync } from "node:sqlite";
import { createRelay } from "../backend/server.mjs";
import { createTestEvents } from "./helpers/events.mjs";
import { createTestStorage } from "./helpers/sqlite-storage.mjs";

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
  const replyContexts = [];
  let xinchaoReads = 0;
  const reply = async (text, threadId, injectMemory, obMemory, attachments, _sharedMemory, context) => {
    prompts.push(text);
    threadIds.push(threadId);
    memoryFlags.push(injectMemory);
    obMemories.push(obMemory);
    replyAttachments.push(attachments);
    replyContexts.push(context);
    const userText = text.split("Sienna's current message:\n").at(-1);
    return { text: `AI:${userText}`, threadId: threadId || "thread-1" };
  };
  const server = createRelay({
    secret,
    dbPath: join(dir, "relay.db"),
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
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
    const stylesheet = await fetch(`http://127.0.0.1:${port}/app.css`);
    assert.equal(stylesheet.headers.get("content-type"), "text/css; charset=utf-8");

    const stream = await fetch(`${base}/app/stream?conversation_id=main`, {
      headers: { Authorization: `Bearer ${secret}` },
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
      new Uint8Array(await fetch(`http://127.0.0.1:${port}${uploaded.url}`, { headers: { Authorization: `Bearer ${secret}` } }).then(response => response.arrayBuffer())),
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
    assert.equal(replyContexts[0].currentMessageId, history.messages[0].id);
    assert.equal(replyContexts[1].currentMessageId, history.messages[2].id);
    assert.match(replyContexts[0].requestContext, /心潮·此刻/);
    assert.match(replyContexts[0].requestContext, /saved to Ombre Brain successfully/);
    assert.equal(replyContexts[1].requestContext, "");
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
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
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
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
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
    const stream = await fetch(`${base}/app/stream?conversation_id=push`, {
      headers: { Authorization: `Bearer ${secret}` },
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
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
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

test("legacy agent adapters share Lucien memory and no longer bind a conversation to one route family", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-relay-"));
  const secret = "phase4-agent-secret";
  const calls = {
    codex: { replies: [], obReads: 0, obWrites: [], interactions: [] },
    claude: { replies: [], obReads: 0, obWrites: [], interactions: [] },
  };
  const sharedReads = [];
  const lucienMemory = {
    readHome: async () => "HOME:lucien",
    readXinchao: async () => "NOW:lucien",
    writeXinchao: async event => calls[event.agentId].interactions.push(event),
    readOb: async () => {
      calls.codex.obReads++;
      return "PRIVATE:lucien";
    },
    writeOb: async memory => calls.codex.obWrites.push(memory),
  };
  const makeAgent = id => ({
    name: "Lucien",
    senderId: "lucien",
    memoryPerReply: id === "claude",
    ...lucienMemory,
    reply: async (text, threadId, injectMemory, privateMemory, attachments, sharedMemory, context) => {
      calls[id].replies.push({ text, threadId, injectMemory, privateMemory, attachments, sharedMemory, context });
      return { text: `${id.toUpperCase()}:ok`, threadId: `${id}-thread` };
    },
  });
  const server = createRelay({
    secret,
    dbPath: join(dir, "relay.db"),
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
    agents: { codex: makeAgent("codex"), claude: makeAgent("claude") },
    readShared: async context => {
      sharedReads.push(context);
      return "SHARED:readonly";
    },
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}/relay`;
  const headers = { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" };
  const send = (conversationId, agentId, text, providerId) => fetch(`${base}/app/send`, {
    method: "POST",
    headers,
    body: JSON.stringify({ text, conversation_id: conversationId, sender_id: "sienna", agent_id: agentId, ...(providerId ? { provider_id: providerId } : {}) }),
  });
  const getHistory = conversationId => fetch(`${base}/app/history?conversation_id=${conversationId}`, { headers })
    .then(response => response.json()).then(result => result.messages);

  try {
    assert.equal((await send("codex-chat", "codex", "记住这个：Codex 私有记忆")).status, 202);
    assert.equal((await send("claude-chat", "claude", "记住这个：Claude 私有记忆")).status, 202);

    let codexHistory = [];
    let claudeHistory = [];
    for (let i = 0; i < 30 && (codexHistory.length < 2 || claudeHistory.length < 2); i++) {
      await new Promise(resolve => setTimeout(resolve, 10));
      codexHistory = await getHistory("codex-chat");
      claudeHistory = await getHistory("claude-chat");
    }

    assert.deepEqual(codexHistory.map(item => item.meta.agent_id), ["codex", "codex"]);
    assert.deepEqual(claudeHistory.map(item => item.meta.agent_id), ["claude", "claude"]);
    assert.deepEqual(codexHistory.map(item => item.text), ["记住这个：Codex 私有记忆", "CODEX:ok"]);
    assert.deepEqual(claudeHistory.map(item => item.text), ["记住这个：Claude 私有记忆", "CLAUDE:ok"]);
    assert.equal(calls.codex.replies[0].privateMemory, "PRIVATE:lucien");
    assert.equal(calls.claude.replies[0].privateMemory, "PRIVATE:lucien");
    assert.equal(calls.codex.replies[0].context.homeMemory, "HOME:lucien");
    assert.equal(calls.claude.replies[0].context.homeMemory, "HOME:lucien");
    assert.equal(calls.codex.replies[0].sharedMemory, "SHARED:readonly");
    assert.equal(calls.claude.replies[0].sharedMemory, "SHARED:readonly");
    assert.deepEqual(calls.codex.obWrites.map(item => item.content), ["Codex 私有记忆", "Claude 私有记忆"]);
    assert.deepEqual(calls.claude.obWrites, []);
    assert.deepEqual(sharedReads.map(item => item.agentId).sort(), ["claude", "codex"]);
    assert.equal(calls.codex.interactions[0].agentId, "codex");
    assert.equal(calls.claude.interactions[0].agentId, "claude");

    assert.equal((await send("claude-chat", "claude", "继续 Claude 会话")).status, 202);
    for (let i = 0; i < 30 && claudeHistory.length < 4; i++) {
      await new Promise(resolve => setTimeout(resolve, 10));
      claudeHistory = await getHistory("claude-chat");
    }
    assert.deepEqual(claudeHistory.map(item => item.text), ["记住这个：Claude 私有记忆", "CLAUDE:ok", "继续 Claude 会话", "CLAUDE:ok"]);
    assert.equal(calls.codex.obReads, 3);
    assert.equal(calls.claude.replies[1].injectMemory, true);
    assert.equal(calls.claude.replies[1].privateMemory, "PRIVATE:lucien");
    assert.equal(calls.claude.replies[1].sharedMemory, "SHARED:readonly");
    assert.deepEqual(calls.claude.replies[1].context.history.map(item => item.text), ["记住这个：Claude 私有记忆", "CLAUDE:ok"]);

    assert.equal((await send("codex-chat", "codex", "切到旧 Claude 路由", "claude")).status, 202);
    assert.equal((await send("unknown-chat", "unknown", "不能路由")).status, 400);
    for (let i = 0; i < 30 && (await getHistory("codex-chat")).length < 4; i++) await new Promise(resolve => setTimeout(resolve, 10));
    assert.equal((await getHistory("codex-chat")).length, 4);
    assert.equal(calls.claude.replies.at(-1).threadId, null);
    assert.deepEqual(calls.claude.replies.at(-1).context.history.map(item => item.text), ["记住这个：Codex 私有记忆", "CODEX:ok"]);
    assert.equal((await getHistory("unknown-chat")).length, 0);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test("one conversation switches Lucien model routes without mixing opaque state or losing canonical history", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-relay-"));
  const secret = "provider-state-secret";
  const calls = [];
  const provider = stateKey => ({
    name: "Claude",
    senderId: "claude",
    stateKey,
    reply: async (_text, threadId, includeMemory, _ob, _attachments, _shared, context) => {
      calls.push({ stateKey, threadId, includeMemory, history: context.history.map(item => item.text) });
      return { text: `${stateKey}:ok`, threadId: `${stateKey}:thread` };
    },
  });
  const server = createRelay({
    secret,
    dbPath: join(dir, "relay.db"),
    storage: createTestStorage(join(dir, "relay.db")),
    events: createTestEvents(),
    agents: {
      codex: provider("codex"),
      claude: {
        defaultProvider: "anthropic_compatible",
        providers: {
          anthropic_compatible: provider("anthropic_compatible"),
          openai_compatible: provider("openai_compatible"),
        },
      },
    },
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}/relay`;
  const headers = { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" };
  const send = (text, providerId) => fetch(`${base}/app/send`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      text,
      conversation_id: "model-route-chat",
      sender_id: "sienna",
      agent_id: "codex",
      provider_id: providerId,
    }),
  });
  const waitFor = async count => {
    let messages = [];
    for (let i = 0; i < 30 && messages.length < count; i++) {
      await new Promise(resolve => setTimeout(resolve, 10));
      messages = await fetch(`${base}/app/history?conversation_id=model-route-chat`, { headers })
        .then(response => response.json()).then(result => result.messages);
    }
    return messages;
  };

  try {
    assert.equal((await send("Codex 路径", "codex")).status, 202);
    await waitFor(2);
    assert.equal((await fetch(`${base}/app/conversations/model-route-chat`, {
      method: "PATCH", headers, body: JSON.stringify({ title: "保留的标题" }),
    })).status, 200);
    assert.equal((await fetch(`${base}/app/conversations/model-route-chat`, {
      method: "PATCH", headers, body: JSON.stringify({ provider_id: "anthropic_compatible" }),
    })).status, 200);
    assert.equal((await send("Anthropic 路径", "anthropic_compatible")).status, 202);
    await waitFor(4);
    assert.equal((await fetch(`${base}/app/conversations/model-route-chat`, {
      method: "PATCH", headers, body: JSON.stringify({ provider_id: "openai_compatible" }),
    })).status, 200);
    assert.equal((await send("OpenAI 路径", "openai_compatible")).status, 202);
    await waitFor(6);
    assert.equal((await send("继续 OpenAI 路径", "openai_compatible")).status, 202);
    await waitFor(8);
    assert.equal((await fetch(`${base}/app/conversations/model-route-chat`, {
      method: "PATCH", headers, body: JSON.stringify({ provider_id: "codex" }),
    })).status, 200);
    assert.equal((await send("切回 Codex", "codex")).status, 202);
    const messages = await waitFor(10);

    assert.deepEqual(calls, [
      { stateKey: "codex", threadId: null, includeMemory: true, history: [] },
      { stateKey: "anthropic_compatible", threadId: null, includeMemory: true, history: ["Codex 路径", "codex:ok"] },
      { stateKey: "openai_compatible", threadId: null, includeMemory: true, history: ["Codex 路径", "codex:ok", "Anthropic 路径", "anthropic_compatible:ok"] },
      { stateKey: "openai_compatible", threadId: "openai_compatible:thread", includeMemory: false, history: ["Codex 路径", "codex:ok", "Anthropic 路径", "anthropic_compatible:ok", "OpenAI 路径", "openai_compatible:ok"] },
      { stateKey: "codex", threadId: null, includeMemory: true, history: ["Codex 路径", "codex:ok", "Anthropic 路径", "anthropic_compatible:ok", "OpenAI 路径", "openai_compatible:ok", "继续 OpenAI 路径", "openai_compatible:ok"] },
    ]);
    assert.deepEqual(messages.map(item => item.meta.agent_id), ["codex", "codex", "claude", "claude", "claude", "claude", "claude", "claude", "codex", "codex"]);
    const listed = await fetch(`${base}/app/conversations`, { headers }).then(response => response.json());
    assert.deepEqual(listed.conversations.map(item => ({
      id: item.id,
      title: item.title,
      agent_id: item.agent_id,
      provider_id: item.provider_id,
    })), [{
      id: "model-route-chat",
      title: "保留的标题",
      agent_id: "codex",
      provider_id: "codex",
    }]);
    assert.ok(listed.conversations[0].last_message_at);
    assert.equal((await send("未配置路径", "claude_code_cli")).status, 400);
    assert.equal((await waitFor(10)).length, 10);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test("existing conversations migrate to the Codex agent", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-relay-"));
  const dbPath = join(dir, "relay.db");
  const db = new DatabaseSync(dbPath);
  db.exec(`
    CREATE TABLE messages (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      conversation_id TEXT NOT NULL,
      sender_id TEXT NOT NULL,
      role TEXT NOT NULL,
      text TEXT NOT NULL,
      attachments TEXT NOT NULL DEFAULT '[]',
      created_at TEXT NOT NULL
    );
    CREATE TABLE conversations (
      id TEXT PRIMARY KEY,
      codex_thread_id TEXT NOT NULL,
      memory_loaded INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO messages (conversation_id, sender_id, role, text, created_at)
      VALUES ('legacy', 'sienna', 'user', '旧消息', '2026-09-28T00:00:00.000Z');
    INSERT INTO messages (conversation_id, sender_id, role, text, created_at)
      VALUES ('orphan', 'sienna', 'user', '回复失败留下的旧消息', '2026-09-28T00:01:00.000Z');
    INSERT INTO conversations (id, codex_thread_id, memory_loaded)
      VALUES ('legacy', 'legacy-thread', 1);
  `);
  db.close();

  const secret = "phase4-migration-secret";
  const threadIds = [];
  const claudeCalls = [];
  const server = createRelay({
    secret,
    dbPath,
    storage: createTestStorage(dbPath),
    events: createTestEvents(),
    agents: {
      codex: { reply: async (_text, threadId) => {
        threadIds.push(threadId);
        return { text: "迁移后回复", threadId };
      } },
      claude: { reply: async (_text, threadId, _memory, _ob, _files, _shared, context) => {
        claudeCalls.push({ threadId, history: context.history.map(item => item.text) });
        return { text: "旧会话已切换通道", threadId: "claude-thread" };
      } },
    },
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}/relay`;
  const headers = { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" };

  try {
    const before = await fetch(`${base}/app/history?conversation_id=legacy`, { headers })
      .then(response => response.json()).then(result => result.messages);
    assert.equal(before[0].meta.agent_id, "codex");
    assert.equal((await fetch(`${base}/app/send`, {
      method: "POST",
      headers,
      body: JSON.stringify({ text: "继续", conversation_id: "legacy", sender_id: "sienna" }),
    })).status, 202);

    let after = [];
    for (let i = 0; i < 20 && after.length < 3; i++) {
      await new Promise(resolve => setTimeout(resolve, 10));
      after = await fetch(`${base}/app/history?conversation_id=legacy`, { headers })
        .then(response => response.json()).then(result => result.messages);
    }
    assert.deepEqual(after.map(item => item.meta.agent_id), ["codex", "codex", "codex"]);
    assert.deepEqual(threadIds, ["legacy-thread"]);
    assert.equal((await fetch(`${base}/app/send`, {
      method: "POST",
      headers,
      body: JSON.stringify({ text: "切换模型通道", conversation_id: "orphan", sender_id: "sienna", agent_id: "codex", provider_id: "claude" }),
    })).status, 202);
    let orphan = [];
    for (let i = 0; i < 20 && orphan.length < 3; i++) {
      await new Promise(resolve => setTimeout(resolve, 10));
      orphan = await fetch(`${base}/app/history?conversation_id=orphan`, { headers })
        .then(response => response.json()).then(result => result.messages);
    }
    assert.deepEqual(orphan.map(item => item.text), ["回复失败留下的旧消息", "切换模型通道", "旧会话已切换通道"]);
    assert.deepEqual(claudeCalls, [{ threadId: null, history: ["回复失败留下的旧消息"] }]);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});
