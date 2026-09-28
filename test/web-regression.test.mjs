import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("PWA keeps upload, notification, and speech paths without provider credentials", async () => {
  const html = await readFile(new URL("../web/index.html", import.meta.url), "utf8");
  const serviceWorker = await readFile(new URL("../web/sw.js", import.meta.url), "utf8");

  assert.match(html, /\/app\/upload/);
  assert.match(html, /\/app\/push_test/);
  assert.match(html, /speechSynthesis\.speak/);
  assert.match(html, /voiceschanged/);
  assert.match(serviceWorker, /showNotification/);
  assert.doesNotMatch(`${html}\n${serviceWorker}`, /CLAUDE_(?:ANTHROPIC|OPENAI)_(?:API_KEY|BASE_URL|MODEL)/);
});
