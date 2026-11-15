import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./src/40-conversations.js", import.meta.url), "utf8");

function node(tag = "div") {
  return {
    tag,
    children: [],
    dataset: {},
    attributes: {},
    className: "",
    textContent: "",
    append(...children) { this.children.push(...children); },
    addEventListener() {},
    setAttribute(name, value) { this.attributes[name] = value; },
  };
}

function conversationList() {
  const list = node();
  list.scrollTop = 0;
  list.replaceChildren = (...children) => {
    list.children = children;
    list.textContent = "";
  };
  list.querySelectorAll = selector => selector === ".conversation-item"
    ? list.children.map(row => row.children[0]).filter(Boolean)
    : [];
  return list;
}

function fixture(responses) {
  const list = conversationList();
  const context = vm.createContext({
    API: "/relay",
    ROUTES: [["codex", "Codex"]],
    auth: () => ({}),
    conversationId: "one",
    conversationList: list,
    conversationDialog: {}, settingsDrawer: {}, conversationsButton: {}, chatSettingsButton: {},
    setRoute() {},
    document: { createElement: node, querySelector: () => node() },
    fetch: async () => {
      const response = await responses.shift();
      if (response instanceof Error) throw response;
      return { ok: true, json: async () => ({ conversations: response }) };
    },
    Date, JSON, String, encodeURIComponent, clearTimeout, setTimeout,
  });
  vm.runInContext(source, context, { filename: "40-conversations.js" });
  vm.runInContext("showConversationDrawer = () => {};", context);
  return { context, list };
}

const item = title => ({
  id: "one", title, provider_id: "codex", agent_id: "codex", last_message_at: null,
});

test("conversation refresh keeps cached rows, failures, and scroll position stable", async () => {
  const ui = fixture([[item("First")], [item("First")], new Error("offline"), [item("Renamed")]]);

  await ui.context.openConversations();
  const cachedRow = ui.list.children[0];
  ui.list.scrollTop = 72;

  await ui.context.openConversations();
  assert.equal(ui.list.children[0], cachedRow);
  assert.equal(ui.list.scrollTop, 72);

  await ui.context.openConversations();
  assert.equal(ui.list.children[0], cachedRow);
  assert.notEqual(ui.list.textContent, "会话列表加载失败。");

  await ui.context.openConversations();
  assert.notEqual(ui.list.children[0], cachedRow);
  assert.equal(ui.list.scrollTop, 72);
  assert.equal(ui.list.children[0].children[0].children[0].textContent, "Renamed");
});

test("an older refresh cannot replace a newer conversation list", async () => {
  let finishOlder;
  const older = new Promise(resolve => { finishOlder = resolve; });
  const ui = fixture([older, [item("Newer")]]);

  const olderRefresh = ui.context.openConversations();
  await ui.context.openConversations();
  finishOlder([item("Older")]);
  await olderRefresh;

  assert.equal(ui.list.children[0].children[0].children[0].textContent, "Newer");
});
