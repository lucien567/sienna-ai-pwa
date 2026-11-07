import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./src/20-memory-center.js", import.meta.url), "utf8");

function records(kind, numbers) {
  return numbers.map(n => ({
    id: kind === "writes" ? `w-${n}` : n,
    record_id: `w-${n}`,
    created_at: new Date(Date.UTC(2026, 9, 22) + n * 60_000).toISOString(),
  }));
}

function fixture(data, { waitForInjections } = {}) {
  const textBlocks = [];
  const list = {
    children: [],
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = [...nodes]; },
  };
  const loadMore = {
    disabled: false, hidden: true,
    classList: { toggle(name, hidden) { if (name === "hidden") loadMore.hidden = hidden; } },
  };
  const buttons = Object.fromEntries(
    ["memoryAllTab", "memoryWritesTab", "memoryInjectionsTab"].map(id => [
      id, { attributes: {}, setAttribute(name, value) { this.attributes[name] = value; } },
    ]),
  );
  const requests = [];
  const detailBody = {
    scrollTop: 42,
    replaceChildren(...children) { this.children = children; },
    append() {},
  };
  const dialog = { open: false, showModal() { this.open = true; } };
  const context = vm.createContext({
    API: "/relay",
    auth: () => ({}),
    memoryTab: "all", memoryFeed: null, memoryLoadToken: 0, memoryLoading: false,
    memoryList: list, memoryListStatus: { textContent: "" }, memoryLoadMore: loadMore,
    memoryDetailDialog: dialog, memoryDetailBody: detailBody,
    formatMemoryTime: String,
    memoryElement: (tag, className, text) => ({
      tag, className, textContent: text,
      append() {}, addEventListener() {},
    }),
    memoryPill: text => ({ text }),
    memoryFacts: values => values,
    memoryTextBlock: (title, text) => {
      textBlocks.push({ title, text });
      return { title, text };
    },
    currentView: () => "memory",
    document: {
      getElementById: id => buttons[id],
      querySelector: () => ({ textContent: "" }),
    },
    URLSearchParams, Date, Number,
    fetch: async url => {
      const kind = /\/memory-center\/(writes|injections)\?/.exec(url)?.[1];
      assert.ok(kind, url);
      const params = new URLSearchParams(url.split("?")[1]);
      requests.push({ kind, params: params.toString() });
      if (kind === "injections" && waitForInjections) await waitForInjections();
      const items = data[kind];
      let first = 0;
      if (kind === "writes" && params.has("before_at")) {
        first = items.findIndex(item => item.created_at === params.get("before_at")
          && item.record_id === params.get("before_key")) + 1;
      }
      if (kind === "injections" && params.has("before_id")) {
        first = items.findIndex(item => String(item.id) === params.get("before_id")) + 1;
      }
      const page = items.slice(first, first + Number(params.get("limit")));
      const last = page.at(-1);
      const next_cursor = first + page.length < items.length && last
        ? kind === "writes"
          ? { created_at: last.created_at, record_id: last.record_id }
          : String(last.id)
        : null;
      return { ok: true, json: async () => ({ items: page, next_cursor }) };
    },
  });
  vm.runInContext(source, context, { filename: "20-memory-center.js" });
  vm.runInContext(`
    renderMemoryWriteCard = item => ({ kind: "writes", item });
    renderMemoryInjectionCard = item => ({ kind: "injections", item });
  `, context);
  return { context, list, loadMore, buttons, requests, detailBody, dialog, textBlocks };
}

test("unified view merges two paginated sources in global time order", async () => {
  const writes = records("writes", Array.from({ length: 66 }, (_, i) => 300 - i));
  const injections = records("injections", Array.from({ length: 52 }, (_, i) => 250 - i));
  const ui = fixture({ writes, injections });
  for (let page = 0; page < 4; page++) await ui.context.loadMemoryList(page === 0);
  assert.equal(ui.list.children.length, 118);
  const times = ui.list.children.map(record => Date.parse(record.item.created_at));
  assert.deepEqual(times, [...times].sort((a, b) => b - a));
  assert.equal(new Set(ui.list.children.map(record => `${record.kind}:${record.item.id}`)).size, 118);
  assert.equal(ui.loadMore.hidden, true);
  assert.deepEqual(new Set(ui.requests.map(request => request.kind)), new Set(["writes", "injections"]));
});

test("write-only and important filters fetch their expected sources", async () => {
  const injections = records("injections", [12, 11, 10]).map((record, index) => ({
    ...record,
    retrieval_status: index === 0 ? "not_requested" : "completed",
    actual_injected_count: index === 0 ? 0 : 1,
    provider_status: "completed",
  }));
  const ui = fixture({
    writes: records("writes", [7, 6, 5]),
    injections,
  });
  ui.context.setMemoryTab("writes", false);
  await ui.context.loadMemoryList(true);
  assert.equal(ui.buttons.memoryWritesTab.attributes["aria-selected"], "true");
  assert.deepEqual(ui.list.children.map(row => row.kind), ["writes", "writes", "writes"]);
  assert.deepEqual(ui.requests.map(row => row.kind), ["writes"]);
  ui.requests.length = 0;
  ui.context.setMemoryTab("important", false);
  await ui.context.loadMemoryList(true);
  assert.equal(ui.buttons.memoryInjectionsTab.attributes["aria-selected"], "true");
  assert.deepEqual(ui.list.children.map(row => row.kind), ["injections", "injections", "writes", "writes", "writes"]);
  assert.deepEqual(ui.requests.map(row => row.kind), ["writes", "injections"]);
  assert.equal(ui.loadMore.hidden, true);
});

test("switching filters ignores results from an obsolete request", async () => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const ui = fixture({
    writes: records("writes", [20, 19]),
    injections: records("injections", [8, 7]),
  }, { waitForInjections: () => gate });
  const oldLoad = ui.context.loadMemoryList(true);
  ui.context.setMemoryTab("writes", false);
  const newLoad = ui.context.loadMemoryList(true);
  await newLoad;
  assert.deepEqual(ui.list.children.map(row => row.kind), ["writes", "writes"]);
  release();
  await oldLoad;
  assert.deepEqual(ui.list.children.map(row => row.kind), ["writes", "writes"]);
});

test("detail dialog resets content scroll when opening a new record", () => {
  const ui = fixture({ writes: [], injections: [] });
  ui.context.beginMemoryDetail("记忆写入详情");
  assert.equal(ui.dialog.open, true);
  assert.equal(ui.detailBody.scrollTop, 0);
});

test("xinchao envelope body is not repeated beside its section bodies", () => {
  const ui = fixture({ writes: [], injections: [] });
  ui.context.renderMemoryInjectionDetail({
    retrieval_status: "not_requested",
    actual_injected_count: null,
    items: [
      { classification: "xinchao_context", original_text: "ENVELOPE", injected_text: "ENVELOPE" },
      { classification: "xinchao_section", source_id: "dynamic_state", original_text: "DYNAMIC", injected_text: "DYNAMIC" },
      { classification: "xinchao_section", source_id: "recent_continuity", original_text: "CONTINUITY", injected_text: "CONTINUITY" },
    ],
  });

  assert.deepEqual(ui.textBlocks.map(block => block.text), ["DYNAMIC", "CONTINUITY"]);
});
