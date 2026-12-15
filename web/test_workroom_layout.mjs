import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { runInNewContext } from "node:vm";

const script = await readFile(new URL("./workroom/workroom.js", import.meta.url), "utf8");
const navigationScript = await readFile(new URL("./workroom-navigation.js", import.meta.url), "utf8");

function workroom(initialPreference, { previousUrl, returnView, tools = false } = {}) {
  let preference = initialPreference;
  const nodes = new Map();
  const pageEvents = {};
  const documentEvents = {};
  const element = () => ({
    hidden: true, open: false, dataset: {}, children: [], listeners: {},
    addEventListener(name, callback) { this.listeners[name] = callback; },
    append(...children) { this.children.push(...children); for (const child of children) if (child && typeof child === 'object') child.parentElement = this; },
    insertBefore(child) { this.children.push(child); },
    replaceChildren(...children) { this.children = children; },
    scrollHeight: 0, scrollTop: 0, clientHeight: 0, offsetWidth: 300,
    style: { values: {}, setProperty(key, value) { this.values[key] = value; }, getPropertyValue(key) { return this.values[key] || ""; }, removeProperty(key) { delete this.values[key]; } },
    classList: { add() {}, remove() {} },
    setAttribute() {},
    getBoundingClientRect: () => ({ left: 0, right: 400, top: 0, bottom: 800, width: 400 }),
    setPointerCapture() { this.captured = true; },
    hasPointerCapture() { return !!this.captured; },
    releasePointerCapture() { this.captured = false; },
    showModal() { this.open = true; },
    close() { this.open = false; this.listeners.close?.(); },
  });
  const realm = {
    URL, URLSearchParams,
    location: new URL("http://127.0.0.1:18788/workroom/?" + (returnView ? "drawer=1&return=" + returnView : "") + (tools ? "&tools=1" : "")),
    history: { state: null, back() { pageEvents.wentBack = true; }, replaceState(state) { this.state = state; } },
    document: {
      hidden: false,
      documentElement: { dataset: {} },
      addEventListener(name, callback) { documentEvents[name] = callback; },
      getElementById(id) {
        if (!nodes.has(id)) nodes.set(id, element());
        return nodes.get(id);
      },
      createElement: element,
      createTextNode: value => value,
    },
    localStorage: {
      getItem: () => preference,
      setItem: (_key, value) => { preference = value; },
    },
    window: {
      getSelection: () => "", confirm: () => false,
      matchMedia: () => ({ matches: true }), onpagereveal: null,
      addEventListener(name, callback) { pageEvents[name] = callback; },
    },
    clearTimeout() {},
    setTimeout: callback => { callback(); return 1; },
    matchMedia: () => ({ matches: true }),
    requestAnimationFrame() {},
  };
  if (previousUrl) realm.window.navigation = {
    currentEntry: { index: 1 },
    entries: () => [{ url: previousUrl }, {}],
  };
  runInNewContext(navigationScript, realm);
  runInNewContext(script.replace(/^import .*\n/, "").replace(/\nboot\(\);\s*$/, "") +
    "\ncurrent = { id: 'session', agent: 'pi', status: 'running' };\nfunction setTestSessions(sessions) { config = { sessions }; renderHistory(); }", realm);
  const node = id => realm.document.getElementById(id);
  node("history").dataset.drawerSide = "left";
  node("tools-menu").dataset.drawerSide = "right";
  node("workspace").hidden = false;
  return { realm, node, pageEvents, documentEvents, getPreference: () => preference };
}

test("the workroom title reuses the matching Home entry and keeps an ordinary link fallback", () => {
  for (const [previousUrl, expectedBack] of [
    ["http://127.0.0.1:18788/#/chat", true],
    ["http://127.0.0.1:18788/#/home", false],
    ["https://example.com/#/chat", false],
    [undefined, false],
  ]) {
    const { node, pageEvents } = workroom(undefined, { previousUrl, returnView: "chat" });
    const link = node("workroomReturn");
    let prevented = false;
    link.listeners.click({ button: 0, preventDefault() { prevented = true; } });
    assert.equal(prevented, expectedBack);
    assert.equal(Boolean(pageEvents.wentBack), expectedBack);
    assert.equal(link.href, "/?drawer=functions#/chat");
  }
  const { node, pageEvents } = workroom(undefined, {
    previousUrl: "http://127.0.0.1:18788/#/chat", returnView: "chat",
  });
  node("workroomReturn").listeners.click({ button: 0, ctrlKey: true, preventDefault() { assert.fail("modified click"); } });
  assert.equal(pageEvents.wentBack, undefined);
});

