import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const navigation = readFileSync(new URL("./src/10-navigation.js", import.meta.url), "utf8");
const chat = readFileSync(new URL("./src/60-chat-history.js", import.meta.url), "utf8");
const capture = navigation.slice(navigation.indexOf("const workroomReturnStorageKey"), navigation.indexOf("let drawerFunctionOrigin"));
const restore = chat.slice(chat.indexOf("async function prepareWorkroomChatReturn"), chat.indexOf("async function enter("));

function fixture(url, stored = new Map(), state = {}) {
  const location = new URL(url);
  const replaced = [];
  const history = { state, replaceState(next, _unused, target) {
    this.state = next;
    if (target) location.href = target;
    replaced.push(this.state);
  } };
  const draft = "未发送的草稿";
  const input = {
    value: draft, selectionStart: 2, selectionEnd: 4,
    setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; },
  };
  const anchor = {
    dataset: { messageId: "47" },
    getBoundingClientRect: () => ({ top: 278 - messages.scrollTop, bottom: 340 - messages.scrollTop }),
  };
  const messages = {
    scrollTop: 210, getBoundingClientRect: () => ({ top: 80 }),
    querySelectorAll: () => [anchor],
  };
  const realm = {
    URL, location, window: { history },
    sessionStorage: {
      getItem: key => stored.get(key) ?? null,
      setItem: (key, value) => stored.set(key, value),
      removeItem: key => stored.delete(key),
    },
    crypto: { randomUUID: () => "fixture-token" },
    currentView: () => location.hash === "#/chat" ? "chat" : "home",
    messages, input, conversationId: "chat-original", followLatest: false, editingMessage: null,
    distanceFromBottom: () => 300, SCROLL_THRESHOLD: 160,
    messageCache: new Map(), messageNodes: new Map([[47, anchor]]),
    editNotice: { classList: { toggle() {} } },
    resizeComposer() {}, updateScrollButton() {},
  };
  runInNewContext(capture + "\n" + restore + "\nthis.captureReturn = rememberWorkroomReturn; this.readReturn = readWorkroomReturn; this.restoreReturn = finishWorkroomReturn; this.prepareReturn = prepareWorkroomChatReturn;", realm);
  return { realm, history, replaced, stored };
}

test("a cold return restores only the matching original chat draft and scroll position", () => {
  const source = fixture("http://127.0.0.1:18788/#/chat");
  const token = source.realm.captureReturn();
  assert.equal(token, "fixture-token");
  assert.equal(source.history.state.workroomReturnKey, token);
  const different = fixture("http://127.0.0.1:18788/?drawer=functions&return_state=other#/chat", source.stored);
  assert.equal(different.realm.readReturn(), null);

  const returned = fixture("http://127.0.0.1:18788/?drawer=functions&return_state=" + token + "#/chat", source.stored);
  returned.realm.input.value = "";
  returned.realm.messages.scrollTop = 0;
  const saved = returned.realm.readReturn();
  assert.equal(saved.chat.conversation, "chat-original");
  returned.realm.restoreReturn(saved);
  assert.equal(returned.realm.input.value, "未发送的草稿");
  assert.equal(returned.realm.input.selectionStart, 2);
  assert.equal(returned.realm.input.selectionEnd, 4);
  assert.equal(returned.realm.messages.scrollTop, 210);
  assert.equal(returned.realm.followLatest, false);
  assert.equal(returned.realm.readReturn(), null);
});

test("a cold return loads just the older pages needed to locate the saved message", async () => {
  const { realm } = fixture("http://127.0.0.1:18788/#/chat");
  realm.historyHasMore = true;
  realm.historyBefore = 40;
  const pages = [];
  realm.loadOlderHistory = async ({ keepPosition }) => {
    assert.equal(keepPosition, false);
    pages.push(realm.historyBefore);
    realm.historyBefore -= 10;
    if (realm.historyBefore === 20) realm.messageNodes.set(23, {});
  };
  await realm.prepareReturn({ anchorId: 23 });
  assert.deepEqual(pages, [40, 30]);
  await realm.prepareReturn({ anchorId: 23 });
  assert.deepEqual(pages, [40, 30]);
});

test("returning to the original home history entry does not apply a chat draft", () => {
  const page = fixture("http://127.0.0.1:18788/#/home", new Map(), {restoreFunctions:true});
  page.realm.captureReturn();
  const saved = page.realm.readReturn();
  assert.equal(saved.view, "home");
  assert.equal(saved.chat, undefined);
  page.realm.restoreReturn(saved);
  assert.equal(page.history.state.restoreFunctions, true);
  assert.equal(page.realm.readReturn(), null);
});
