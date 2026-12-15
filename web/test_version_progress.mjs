import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const settings = readFileSync(new URL("./src/30-settings.js", import.meta.url), "utf8");
const scripts = [
  settings.slice(settings.indexOf("function deploymentInProgress"), settings.indexOf("function versionTaskRunning")),
  settings.slice(settings.indexOf("function renderDeploymentStages"), settings.indexOf("function showRunningVersion")),
].join("\n");

function versionPage(storage = new Map()) {
  const nodes = new Map();
  function element() {
    const children = new Map();
    return {
      dataset: {}, hidden: false, open: false, textContent: "", children: [],
      querySelector(selector) {
        if (!children.has(selector)) children.set(selector, element());
        return children.get(selector);
      },
      replaceChildren(...children) { this.children = children; },
      prepend(child) { this.children.unshift(child); },
      append(child) {
        if (child.parentElement) {
          const siblings = child.parentElement.children;
          siblings.splice(siblings.indexOf(child), 1);
        }
        this.children.push(child);
        child.parentElement = this;
      },
    };
  }
  function get(id) {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  }
  const context = {
    versionProgress: {},
    document: { getElementById: get, querySelector: get, createElement: element },
    localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
    observeMain() {}, renderGitHubSync() {}, syncVersionActions() {}, renderMobileTargets() {},
  };
  runInNewContext(scripts, context);
  return { render: context.renderVersionProgress, get, storage };
}

test("dismissing one failure survives reload and a new failure still appears", () => {
  const page = versionPage();
  const failure = { job: { id: "old", status: "failed" } };
  page.render(failure);
  assert.equal(page.get("deployProgress").open, true);
  const close = page.get("deployProgress").querySelector(".version-dismiss");
  assert.equal(typeof close.onclick, "function");
  close.onclick();
  assert.equal(page.get("deployProgress").open, false);
  assert.equal(page.get("deployProgress").hidden, false);

  const reloaded = versionPage(page.storage);
  reloaded.render(failure);
  assert.equal(reloaded.get("deployProgress").open, false);
  assert.equal(reloaded.get("deployProgress").hidden, false);
  reloaded.render({ job: { id: "new", status: "failed" } });
  assert.equal(reloaded.get("deployProgress").hidden, false);
  assert.equal(reloaded.get("deployProgress").open, true);
});

test("the main update stops reporting its old failure once the corresponding retry succeeds", () => {
  const page = versionPage();
  const update = { id: "main-attempt", status: "failed", phase: "sync", message: "旧错误" };
  page.render({ update, operations: { sync: { update_id: update.id, status: "failed" } } });
  assert.equal(page.get("mainUpdateProgress").open, true);
  assert.match(page.get("mainUpdateProgress").querySelector("ol").children[0].textContent, /旧错误/);
  page.render({ update, operations: { sync: { status: "running" }, cleanup: { status: "completed" } } });
  assert.equal(page.get("mainUpdateProgress").open, true);
  assert.match(page.get("mainUpdateProgress").querySelector("ol").children[0].textContent, /旧错误/);
  page.render({ update, operations: { sync: { status: "completed" } } });
  assert.equal(page.get("mainUpdateProgress").open, false);
  assert.equal(page.get("syncProgress").dataset.status, "completed");
  assert.equal(page.get("#mainUpdateStatus").textContent, "");
});

test("confirmation and recovery remain visible even if the same task had a dismissed failure", () => {
  const page = versionPage();
  const job = { id: "same-task", status: "failed" };
  page.render({ job });
  const close = page.get("deployProgress").querySelector(".version-dismiss");
  assert.equal(typeof close.onclick, "function");
  close.onclick();
  page.render({ job: { ...job, status: "recovery_required" }, update: { id: "update", status: "confirm" } });
  assert.equal(page.get("deployProgress").hidden, false);
  assert.equal(page.get("deployProgress").open, true);
  assert.equal(close.hidden, true);
  assert.match(page.get("#mainUpdateStatus").textContent, /确认/);
});

test("cancelling a cleanup review cannot clear an unfinished cleanup failure", () => {
  const page = versionPage();
  const update = { id: "update", status: "failed", phase: "clean", message: "清理未完成" };
  page.render({ update, operations: { cleanup: { status: "skipped", phase: "check" } } });
  assert.equal(page.get("mainUpdateProgress").open, true);
  assert.match(page.get("mainUpdateProgress").querySelector("ol").children[0].textContent, /清理未完成/);
  page.render({ update, operations: { cleanup: { status: "completed", phase: "clean" } } });
  assert.equal(page.get("mainUpdateProgress").open, false);
});

test("dismissing a failed main update also dismisses its failed step, while an unrelated failure remains", () => {
  const page = versionPage();
  page.render({
    update: { id: "update", status: "failed", phase: "sync" },
    operations: {
      sync: { id: "sync", update_id: "update", status: "failed" },
      merge: { id: "merge", status: "failed" },
    },
  });
  page.get("mainUpdateProgress").querySelector(".version-dismiss").onclick();
  assert.equal(page.get("mainUpdateProgress").open, false);
  assert.equal(page.get("syncProgress").open, false);
  assert.equal(page.get("syncProgress").hidden, false);
  assert.equal(page.get("mergeProgress").open, true);
});

test("running and unresolved tasks stay in current progress and terminal results move to history", () => {
  const page = versionPage();
  page.render({
    job: { id: "deploy", status: "completed", manager_update: { status: "restarting" } },
    operations: {
      sync: { id: "sync", status: "completed" },
      merge: { id: "merge", status: "interrupted" },
      cleanup: { id: "cleanup", status: "confirm" },
    },
  });
  const current = page.get("versionProgress");
  const history = page.get("versionOperationHistory");
  assert.equal(page.get("deployProgress").parentElement, current);
  assert.equal(page.get("mergeProgress").parentElement, current);
  assert.equal(page.get("cleanupProgress").parentElement, current);
  assert.equal(page.get("syncProgress").parentElement, history);
  assert.equal(page.get("versionProgressEmpty").hidden, true);
  assert.equal(page.get("versionHistory").open, false);

  page.render({ job: { id: "deploy", status: "completed" }, update: { id: "update", status: "completed" } });
  assert.equal(page.get("versionProgressEmpty").hidden, false);
  assert.equal(page.get("deployProgress").parentElement, history);
  assert.equal(page.get("versionHistory").open, true);
  assert.equal(page.get("mainUpdateProgress").parentElement, history);
  assert.equal(page.get("#mainUpdateStatus").textContent, "");
});
