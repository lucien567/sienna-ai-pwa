import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { createProviderSettings } from "../backend/provider-settings.mjs";
import { createClaudeAdapter } from "../backend/server.mjs";

test("provider settings install executor-only adapters without exposing keys", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-settings-"));
  const filePath = join(dir, "settings.json");
  const agent = { providers: {} };
  const configs = { claude_code_cli: {}, anthropic_compatible: {}, openai_compatible: {} };
  const settings = createProviderSettings({
    filePath,
    configs,
    agent,
    createAdapter: config => createClaudeAdapter(config, {
      fetchImpl: async () => Response.json({ choices: [{ message: { content: "ok" } }] }),
    }),
  });
  try {
    const result = settings.update("openai_compatible", {
      base_url: "https://gateway.example.test/v1",
      api_key: "private-key",
      model: "model-name",
    });
    const publicConfig = result.find(item => item.provider_id === "openai_compatible");
    assert.equal(publicConfig.ready, true);
    assert.equal(publicConfig.api_key_configured, true);
    assert.equal(Object.hasOwn(publicConfig, "api_key"), false);
    assert.equal(typeof agent.providers.openai_compatible.reply, "function");
    assert.match(await readFile(filePath, "utf8"), /private-key/);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});
