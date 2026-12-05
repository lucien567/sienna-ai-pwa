import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
const source = readFileSync(new URL("./src/40-conversations.js", import.meta.url), "utf8");

function node(tag = "div") {
  const classes = new Set();
  return {
    tag,
    children: [],
    dataset: {},
    attributes: {},
    className: "",
    textContent: "",
    append(...children) { this.children.push(...children); },
    disabled: false,
    classList: {
      contains(name) { return classes.has(name); },
      toggle(name, force) {
        if (force === undefined ? !classes.has(name) : force) classes.add(name);
        else classes.delete(name);
      },
    },
    addEventListener(name, handler) { this[`on${name}`] = handler; },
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
  const archivedList = conversationList();
  const archiveCount = node("span");
  const scroll = conversationList();
  scroll.querySelectorAll = selector => [
    ...list.querySelectorAll(selector), ...archivedList.querySelectorAll(selector),
  ];
  const elements = {
    "#activeConversationList": list,
    "#archivedConversationList": archivedList,
    "#archivedConversationCount": archiveCount,
  };
  const context = vm.createContext({
    API: "/relay",
    ROUTES: [["codex", "Codex"]],
    auth: () => ({}),
    conversationId: "one",
    conversationBound: true,
    cabinTargetButton: node("button"),
    conversationList: scroll,
    conversationDialog: {}, settingsDrawer: {}, conversationsButton: {}, chatSettingsButton: {},
    setRoute() {},
    confirm: () => true,
    go() {},
    showMemoryToast() {},
    document: { createElement: node, querySelector: selector => elements[selector] || node() },
    fetch: async () => {
      const response = await responses.shift();
      if (response instanceof Error) throw response;
      return { ok: true, json: async () => ({ conversations: response }) };
    },
    Date, JSON, String, encodeURIComponent, clearTimeout, setTimeout,
  });
  vm.runInContext(source, context, { filename: "40-conversations.js" });
  vm.runInContext("showConversationDrawer = () => {}; closeConversationDrawer = () => {};", context);
  return { context, list, archivedList, archiveCount, scroll };
}

const item = title => ({
  id: "one", title, provider_id: "codex", agent_id: "codex", last_message_at: null,
});

test("conversation refresh keeps cached rows, failures, and scroll position stable", async () => {
  const ui = fixture([[item("First")], [item("First")], new Error("offline"), [item("Renamed")]]);

  await ui.context.openConversations();
  const cachedRow = ui.list.children[0];
  ui.scroll.scrollTop = 72;

  await ui.context.openConversations();
  assert.equal(ui.list.children[0], cachedRow);
  assert.equal(ui.scroll.scrollTop, 72);

  await ui.context.openConversations();
  assert.equal(ui.list.children[0], cachedRow);
  assert.notEqual(ui.list.textContent, "会话列表加载失败。");

  await ui.context.openConversations();
  assert.notEqual(ui.list.children[0], cachedRow);
  assert.equal(ui.scroll.scrollTop, 72);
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

test("cabin target button changes state only after the server confirms", async () => {
  const ui = fixture([]);
  let finish;
  ui.context.fetch = async (_url, options) => {
    assert.equal(options.method, "PUT");
    assert.equal(JSON.parse(options.body).conversation_id, "one");
    return await new Promise(resolve => { finish = resolve; });
  };

  const switching = ui.context.selectCurrentConversationForCabin();
  assert.equal(ui.context.cabinTargetButton.attributes["aria-pressed"], undefined);
  finish({ ok: true, json: async () => ({ conversation_id: "one" }) });
  await switching;

  assert.equal(ui.context.cabinTargetButton.attributes["aria-pressed"], "true");
  assert.equal(ui.context.cabinTargetButton.disabled, false);
});

test("the archive section follows active conversations and is collapsed by default", () => {
  assert.match(html, /id="activeConversationList"[^>]*><\/div>\s*<details class="conversation-archive">\s*<summary>已归档会话/);
});

test("archive and unarchive move rows between sections and update the count", async () => {
  const ui = fixture([[item("First"), { ...item("Second"), id: "two", archived: true }]]);
  await ui.context.openConversations();
  assert.equal(ui.list.children.length, 1);
  assert.equal(ui.archiveCount.textContent, "1");
  assert.equal(ui.archivedList.children.length, 1);
  const archive = ui.list.children[0].children[1].children[1].children.find(
    action => action.textContent === "归档",
  );
  let finish;
  ui.context.fetch = async (url, options) => {
    assert.equal(url, "/relay/app/conversations/one");
    assert.equal(options.method, "PATCH");
    assert.deepEqual(JSON.parse(options.body), { archived: true });
    return await new Promise(resolve => { finish = resolve; });
  };
  const archiving = archive.onclick();
  assert.equal(ui.list.children.length, 1);
  finish({ ok: true });
  await archiving;
  assert.equal(ui.list.children.length, 0);
  assert.equal(ui.context.conversationId, "one");

  assert.equal(ui.archiveCount.textContent, "2");
  assert.equal(ui.archivedList.children.length, 2);
  const restore = ui.archivedList.children[0].children[1].children[1].children.find(
    action => action.textContent === "取消归档",
  );
  ui.context.fetch = async (_url, options) => {
    assert.deepEqual(JSON.parse(options.body), { archived: false });
    return { ok: true };
  };
  await restore.onclick();
  assert.equal(ui.archiveCount.textContent, "1");
  assert.equal(ui.archivedList.children.length, 1);
  assert.equal(ui.list.children[0].children[0].dataset.conversationId, "one");
});

test("archived conversations can be opened and deleted through their usual actions", async () => {
  const archived = { ...item("Second"), id: "two", archived: true };
  const ui = fixture([[item("First"), archived]]);
  await ui.context.openConversations();

  let opened;
  ui.context.switchConversation = id => { opened = id; };
  const [open, actions] = ui.archivedList.children[0].children;
  open.onclick();
  assert.equal(opened, "two");

  const remove = actions.children[1].children.find(action => action.textContent === "删除对话");
  ui.context.fetch = async (url, options) => {
    if (options.method === "DELETE") {
      assert.equal(url, "/relay/app/conversations/two");
      return { ok: true };
    }
    return { ok: true, json: async () => ({ conversations: [item("First")] }) };
  };
  await remove.onclick();
  assert.equal(ui.archiveCount.textContent, "0");
  assert.equal(ui.archivedList.children.length, 0);
  assert.equal(ui.list.children.length, 1);
});
