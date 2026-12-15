import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";
import assert from "node:assert/strict";

const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
const history = readFileSync(new URL("./src/60-chat-history.js", import.meta.url), "utf8");
const events = readFileSync(new URL("./src/80-events-and-startup.js", import.meta.url), "utf8");
const enterCode = history.slice(history.indexOf("async function enter("), history.indexOf("async function loadConversation("));
const startupCode = events.slice(events.indexOf("const oldSecret ="), events.lastIndexOf("\nupdateHomeTime();"));

function element(hidden) {
  const classes = new Set(hidden ? ["hidden"] : []);
  return { classList: { add: value => classes.add(value), remove: value => classes.delete(value), contains: value => classes.has(value) },
    addEventListener: () => {} };
}

function start(loadConversation, mode, oldSecret = "", savedReturn = null) {
  const startup = element(false), dialog = element(true), app = element(true);
  const retry = element(true), startupStatus = {};
  let loginMounted = 0;
  const requests = [];
  const hashChanges = [];
  dialog.querySelector = () => element();
  const template = {
    content: { firstElementChild: { cloneNode: () => dialog } },
    after: () => { loginMounted++; },
  };
  const context = {
    startup, login: null, app, API: "/relay", SECRET_KEY: "secret", URL,
    conversationId: "another-conversation", followLatest: true,
    loadConversation: () => loadConversation(context.conversationId),
    readWorkroomReturn: () => savedReturn,
    prepareWorkroomChatReturn: async () => {},
    finishWorkroomReturn(saved) { context.finishedReturn = saved; },
    fetch: async (url, options) => {
      requests.push({ url, options });
      return url.endsWith("/access-mode")
        ? { ok: Boolean(mode), json: async () => ({ mode }) }
        : { ok: false, status: 401 };
    },
    localStorage: { getItem: () => oldSecret, removeItem: () => {} },
    document: { querySelector: selector => ({
      "#startupStatus": startupStatus, "#startupRetry": retry, "#externalLoginTemplate": template,
    })[selector] },
    loadAvatars: async () => {}, location: new URL("http://127.0.0.1:18788/" + (savedReturn ? "#/chat" : "")),
    window: { history: { replaceState: (_state, _title, hash) => hashChanges.push(hash) } },
    updateHomeTime: () => {}, showView: () => {}, refreshPushButton: async () => {},
    clearTimeout: () => {}, setTimeout: callback => { context.reconnect = callback; },
  };
  runInNewContext(enterCode + "\n" + startupCode, context);
  return { startup, dialog, app, startupStatus, retry, requests, hashChanges, context, get loginMounted() { return loginMounted; } };
}

test("local cold start enters chat without mounting a login form or sending a stored password", async () => {
  assert.match(html, /<template id="externalLoginTemplate">\s*<section id="login"/);
  const state = start(async () => {}, "mobile", "old-secret");
  await new Promise(setImmediate);
  assert.equal(state.startup.classList.contains("hidden"), true);
  assert.equal(state.app.classList.contains("hidden"), false);
  assert.equal(state.loginMounted, 0);
  assert.deepEqual(state.hashChanges, ["#/chat"]);
  assert.deepEqual(state.requests.map(item => item.url), ["/relay/app/access-mode"]);
});

test("a cold return loads the saved conversation instead of the last conversation from another tab", async () => {
  const requests = [];
  const saved = { chat: { conversation: "original-conversation", followLatest: false } };
  const state = start(async id => { requests.push(id); }, "mobile", "", saved);
  await new Promise(setImmediate);
  assert.deepEqual(requests, ["original-conversation"]);
  assert.equal(state.context.finishedReturn, saved);
  assert.equal(state.context.followLatest, false);
});

test("a local history failure retries without ever offering the password form", async () => {
  let attempts = 0;
  const state = start(async () => { if (++attempts === 1) throw new Error("401"); }, "mobile");
  await new Promise(setImmediate);
  assert.equal(state.loginMounted, 0);
  assert.equal(state.retry.classList.contains("hidden"), false);
  assert.match(state.startupStatus.textContent, /自动重连/);
  await state.context.reconnect();
  assert.equal(state.loginMounted, 0);
  assert.equal(state.app.classList.contains("hidden"), false);
});

test("unknown access mode during a restart stays on the reconnect screen", async () => {
  const state = start(async () => assert.fail("should not enter"), "");
  await new Promise(setImmediate);
  assert.equal(state.loginMounted, 0);
  assert.equal(state.retry.classList.contains("hidden"), false);
});

test("only confirmed external mode can mount the existing password form", async () => {
  const state = start(async () => { throw new Error("401"); }, "external");
  await new Promise(setImmediate);
  assert.equal(state.loginMounted, 1);
  assert.equal(state.dialog.classList.contains("hidden"), false);
});
