import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { createInternalServer } from "../backend/server.mjs";

async function startInternalService(overrides = {}) {
  const directory = await mkdtemp(join(tmpdir(), "sienna-internal-"));
  const server = createInternalServer({
    internalSecret: "internal-secret",
    dbPath: join(directory, "relay.db"),
    ...overrides,
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  return {
    server,
    directory,
    base: `http://127.0.0.1:${server.address().port}`,
    async close() {
      await new Promise(resolve => server.close(resolve));
      await rm(directory, { recursive: true, force: true });
    },
  };
}

test("internal service health requires the exact internal secret", async () => {
  const service = await startInternalService();
  try {
    for (const headers of [
      {},
      { "X-Sienna-Internal": "wrong-secret" },
      { "X-Sienna-Internal": "é".repeat("internal-secret".length) },
    ]) {
      const response = await fetch(`${service.base}/internal/health`, { headers });
      assert.equal(response.status, 401);
      assert.deepEqual(await response.json(), { error: "unauthorized" });
    }
    const response = await fetch(`${service.base}/internal/health`, {
      headers: { "X-Sienna-Internal": "internal-secret" },
    });
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), { ok: true });
  } finally {
    await service.close();
  }
});

test("internal service exposes only explicit provider, settings, and push actions", async () => {
  const jobs = [];
  const settingsUpdates = [];
  const pushes = [];
  const evidence = [];
  const adapter = {
    async reply(text, threadId, includeMemory, obMemory, attachments, sharedMemory, context) {
      jobs.push({ text, threadId, includeMemory, obMemory, attachments, sharedMemory, context });
      return { text: "executed", threadId: "next-thread" };
    },
  };
  const publicSettings = [{
    provider_id: "anthropic_compatible",
    base_url: "https://gateway.example.test/v1",
    model: "claude-test",
    api_key_configured: true,
    ready: true,
    memory_configured: false,
  }];
  const service = await startInternalService({
    agents: { claude: { providers: { anthropic_compatible: adapter } } },
    providerSettings: {
      get: () => publicSettings,
      update(provider, body) {
        settingsUpdates.push({ provider, body });
        return publicSettings;
      },
    },
    pushPublicKey: "vapid-public-key",
    sendPush: async (_subscription, payload) => pushes.push(payload),
  });
  const headers = {
    "X-Sienna-Internal": "internal-secret",
    "Content-Type": "application/json",
  };
  async function request(path, options = {}) {
    const response = await fetch(`${service.base}${path}`, { headers, ...options });
    const text = await response.text();
    evidence.push(text);
    return { response, body: JSON.parse(text) };
  }

  try {
    assert.deepEqual((await request("/internal/providers")).body.providers, ["anthropic_compatible"]);
    const job = {
      conversation_id: "main", current_message_id: 4,
      agent_id: "claude", provider_id: "anthropic_compatible",
      text: "already prepared", thread_id: "old-thread", include_memory: true,
      home_memory: "HOME", ob_memory: "OB", shared_memory: "SHARED",
      history: [], attachments: [],
    };
    const executed = await request("/internal/provider/reply", {
      method: "POST", body: JSON.stringify(job),
    });
    assert.equal(executed.response.status, 200);
    assert.deepEqual(executed.body, { text: "executed", thread_id: "next-thread" });
    assert.equal(jobs.length, 1);
    assert.equal(jobs[0].context.homeMemory, "HOME");
    assert.equal((await request("/internal/provider/reply", {
      method: "POST", body: JSON.stringify({ ...job, provider_id: "not-configured" }),
    })).response.status, 400);
    assert.equal(jobs.length, 1);

    assert.deepEqual((await request("/internal/settings")).body, { claude: publicSettings });
    const updated = await request("/internal/settings/claude/anthropic_compatible", {
      method: "PUT",
      body: JSON.stringify({
        base_url: "https://gateway.example.test/v1",
        api_key: "provider-api-key",
        model: "claude-test",
      }),
    });
    assert.equal(updated.response.status, 200);
    assert.equal(settingsUpdates.length, 1);
    assert.equal(JSON.stringify(updated.body).includes("provider-api-key"), false);

    assert.deepEqual((await request("/internal/push/public-key")).body, { key: "vapid-public-key" });
    assert.equal((await request("/internal/push/subscriptions", {
      method: "POST", body: JSON.stringify({ endpoint: "http://bad", keys: {} }),
    })).response.status, 400);
    assert.equal(pushes.length, 0);
    const subscription = {
      endpoint: "https://push.example.test/subscription-1",
      keys: { p256dh: "p256dh", auth: "auth" },
    };
    assert.equal((await request("/internal/push/subscriptions", {
      method: "POST", body: JSON.stringify({ subscription, user_agent: "test-agent" }),
    })).response.status, 200);
    await request("/internal/push/test", { method: "POST", body: "{}" });
    assert.equal(pushes.at(-1).id, 0);
    assert.equal((await request("/internal/push/reply", {
      method: "POST", body: JSON.stringify({ message_id: 0 }),
    })).response.status, 400);
    const pushCount = pushes.length;
    await request("/internal/push/reply", {
      method: "POST", body: JSON.stringify({ message_id: 42 }),
    });
    assert.equal(pushes.length, pushCount + 1);
    assert.deepEqual(Object.keys(pushes.at(-1)).sort(), ["body", "id", "title", "url"]);
    assert.equal((await request("/internal/push/subscriptions", {
      method: "DELETE", body: JSON.stringify({ endpoint: subscription.endpoint }),
    })).response.status, 200);
    const afterUnsubscribe = pushes.length;
    await request("/internal/push/test", { method: "POST", body: "{}" });
    assert.equal(pushes.length, afterUnsubscribe);

    assert.equal(evidence.join("\n").includes("internal-secret"), false);
    assert.equal(evidence.join("\n").includes("provider-api-key"), false);
  } finally {
    await service.close();
  }
});
