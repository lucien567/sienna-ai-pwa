import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./src/35-usage-statistics.js", import.meta.url), "utf8");

test("usage failures and paged call records use the selected filters", async () => {
  function element() {
    return {
      value: "", children: [], listeners: {},
      get options() { return this.children; },
      append(...children) { this.children.push(...children); },
      add(child) { this.append(child); },
      replaceChildren(...children) { this.children = children; this.value = children[0]?.value ?? ""; },
      addEventListener(type, callback) { this.listeners[type] = callback; },
    };
  }
  class Option {
    constructor(label, value) { this.label = label; this.value = value; }
  }
  const nodes = new Map();
  const requests = [];
  const pageTwo = Promise.withResolvers();
  const context = vm.createContext({
    API: "/relay", ROUTES: [], URLSearchParams, Option, usageNumber: String, usageSeconds: String,
    currentView: () => "stats",
    document: {
      createElement: element,
      querySelector(id) {
        if (!nodes.has(id)) nodes.set(id, element());
        return nodes.get(id);
      },
    },
    fetch: async url => {
      if (url.endsWith("/codex-rate-limits")) return { ok: true, json: async () => ({}) };
      const query = new URL(url, "http://localhost").searchParams;
      requests.push(query);
      const page = Number(query.get("detail_page"));
      if (page === 2) await pageTwo.promise;
      const data = page ? {
        page, has_more: page === 1,
        items: [{ provider_id: "codex", model_id: query.get("source") || "newest", status: "timeout",
                  thread: { conversation: "home", state: "复用", id: "abcd1234" }, cache_hit_percent: 99.91,
                  source: "chat", recorded_at: "2026-06-01T00:00:00Z", input_tokens: null, output_tokens: 0 }],
      } : { summary: { failed_attempts: 5 } };
      return { ok: true, json: async () => data };
    },
  });
  vm.runInContext(source, context);
  const node = id => nodes.get("#" + id);
  const settle = () => new Promise(resolve => setImmediate(resolve));
  node("statsPeriod").value = "30";

  await vm.runInContext("loadUsageStats()", context);
  await settle();
  const failure = node("statsSummary").children.find(tile => tile.children[0].textContent === "失败调用");
  assert.equal(failure.children[1].textContent, "5");
  assert.equal(node("statsCallsNext").disabled, false);
  const [, contextRow, usageRow] = node("statsCalls").children[0].children;
  assert.match(contextRow.textContent, /对话 home · Thread 复用 abcd1234/);
  assert.match(usageRow.textContent, /99\.91%/);
  node("statsCallsNext").listeners.click();
  assert.deepEqual(requests.map(query => query.get("detail_page")), [null, "1", "2"]);

  node("statsSourceFilter").value = "hook";
  await node("statsSourceFilter").listeners.change();
  await settle();
  pageTwo.resolve();
  await settle();
  assert.equal(requests.at(-1).get("source"), "hook");
  assert.equal(requests.at(-1).get("detail_page"), "1");
  assert.equal(node("statsCallsStatus").textContent, "第 1 页");
  const [model, status] = node("statsCalls").children[0].children[0].children;
  assert.equal(model.textContent, "codex · hook");
  assert.equal(status.textContent, "超时");
  assert.equal(node("statsCallsPrev").disabled, true);
});
