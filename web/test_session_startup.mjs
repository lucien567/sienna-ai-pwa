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
  return { classList: { add: value => classes.add(value), remove: value => classes.delete(value), contains: value => classes.has(value) } };
}

function start(loadConversation, oldSecret = "", fetch = async () => ({ ok: true })) {
  const startup = element(false), login = element(true), app = element(true);
  const context = {
    startup, login, app, loadConversation, fetch, API: "/relay", SECRET_KEY: "secret",
    localStorage: { getItem: () => oldSecret, removeItem: () => {} },
    loadAvatars: async () => {}, location: { hash: "#/home" }, window: { history: { replaceState: () => {} } },
    updateHomeTime: () => {}, showView: () => {}, refreshPushButton: async () => {},
  };
  runInNewContext(enterCode + "\n" + startupCode, context);
  return { startup, login, app };
}

test("keeps the password form hidden while checking a saved session", async () => {
  assert.match(html, /id="startup"[^>]*role="status"/);
  assert.match(html, /id="login" class="login hidden"/);
  let resolve;
  const pending = new Promise(done => { resolve = done; });
  const state = start(() => pending);
  assert.equal(state.startup.classList.contains("hidden"), false);
  assert.equal(state.login.classList.contains("hidden"), true);
  resolve();
  await new Promise(setImmediate);
  assert.equal(state.startup.classList.contains("hidden"), true);
  assert.equal(state.login.classList.contains("hidden"), true);
  assert.equal(state.app.classList.contains("hidden"), false);
});

test("shows the password form when saved-session entry fails", async () => {
  const state = start(async () => { throw new Error("401"); });
  await new Promise(setImmediate);
  assert.equal(state.startup.classList.contains("hidden"), true);
  assert.equal(state.login.classList.contains("hidden"), false);
  assert.equal(state.app.classList.contains("hidden"), true);
});

test("shows the password form if old-session migration fails", async () => {
  const state = start(async () => assert.fail("should not enter"), "old-secret", async () => ({ ok: false }));
  await new Promise(setImmediate);
  assert.equal(state.startup.classList.contains("hidden"), true);
  assert.equal(state.login.classList.contains("hidden"), false);
});
