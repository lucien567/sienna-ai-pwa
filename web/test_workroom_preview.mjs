import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const script = await readFile(new URL("./workroom/preview.js", import.meta.url), "utf8");
const origin = "http://127.0.0.1:18788";

function response(status, body = {}) {
  return { status, ok: status >= 200 && status < 300, json: async () => body };
}

async function previewPage(fetch, search = "?session=workroom-session&preview=preview-id") {
  const elements = new Map();
  const redirects = [];
  vm.runInNewContext(script, {
    URL, URLSearchParams, fetch,
    location: {
      search,
      href: origin + "/workroom/preview.html" + search,
      replace: url => redirects.push(url),
    },
    document: {
      querySelector(selector) {
        if (!elements.has(selector)) {
          elements.set(selector, {
            addEventListener(event, callback) { this[event] = callback; },
          });
        }
        return elements.get(selector);
      },
    },
    window: { setInterval() {}, addEventListener() {} },
  });
  await new Promise(resolve => setImmediate(resolve));
  return { elements, redirects };
}

test("closing renews an expired formal session and returns to the original workroom", async () => {
  const calls = [];
  let renewed = false;
  const page = await previewPage(async (path, options) => {
    calls.push([path, options.method]);
    if (path === "/relay/app/session") {
      renewed = true;
      return response(200);
    }
    if (path.endsWith("/stop")) return response(renewed ? 200 : 401);
    return response(200, { id: "preview-id", status: "running", url: "http://127.0.0.1:19000" });
  });
  await page.elements.get("#close-preview").click();
  assert.deepEqual(calls.slice(1), [
    ["/relay/mobile-manager/preview/stop", "POST"],
    ["/relay/app/session", "POST"],
    ["/relay/mobile-manager/preview/stop", "POST"],
  ]);
  assert.deepEqual(page.redirects, ["/workroom/?session=workroom-session&return=home&tools=1"]);
});

test("closing either preview path carries the original Home return key", async () => {
  const stopped = async () => response(200, { id: "preview-id", status: "stopped" });
  const local = await previewPage(stopped, "?session=workroom-session&preview=preview-id&origin=chat&return_state=return-key");
  assert.deepEqual(local.redirects, ["/workroom/?session=workroom-session&return=chat&tools=1&return_state=return-key"]);
  const versions = await previewPage(stopped, "?preview=preview-id&return=settings&back="
    + encodeURIComponent("?return=chat&workroom_session=workroom-session&return_state=return-key"));
  assert.deepEqual(versions.redirects, ["/?from=workroom&return=chat&workroom_session=workroom-session&return_state=return-key#/settings"]);
});

test("reloading the toolbar for a stopped preview returns to the workroom", async () => {
  const page = await previewPage(async () => response(200, { id: "preview-id", status: "stopped" }));
  assert.deepEqual(page.redirects, ["/workroom/?session=workroom-session&return=home&tools=1"]);
});

test("preview header shows a short status and preserves the URL only as a title", async () => {
  const page = await previewPage(async () => response(200, { id: "preview-id", status: "running", url: "http://127.0.0.1:19000" }));
  assert.equal(page.elements.get("#preview-status").textContent, "隔离预览");
  assert.match(page.elements.get("#preview-status").title, /19000/);
  assert.equal(page.elements.get("#app-preview").src, "http://127.0.0.1:19000/");
});
