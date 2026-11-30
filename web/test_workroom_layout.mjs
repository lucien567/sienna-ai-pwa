import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { runInNewContext } from "node:vm";

const script = await readFile(new URL("./workroom/workroom.js", import.meta.url), "utf8");

function workroom(initialPreference) {
  let preference = initialPreference;
  const nodes = new Map();
  const element = () => ({
    hidden: true, open: false, dataset: {}, children: [], listeners: {},
    addEventListener(name, callback) { this.listeners[name] = callback; },
    append(...children) { this.children.push(...children); },
    insertBefore(child) { this.children.push(child); },
    replaceChildren(...children) { this.children = children; },
    scrollHeight: 0, scrollTop: 0, clientHeight: 0,
  });
  const realm = {
    document: {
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
    window: {},
    requestAnimationFrame() {},
  };
  runInNewContext(script.replace(/^import .*\n/, "").replace(/\nboot\(\);\s*$/, "") +
    "\ncurrent = { id: 'session', agent: 'pi', status: 'running' };", realm);
  return { realm, node: id => realm.document.getElementById(id), getPreference: () => preference };
}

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