test("the tools drawer restores on arrival without reopening a drawer the user closed", () => {
  const { realm, node, pageEvents } = workroom(undefined, { tools: true });
  const drawer = node("tools-menu");
  runInNewContext("restoreToolsDrawer({ fromUrl: true }); bindWorkroomLifecycle();", realm);
  assert.equal(drawer.open, true);
  drawer.close();
  pageEvents.pageshow({ persisted: true });
  assert.equal(drawer.open, false);
  realm.history.state = { restoreWorkroomTools: true };
  pageEvents.pageshow({ persisted: true });
  assert.equal(drawer.open, true);
  assert.deepEqual(Object.keys(realm.history.state), []);
});

test("tool permission is on by default and stores a user's decision to turn it off", () => {
  const first = workroom();
  const toggle = first.node("allow-tools");
  assert.equal(toggle.checked, true);
  toggle.checked = false;
  toggle.listeners.change();
  assert.equal(workroom(first.getPreference()).node("allow-tools").checked, false);
});

test("only reported metrics and test results are shown, and new turns clear old results", () => {
  const { realm, node } = workroom();
  realm.updateUsage({});
  assert.equal(node("session-usage").hidden, true);
  realm.appendEvent({ type: "usage", text: '{"tokens":128,"cached":0,"window":2048}' });
  assert.match(node("session-usage").textContent, /Token 128.*缓存 0.*上下文窗口/);
  realm.appendEvent({ type: "test_result", text: '{"tool":"pytest","passed":true}' });
  assert.equal(node("task-tests").children[0].textContent, "pytest · 通过");
  realm.appendEvent({ type: "user", text: "检查代码" });
  assert.equal(node("task-tests").children.length, 0);
  assert.equal(node("task-tests-status").hidden, false);
});

test("new approvals show the purpose and start with the exact command collapsed", () => {
  const { realm, node } = workroom();
  node("approval-details").open = true;
  realm.showApproval({ purpose: "查看 Git 状态", command: "git status --short" });
  assert.equal(node("approval-purpose").textContent, "查看 Git 状态");
  assert.equal(node("approval-command").textContent, "git status --short");
  assert.equal(node("approval-details").open, false);
});

test("workroom drawers reuse chat gesture thresholds, support both directions and keep scrolling and selection", () => {
  const { node } = workroom();
  const surface = node("workspace"), left = node("history"), right = node("tools-menu");
  const event = (target, x, y, time, blocked = false) => ({
    currentTarget: target, target: { closest: () => blocked },
    isPrimary: true, pointerType: "touch", pointerId: 1,
    clientX: x, clientY: y, timeStamp: time, preventDefault() {}, stopImmediatePropagation() {},
  });
  const swipe = (target, x, y, endX, endY, blocked = false) => {
    target.listeners.pointerdown(event(target, x, y, 0, blocked));
    target.listeners.pointermove(event(target, endX, endY, 500, blocked));
    target.listeners.pointerup(event(target, endX, endY, 510, blocked));
  };
  swipe(surface, 45, 200, 48, 400);
  assert.equal(left.open, false);
  swipe(surface, 45, 200, 240, 205, true);
  assert.equal(left.open, false);
  swipe(surface, 45, 200, 240, 205);
  assert.equal(left.open, true);
  swipe(left, 250, 200, 50, 205);
  assert.equal(left.open, false);
  swipe(surface, 355, 200, 160, 205);
  assert.equal(right.open, true);
  swipe(right, 160, 200, 355, 205);
  assert.equal(right.open, false);
  swipe(surface, 45, 200, 70, 205);
  assert.equal(left.open, false);
  node("open-history").listeners.click();
  assert.equal(left.open, true);
  left.listeners.cancel({ preventDefault() {} });
  assert.equal(left.open, false);
});

