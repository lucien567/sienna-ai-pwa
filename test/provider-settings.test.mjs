import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { createProviderSettings } from "../backend/provider-settings.mjs";
import { createClaudeAdapter, createRelay } from "../backend/server.mjs";
import { createTestEvents } from "./helpers/events.mjs";
import { createTestStorage } from "./helpers/sqlite-storage.mjs";

test("backend settings persist, never return keys, and route both API providers without affecting Codex", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-settings-"));
  const filePath = join(dir, "settings.json");
  const calls = [];
  const configs = { claude_code_cli: {}, anthropic_compatible: {}, openai_compatible: {} };
  const makeSettings = (agent, mind) => createProviderSettings({
    filePath, configs, agent, mind,
    createAdapter: config => createClaudeAdapter(config, { fetchImpl: async (url, options) => {
      calls.push({ url, options });
      return Response.json(config.provider === "anthropic_compatible"
        ? { content: [{ type: "text", text: "Claude OK" }] }
        : { choices: [{ message: { content: "Claude OK" } }] });
    } }),
  });
  let server;
  try {
    const agent = { providers: {}, defaultProvider: "claude_code_cli" };
    const settings = makeSettings(agent, {});
    server = createRelay({
      secret: "relay-private-test", dbPath: join(dir, "relay.db"), providerSettings: settings,
      storage: createTestStorage(join(dir, "relay.db")),
      events: createTestEvents(),
      agents: { claude: agent, codex: { stateKey: "codex", reply: async () => ({ text: "Codex OK", threadId: "codex-only" }) } },
    });
    await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
    const base = `http://127.0.0.1:${server.address().port}/relay/app`;
    assert.equal((await fetch(`${base}/session`, { method: "POST" })).status, 401);
    assert.equal((await fetch(`${base}/settings?token=relay-private-test`)).status, 401);
    const login = await fetch(`${base}/session`, {
      method: "POST", headers: { Authorization: "Bearer relay-private-test", "x-forwarded-proto": "https" },
    });
    assert.equal(login.status, 200);
    const cookie = login.headers.get("set-cookie");
    for (const flag of ["HttpOnly", "SameSite=Strict", "Secure", "Path=/relay/"]) assert.ok(cookie.includes(flag));
    assert.ok(!cookie.includes("relay-private-test"));
    const headers = { Cookie: cookie.split(";")[0], "Content-Type": "application/json" };
    const request = (path, method = "GET", body) => fetch(`${base}/${path}`, { method, headers, ...(body ? { body: JSON.stringify(body) } : {}) });
    assert.equal((await fetch(`${base}/settings`, { headers: { Cookie: `${headers.Cookie}bad` } })).status, 401);
    assert.equal((await fetch(`${base}/settings/claude/openai_compatible`, {
      method: "PUT", headers: { ...headers, "sec-fetch-site": "cross-site" }, body: "{}",
    })).status, 403);
    for (const provider of ["anthropic_compatible", "openai_compatible"]) {
      const body = { base_url: `https://${provider}.example.test/custom/v1`, api_key: `secret-${provider}`, model: `model-${provider}` };
      for (const field of ["base_url", "api_key", "model"]) {
        const incomplete = { ...body };
        delete incomplete[field];
        const invalid = await request(`settings/claude/${provider}`, "PUT", incomplete);
        assert.equal(invalid.status, 400);
        assert.match((await invalid.json()).error, new RegExp(field));
      }
      const result = await request(`settings/claude/${provider}`, "PUT", body);
      assert.equal(result.status, 200);
      assert.ok(!(await result.text()).includes(body.api_key));
      const config = (await (await request("settings")).json()).claude.find(item => item.provider_id === provider);
      assert.equal(config.api_key_configured, true);
      assert.equal(config.base_url, body.base_url);
      assert.equal(config.model, body.model);
      assert.equal(Object.hasOwn(config, "api_key"), false);
      assert.equal((await request(`settings/claude/${provider}`, "PUT", { ...body, api_key: "" })).status, 200);
      assert.equal((await request(`settings/claude/${provider}`, "PUT", { ...body, api_key: "", base_url: "https://different.test/v1" })).status, 400);
      assert.equal((await request(`settings/claude/${provider}`, "PUT", { ...body, base_url: "https://gateway.test/?key=secret" })).status, 400);
      const sent = await request("send", "POST", { conversation_id: provider, agent_id: "claude", provider_id: provider, text: "hello" });
      assert.equal(sent.status, 202);
      let history;
      for (let i = 0; i < 100; i++) {
        history = await (await request(`history?conversation_id=${provider}`)).json();
        if (history.messages.length === 2) break;
        await new Promise(resolve => setTimeout(resolve, 10));
      }
      assert.equal(history.messages[1].text, "Claude OK");
      assert.ok(!JSON.stringify(history).includes(body.api_key));
      assert.ok(calls.at(-1).url.startsWith(body.base_url));
      assert.equal(calls.at(-1).options.headers.Authorization, `Bearer ${body.api_key}`);
      assert.equal(JSON.parse(calls.at(-1).options.body).model, body.model);
      await request(`conversations/${provider}`, "PATCH", { title: "keep title" });
      assert.equal((await request(`conversations/${provider}`, "PATCH", { provider_id: "claude_code_cli" })).status, 200);
      const after = await (await request(`history?conversation_id=${provider}`)).json();
      assert.equal(after.conversation.provider_id, "claude_code_cli");
      assert.deepEqual(after.messages, history.messages);
      assert.equal((await (await request("conversations")).json()).conversations.find(item => item.id === provider).title, "keep title");
    }
    const text = await readFile(filePath, "utf8");
    assert.ok(text.includes("secret-openai_compatible"));
    const restarted = makeSettings({ providers: {} }, {});
    assert.equal(restarted.get().find(item => item.provider_id === "openai_compatible").ready, true);
    const noMind = makeSettings({ providers: {} }, null);
    assert.ok(noMind.get().every(item => !item.ready));
    assert.ok(noMind.get().find(item => item.provider_id === "openai_compatible").api_key_configured);
    assert.equal((await request("settings/claude/unknown", "PUT", {})).status, 400);
    assert.equal((await request("send", "POST", { conversation_id: "codex", text: "hello" })).status, 202);
    for (let i = 0; i < 100; i++) {
      const result = await (await request("history?conversation_id=codex")).json();
      if (result.messages.length === 2) { assert.equal(result.messages[1].text, "Codex OK"); break; }
      if (i === 99) assert.fail("Codex reply missing");
      await new Promise(resolve => setTimeout(resolve, 10));
    }
    const controller = new AbortController();
    const stream = await fetch(`${base}/stream?conversation_id=codex`, { headers, signal: controller.signal });
    assert.equal(stream.status, 200);
    controller.abort();
  } finally {
    if (server) await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});
