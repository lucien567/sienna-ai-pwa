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
  assert.equal(page.get("versionHistory").open, false);
  assert.equal(page.get("mainUpdateProgress").parentElement, history);
  assert.equal(page.get("#mainUpdateStatus").textContent, "");

  page.get("versionHistory").open = true;
  page.render({ job: { id: "retry", status: "running" } });
  page.render({ job: { id: "retry", status: "failed" } });
  assert.equal(page.get("versionHistory").open, true);
  assert.equal(page.get("deployProgress").parentElement, history);
});

test("a running task summary follows each reported phase even with details collapsed", () => {
  const page = versionPage();
  const job = {
    id: "deploy", status: "running", phase: "fetch", stage_labels: { fetch: "获取版本", health: "验证健康" },
    stages: { fetch: "running", health: "waiting" },
  };
  page.render({ job });
  const panel = page.get("deployProgress");
  assert.match(panel.querySelector("summary").textContent, /进行中 · 获取版本/);
  panel.open = false;
  page.render({ job: { ...job, phase: "health", stages: { fetch: "completed", health: "running" } } });
  assert.equal(panel.open, false);
  assert.match(panel.querySelector("summary").textContent, /进行中 · 验证健康/);
  page.render({ job: { ...job, status: "completed", manager_update: { status: "restarting" } } });
  assert.match(panel.querySelector("summary").textContent, /进行中 · 重启版本管理服务/);
});

function versionPolling(responses) {
  const timers = new Map();
  let token = 0;
  let running = false;
  const status = { dataset: {} };
  const requests = [];
  const context = {
    updatePull: {}, updateRequest: 0, versionPreview: false, versionStatusRetry: null,
    versionOperation: false, historyJob: null,
    document: { hidden: false, querySelector: selector => selector === "#updateStatus" ? status
      : { classList: { contains: () => false } } },
    setTimeout(fn, delay) { timers.set(++token, { fn, delay }); return token; },
    clearTimeout(id) { timers.delete(id); },
    async mobileManagerRequest(path) {
      requests.push(path);
      const data = responses.shift();
      if (data instanceof Error) throw data;
      return { version: "test", ...data };
    },
    deploymentInProgress: job => job?.status === "running",
    showRunningVersion() {},
    renderVersionProgress(data) { running = data.job?.status === "running"; },
    versionTaskRunning: () => running,
    syncVersionActions() {},
  };
  const pollStart = settings.indexOf("function versionUpdatesVisible");
  const listeners = settings.indexOf('document.addEventListener("visibilitychange"', pollStart);
  runInNewContext(settings.slice(pollStart, listeners), context);
  return { context, requests, status, timers, async tick() {
    const [id, timer] = [...timers][0];
    timers.delete(id);
    await timer.fn();
  } };
}

test("a visible idle page discovers a task, switches to frequent polling, and pauses when hidden", async () => {
  const page = versionPolling([{ job: null }, { job: { id: "job", status: "running" } }]);
  await page.context.loadMobileUpdates({ refreshTargets: false, progressOnly: true });
  const idleDelay = [...page.timers.values()][0].delay;
  await page.tick();
  const activeDelay = [...page.timers.values()][0].delay;
  assert.ok(activeDelay < idleDelay);
  assert.deepEqual(page.requests, ["/progress", "/progress"]);
  page.context.document.hidden = true;
  await page.tick();
  assert.equal(page.requests.length, 2);
  assert.equal(page.timers.size, 0);
});

test("polling reconnects after downtime and then shows live progress again", async () => {
  const page = versionPolling([new Error("offline"), { job: { id: "job", status: "running" } }]);
  await page.context.loadMobileUpdates({ refreshTargets: false, progressOnly: true });
  assert.match(page.status.textContent, /重连/);
  await page.tick();
  assert.equal(page.status.textContent, "");
  assert.equal(page.timers.size, 1);
});
