import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("PWA keeps upload, notification, and speech paths without provider credentials", async () => {
  const html = await readFile(new URL("../web/index.html", import.meta.url), "utf8");
  const app = await readFile(new URL("../web/app.js", import.meta.url), "utf8");
  const serviceWorker = await readFile(new URL("../web/sw.js", import.meta.url), "utf8");
  assert.doesNotThrow(() => new Function(app));

  assert.match(app, /\/app\/upload/);
  assert.match(app, /\/app\/push_test/);
  assert.match(app, /\/app\/conversations/);
  assert.match(app, /agent_id: agentId/);
  assert.match(app, /provider_id: providerId/);
  assert.match(app, /claude_code_cli/);
  assert.match(app, /anthropic_compatible/);
  assert.match(app, /openai_compatible/);
  assert.match(html, /Lucien 模型通道/);
  assert.match(app, /模型通道 · \$\{route\[1\]\}/);
  assert.match(app, /speechSynthesis\.speak/);
  assert.match(app, /voiceschanged/);
  assert.match(serviceWorker, /showNotification/);
  assert.match(html, /id="homeView"[\s\S]*id="chatView"[\s\S]*id="messages"[\s\S]*id="settingsView"/);
  assert.match(app, /location\.hash = `#\/\$\{view\}`/);
  assert.match(app, /view\.classList\.toggle\("hidden", name !== active\)/);
  assert.match(html, /app\.css\?v=12/);
  assert.match(html, /app\.js\?v=12/);
  assert.match(serviceWorker, /"\/app\.css\?v=12"/);
  assert.match(serviceWorker, /"\/app\.js\?v=12"/);
  assert.doesNotMatch(`${html}\n${app}\n${serviceWorker}`, /CLAUDE_(?:ANTHROPIC|OPENAI)_(?:API_KEY|BASE_URL|MODEL)/);
  assert.doesNotMatch(app, /localStorage\.(?:setItem|getItem)\([^)]*(?:api.?key|base.?url|model)/i);
  assert.doesNotMatch(app, /token=|token: secret|speakReply\(|speakReplies/);
  assert.doesNotMatch(app, /(?:localStorage|sessionStorage)\.setItem\(SECRET_KEY/);
  assert.doesNotMatch(app, /data-agent=|conversationBound\) await startConversation/);
});
