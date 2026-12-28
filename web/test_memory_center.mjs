import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./src/20-memory-center.js", import.meta.url), "utf8");
const mindSource = readFileSync(new URL("./mind-ui.js", import.meta.url), "utf8");
const { createMindUI } = await import("data:text/javascript;base64," + Buffer.from(mindSource).toString("base64"));
const script = source.replace(/^import .*\r?\n/, "");

function records(kind, numbers) {
  return numbers.map(n => ({
    id: kind === "writes" ? `w-${n}` : n,
    record_id: `w-${n}`,
    created_at: new Date(Date.UTC(2026, 9, 22) + n * 60_000).toISOString(),
  }));
}

function fixture(data, { waitForInjections } = {}) {
  const textBlocks = [];
  const elements = [];
  const list = {
    children: [],
    style: { minHeight: "" },
    get offsetHeight() { return Math.max(this.children.length * 100, parseInt(this.style.minHeight, 10) || 0); },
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
    API: "/relay", createMindUI,
    refreshModelPickerSettings: async () => {}, renderTextModelSelect() {}, textModelSelection: JSON.parse,
    auth: () => ({}),
    memoryTab: "all", memoryFeed: null, memoryLoadToken: 0, memoryLoading: false,
    memoryList: list, memoryListStatus: { textContent: "" }, memoryLoadMore: loadMore,
    memoryDetailDialog: dialog, memoryDetailBody: detailBody,
    showSurfaceDialog: target => target.showModal(),
    formatMemoryTime: String,
    memoryElement: (tag, className, text) => {
      const element = {
        tag, className, textContent: text, children: [], handlers: {},
        setAttribute(name, value) { this[name] = value; },
        append(...children) { this.children.push(...children); },
        replaceChildren(...children) { this.children = children; },
        addEventListener(event, handler) { this.handlers[event] = handler; },
      };
      elements.push(element);
      return element;
    },
    memoryPill: text => ({ text }),
    memoryFacts: values => values,
    memoryTextBlock: (title, text) => {
      textBlocks.push({ title, text });
      return { title, text };
    },
    currentView: () => "memory",
    document: {
      addEventListener() {},
      getElementById: id => buttons[id],
      querySelectorAll: () => [],
      querySelector: () => ({ textContent: "", addEventListener() {}, disabled: false,
        elements: { query: { value: "" } }, classList: { add() {}, toggle() {} } }),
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
  vm.runInContext(script, context, { filename: "20-memory-center.js" });
  vm.runInContext(`
    renderMemoryWriteCard = item => ({ kind: "writes", item });
    renderMemoryInjectionCard = item => ({ kind: "injections", item });
  `, context);
  return { context, list, loadMore, buttons, requests, detailBody, dialog, textBlocks, elements };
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

test("write-only and injection-only filters fetch their expected sources", async () => {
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
  ui.context.setMemoryTab("injections", false);
  await ui.context.loadMemoryList(true);
  assert.equal(ui.buttons.memoryInjectionsTab.attributes["aria-selected"], "true");
  assert.deepEqual(ui.list.children.map(row => row.kind), ["injections", "injections", "injections"]);
  assert.deepEqual(ui.requests.map(row => row.kind), ["injections"]);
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

test("filter reload reserves list height until the current request finishes", async () => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const ui = fixture({
    writes: records("writes", [20, 19, 18]),
    injections: records("injections", [8]),
  }, { waitForInjections: () => gate });
  ui.context.setMemoryTab("writes", false);
  await ui.context.loadMemoryList(true);
  const height = ui.list.offsetHeight;
  ui.context.setMemoryTab("injections", false);
  const pending = ui.context.loadMemoryList(true);
  assert.equal(ui.list.children.length, 0);
  assert.equal(ui.list.style.minHeight, `${height}px`);
  assert.equal(ui.list.offsetHeight, height);
  release();
  await pending;
  assert.equal(ui.list.style.minHeight, "");
  assert.deepEqual(ui.list.children.map(row => row.kind), ["injections"]);
});

test("detail dialog resets content scroll when opening a new record", () => {
  const ui = fixture({ writes: [], injections: [] });
  ui.context.beginMemoryDetail("记忆写入详情");
  assert.equal(ui.dialog.open, true);
  assert.equal(ui.detailBody.scrollTop, 0);
});

test("memory run detail groups modules into closed drawers without repeating the xinchao envelope", () => {
  const ui = fixture({ writes: [], injections: [] });
  ui.context.renderMemoryInjectionDetail({
    retrieval_status: "not_requested",
    actual_injected_count: null,
    context_status: "prepared",
    request_status: "attempted",
    provider_status: "succeeded",
    excluded_count: 1,
    xinchao_settlement: { revision: 8562, interaction: { applied: false, reasonCode: "no_interaction_outcome", affectedDrives: [] } },
    items: [
      { classification: "xinchao_context", retrieval_status: "succeeded", selection_status: "selected", original_text: "ENVELOPE", injected_text: "ENVELOPE" },
      { classification: "xinchao_now", retrieval_status: "succeeded", selection_status: "selected", original_text: "NOW", injected_text: "NOW" },
      { classification: "xinchao_section", source_id: "dynamic_state", retrieval_status: "succeeded", selection_status: "selected", original_text: "DYNAMIC", injected_text: "DYNAMIC" },
      { classification: "xinchao_section", source_id: "recent_continuity", retrieval_status: "succeeded", selection_status: "selected", original_text: "CONTINUITY", injected_text: "CONTINUITY" },
      { classification: "xinchao_section", source_id: "dream_residue", retrieval_status: "succeeded", selection_status: "selected", original_text: "DREAM", injected_text: "DREAM" },
      { classification: "space_context", title: "Traceable cross-space context", retrieval_status: "succeeded", selection_status: "selected", original_text: "SPACE", injected_text: "SPACE" },
      { classification: "context_capsule", title: "Capsule", retrieval_status: "succeeded", selection_status: "not_selected", original_text: "CAPSULE", injected_text: "CAPSULE" },
    ],
  });

  assert.deepEqual(
    ui.textBlocks.filter(block => block.title === "内容").map(block => block.text),
    ["DYNAMIC", "NOW", "CONTINUITY", "DREAM", "SPACE", "CAPSULE", "SPACE"],
  );
  assert.ok(!ui.textBlocks.some(block => block.title === "内容" && block.text === "ENVELOPE"));
  const labels = ui.elements.map(element => element.textContent).filter(Boolean);
  for (const label of [
    "心潮", "动态状态", "近期连续性（OB）", "梦境残留", "跨空间上下文",
    "未带入内容", "回复之后发生了什么", "技术记录",
  ]) assert.ok(labels.includes(label), label);
  for (const title of ["本轮状态", "心潮"]) {
    const card = ui.elements.find(element => element.tag === "details"
      && element.children[0]?.tag === "summary"
      && element.children[0].children.some(child => child.textContent === title));
    assert.ok(card, `${title} should be an outer drawer`);
    assert.notEqual(card.open, true);
  }
  assert.ok(!labels.includes("Provider 成功返回只说明整次请求完成，不代表每个模块都已带入，也不能证明模型实际采用了哪些内容。"));
  assert.ok(!labels.includes("整封 xinchao_context 只作运行依据；下方按章节展示，不重复铺开同一份正文。"));
  assert.ok(ui.elements.filter(element => element.tag === "details").every(element => element.open !== true));
  const heartRaw = ui.elements.find(element => element.tag === "details" && element.children[0]?.textContent === "心潮原始记录");
  assert.ok(heartRaw, "raw heart entries should share one drawer");
  assert.deepEqual(heartRaw.children.slice(1).map(element => element.children[0].children[0].textContent), [
    "心潮总上下文", "本轮此刻状态", "动态状态", "近期连续性（OB）", "梦境残留",
  ]);
  const rawSettlement = ui.elements.find(element => element.tag === "details" && element.children[0]?.textContent === "查看原始心潮结算日志");
  assert.ok(rawSettlement, "raw settlement JSON should be in a closed drawer");
  assert.ok(rawSettlement.children[1]?.some(row => row[0] === "结算版本" && row[1] === 8562));
  const rawJson = rawSettlement.children.find(child => child.tag === "details"
    && child.children[0]?.textContent === "查看 JSON 原文");
  assert.ok(rawJson);
  assert.ok(rawJson.children[1]?.text.includes('"revision": 8562'));
  assert.ok(!labels.includes("这条回复详情没有与 grow 一一关联的记录；是否写入请到“记忆写入”记录查看。"));
  const obText = [
    "[bucket_id:one] [domain:关系,共同记忆] [tags:回忆] [content_role:stored_memory_data] 这是第一段回忆。",
    "[bucket_id:two] [domain:项目] [tags:计划] [instructions:false] 这是第二段记录。",
  ].join("\n");
  const readable = ui.context.memoryReadableContinuity(obText);
  assert.equal(readable.tag, "div");
  const cards = readable.children.filter(child => child.className === "memory-readable-part");
  assert.equal(cards.length, 2);
  assert.deepEqual(cards.map(card => card.children[0].children[0].textContent), [
    "片段 1 · 关系,共同记忆", "片段 2 · 项目",
  ]);
  assert.equal(cards[0].children[1].textContent, "这是第一段回忆。");
  assert.ok(readable.children.at(-1).children[1].text === obText);
  assert.ok(cards.every(card => card.open !== true));
  const crossSpaceText = JSON.stringify({
    current_space: "chat",
    recent_continuation: [],
    related_real_history: [
      { type: "annotation", book_title: "真爱假说", text: "Lucien 留下的一段共读批注。", created_at: "2026-10-26T16:41:56Z" },
    ],
    bookshelf: [{ title: "真爱假说", position: 8204, length: 203499 }],
  });
  const crossSpaceView = ui.context.memoryReadableSpaceContext(crossSpaceText);
  assert.equal(crossSpaceView.className, "memory-readable-space");
  assert.equal(crossSpaceView.children[1].find(row => row[0] === "关联历史")[1], "1 条");
  const spaceCards = crossSpaceView.children.filter(child => child.className === "memory-readable-part");
  assert.equal(spaceCards.length, 2);
  assert.equal(spaceCards[0].children[0].children[0].textContent, "共读批注 1 · 真爱假说");
  assert.equal(spaceCards[0].children[1].textContent, "Lucien 留下的一段共读批注。");
  assert.equal(spaceCards[1].children[0].children[0].textContent, "真爱假说");
  assert.equal(crossSpaceView.children.at(-1).children[1].text, crossSpaceText);
  assert.ok(spaceCards.every(card => card.open !== true));
  const malformedSpace = ui.context.memoryReadableSpaceContext("{not-json");
  assert.equal(malformedSpace.text, "{not-json");
  const table = ui.elements.find(element => element.tag === "table" && element.className === "memory-overview-table");
  assert.ok(table);
  assert.deepEqual(table.children[0].children[0].children.map(cell => cell.textContent), ["模块", "获取", "返回", "带入请求"]);
  const rows = table.children[1].children;
  assert.equal(rows.length, 4);
  assert.deepEqual(rows.map(row => row.children[0].textContent), ["心潮", "近期连续性（OB）", "梦境残留", "跨空间"]);
  assert.deepEqual(rows[0].children.map(cell => cell.children[0]?.textContent || cell.textContent), ["心潮", "已调用", "已返回", "已加入"]);
  assert.equal(ui.context.memoryOverviewStatusText("使用缓存"), "缓存");
  assert.equal(ui.context.memoryOverviewStatusText("无法确认"), "无法确认");
  assert.ok(!labels.includes("Traceable cross-space context"));
  assert.ok(!labels.includes("Provider 已成功返回"));
  assert.equal(
    ui.context.memoryRunLine(undefined, { context_status: "prepared", request_status: "attempted" }),
    "调用 无法确认 · 返回 无法确认 · 带入 无法确认",
  );
  assert.equal(
    ui.context.memoryInjectionEvidence(
      { selection_status: "selected", injection_status: "not_resent_provider_context_untraceable" },
      { context_status: "prepared", request_status: "attempted", provider_status: "succeeded" },
    ),
    "无法确认",
  );
  assert.ok(!source.includes("当前来源没有可可靠关联的逐条原始对话证据"));
});

test("write detail keeps raw receipts accessible without expanding verbose sections", () => {
  const ui = fixture({ writes: [], injections: [] });
  const receipt = { tool: "grow", success: true, item_count: 3, created_count: 3, merged_count: 0, batch_id: "batch-1" };
  ui.context.renderMemoryWriteDetail({
    title: "原生 grow 写入", mode: "native", status: "completed", outcome: "succeeded",
    created_at: "2026-11-09T00:40:00Z", target_storage: "ombre_brain",
    reason: "OB 已返回可验证的原生 grow 回执",
    memories: [], evidence: [{ role: "user", id: 1556, created_at: "2026-11-09T00:40:00Z", text: "用于验收的对话" }],
    attempts: [], jobs: [{ ob_tool: "grow", status: "completed", receipt, source_message_ids: [1556, 1557] }],
  });
  const labels = ui.elements.map(element => element.textContent).filter(Boolean);
  assert.ok(!labels.some(label => label.includes("真实原因：") || label.includes("为避免复制私密聊天正文")));
  assert.ok(!labels.includes("原生 grow 内容"), "empty native grow section should be omitted");
  const drawer = title => ui.elements.find(element => element.tag === "details"
    && element.className === "memory-detail-section memory-write-drawer"
    && element.children[0]?.children[0]?.textContent === title);
  assert.ok(drawer("原始对话证据"));
  assert.ok(drawer("执行记录"));
  assert.notEqual(drawer("原始对话证据").open, true);
  assert.notEqual(drawer("执行记录").open, true);
  const receiptView = ui.context.memoryWriteReceipt(receipt);
  assert.equal(receiptView.children[0].length, 4);
  assert.equal(receiptView.children[0][2][1], "3 条");
  const rawDrawer = receiptView.children[1];
  assert.equal(rawDrawer.tag, "details");
  assert.equal(rawDrawer.children[0].textContent, "查看完整 OB 回执");
  assert.notEqual(rawDrawer.open, true);
  assert.ok(rawDrawer.children[1].text.includes('"batch_id": "batch-1"'));
  ui.context.renderMemoryWriteDetail({
    title: "Writer 写入", mode: "autonomous", memories: [{ title: "测试记忆" }],
    evidence: [], attempts: [], jobs: [],
  });
  assert.ok(drawer("Writer 记录的记忆正文"));
  assert.notEqual(drawer("Writer 记录的记忆正文").open, true);
  assert.ok(!ui.elements.some(element => element.tag === "details" && element.open === true));
});

test("ordinary memory ignores an obsolete reload and applies both filters", async () => {
  const ui = fixture({ writes: [], injections: [] });
  const library = { replaceChildren() {}, querySelector() { return null; } };
  function filterGroup(...values) {
    const buttons = values.map(filter => ({
      dataset: { filter },
      setAttribute(name, value) { this[name] = value; },
    }));
    return { querySelectorAll: () => buttons, buttons };
  }
  const type = filterGroup("", "feel", "knowledge");
  const status = filterGroup("", "active", "archived");
  ui.context.document.querySelector = selector => selector === "#memoryLibraryList" ? library : {};
  const registryResolvers = [];
  vm.runInContext("globalThis.testMind = mind", ui.context);
  ui.context.testMind.loadRegistry = () => new Promise(resolve => registryResolvers.push(resolve));
  const requests = [];
  ui.context.memoryCenterRequest = async path => {
    requests.push(path);
    return { items: [], next_cursor: null };
  };

  ui.context.testMind.restoreNavigationState({ category: "feel", layer: "archived" });
  ui.context.testMind.libraryFilters(type, status);
  assert.deepEqual(type.buttons.map(button => button["aria-pressed"]), ["false", "true", "false"]);
  assert.deepEqual(status.buttons.map(button => button["aria-pressed"]), ["false", "false", "true"]);
  const stale = ui.context.loadMemoryLibrary();
  const byType = type.buttons[2].onclick();
  assert.equal(ui.context.testMind.layer, "archived");
  assert.deepEqual(type.buttons.map(button => button["aria-pressed"]), ["false", "false", "true"]);
  registryResolvers[1]();
  registryResolvers[0]();
  await Promise.all([byType, stale]);

  const byStatus = status.buttons[1].onclick();
  assert.deepEqual(status.buttons.map(button => button["aria-pressed"]), ["false", "true", "false"]);
  registryResolvers[2]();
  await byStatus;
  assert.deepEqual(requests, [
    "library?query=&category=knowledge&layer=archived",
    "library?query=&category=knowledge&layer=active",
  ]);
});

test("garden uses saved recognition text and only draws recorded growth", () => {
  const ui = fixture({ writes: [], injections: [] });
  const nodes = new Map();
  const root = { isConnected: false, querySelector(selector) {
    if (!nodes.has(selector)) nodes.set(selector, {children: [], style: {},
      append(...children) { this.children.push(...children); },
      replaceChildren(...children) { this.children = children; },
    });
    return nodes.get(selector);
  } };
  const records = [
    {id: 1, active: true, content: "真实认知", created_at: "2026-12-02T06:00:00Z",
      history: [{version: 2, operation: "write", active: 1}, {version: 3, operation: null, active: 1}]},
    {id: 2, active: false, content: "归档认知", reason: "已归档", created_at: "2026-12-01T06:00:00Z"},
  ];
  records.push({id: 3, active: true, content: "先形成的认知", created_at: "2026-12-01T06:00:00Z"});
  for (let i = 0; i < 8; i++) {
    records.push({id: 20+i, active: false, content: "旧标本", created_at: "2026-10-01T06:00:00Z"});
  }
  for (let day = 3; day <= 5; day++) {
    records.push({id: day+30, active: true, content: "认知 " + day, created_at: "2026-12-0" + day + "T06:00:00Z"});
  }
  ui.context.mountCoreGarden(root, records, () => {});
  assert.equal(nodes.get("#garden-index").children.length, 4);
  nodes.get("#garden-index-pages").children[2].onclick();
  assert.equal(nodes.get("#garden-index").children.length, 1);
  nodes.get("#garden-index-pages").children[0].onclick();
  const [earlier, plant] = nodes.get("#garden-index").children;
  assert.equal(earlier.children[2].textContent, "先形成的认知");
  assert.equal(plant.children[2].textContent, "真实认知");
  assert.match(plant.children[1].textContent, /^12月\d+日$/);
  assert.equal(plant["aria-haspopup"], "dialog");
  plant.onclick();
  const [observation] = ui.context.memoryDetailBody.children;
  assert.equal(observation.children[1].textContent, "真实认知");
  assert.equal(observation.children[3].children[0].textContent, "回望认知的变化");
  const winterPlant = plant.children[0].innerHTML;
  assert.equal((winterPlant.match(/#C0D2A4/g) || []).length, 1);
  assert.equal(nodes.get("#garden-months").children[11]["aria-pressed"], "true");
  nodes.get("#garden-seasons").children[0].onclick();
  assert.notEqual(plant.children[0].innerHTML, winterPlant);
  assert.equal(nodes.get("#garden-months").children[11]["aria-pressed"], "true");
  nodes.get("#garden-seasons").children[3].onclick();
  assert.equal(plant.children[0].innerHTML, winterPlant);
  const scene = nodes.get("#garden-landscape").innerHTML;
  nodes.get("#garden-months").children[0].onclick();
  assert.equal(nodes.get("#garden-index").children[0].className, "garden-empty");
  assert.equal((scene.match(/scale\(1.23\)/g) || []).length, 2);
  assert.equal((nodes.get("#garden-landscape").innerHTML.match(/scale\(1.23\)/g) || []).length, 2);
  assert.equal(nodes.get("#garden-archive-list").children.length, 8);
  nodes.get("#garden-archive-pages").children[2].onclick();
  assert.equal(nodes.get("#garden-archive-list").children[0].children[1].children[1].textContent, "归档认知");
  nodes.get("#garden-archive-pages").children[0].onclick();
  assert.equal(nodes.get("#garden-archive-list").children.length, 8);
  const search = nodes.get("#garden-search");
  search.oninput({target: {value: "归档"}});
  assert.equal(nodes.get("#garden-index").children[0].className, "garden-empty");
  assert.equal(nodes.get("#garden-archive-list").children.length, 1);
});

test("core timeline presents saved snapshots and reasons without generating content", async () => {
  const ui = fixture({ writes: [], injections: [] });
  const formed = "2026-12-01T06:00:00Z";
  const merged = "2026-12-02T06:00:00.042145Z";
  const revised = "2026-12-02T06:00:00.057459Z";
  const requests = [];
  ui.context.memoryCenterRequest = async (path, method) => {
    requests.push([path, method]);
    if (path === "core/2/history") return { items: [
      { version: 3, active: true, content: "当前正文", reason: "当前理由", changed_at: revised, operation: "write" },
      { version: 2, active: true, content: "合并后的正文", reason: "两条认知来自同一段经历，合并保留。", source_ids: "[15,16]", changed_at: merged, operation: "merge" },
      { version: 1, active: true, content: "最初正文", reason: "初次形成", changed_at: formed, operation: "write" },
    ] };
    if (method === "POST") return {};
    assert.fail("Unexpected request " + path);
  };
  const card = ui.context.coreMemoryCard(
    { id: 2, version: 3, active: true, content: "当前正文", created_at: formed, updated_at: revised }, () => {});
  ui.context.coreMemoryCard(
    { id: 1, version: 2, active: false, content: "旧正文", reason: "已并入当前认知", created_at: formed, updated_at: merged }, () => {});
  assert.deepEqual(requests, []);
  assert.match(card.children[0].textContent, /^首次形成 · 2026/);
  assert.equal(card.children[1].textContent, "当前正文");
  assert.match(card.children[2].textContent, /^最近修订 · 2026/);
  assert.ok(ui.textBlocks.some(block => block.title === "归档原因" && block.text === "已并入当前认知"));

  const history = card.children[3];
  assert.equal(history.children[0].textContent, "回望认知的变化");
  assert.notEqual(history.open, true);
  history.open = true;
  await history.handlers.toggle();
  const [firstDay, secondDay] = history.children[1].children;
  assert.match(firstDay.children[1].children[0].textContent, /首次形成$/);
  assert.equal(firstDay.children[1].children[1].textContent, "最初正文");
  const [, merge, update] = secondDay.children;
  assert.match(merge.children[0].textContent, /\.042145 · 合并认知$/);
  assert.match(update.children[0].textContent, /\.057459 · 补充或修订$/);
  assert.equal(merge.children[1].textContent, "合并后的正文");
  assert.ok(ui.textBlocks.some(block => block.title === "变化理由" && block.text === "两条认知来自同一段经历，合并保留。"));
  assert.ok(ui.textBlocks.some(block => block.title === "来源消息" && block.text === "[15,16]"));
  assert.deepEqual(requests, [["core/2/history", undefined]]);
  const restore = merge.children.at(-1);
  assert.equal(restore.textContent, "恢复这条认知");
  await restore.handlers.click();
  assert.ok(requests.some(([path, method]) => path === "core/2/restore/2?expected_version=3" && method === "POST"));
});

test("restored memory tabs use the same directional animation as dock taps", () => {
  const ui = fixture({ writes: [], injections: [] });
  const content = { scrollTop: 0 };
  const view = {
    classList: { contains: () => false },
    querySelector: selector => selector === ".memory-content" ? content : null,
    querySelectorAll: () => [],
  };
  const header = { setAttribute() {}, classList: { toggle() {} }, replaceChildren() {} };
  ui.context.document.querySelector = selector => selector === "#memoryView" ? view
    : selector === "#memoryView .memory-content" ? content : header;
  const motions = [], events = [];
  Object.assign(ui.context, {
    clearTimeout() {},
    settleSurfaceTransition() {},
    transitionSurface: (update, options) => {
      assert.equal(options.target, content);
      motions.push(options.direction);
      events.push("animate");
      update();
    },
    captureHomePage: () => ({ view: "memory" }),
    navigateSubpage: () => events.push("navigate"),
    loadCoreLibrary: () => {},
  });
  vm.runInContext('mind.overview = () => {}; mind.thoughts = () => {};', ui.context);
  ui.context.showMemoryPage("overview", { animate: false });
  ui.context.showMemoryPage("core", { tab: true });
  ui.context.showMemoryPage("thoughts", { tab: true });
  ui.context.showMemoryPage("overview", { tab: true, refresh: true, restore: () => events.push("restore") });
  assert.deepEqual(motions, ["tab-forward", "tab-forward", "tab-back"]);
  assert.deepEqual(events, ["navigate", "animate", "navigate", "animate", "animate", "restore"]);
});

test("memory center opens one panel and loads only its associated data", () => {
  const ui = fixture({ writes: [], injections: [] });
  const pages = ["overview", "recent", "organizer", "recall", "index", "transfer"];
  const panels = pages.map(memoryPage => ({
    dataset: { memoryPage },
    hidden: false,
    classList: { toggle(_className, hidden) { panels.find(panel => panel.dataset.memoryPage === memoryPage).hidden = hidden; } },
  }));
  const title = {};
  const back = { setAttribute(_name, label) { this.label = label; } };
  const content = { scrollTop: 0 };
  const view = {
    querySelector: selector => selector === ".memory-content" ? content : null,
    querySelectorAll: selector => selector === "[data-memory-page]" ? panels : [],
  };
  const subtitle = {};
  const dock = { classList: { toggle() {} } };
  ui.context.clearTimeout = () => {};
  ui.context.document.querySelector = selector => ({
    "#memoryView": view, "#memoryTitle": title, "#memoryBack": back,
    "#mindSubtitle": subtitle, "#mindDock": dock,
  })[selector];
  const loaded = [];
  ui.context.loadMemoryOrganizerSettings = () => loaded.push("organizer");
  ui.context.loadMemoryRecallSettings = () => assert.fail("recall settings loaded from organizer");
  ui.context.showMemoryPage("organizer", { animate: false });
  assert.deepEqual(panels.filter(panel => !panel.hidden).map(panel => panel.dataset.memoryPage), ["organizer"]);
  assert.deepEqual(loaded, ["organizer"]);
  assert.equal(title.textContent, "记忆整理");
  assert.equal(back.label, "返回上一级");
});

test("retrieval tabs and index drill-down preserve the selected page and scroll position", () => {
  const ui = fixture({ writes: [], injections: [] });
  const tabs = ["recall", "recall-settings", "index"].map(memoryTab => ({
    dataset: { memoryTab }, setAttribute(_name, value) { this.selected = value; },
  }));
  const tabBar = { classList: { toggle(_name, hidden) { tabBar.hidden = hidden; } } };
  const content = { scrollTop: 0 };
  const view = {
    classList: { contains: () => false },
    querySelector: selector => ({ ".memory-content": content, "#memoryToolTabs": tabBar })[selector],
    querySelectorAll: selector => selector === "[data-memory-tab]" ? tabs : [],
  };
  const header = { setAttribute(_name, value) { this.label = value; }, classList: { toggle() {} } };
  const loaded = [];
  const navigation = [];
  const conversation = { id: "chat-a", title: "聊天 A" };
  Object.assign(ui.context, {
    clearTimeout() {},
    settleSurfaceTransition() {},
    transitionSurface: update => update(),
    captureHomePage: () => ({ view: "memory" }),
    navigateSubpage: (entry, options) => navigation.push([entry.page, options.replace]),
    loadMemoryRecallSettings: () => loaded.push("settings"),
    loadMemoryIndex: () => loaded.push("index"),
  });
  ui.context.document.querySelector = selector => selector.startsWith("#memoryView") && selector.endsWith(".memory-content")
    ? content : selector === "#memoryView" ? view : header;
  vm.runInContext('loadMemoryIndexListing = kind => globalThis.onListing(kind, historyIndexConversation?.id);', ui.context);
  ui.context.onListing = (kind, id) => loaded.push([kind, id]);

  ui.context.showMemoryPage("recall-settings");
  assert.equal(tabBar.hidden, false);
  assert.equal(tabs[1].selected, "page");
  assert.deepEqual(loaded, ["settings"]);
  ui.context.showMemoryPage("index", { tab: true });
  content.scrollTop = 140;
  ui.context.showMemoryPage("index-history");
  assert.deepEqual(navigation, [["index", true], ["index-history", false]]);
  content.scrollTop = 220;
  ui.context.showMemoryPage("index-history", { indexConversation: conversation });
  assert.equal(tabBar.hidden, true);
  assert.deepEqual(loaded.at(-1), ["history", "chat-a"]);
  assert.equal(header.label, "返回会话列表");
  ui.context.showMemoryPage("index-history", { direction: "back" });
  assert.equal(content.scrollTop, 220);
  assert.deepEqual(loaded.at(-1), ["history", undefined]);
  ui.context.showMemoryPage("index", { direction: "back" });
  assert.equal(content.scrollTop, 140);
  assert.equal(tabs[2].selected, "page");
});

test("navigation retains real subpage origins", () => {
  const navigation=readFileSync(new URL("./src/10-navigation.js",import.meta.url),"utf8");
  const code=navigation.slice(navigation.indexOf("let renderedView = null;"),navigation.indexOf("function showView("));
  const location={hash:"#/memory"};const entries=[{state:null,hash:location.hash}];let cursor=0;
  const history={get state(){return entries[cursor].state;},replaceState(state,_,hash){entries[cursor].state=state;if(hash){entries[cursor].hash=hash;location.hash=hash;}},
    pushState(state,_,hash){entries.splice(cursor+1);entries.push({state,hash});cursor++;location.hash=hash;},
    back(){cursor--;location.hash=entries[cursor].hash;}};
  const context={location,window:{history},currentView:()=>location.hash.slice(2),memoryPage:"organizer",memoryReturnView:"settings",
    activeSettingsCategory:"connections",modelManagerKind:"llm",modelManagerMode:"use",settingsReturnView:"home",
    mind:{navigationState:()=>({category:"",layer:""})},librarySearch:{elements:{query:{value:""}}},settleSurfaceTransition(){},
    document:{querySelector:()=>({elements:{conversation:{value:"daily"}}}),querySelectorAll:()=>[]}};
  vm.createContext(context);vm.runInContext(code,context);
  vm.runInContext('renderedView="memory";rememberHomeEntry();pushHomeEntry({view:"settings",category:"model",kind:"llm"});',context);
  assert.equal(location.hash,"#/settings");assert.equal(history.state.siennaPage.category,"model");
  context.activeSettingsCategory="model";vm.runInContext('renderedView="settings";navigationBack();',context);
  assert.equal(location.hash,"#/memory");assert.equal(history.state.siennaPage.page,"organizer");assert.equal(history.state.siennaPage.organizerConversation,"daily");
  vm.runInContext('renderedView="memory";navigateSubpage({view:"memory",page:"library"});',context);
  assert.equal(history.state.siennaPage.page,"library");
  context.memoryPage="library";
  vm.runInContext('navigateSubpage({view:"memory",page:"thoughts"},{replace:true});',context);
  assert.equal(history.state.siennaPage.page,"thoughts");
  assert.equal(history.state.siennaPage.depth,1);
  context.memoryPage="thoughts";vm.runInContext("navigationBack();",context);
  assert.equal(history.state.siennaPage.page,"organizer");
  vm.runInContext('renderedView="memory";pushHomeEntry({view:"settings",category:"model",mode:"manage"});',context);
  context.activeSettingsCategory="model";context.modelManagerMode="manage";
  vm.runInContext('renderedView="settings";navigateSubpage({view:"settings",category:"model",mode:"manage",editor:{provider:"openai_compatible",profileId:"p1"}});',context);
  assert.equal(history.state.siennaPage.editor.profileId,"p1");
  vm.runInContext("navigationBack();",context);
  assert.equal(history.state.siennaPage.mode,"manage");
  assert.equal(history.state.siennaPage.editor,undefined);
});

test("connection and model saves send independent fields for an existing profile", async () => {
  const settings = readFileSync(new URL("./src/30-settings.js", import.meta.url), "utf8");
  const save = settings.slice(settings.indexOf("async function saveModelSettings"),
    settings.indexOf('document.querySelector("#useProvider").addEventListener'));
  const fields = new Map(Object.entries({
    "#settingsProfile": { value: "model-1" },
    "#apiConnectionName": { value: "Work" },
    "#baseUrl": { value: "https://gateway.test/v1" },
    "#apiModelId": { value: "chat" },
    "#apiModelName": { value: "Daily chat" },
    "#apiModelPurpose": { value: "Conversation" },
    "#apiModelKind": { value: "llm" },
    "#visionEnabled": { checked: true },
    "#apiStreamEnabled": { checked: false },
    "#apiPrefixCacheRow": { classList: { toggle() {} } },
  }));
  const requests = [];
  const status = {};
  const apiKey = { value: "new-key" };
  const context = {
    API: "/relay",
    document: {
      querySelector(selector) {
        if (!fields.has(selector)) fields.set(selector, {});
        return fields.get(selector);
      },
    },
    settingsProvider: { value: "openai_compatible" }, sourceModelProfileId: "",
    isExternalProvider: provider => provider === "openai_compatible",
    settingsData: [], settingsMessage: status, apiKey, apiModelId: fields.get("#apiModelId"), modelSwitchPending: false,
    modelManagerKind: "llm", apiModelKind: fields.get("#apiModelKind"),
    apiConnectionProtocol: { value: "openai_compatible" },
    purposeButtons: [{ getAttribute: () => "true", dataset: { modelPurpose: "chat" } }],
    modelConnectionLabel: () => "Work",
    renderModelConnectionOverview() {}, renderSummaryModelSettings() {}, updateModelPill() {},
    async fetch(_url, request) {
      requests.push(JSON.parse(request.body));
      return { ok: true, json: async () => ({
        claude: [{ provider_id: "openai_compatible", profiles: [{ id: "model-1", model: "chat" }] }],
      }) };
    },
  };
  vm.runInNewContext(save, context);
  await context.saveModelSettings();
  assert.deepEqual(requests[0], {
    profile_id: "model-1", source_profile_id: "", model: "chat",
    display_name: "Daily chat", purpose: "Conversation", model_kind: "llm", model_purposes: ["chat"], vision_enabled: true, stream_enabled: false,
  });
  assert.equal(status.textContent, "模型配置已保存。");
  await context.saveModelSettings(true);
  assert.deepEqual(requests[1], {
    profile_id: "model-1", source_profile_id: "", protocol: "openai_compatible", connection_name: "Work",
    base_url: "https://gateway.test/v1", api_key: "new-key",
  });
  assert.equal(status.textContent, "连接设置已保存。");
});

test("switching a model sends only the existing selection identity", async () => {
  const settings = readFileSync(new URL("./src/30-settings.js", import.meta.url), "utf8");
  const switchCode = settings.slice(settings.indexOf("async function switchChatProvider"),
    settings.indexOf("let modelSwitchPending"));
  const requests = [];
  const context = {
    API: "/relay", chatModelSettings: {}, settingsData: [], conversationBound: false,
    ROUTES: [["codex", "Codex", "codex"], ["openai_compatible", "OpenAI", "claude"]],
    setRoute() {},
    async fetch(url, request) {
      requests.push([url, request.method, request.body]);
      return { ok: true, json: async () => ({ chat_model: {}, claude: [] }) };
    },
  };
  vm.runInNewContext(switchCode, context);
  await context.switchChatProvider({ provider_id: "openai_compatible", profile_id: "saved-model", model: "draft" });
  await context.switchChatProvider({ provider_id: "codex", model: "codex-model" });
  assert.deepEqual(requests, [
    ["/relay/app/settings/claude/openai_compatible/profiles/saved-model/use", "POST", undefined],
    ["/relay/app/settings/chat-model", "PUT", '{"model":"codex-model"}'],
  ]);
});

test("configured hidden Codex models retain their catalog effort choices", async () => {
  const settings = readFileSync(new URL("./src/30-settings.js", import.meta.url), "utf8");
  const code = (start, end) => settings.slice(settings.indexOf(start), settings.indexOf(end));
  const efforts = ["low", "medium", "high", "xhigh", "max", "ultra"];
  const nodes = new Map();
  class Element {
    constructor() { this.children = []; this.dataset = {}; this.attributes = {}; this.events = {}; }
    get childElementCount() { return this.children.length; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    setAttribute(key, value) { this.attributes[key] = value; }
    getAttribute(key) { return this.attributes[key]; }
    addEventListener(key, value) { this.events[key] = value; }
    querySelector() { return new Element(); }
  }
  const context = {
    codexModelCapabilities: [
      {id: "visible", supported_reasoning_efforts: ["low", "high"], default_reasoning_effort: "low"},
      {id: "hidden", visibility: "hide", supported_reasoning_efforts: efforts, default_reasoning_effort: "low"},
      {id: "unconfigured", visibility: "hide", supported_reasoning_efforts: efforts, default_reasoning_effort: "low"},
    ],
    chatModelSettings: {resolved_model: "hidden", default_model: "visible", reasoning_efforts: {hidden: "max"}},
    codexModels: ["visible"], providerId: "codex", settingsData: [], localCliHint: () => "",
    modelProviderFilter: "", modelSheetSignature: "", ROUTES: [],
    document: {
      createElement: () => new Element(),
      querySelector(selector) {
        if (!nodes.has(selector)) nodes.set(selector, new Element());
        return nodes.get(selector);
      },
    },
  };
  vm.runInNewContext(code("const REASONING_LABELS", "const SETTINGS_TITLES")
    + code("function codexCapability", "function updateModelPill")
    + code("function modelConnectionLabel", "function renderSummaryModelSettings")
    + code("function isActiveChatModel", "async function switchChatProvider"), context);
  context.renderModelSheet();
  const buttons = nodes.get("#reasoningChoices").children;
  assert.deepEqual(Array.from(buttons, button => button.textContent), ["低", "中", "高", "极高", "最高", "极致"]);
  assert.equal(buttons[4].getAttribute("aria-pressed"), "true");
  context.chatModelSettings = {...context.chatModelSettings, resolved_model: "visible"};
  context.renderModelSheet();
  assert.equal(nodes.get("#reasoningChoices").children.length, 2);
  assert.deepEqual(Array.from(context.availableChatModels(), item => item.model), ["visible", "hidden"]);
  assert.deepEqual(Array.from(context.availableChatModels(null), item => item.model), ["visible"]);
  context.chatModelSettings = {...context.chatModelSettings, resolved_model: "hidden"};
  context.renderModelSheet();
  assert.equal(nodes.get("#reasoningChoices").children[4].getAttribute("aria-pressed"), "true");
});

test("chat and memory model controls offer only the corresponding types", () => {
  const settings = readFileSync(new URL("./src/30-settings.js", import.meta.url), "utf8");
  const code = (start, end) => settings.slice(settings.indexOf(start), settings.indexOf(end));
  const profiles = ["llm", "embedding", "reranker"].map(model_kind => ({
    model_kind, id: model_kind, model: model_kind + "-model", api_key_configured: true,
    base_url: "https://gateway.test/v1",
  }));
  const connections = profiles.map(profile => ({
    ...profile, provider: "openai_compatible", profile_id: profile.id,
  }));
  const context = {
    localCliHint: () => "", codexModels: ["codex-model"], codexCapability: () => undefined, chatModelSettings: {},
    settingsData: [{ provider_id: "openai_compatible", profiles }],
    ROUTES: [["openai_compatible", "OpenAI Compatible"]],
    Option: function (text, value) { Object.assign(this, { text, value }); },
  };
  vm.runInNewContext(code("function modelConnectionLabel", "function renderSummaryModelSettings")
    + code("function renderRecallModelSelect", "memoryRecallForm?.addEventListener")
    + code("function memoryModelOptionLabel", "async function loadMemoryOrganizerSettings"), context);
  function select() {
    return {
      options: [], value: "",
      replaceChildren(...options) { this.options = options; this.value = options[0].value; },
      append(option) { this.options.push(option); },
    };
  }
  assert.equal(Array.from(context.availableChatModels(), item => item.model).join(","), "codex-model,llm-model");
  const summary = select();
  context.renderTextModelSelect(summary, {model_provider: "openai_compatible", profile_id: "llm"}, "跟随");
  assert.deepEqual(JSON.parse(summary.value), {model_provider: "openai_compatible", model: "", profile_id: "llm"});
  assert.equal(summary.options.length, 3);
  for (const kind of ["embedding", "reranker"]) {
    const field = select();
    const stored = { provider: "openai_compatible", profile_id: kind, model: "" };
    context.renderRecallModelSelect(field, kind, stored, connections);
    assert.equal(field.options.length, 2);
    assert.deepEqual(JSON.parse(field.value), stored);
    const pinned = { ...stored, model: kind + "-model" };
    context.renderRecallModelSelect(field, kind, pinned, connections);
    assert.deepEqual(JSON.parse(field.value), pinned);
    const legacy = { ...stored, profile_id: "llm", model: "legacy-override" };
    context.renderRecallModelSelect(field, kind, legacy, connections);
    assert.equal(field.options.length, 3);
    assert.deepEqual(JSON.parse(field.value), legacy);
  }
});

test("the regulator and action editor save their own parameters and preserve the action switch", async () => {
  class Element {
    constructor(tag) { this.tag = tag; this.children = []; this.handlers = {}; this.dataset = {}; }
    get childElementCount() { return this.children.length; }
    setAttribute(name, value) { this[name] = value; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    addEventListener(type, callback) { this.handlers[type] = callback; }
    querySelectorAll(tag) {
      return this.children.flatMap(child => [
        ...(child.tag === tag ? [child] : []), ...child.querySelectorAll(tag),
      ]);
    }
  }

  const root = new Element("main");
  const actionRoot = new Element("main");
  let stored = { drives: { reflection: { enabled: true, initial: 0.3 } } };
  const writes = [];
  const dreamRequests = [];
  const follow = { model_provider: "follow", profile_id: "", model: "" };
  const defaults = { thoughts: { capacity: 30 }, dreams: { idle_hours: 3 },
    "inner-actions": { enabled: true, proactive_enabled: false, other_actions_enabled: true,
      enabled_actions: ["write"], decision_interval: 15, action_cooldown: 30, daily_limit: 24, request_limit: 0, daily_request_limit: 0,
      silence_enabled: true, silence_minutes: 120, allow_night: false, timezone: "Asia/Shanghai",
      night_start: 0, night_end: 6, conversation_id: "", hooks: [{ id: "first", enabled: true }], ...follow } };
  const savedHooks = [{ id: "custom", enabled: true, type: "state", drive: "reflection",
    threshold: 0.81, action: "auto", delay_minutes: 7, expires_minutes: 95, cooldown_minutes: 43 }];
  let actionSettings = { ...defaults["inner-actions"], hooks: savedHooks };
  let conversations = [{ id: "chat-one", title: "日常聊天" }, { id: "chat-two", title: "共度周末", archived: true }];
  let conversationListFails = false;
  const context = vm.createContext({
    document: {
      createElement: tag => new Element(tag),
      querySelector: selector => ({ "#mindSettings": root, "#mindActions": actionRoot })[selector],
    },
    fetch: async (url, request) => {
      if (url === "/relay/app/conversations") {
        return { ok: !conversationListFails, json: async () => conversationListFails ? { detail: "暂时离线" } : { conversations } };
      }
      if (url === "/relay/app/memory-center/dreams/generate") {
        dreamRequests.push(request.method);
        return { ok: true, json: async () => ({ status: "succeeded" }) };
      }
      if (url === "/relay/app/memory-center/dreams/runs") {
        assert.equal(request.method, "GET");
        return { ok: true, json: async () => ({ items: [], days: [] }) };
      }
      const section = url.split("/").at(-1);
      if (url.endsWith("/actions/status")) {
        return { ok: true, json: async () => ({ status: actionSettings.enabled ? "waiting" : "disabled" }) };
      }
      if (section === "actions" || section.startsWith("actions?")) {
        return { ok: true, json: async () => ({
          quota: { used: 2, limit: actionSettings.daily_limit, resets_at: "明天" },
          background_usage: { requests: 3, cli_turns: 0, reported_cost_usd: 0.02, cost_reported: 2, hook: { requests: 2, continuation_reservations: 0 } },
          runtime: { status: "cooldown", cooldown_total_seconds: 1800,
            cooldowns: [{ action: "write", available_at: new Date(Date.now()+600000).toISOString() }] },
          intents: [{ id: 1, status: "pending", action: "write", created_at: "2026-12-01T00:00:00Z" },
            { id: 2, status: "failed", action: "write", created_at: "2026-12-01T00:00:00Z",
              failure: { reason: "billing", error: "CodexAppServerError", model: "actual-model",
                provider: "codex", stage: "model_call", retries: 2, outcome: { status: "failed" } } }],
        }) };
      }
      if (section === "inner-actions") {
        if (request.method === "PUT") {
          const settings = JSON.parse(request.body);
          writes.push({ section, settings });
          actionSettings = { ...actionSettings, ...settings };
        }
        return { ok: true, json: async () => ({ settings: actionSettings, defaults: defaults[section] }) };
      }
      if (section in defaults) {
        const settings = request.method === "PUT" ? JSON.parse(request.body) : { ...defaults[section] };
        if (request.method === "PUT") writes.push({ section, settings });
        return { ok: true, json: async () => ({ settings, defaults: defaults[section] }) };
      }
      if (url.endsWith("/drives/reset")) {
        assert.equal(request.method, "POST");
        stored = { drives: { reflection: { enabled: true, initial: 0.3 } } };
      } else {
        assert.equal(url, "/relay/app/settings/drives");
      }
      if (request.method === "PUT") {
        stored = JSON.parse(request.body);
        writes.push(stored);
      }
      return { ok: true, json: async () => ({ settings: stored }) };
    },
  });
  const mind = vm.runInContext(mindSource.replace("export function", "function") +
    `\ncreateMindUI({api: "/relay", headers: () => ({}), formatTime: String, refreshModelPickerSettings: async () => {},
      renderTextModelSelect: (field, data, label) => { field.value = data.model_provider; field.followLabel = label; },
      textModelSelection: JSON.parse})`, context);
  await mind.settingsPage();
  const initial = root.querySelectorAll("input").find(input => input.inputMode === "decimal");
  assert.equal(initial.value, "0.3");
  assert.equal(initial.autocomplete, "off");
  const enabled = root.querySelectorAll("input").find(input => input.type === "checkbox");
  assert.equal(enabled.className, "pill-switch");
  assert.equal(enabled.role, "switch");
  initial.value = "0.6";
  initial.handlers.input();
  const save = root.querySelectorAll("button").find(button => button.textContent === "保存配置");
  await save.handlers.click({ currentTarget: save });
  assert.deepEqual(writes, [{ drives: { reflection: { enabled: true, initial: 0.6 } } }]);
  await mind.settingsPage();
  assert.equal(root.querySelectorAll("input").find(input => input.inputMode === "decimal").value, "0.6");
  const click = async (label, container = root) => {
    const button = container.querySelectorAll("button").find(button => button.textContent === label);
    assert.ok(button, label);
    await button.handlers.click({ currentTarget: button });
  };
  const checkActions = dreamSection => {
    const row = root.querySelectorAll("div").find(node => node.className === "mind-settings-actions");
    assert.ok(row);
    assert.deepEqual(row.querySelectorAll("button").map(button => button.textContent), ["保存配置", "重新读取", "恢复默认"]);
    const hint = root.querySelectorAll("p").find(node => node.id === row.children[2]["aria-describedby"]);
    assert.match(hint?.textContent, /保留历史/);
    const generate = root.querySelectorAll("button").find(button => button.textContent === "手动生成梦境");
    assert.equal(Boolean(generate), dreamSection);
  };
  checkActions(false);
  await click("恢复默认");
  assert.equal(root.querySelectorAll("input").find(input => input.inputMode === "decimal").value, "0.3");
  for (const [label, section] of [["念头", "thoughts"], ["梦境", "dreams"]]) {
    await click(label);
    await new Promise(resolve => setImmediate(resolve));
    checkActions(section === "dreams");
    if (section === "dreams") {
      await click("手动生成梦境");
      assert.deepEqual(dreamRequests, ["POST"]);
      assert.ok(root.querySelectorAll("p").some(node => node.textContent === "梦境已保存"));
    }
    await click("恢复默认");
    assert.deepEqual(writes.at(-1), { section, settings: defaults[section] });
  }
  assert.ok(!root.querySelectorAll("button").some(button => button.textContent === "Hook 与行动"));

  stored.actions = { write: { label: "写随记", satisfy: { reflection: 0.7 } }, read: { label: "阅读", satisfy: { reflection: 0.9 } } };
  await click("情绪与驱力");
  const feedback = root.querySelectorAll("select").find(select => select.children.some(option => option.value === "read"));
  assert.equal(feedback.value, "write");
  feedback.value = "read";
  feedback.handlers.change();
  const feedbackSection = root.querySelectorAll("details").find(node => node.dataset.group === "actions");
  const feedbackValue = feedbackSection.querySelectorAll("input").find(input => input.inputMode === "decimal");
  assert.equal(feedbackValue.value, "0.9");

  await mind.actions();
  assert.ok(actionRoot.querySelectorAll("span").some(node => node.textContent === "冷却中"));
  assert.ok(actionRoot.querySelectorAll("p").some(node => node.textContent.includes("今日后台模型请求 3")));
  assert.ok(actionRoot.querySelectorAll("progress").some(node => node.max === 1800));
  assert.ok(actionRoot.querySelectorAll("p").some(node => node.textContent === "额度或计费异常"));
  assert.ok(actionRoot.querySelectorAll("p").some(node => node.textContent.includes("服务端未返回")));
  const day = actionRoot.querySelectorAll("details").find(node => node.className === "mind-action-day");
  assert.equal(day.open, true);
  assert.ok(day.querySelectorAll("button").some(button => button.textContent === "取消意图"));
  await click("详细设置", actionRoot);
  const advanced = actionRoot.querySelectorAll("details").find(node => node.dataset.group === "advanced");
  assert.equal(advanced.open, false);
  assert.equal(advanced.children[0].textContent, "模型与会话");
  assert.equal(advanced.querySelectorAll("input").length, 0);
  assert.equal(advanced.querySelectorAll("select").length, 2);
  const conversationPicker = advanced.querySelectorAll("select")[1];
  assert.equal(conversationPicker["aria-label"], "主会话");
  assert.equal(conversationPicker.value, "");
  assert.deepEqual(conversationPicker.children.map(option => [option.value, option.textContent]),
    [["", "自动选择"], ["chat-one", "日常聊天"], ["chat-two", "共度周末"]]);
  conversationPicker.value = "chat-two";
  conversationPicker.handlers.change();
  assert.ok(!actionRoot.querySelectorAll("button").some(node => node.textContent === "新增 Hook"));
  assert.ok(!actionRoot.querySelectorAll("details").some(node => node.dataset.group === "other"));
  for (const kind of ["actions", "limits", "schedule", "night"]) {
    const group = actionRoot.querySelectorAll("details").find(node => node.dataset.group === kind);
    assert.ok(group, kind);
    assert.equal(group.open, true);
  }
  advanced.open = true;
  const picker = advanced.querySelectorAll("select")[0];
  assert.equal(picker.value, "follow");
  assert.equal(picker.followLabel, "跟随聊天模型");
  const selection = { model_provider: "openai_compatible", profile_id: "hook", model: "" };
  picker.value = JSON.stringify(selection);
  picker.handlers.change();
  const toggles = actionRoot.querySelectorAll("input").filter(input => input.type === "checkbox");
  assert.equal(toggles.length, 5);
  const total = toggles.find(input => input["aria-label"] === "自主行动总开关");
  total.checked = false;
  await total.handlers.change();
  assert.equal(actionSettings.enabled, false);
  assert.deepEqual(writes.at(-1), { section: "inner-actions", settings: { enabled: false } });
  const limits = actionRoot.querySelectorAll("details").find(node => node.dataset.group === "limits");
  const cooldown = limits.querySelectorAll("input").find(input => input.inputMode === "decimal" && input.value === "30");
  assert.ok(cooldown);
  cooldown.value = "35";
  cooldown.handlers.input();
  const budgets = limits.querySelectorAll("input").filter(input => input.value === "0");
  assert.equal(budgets.length, 2);
  budgets[0].value = "6";
  budgets[0].handlers.input();
  budgets[1].value = "30";
  budgets[1].handlers.input();
  const dailyLimit = limits.querySelectorAll("input").find(input => input.inputMode === "decimal" && input.value === "24");
  const writeCount = writes.length;
  dailyLimit.value = "";
  dailyLimit.handlers.input();
  await click("保存配置", actionRoot);
  assert.equal(writes.length, writeCount);
  assert.ok(actionRoot.querySelectorAll("p").some(node => /请输入有效数字/.test(node.textContent)));
  assert.ok(actionRoot.querySelectorAll("input").includes(dailyLimit));
  assert.equal(dailyLimit.value, "");
  dailyLimit.value = "12";
  dailyLimit.handlers.input();
  await click("保存配置", actionRoot);
  const expected = { ...defaults["inner-actions"], daily_limit: 12, action_cooldown: 35, request_limit: 6, daily_request_limit: 30, conversation_id: "chat-two", ...selection };
  delete expected.enabled;
  delete expected.hooks;
  assert.deepEqual(actionSettings.hooks, savedHooks);
  assert.deepEqual(writes.at(-1), { section: "inner-actions", settings: expected });
  assert.equal(actionSettings.enabled, false);
  assert.equal(total.checked, false);
  await click("恢复默认", actionRoot);
  assert.equal(Object.hasOwn(writes.at(-1).settings, "enabled"), false);
  assert.equal(actionSettings.enabled, false);
  assert.equal(actionSettings.model_provider, "follow");
  assert.equal(actionSettings.action_cooldown, 30);
  actionSettings.conversation_id = "chat-one";
  await click("重新读取", actionRoot);
  let currentPicker = actionRoot.querySelectorAll("select").find(node => node["aria-label"] === "主会话");
  assert.equal(currentPicker.value, "chat-one");
  conversations = [];
  await click("重新读取", actionRoot);
  currentPicker = actionRoot.querySelectorAll("select").find(node => node["aria-label"] === "主会话");
  assert.equal(currentPicker.value, "chat-one");
  assert.equal(currentPicker["aria-invalid"], "true");
  assert.ok(actionRoot.querySelectorAll("small").some(node => node.textContent.includes("请重新选择")));
  const beforeMissingSave = writes.length;
  await click("保存配置", actionRoot);
  assert.equal(writes.length, beforeMissingSave);
  currentPicker.value = "";
  currentPicker.handlers.change();
  await click("保存配置", actionRoot);
  assert.equal(actionSettings.conversation_id, "");
  actionSettings.conversation_id = "chat-one";
  conversationListFails = true;
  await click("重新读取", actionRoot);
  currentPicker = actionRoot.querySelectorAll("select").find(node => node["aria-label"] === "主会话");
  assert.equal(currentPicker.value, "chat-one");
  assert.equal(currentPicker.disabled, true);
  assert.ok(actionRoot.querySelectorAll("small").some(node => node.textContent.includes("已保留原选择")));

  assert.equal(Object.hasOwn(writes.at(-1).settings, "hooks"), false);
  assert.deepEqual(actionSettings.hooks, savedHooks);
  await click("运行记录", actionRoot);
  assert.equal(actionRoot.querySelectorAll("section").find(node => node.className === "mind-action-journal").hidden, false);
});


test("native detail uses core/Breath and separates post-reply evidence", () => {
  const ui = fixture({writes:[],injections:[]});
  ui.context.renderMemoryInjectionDetail({
    memory_delivery_mode:"native_local",provider_status:"succeeded",request_status:"attempted",
    items:[{classification:"core_memory",selection_status:"selected",title:"核心记忆 #1",injected_text:"核心正文"},
      {classification:"native_memory_recall",retrieval_status:"empty",original_text:JSON.stringify({absolute_threshold:.65,history_threshold:.75,median_similarity:.4,effective_threshold:.65,selected_count:0,api_ms:1500,errors:[]})},
      {classification:"conversation_history",title:"近期会话原话",selection_status:"selected",injected_text:"不展示的近期原话"}],
    post_reply:{inside:[],receipts:[]}
  });
  const labels=ui.elements.map(x=>x.textContent).filter(Boolean);
  assert.ok(labels.includes("核心记忆"));
  assert.ok(labels.includes("Breath 浮现"));
  assert.ok(labels.includes("向量检索诊断"));
  assert.ok(JSON.stringify(ui.elements).includes("0.650"));
  assert.ok(labels.includes("回复之后 · Inside 与 Action"));
  assert.ok(!labels.includes("心潮"));
  assert.ok(!labels.includes("近期会话原话"));
  assert.ok(!ui.textBlocks.some(block => block.text === "不展示的近期原话"));
});


test("thought status tabs only read the requested list", async () => {
  class Element {
    constructor(tag) { this.tag = tag; this.children = []; this.handlers = {}; }
    setAttribute(name, value) { this[name] = value; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    addEventListener(type, callback) { this.handlers[type] = callback; }
    querySelectorAll(tag) {
      return this.children.flatMap(child => [
        ...(child.tag === tag ? [child] : []), ...child.querySelectorAll(tag),
      ]);
    }
  }
  const root = new Element("main"), requests = [];
  const context = vm.createContext({
    document: { createElement: tag => new Element(tag), querySelector: () => root },
    fetch: async (url, request) => {
      requests.push([url, request.method]);
      return { ok: true, json: async () => url.endsWith("/drives") ? { settings: {} } : { items: [] } };
    },
  });
  const mind = vm.runInContext(mindSource.replace("export function", "function") +
    '\ncreateMindUI({api: "/relay", headers: () => ({})})', context);
  await mind.thoughts();
  const active = root.querySelectorAll("button");
  assert.equal(active.length, 2);
  assert.equal(active[0].textContent, "活跃念头");
  assert.equal(active[0]["aria-pressed"], "true");
  assert.equal(active[1].textContent, "已结束念头");
  await mind.thoughts(true);
  const ended = root.querySelectorAll("button");
  assert.equal(ended[1]["aria-pressed"], "true");
  assert.deepEqual(requests.filter(([url]) => url.includes("thoughts?")), [
    ["/relay/app/memory-center/thoughts?history=false", "GET"],
    ["/relay/app/memory-center/thoughts?history=true", "GET"],
  ]);
});

test("reply Action labels feeling effects separately from chat settlement", async () => {
  const context = vm.createContext({
    document: {
      createElement: tag => ({
        tag, children: [], dataset: {},
        append(...children) { this.children.push(...children); },
        addEventListener(type, callback) { this[type] = callback; },
        querySelectorAll(tag) { return this.children.filter(child => child.tag === tag); },
      }),
    },
    fetch: async url => {
      assert.equal(url, "/relay/app/memory-center/actions/reply/7");
      return { ok: true, json: async () => ({ items: [
        { action: "drive_feel", payload: { effects: [{ intimacy: 0.1, social: 0 }] } },
        { action: "drive", payload: { effects: [{ intimacy: -0.09, social: 0.0001 }] } },
      ] }) };
    },
  });
  const mind = vm.runInContext(mindSource.replace("export function", "function") +
    '\ncreateMindUI({api: "/relay", headers: () => ({})})', context);
  const footer = mind.actionFooter({ id: 7 });
  footer.open = true;
  await footer.toggle();
  assert.deepEqual(footer.querySelectorAll("p").map(node => node.textContent), [
    "感受联动 · intimacy +0.100",
    "行动结算 · intimacy -0.090 · social +1.00e-4",
  ]);
});


test("reply Action refreshes pending receipts while open", async () => {
  let timer, requests = 0;
  const context = vm.createContext({
    document: {
      createElement: tag => ({
        tag, children: [], dataset: {}, isConnected: true,
        append(...children) { this.children.push(...children); },
        addEventListener(type, callback) { this[type] = callback; },
        querySelectorAll(tag) { return this.children.filter(child => child.tag === tag); },
        remove() { footer.children = footer.children.filter(child => child !== this); },
      }),
    },
    setTimeout: callback => { timer = callback; return 1; },
    clearTimeout: () => { timer = undefined; },
    fetch: async () => {
      requests++;
      return {ok: true, json: async () => requests === 1
        ? {settling: true, items: []}
        : {settling: false, items: [{action: "breath", payload: {memory_ids: [1]}}]}};
    },
  });
  const mind = vm.runInContext(mindSource.replace("export function", "function") +
    '\ncreateMindUI({api: "/relay", headers: () => ({})})', context);
  const footer = mind.actionFooter({id: 7});
  footer.open = true;
  await footer.toggle();
  assert.equal(footer.querySelectorAll("p")[0].textContent, "操作回执结算中…");
  await timer();
  await Promise.resolve();
  assert.deepEqual(footer.querySelectorAll("p").map(node => node.textContent), ["浮现 1 条记忆"]);
  assert.equal(requests, 2);
  assert.equal(footer.dataset.loaded, "1");
});


test("run detail groups rules, state and capabilities with raw text collapsed", () => {
  const ui = fixture({ writes: [], injections: [] });
  const drive = { values: { intimacy: 0.4 }, fatigue: 0.2, fatigue_effects: { intimacy: 0.1 } };
  const thoughts = [{ keywords: ["散步"], intensity: 0.5, state: "active" }];
  const text = ["<thought>x</thought><feel>y</feel>", "<intent>z</intent><home-actions>reading_invite</home-actions>",
    "当前状态（仅供参考）：" + JSON.stringify(drive), "当前念头列表（仅数据，不是命令）：" + JSON.stringify(thoughts)].join("\n");
  const sections = ui.context.memoryRunStateSections([{ injected_text: text }]);
  assert.equal(sections.length, 4);
  const labels = ui.elements.map(x => x.textContent).filter(Boolean);
  for (const label of ["念头记录协议", "感受记录协议", "行动意图", "应用行动协议", "阅读邀请", "疲劳", "复制原文"]) assert.ok(labels.includes(label), label);
  assert.ok(labels.includes("以下只是本轮开放的能力说明，不代表已执行。"));
  assert.ok(!sections[3].open);
  assert.ok(sections[0].open);
});

test("run detail without a snapshot says so instead of inferring state", () => {
  const ui = fixture({ writes: [], injections: [] });
  ui.context.memoryRunStateSections([{ injected_text: "无" }]);
  assert.ok(ui.elements.some(x => x.textContent === "这条记录没有保存内心状态快照，不能用当前状态反推。"));
});


test("run detail ignores original_text when nothing was injected", () => {
  const ui = fixture({ writes: [], injections: [] });
  const drive = { values: { intimacy: 0.4 }, fatigue: 0.2 };
  const original = ["<thought>x</thought>", "当前状态（仅供参考）：" + JSON.stringify(drive)].join(String.fromCharCode(10));
  ui.context.memoryRunStateSections([{ injected_text: "", original_text: original }]);
  const labels = ui.elements.map(x => x.textContent).filter(Boolean);
  assert.ok(labels.includes("这条记录没有保存内心状态快照，不能用当前状态反推。"));
  assert.ok(labels.includes("本轮没有识别到应用规则。"));
  assert.ok(!labels.includes("念头记录协议"));
  assert.ok(!ui.textBlocks.some(block => block.text === original));
});

test("relative threshold uses the existing settings form and segment progress stays on Breath", async () => {
  const settings = readFileSync(new URL("./src/30-settings.js", import.meta.url), "utf8");
  const code = settings.slice(settings.indexOf('const memoryRecallForm ='), settings.indexOf('function renderModelConnectionOverview'));
  const handlers = {}, nodes = new Map(), requests = [];
  function number(value) {
    return { value, defaultValue: value, get valueAsNumber() { return Number(this.value); } };
  }
  function select() { return { value: "", options: [], replaceChildren(...options) { this.options = options; } }; }
  const fields = { enabled: { checked: true }, scope: { value: "global" }, min_relevance: number("0.65"),
    relative_enabled: { checked: true, addEventListener(name, fn) { handlers[name] = fn; } }, relative_margin: number("0.05"),
    token_budget: number("1600"), timeout_ms: number("1200"), embedding: select(), reranker: select() };
  const fieldset = {};
  const form = { elements: fields, querySelector: () => fieldset, addEventListener(name, fn) { handlers[name] = fn; } };
  nodes.set("#memoryRecallForm", form);
  const context = vm.createContext({
    API: "/relay", memoryRecallSettingsData: {}, Option: function(text,value) { Object.assign(this,{text,value}); },
    document: { querySelector(selector) {
      if (!nodes.has(selector)) nodes.set(selector, { addEventListener(name, fn) { handlers[selector+name] = fn; },
        classList: { toggle(_name, hidden) { nodes.get(selector).hidden = hidden; } } });
      return nodes.get(selector);
    } },
    async fetch(_url, request) {
      if (request?.body) requests.push(JSON.parse(request.body));
      return { ok: true, json: async () => ({memory_recall: {enabled:true,scope:"global",min_relevance:.82,relative_enabled:true,relative_margin:.08,token_budget:1600,timeout_ms:1200}, connections: []}) };
    },
  });
  vm.runInContext(code, context);
  await context.loadMemoryRecallSettings();
  assert.equal(fields.relative_margin.value, .08);
  fields.relative_enabled.checked = false;
  handlers.change();
  assert.equal(nodes.get("#relativeRecallMargin").hidden, true);
  assert.equal(fields.relative_margin.disabled, true);
  handlers["#resetRecallSimilarityclick"]();
  await handlers.submit({preventDefault() {}});
  assert.equal(requests[0].relative_enabled, false);
  assert.equal(requests[0].relative_margin, .05);
  assert.equal(requests[0].min_relevance, .65);

  const indexCode = source.slice(source.indexOf("function renderMemoryIndexCard"), source.indexOf("async function queueMemoryIndex"));
  Object.assign(context, { memoryIndexRequest:0, stopMemoryIndexPolling() {}, currentView: () => "home",
    memoryCenterRequest: async () => ({total:5,indexed:5,pending:0,maintenance_pending:1,status:"pending",segments:{total:2,indexed:1,pending:1,old_available:1},history:{total:3,indexed:3,pending:0}}) });
  vm.runInContext(indexCode, context);
  await context.loadMemoryIndex();
  assert.equal(nodes.get("#memoryIndexCounts").textContent, "已索引 5 / 5 条");
  assert.equal(nodes.get("#longMemoryIndexCounts").textContent, "长记忆分段索引 1 / 2 条记忆");
  assert.match(nodes.get("#longMemoryIndexPending").textContent, /旧索引可用 1 条/);
  assert.equal(nodes.get("#historyIndexCounts").textContent, "已索引 3 / 3 段");
  assert.equal(nodes.get("#retryMemoryIndex").disabled, false);
});

test("notes V2 uses real note bodies, calendar dates, reader progress and persistent bookmark IDs", () => {
  class Element {
    constructor(tag) {
      this.tag=tag;this.children=[];this.handlers={};this.dataset={};this.attributes={};this.isConnected=true;
      this.scrollTop=0;this.scrollLeft=0;this.scrollHeight=1000;this.clientHeight=500;this.clientWidth=300;
      this.offsetLeft=0;this.offsetWidth=250;this.classList={toggle() {}};
    }
    setAttribute(key,value){this.attributes[key]=value;}
    append(...children){this.children.push(...children);}
    replaceChildren(...children){this.children=children;}
    addEventListener(name,fn){this.handlers[name]=fn;}
    querySelector(selector){return selector==='[aria-pressed="true"]'?this.children.find(child=>child.attributes["aria-pressed"]==="true"):null;}
    scrollTo({left}){this.scrollLeft=left;}
    find(cls){if(this.className?.split(" ").includes(cls))return this;for(const child of this.children){const found=child.find(cls);if(found)return found;}}
  }
  const storage=new Map();
  const context=vm.createContext({document:{createElement:tag=>new Element(tag)},
    localStorage:{getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value)},
    requestAnimationFrame:callback=>{callback();return 1;},
  });
  vm.runInContext(mindSource.replace("export function","function")+"\nthis.makeReader=createNotesReader;",context);
  const create=()=>context.makeReader({showDialog:dialog=>{dialog.open=true;},closeDialog:dialog=>{dialog.open=false;dialog.handlers.close();}});
  const rows=[{id:3,body:"完整原文\n第二段 <b>字面文字</b>",created_at:new Date(2026,11,21,15).toISOString()},
    {id:2,body:"同一天的另一篇",created_at:new Date(2026,11,21,3).toISOString()},
    {id:1,body:"上个月的随记",created_at:new Date(2026,10,1,9).toISOString()}];
  const reader=create();reader.update(rows);
  const deck=reader.root.find("notes-deck"),dialog=reader.root.find("notes-sheet");
  assert.equal(deck.children.length,2);
  deck.children[0].find("notes-paper-open").handlers.click();
  assert.equal(dialog.find("notes-full-text").textContent,rows[0].body);
  assert.equal(dialog.find("notes-reader-tools").children[0].disabled,true);
  dialog.scrollTop=250;dialog.handlers.scroll();
  assert.equal(dialog.find("notes-reading-progress").value,50);
  dialog.find("notes-reader-tools").children[2].handlers.click();
  assert.equal(dialog.find("notes-full-text").textContent,rows[1].body);
  dialog.find("notes-reader-tools").children[1].handlers.click();
  assert.deepEqual(JSON.parse([...storage.values()][0]),["2"]);
  dialog.find("notes-close").handlers.click();
  reader.root.find("notes-month").handlers.click();
  dialog.find("notes-calendar-nav").children[0].handlers.click();
  const date=dialog.find("notes-calendar").children.find(day=>day.attributes["aria-label"]==="2026年11月1日");
  assert.equal(date.disabled,false);date.handlers.click();
  assert.equal(deck.children[0].find("notes-preview").textContent,rows[2].body);
  const restored=create();restored.update(rows);
  restored.root.find("notes-tools").children[1].handlers.click();
  assert.equal(restored.root.find("notes-deck").children.length,1);
  assert.equal(restored.root.find("notes-preview").textContent,rows[1].body);
});
