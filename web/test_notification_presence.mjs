import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("./src/70-uploads-and-push.js", import.meta.url), "utf8");
const presence = source.slice(source.indexOf("function reportNotificationPresence"), source.indexOf("localNotificationTest.addEventListener"));

test("reports conversation switches and background promptly and restores presence on return", () => {
  const handlers = {};
  const requests = [];
  const listen = (name, handler) => { handlers[name] = handler; };
  const document = { visibilityState: "visible", addEventListener: listen };
  let queued = true;
  const context = {
    chatBubbleStyle: "paragraph", reportSpaceTransition: () => {},
    API: "/relay", auth: () => ({}), document, conversationId: "first",
    currentView: () => "chat", crypto: { randomUUID: () => "tab" }, Blob,
    navigator: { sendBeacon: (_, body) => { requests.push({ body, transport: "beacon" }); return queued; } },
    fetch: async (_, options) => { requests.push({ body: options.body, transport: "fetch", keepalive: options.keepalive }); },
    window: { addEventListener: listen, setInterval: (_, interval) => assert.equal(interval, 3000) },
  };

  runInNewContext("let notificationPresenceClient, notificationPresenceSequence = 0, lastReportedNotificationConversation = '';\n" + presence + "startNotificationPresence();", context);
  context.conversationId = "other";
  runInNewContext("reportNotificationPresence()", context);
  document.visibilityState = "hidden";
  handlers.visibilitychange();
  queued = false;
  handlers.pagehide();
  document.visibilityState = "visible";
  context.conversationId = "second";
  handlers.pageshow();
  return Promise.all(requests.map(async ({ body, transport, keepalive }) => [
    JSON.parse(typeof body === "string" ? body : await body.text()), transport, keepalive,
  ])).then(result => assert.deepEqual(result, [
    [{ client: "tab", conversation: "first", sequence: 1, bubble_style: "paragraph" }, "fetch", true],
    [{ client: "tab", conversation: "other", sequence: 2, bubble_style: "paragraph" }, "beacon", undefined],
    [{ client: "tab", conversation: "", sequence: 3, bubble_style: "paragraph" }, "beacon", undefined],
    [{ client: "tab", conversation: "", sequence: 4, bubble_style: "paragraph" }, "beacon", undefined],
    [{ client: "tab", conversation: "", sequence: 4, bubble_style: "paragraph" }, "fetch", true],
    [{ client: "tab", conversation: "second", sequence: 5, bubble_style: "paragraph" }, "fetch", true],
  ]));
});
