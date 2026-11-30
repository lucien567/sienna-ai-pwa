import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { runInNewContext } from "node:vm";

const script = await readFile(new URL("./workroom/workroom.js", import.meta.url), "utf8");

function workroom() {
  const nodes = new Map();
  const element = () => ({
    hidden: true, dataset: {}, children: [],
    addEventListener() {},
    append(...children) { this.children.push(...children); },
    insertBefore(child) { this.children.push(child); },
    replaceChildren(...children) { this.children = children; },
    scrollHeight: 0, scrollTop: 0, clientHeight: 0,
  });
  const realm = {
    URLSearchParams,
    location: { search: "" },
    document: {
      getElementById(id) {
        if (!nodes.has(id)) nodes.set(id, element());
        return nodes.get(id);
      },
      createElement: element,
      createTextNode: value => value,
    },
    window: {},
    requestAnimationFrame() {},
  };
  runInNewContext(script.replace(/^import .*\n/, "").replace(/\nboot\(\);\s*$/, "") +
    "\ncurrent = { id: 'session', agent: 'pi', status: 'running' };", realm);
  return { realm, notice: nodes.get("notice"), logs: realm.document.getElementById("logs") };
}

test("a subsequent reply removes a stale error banner and retains its diagnostic log", () => {
  const { realm, notice, logs } = workroom();
  realm.appendEvent({ type: "error", text: "模型服务返回 HTTP 404" });
  assert.equal(notice.hidden, false);
  realm.appendEvent({ type: "delta", text: "恢复后的回复" });
  assert.equal(notice.hidden, true);
  assert.equal(logs.children[0].textContent, "错误 · 模型服务返回 HTTP 404");
});

test("failure and unrelated request errors stay visible", () => {
  const { realm, notice } = workroom();
  realm.appendEvent({ type: "error", text: "模型服务返回 HTTP 404" });
  realm.appendEvent({ type: "status", text: "failed" });
  assert.equal(notice.hidden, false);
  realm.displayError(new Error("提交失败"));
  realm.appendEvent({ type: "status", text: "completed" });
  assert.equal(notice.hidden, false);
  assert.equal(notice.children[0], "提交失败");
});


test("successful completion clears a reply recovery error even without text", () => {
  const { realm, notice } = workroom();
  realm.displayError(new Error("请求失败（404）"), false, true);
  realm.appendEvent({ type: "status", text: "completed" });
  assert.equal(notice.hidden, true);
  assert.equal(notice.children.length, 0);
});