test("session deletion is separate from selection, blocked while running and requires confirmation", () => {
  const { realm, node } = workroom();
  realm.setTestSessions([
    { id: "session", title: "Running", status: "running" },
    { id: "old", title: "Old project", status: "completed" }
  ]);
  const [running, old] = node("sessions").children;
  assert.equal(running.children[1].disabled, true);
  assert.equal(old.children[1].textContent, "删除");
  assert.equal(old.children[1].disabled, false);
  let confirmations = 0;
  realm.window.confirm = () => { confirmations++; return false; };
  running.children[1].listeners.click();
  assert.equal(confirmations, 0);
  old.children[1].listeners.click();
  assert.equal(confirmations, 1);
  assert.equal(node("sessions").children.length, 2);
});

test("each turn replays a collapsed development process with visible replies and blocking errors", () => {
  const { realm, node } = workroom();
  for (const [type, text] of [
    ["user", "第一轮"], ["progress", "核对代码"], ["tool", "git status"], ["log", "working tree clean"],
    ["assistant", "最终回复"], ["status", "completed"],
    ["user", "第二轮"], ["tool", "tests"], ["error", "无法运行"], ["status", "failed"],
  ]) realm.appendEvent({ type, text }, true);
  const transcript = node("transcript").children;
  const processes = transcript.filter(element => element.className?.includes("development-process"));
  assert.equal(processes.length, 2);
  assert.equal(processes[0].open, false);
  assert.match(processes[0].children[0].textContent, /已完成/);
  assert.match(processes[0].children[1].children[2].textContent, /working tree clean/);
  assert.equal(transcript.find(element => element.dataset.role === "assistant").children[0].textContent, "Pi");
  assert.equal(transcript.find(element => element.className === "workroom-blocker").textContent, "无法运行");
});

test("returning to the workroom restores a pending approval and then catches up to completion", async () => {
  const { realm, node, documentEvents, pageEvents } = workroom();
  const calls = [], streams = [];
  const approval = { id: "approval-1", command: "git status --short" };
  const details = [
    { status: "running", events: [{ id: 2, type: "approval", text: approval.command }], pending_approval: approval },
    { status: "completed", events: [{ id: 3, type: "approval_result" }, { id: 4, type: "status", text: "completed" }],
      pending_approval: null },
  ];
  realm.fetch = async (url, options) => {
    calls.push([url, options]);
    const payload = options.method === "GET" ? (details.length > 1 ? details.shift() : details[0]) : { ok: true };
    return { ok: true, json: async () => payload };
  };
  realm.EventSource = class {
    constructor(url) { this.url = url; streams.push(this); }
    close() { this.closed = true; }
  };
  runInNewContext(`cursor = 1; config = { sessions: [], projects: [], channels: {} };
    current = { id: "session", agent: "pi", status: "running" };
    connectStream(current.id); bindWorkroomLifecycle();`, realm);
  realm.document.hidden = true;
  documentEvents.visibilitychange();
  assert.equal(streams[0].closed, true);
  assert.equal(calls.length, 0);

  realm.document.hidden = false;
  await documentEvents.visibilitychange();
  assert.equal(calls[0][0], "/relay/workroom/sessions/session?after=1");
  assert.equal(streams[1].url, "/relay/workroom/sessions/session/events?after=2");
  assert.equal(node("approval").hidden, false);
  assert.equal(node("approval-command").textContent, approval.command);
  await node("approve").listeners.click();
  assert.deepEqual(JSON.parse(calls[1][1].body), { allow: true, remember: false, id: approval.id });

  pageEvents.pagehide();
  realm.document.hidden = false;
  const resumed = documentEvents.visibilitychange();
  await Promise.all([resumed, pageEvents.pageshow({ persisted: true })]);
  assert.equal(calls.length, 3);
  assert.equal(calls[2][0], "/relay/workroom/sessions/session?after=2");
  assert.equal(streams[1].closed, true);
  assert.equal(streams.length, 2);
  assert.equal(node("approval").hidden, true);
  assert.equal(node("task-result").hidden, false);
});
