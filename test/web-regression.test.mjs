import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("PWA keeps upload, notification, and speech paths without provider credentials", async () => {
  const html = await readFile(new URL("../web/index.html", import.meta.url), "utf8");
  const serviceWorker = await readFile(new URL("../web/sw.js", import.meta.url), "utf8");
  assert.doesNotThrow(() => new Function(html.match(/<script type="module">([\s\S]*?)<\/script>/)[1]));

  assert.match(html, /\/app\/upload/);
  assert.match(html, /\/app\/push_test/);
  assert.match(html, /\/app\/conversations/);
  assert.match(html, /agent_id: agentId/);
  assert.match(html, /provider_id: providerId/);
  assert.match(html, /claude_code_cli/);
  assert.match(html, /anthropic_compatible/);
  assert.match(html, /openai_compatible/);
  assert.match(html, /Lucien 模型通道/);
  assert.match(html, /Lucien · \$\{route\[1\]\}/);
  assert.match(html, /speechSynthesis\.speak/);
  assert.match(html, /voiceschanged/);
  assert.match(serviceWorker, /showNotification/);
  assert.doesNotMatch(`${html}\n${serviceWorker}`, /CLAUDE_(?:ANTHROPIC|OPENAI)_(?:API_KEY|BASE_URL|MODEL)/);
  assert.doesNotMatch(html, /localStorage\.(?:setItem|getItem)\([^)]*(?:api.?key|base.?url|model)/i);
  assert.doesNotMatch(html, /token=|token: secret|speakReply\(|speakReplies/);
  assert.doesNotMatch(html, /(?:localStorage|sessionStorage)\.setItem\(SECRET_KEY/);
  assert.doesNotMatch(html, /data-agent=|conversationBound\) await startConversation/);
});
