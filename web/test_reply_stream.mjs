import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { chatMessageSegments, visualSegments, suppressStreamingWorks } from "./chat-markdown.js";
import { chatMarkdownHtml, chatMarkdownText } from "./chat-markdown.js";

const sourceMessageId = 10;
const replyMessageId = 11;
const sources = ["50-message-rendering.js", "60-chat-history.js"]
  .map(name => readFileSync(new URL("./src/" + name, import.meta.url), "utf8"))
  .join("\n");

class Element {
  constructor(tag = "") {
    this.tag = tag;
    this.children = []; this.parent = null; this.id = ""; this.dataset = {};
    this.className = ""; this._text = ""; this.attributes = {};
    this.listeners = {};
    this.classList = {
      add: (...names) => { this.className = [...new Set([...this.className.split(" ").filter(Boolean), ...names])].join(" "); },
      remove: (...names) => { this.className = this.className.split(" ").filter(name => !names.includes(name)).join(" "); },
      contains: name => this.className.split(" ").includes(name),
      toggle: (name, enabled) => enabled ? this.classList.add(name) : this.classList.remove(name),
    };
  }
  get textContent() { return this.children.length ? this.children.map(x => x.textContent).join("") : this._text; }
  set textContent(value) { this.replaceChildren(); this._text = String(value); }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children.at(-1) || null; }
  remove() {
    if (!this.parent) return;
    const siblings = this.parent.children;
    siblings.splice(siblings.indexOf(this), 1);
    this.parent = null;
  }
  append(...children) {
    for (const child of children) { child.remove(); child.parent = this; this.children.push(child); }
  }
  replaceChildren(...children) {
    for (const child of this.children) child.parent = null;
    this.children = []; this._text = ""; this.append(...children);
  }
  replaceWith(child) {
    if (!this.parent) return;
    const owner = this.parent, index = owner.children.indexOf(this);
    child.remove(); owner.children[index] = child; child.parent = owner; this.parent = null;
  }
  insertBefore(child, anchor) {
    child.remove();
    const index = this.children.indexOf(anchor);
    this.children.splice(index < 0 ? this.children.length : index, 0, child); child.parent = this;
  }
  removeAttribute(name) { if (name === "id") this.id = ""; else delete this.attributes[name]; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(event, listener) { this.listeners[event] = listener; }
  querySelector(selector) {
    const className = selector.startsWith(".") ? selector.slice(1) : null;
    const visit = node => {
      if (className && node.className?.split(" ").includes(className)) return node;
      for (const child of node.children || []) { const found = visit(child); if (found) return found; }
      return null;
    };
    return visit(this);
  }
  querySelectorAll() { return []; }
}

function fixture() {
  let now = 0, timerId = 0, stream, splits = 0;
  const timers = new Map(), messages = new Element();
  class EventSourceStub {
    constructor() { stream = this; this.events = {}; }
    close() {}
    addEventListener(name, fn) { this.events[name] = fn; }
    emit(name, data) { (name === "message" ? this.onmessage : this.events[name])({ data: JSON.stringify(data) }); }
  }
  const context = vm.createContext({
    summaryUi: { refreshProgress() {} }, showChatTokenUsage: false, mind: { actionFooter: () => new Element(), insideCard: () => new Element() },
    API: "/relay", auth: () => ({}), conversationId: "main", stream: null,
    visualSegments, suppressStreamingWorks, chatMarkdownText, messages, empty: new Element(), messageNodes: new Map(), messageCache: new Map(),
    lastHumanMessage: null, followLatest: true, historyRendering: false, chatBubbleStyle: "paragraph", status: { textContent: "" },
    document: {
      body: new Element("body"),
      createElement: tag => new Element(tag),
      querySelector: selector => selector === "#liveReplyPreview"
        ? messages.children.find(child => child.id === "liveReplyPreview") || null : null,
    },
    showSurfaceDialog(dialog) { dialog.open = true; },
    closeSurfaceDialog(dialog) { dialog.open = false; },
    resetSurfaceDialog() {},
    bindSheetDrag() {},
    chatMessageSegments(value, style) { splits += 1; return chatMessageSegments(value, style); },
    summaryUi: { refreshProgress() {} },
    renderChatMarkdown(node, value) {
      node.textContent = value;
      node.renderedHtml = chatMarkdownHtml(value);
    },
    messageAvatar: () => new Element(),
    schedulePinToLatest() {}, showTypingIndicator() {}, hideTypingIndicator() {}, updateScrollButton() {},
    reconcileMessagePlayers() {}, existingReadPlayer: () => null,
    messageVoicePlayer: () => ({ root: new Element(), bind() {}, toggle() {} }),
    performance: { now: () => now },
    setTimeout(fn, ms) { const id = ++timerId; timers.set(id, { at: now + ms, fn }); return id; },
    clearTimeout: id => timers.delete(id),
    requestAnimationFrame: fn => fn(), EventSource: EventSourceStub, URLSearchParams,
  });
  vm.runInContext(sources, context);
  vm.runInContext("rebuildMessageTimeline = () => {};", context);
  context.connectStream();
  const reply = text => ({
    id: replyMessageId, from: "ai", kind: "reply", text, ts: "2026-11-15T01:00:00Z",
    meta: { conversation_id: "main", reply_status: "succeeded", reply_to_message_id: sourceMessageId },
  });
  return {
    emit: (name, data) => stream.emit(name, data),
    context, messages, timers, splits: () => splits,
    delta: (sequence, delta, message_id = sourceMessageId) => stream.emit("reply_delta", { sequence, delta, message_id }),
    done: text => stream.emit("message", reply(text)),
    history: text => {
      context.fetch = async () => ({ ok: true, json: async () => ({ messages: [reply(text)] }) });
      return context.history();
    },
    advance(ms) {
      const end = now + ms;
      for (;;) {
        const next = [...timers.entries()].filter(([, task]) => task.at <= end)
          .sort((a, b) => a[1].at - b[1].at)[0];
        if (!next) break;
        now = next[1].at; timers.delete(next[0]); next[1].fn();
      }
      now = end;
    },
  };
}

test("deltas paint immediately once, then combine UI refreshes within 50ms", () => {
  const ui = fixture();
  ui.delta(1, "你");
  const preview = ui.messages.children.find(child => child.id === "liveReplyPreview");
  assert.equal(preview.querySelector(".message-content").children[0].textContent, "你");
  ui.advance(10); ui.delta(2, "好");
  ui.advance(10); ui.delta(3, "。");
  assert.equal(ui.splits(), 1);
  assert.equal(ui.timers.size, 1);
  ui.advance(30);
  assert.equal(ui.splits(), 2);
  assert.equal(preview.querySelector(".message-content").children[0].textContent, "你好。");
});

test("final markdown message retains group and bubble identities, including queued final text", () => {
  const ui = fixture();
  ui.delta(1, "第一段");
  ui.advance(50); ui.delta(2, "\n\n第二段");
  const preview = ui.messages.children.find(child => child.id === "liveReplyPreview");
  const before = [...preview.querySelector(".message-content").children];
  assert.equal(before.length, 2);
  ui.advance(10); ui.delta(3, "！");
  assert.equal(ui.timers.size, 1);
  ui.done("第一段\n\n第二段！");
  assert.equal(ui.timers.size, 0);
  assert.equal(ui.context.messageNodes.get(replyMessageId), preview);
  assert.equal(preview.id, "");
  assert.equal(preview.dataset.text, undefined);
  const after = preview.querySelector(".message-content").children;
  assert.equal(after[0], before[0]);
  assert.equal(after[1], before[1]);
  assert.equal(after[1].textContent, "第二段！");
  assert.equal(after.length, 4); // Two bubbles, the action footer, and the toolbar.
  ui.advance(100);
  assert.equal(after[1].textContent, "第二段！");
});

test("streaming and history keep rich structure and render the same bubbles", async () => {
  const ui = fixture();
  const opening = "来了。\n\n\n# 标题\n\n- 第一项";
  const closing = "\n\n- :mark[第二项]\n\n    :underline[补充]";
  const raw = opening + closing;
  ui.delta(1, opening);
  ui.advance(50);
  ui.delta(2, closing);
  const preview = ui.messages.children.find(child => child.id === "liveReplyPreview");
  const html = group => group.querySelector(".message-content").children
    .map(bubble => bubble.renderedHtml).filter(Boolean);
  const streamed = html(preview);
  assert.equal(streamed.length, 2);
  assert.match(streamed[1], /<h1>标题<\/h1>\s*<ul>[\s\S]*<mark>第二项<\/mark>[\s\S]*<u>补充<\/u>/);
  ui.done(raw);
  assert.deepEqual(html(preview), streamed);
  assert.equal(ui.context.messageCache.get(replyMessageId).message.text, raw);

  const reloaded = fixture();
  await reloaded.history(raw);
  assert.deepEqual(html(reloaded.messages.children[0]), streamed);
});

test("history sync settles the preview without resetting the composer draft", async () => {
  const ui = fixture();
  const draft = {value: "正在输入", selectionStart: 2, selectionEnd: 2, readOnly: false};
  ui.context.input = {...draft};
  ui.delta(1, "局部");
  const preview = ui.messages.children.find(child => child.id === "liveReplyPreview");
  await ui.history("完整回复");
  assert.equal(ui.messages.children.length, 1);
  assert.equal(ui.messages.children[0], preview);
  assert.equal(preview.id, "");
  assert.equal(preview.querySelector(".message-content").children[0].textContent, "完整回复");
  assert.deepEqual(ui.context.input, draft);
});

test("deltas queued before history sync cannot duplicate a saved reply", async () => {
  const ui = fixture();
  await ui.history("完整回复");
  const saved = ui.context.messageNodes.get(replyMessageId);
  ui.delta(1, "局部");
  assert.equal(ui.messages.children.length, 1);
  assert.equal(ui.messages.children[0], saved);
});

test("an inferred legacy source stays available without settling an active reply", () => {
  const ui = fixture();
  ui.context.render({
    id: sourceMessageId, from: "human", text: "这一轮", meta: { conversation_id: "main" },
  });
  ui.context.render({
    id: replyMessageId, from: "ai", kind: "reply", text: "旧回复",
    meta: { conversation_id: "main", reply_status: "succeeded" },
  });
  const cached = ui.context.messageCache.get(replyMessageId).message;
  assert.equal(cached.meta.reply_to_message_id, sourceMessageId);
  ui.context.render(cached);
  ui.delta(1, "局部");
  assert.ok(ui.messages.children.some(child => child.id === "liveReplyPreview"));
});

test("sequence gaps preserve the preview and resume from an authoritative snapshot", () => {
  const ui = fixture();
  ui.delta(1, "甲");
  ui.advance(10); ui.delta(2, "乙");
  assert.equal(ui.timers.size, 1);
  ui.delta(4, "跳号");
  const node = ui.messages.children[0];
  ui.context.drawTurns = () => {};
  ui.context.waitingTurns = [];
  ui.context.showTypingIndicator = phase => { ui.context.phase = phase; };
  ui.emit("reply_snapshot", { active: { message_id: sourceMessageId, sequence: 4, delta: "甲乙丙丁", status: "工具" }, waiting: [] });
  assert.equal(ui.context.phase, "工具");
  ui.delta(4, "丁");
  ui.delta(5, "戊");
  ui.advance(50);
  assert.equal(ui.messages.children[0], node);
  assert.equal(node.dataset.text, "甲乙丙丁戊");
  ui.done("完整");
  assert.equal(ui.messages.children.length, 1);
});

test("autonomous messages keep their own source and do not settle an active user reply", () => {
  const ui = fixture();
  ui.context.render({
    id: sourceMessageId, from: "human", text: "一段聊天", meta: { conversation_id: "main" },
  });
  ui.delta(1, "局部回复");
  ui.context.render({
    id: replyMessageId, from: "ai", kind: "reply", text: "主动消息",
    meta: { conversation_id: "main", reply_status: "succeeded", reply_to_message_id: null,
      presentation: { source_type: "autonomous_action" } },
  });
  const cached = ui.context.messageCache.get(replyMessageId);
  assert.equal(cached.message.meta.reply_to_message_id, null);
  assert.equal(cached.replyTo, null);
  assert.ok(ui.messages.children.some(child => child.id === "liveReplyPreview"));
});

function composerFixture() {
  const events = readFileSync(new URL("./src/80-events-and-startup.js", import.meta.url), "utf8");
  const sendCode = events.slice(0, events.indexOf("function startConversation"));
  const eventCode = events.slice(events.indexOf('input.addEventListener("compositionstart"'), events.indexOf('document.addEventListener("visibilitychange"'));
  const draftCode = sources.slice(sources.indexOf("function replyStrip"), sources.indexOf("function replyToBubble"));
  const handlers = {}, timers = [];
  const replySlot = new Element(), saveButton = new Element(), editLabel = new Element();
  const input = {
    value: "", readOnly: false, selectionStart: 0, selectionEnd: 0,
    addEventListener(name, callback) { handlers[name] = callback; },
    setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; },
    blur() {}, focus() {},
  };
  const send = { disabled: false, setAttribute() {}, removeAttribute() {} };
  let resizeCount = 0, submitted = 0, markRequestStarted;
  const requestStarted = new Promise(resolve => {
    markRequestStarted = resolve;
  });
  let failRequest, requestBody;
  const composer = {
    addEventListener(name, callback) { handlers[name] = callback; },
    requestSubmit() { submitted++; },
  };
  const context = vm.createContext({
    document: {
      querySelector: selector => selector === "#replyDraft" ? replySlot : selector === "#saveBubbleEdit" ? saveButton : composer,
      createElement: () => new Element(),
    }, input, send, chatMarkdownText,
    editNotice: { classList: { toggle() {} }, querySelector: () => editLabel },
    crypto: { randomUUID: () => "test" }, messageCache: new Map(), reportSpaceTransition: async () => {},
    window: { matchMedia: () => ({ matches: true }) }, editingMessage: null, selectedFiles: [],
    conversationsButton: {}, files: {}, imageFiles: {}, cameraFile: {}, clearFiles: {},
    lastHumanMessage: null, conversationId: "main", agentId: "claude", providerId: "openai_compatible",
    API: "/relay", SENDER_ID: "sienna", auth: () => ({}), status: {}, uploadFeedback: null,
    ensureSelectedProviderVision: async () => {}, showTypingIndicator() {}, hideTypingIndicator() {}, typingIndicator: null, showMemoryToast() {},
    resizeComposer() { resizeCount++; }, schedulePinToLatest() {},
    setTimeout(callback) { timers.push(callback); },
    fetch(_url, options) {
      requestBody = JSON.parse(options.body);
      return new Promise((_, reject) => { failRequest = reject; markRequestStarted(); });
    },
  });
  vm.runInContext(draftCode + sendCode + eventCode, context);
  context.drawTurns = () => {};
  return { context, input, send, handlers, timers, requestStarted, replySlot, saveButton,
    requestBody: () => requestBody, failRequest: error => failRequest(error),
    resizeCount: () => resizeCount, submitted: () => submitted };
}

test("composer accepts a new draft during send and leaves IME text intact", async () => {
  const { context, input, send, handlers, timers, requestStarted, failRequest, resizeCount, submitted } = composerFixture();
  handlers.compositionstart();
  input.value = "nihao";
  handlers.input({ isComposing: true });
  const enter = { key: "Enter", isComposing: false, keyCode: 13, preventDefault() { assert.fail("IME Enter must not send"); } };
  handlers.keydown(enter);
  await handlers.submit({ preventDefault() {} });
  assert.equal(submitted(), 0);
  assert.equal(resizeCount(), 0);
  handlers.compositionend();
  input.value = "你好";
  timers.shift()();
  assert.equal(input.value, "你好");
  input.value = "";
  handlers.input({ isComposing: false });
  input.value = "你好";
  handlers.input({ isComposing: false });
  const sending = handlers.submit({ preventDefault() {} });
  await requestStarted;
  assert.equal(send.disabled, true);
  assert.equal(input.readOnly, false);
  assert.equal(input.value, "");
  handlers.compositionstart();
  input.value = "xiayitiao";
  failRequest(new Error("offline"));
  await sending;
  assert.equal(input.value, "xiayitiao");
  assert.equal(send.disabled, false);
  handlers.compositionend();
  input.value = "下一条";
  input.selectionStart = input.selectionEnd = input.value.length;
  timers.shift()();
  assert.equal(input.value, "你好\n下一条");
  assert.equal(input.selectionEnd, input.value.length);
  context.drawTurns = () => {};
  handlers.keydown({ ...enter, shiftKey: true });
  handlers.beforeinput({ inputType: "insertLineBreak", cancelable: true });
  assert.equal(input.value, "你好\n下一条");
  handlers.keyup();
  handlers.beforeinput({ inputType: "insertParagraph", cancelable: true, preventDefault() {} });
  assert.equal(input.value, "");
  assert.equal(context.chatDraft().bubbles[0].text, "你好\n下一条");
  assert.equal(submitted(), 0);
});

test("staging and editing drafts keep references attached to each bubble through send and retry", async () => {
  const { context, input, handlers, requestStarted, requestBody, failRequest, replySlot, saveButton } = composerFixture();
  const state = context.chatDraft();
  const a = { id: 12, sender: "sienna", text: "原话一", excerpt: "原话一" };
  const b = { id: 14, sender: "lucien", text: "原话二", excerpt: "" };
  const c = { id: 15, sender: "lucien", text: "原话三", excerpt: "" };
  const commit = () => context.stageBubble({ preventDefault() {} });
  for (const [text, reply] of [["先回答", a], ["接着说", b], ["没有引用", undefined]]) {
    input.value = text;
    state.reply = reply;
    context.drawReplyDraft();
    commit();
    assert.equal(state.reply, undefined);
    assert.equal(replySlot.hidden, true);
  }
  input.value = "补充";
  state.reply = c;
  context.startBubbleEdit(state.bubbles[0]);
  assert.equal(state.reply, a);
  assert.equal(saveButton.hidden, false);
  input.value = "先回答（改）";
  replySlot.children[1].onclick();
  context.finishBubbleEdit(true);
  assert.equal(state.reply, c);
  assert.equal(input.value, "补充");
  context.startBubbleEdit(state.bubbles[2]);
  state.reply = a;
  commit();
  assert.equal(state.bubbles[1].reply, b);
  assert.equal(state.bubbles[2].reply, a);

  const sending = handlers.submit({ preventDefault() {} });
  await requestStarted;
  const sent = requestBody();
  assert.deepEqual(sent.bubbles.map(bubble => [bubble.text, bubble.reply_target]), [
    ["先回答（改）", null], ["接着说", 14], ["没有引用", 12],
  ]);
  assert.equal(sent.reply_target, 15);
  failRequest(new Error("offline"));
  await sending;
  assert.equal(state.bubbles[1].reply, b);
  assert.equal(state.reply, c);
});

test("only the addressed bubble carries the reply", () => {
  const { context } = fixture();
  const source = { id: 7, offset: 5, text: "原话" };
  const parts = context.replySegments({ text: "第一段\n\n第二段", meta: { presentation: { message_replies: [source] } } });
  assert.equal(parts.length, 2);
  assert.ok(!parts[0].replySource);
  assert.equal(parts[1].replySource, source);
});

test("holding a sent text bubble opens its composer reference directly", () => {
  const ui = fixture();
  const { context } = ui;
  const draft = {}, slot = new Element();
  let focused = 0;
  context.chatDraft = () => draft;
  context.editingMessage = null;
  context.input = { focus: () => focused++ };
  const querySelector = context.document.querySelector;
  context.document.querySelector = selector => selector === "#replyDraft" ? slot : querySelector(selector);
  ui.done("第一段\n\n**第二段** 和 `C++`");
  const [, bubble] = context.messageNodes.get(replyMessageId).querySelector(".message-content").children;
  bubble.isConnected = true;
  const down = {
    pointerType: "touch", isPrimary: true, button: 0, clientX: 0, clientY: 0,
    target: { closest: () => null },
  };
  bubble.onpointerdown(down);
  bubble.onpointermove({ clientX: 0, clientY: 20 });
  ui.advance(500);
  assert.equal(draft.reply, undefined);

  bubble.onpointerdown(down);
  ui.advance(500);
  assert.equal(draft.reply.id, replyMessageId);
  assert.equal(draft.reply.excerpt, "**第二段** 和 `C++`");
  assert.equal(slot.hidden, false);
  assert.equal(slot.children[0].children[1].textContent, "第二段 和 C++");
  bubble.oncontextmenu({ ...down, preventDefault() {} });
  assert.equal(focused, 1);
  slot.children[1].onclick();
  assert.equal(draft.reply, undefined);
  assert.equal(slot.hidden, true);
});

test("attachment prompts stay hidden while identical authored text and photos render", () => {
  const { context } = fixture();
  context.collectionButton = () => new Element();
  context.fetch = async () => ({ ok: true, json: async () => [] });
  const opened = [];
  context.openImageViewer = url => opened.push(url);
  const url = "/relay/uploads/0123456789abcdef.png";
  const text = "请查看我发送的附件。";
  const message = {
    id: sourceMessageId, from: "human", kind: "user", text,
    meta: { conversation_id: "main", attachments: [{ kind: "image", name: "截图", url }] },
  };
  context.render({ ...message, meta: { ...message.meta, presentation: { attachment_prompt: true } } });
  const content = () => context.messageNodes.get(sourceMessageId).querySelector(".message-content");
  assert.ok(!content().textContent.includes(text));
  const [photo] = content().children[0].children;
  const [photoButton, collectButton] = photo.children;
  assert.equal(photoButton.className, "chat-image");
  assert.equal(collectButton.dataset.collectionKind, "image");
  const [image] = photoButton.children;
  assert.equal(image.src, url + "/thumbnail");
  image.naturalWidth = 120;
  image.naturalHeight = 480;
  image.listeners.load();
  assert.ok(photo.classList.contains("chat-photo-tall"));
  photoButton.listeners.click();
  assert.deepEqual(opened, [url]);

  context.render(message);
  assert.equal(content().children[0].textContent, text);
});

test("web sources appear in the existing message toolbar only when real sources exist", async () => {
  const ui = fixture();
  const source = { url: "https://example.com/article", title: "一篇真实文章", site_name: "示例网站",
    published_at: "2026-03-04T12:00:00Z", site_icon: "https://example.com/icon.png", source: "web.fetch" };
  ui.context.render({
    id: replyMessageId, from: "ai", kind: "reply", text: "回复正文", ts: "2026-11-15T01:00:00Z",
    meta: { conversation_id: "main", reply_status: "succeeded", reply_to_message_id: sourceMessageId,
      presentation: { sources: [source, { ...source }] } },
  });
  const group = ui.context.messageNodes.get(replyMessageId);
  const tools = group.querySelector(".message-tools");
  const trigger = tools.children.find(item => item.className.includes("web-sources-trigger"));
  assert.ok(trigger);
  assert.equal(trigger.textContent, "来源");
  trigger.listeners.click();
  const sheet = ui.context.document.body.children.find(item => item.className === "model-sheet web-sources-sheet");
  assert.ok(sheet, "source sheet reuses model-sheet");
  const scroll = sheet.children.find(item => item.className.includes("model-sheet-scroll"));
  assert.ok(scroll);
  const row = scroll.children[0];
  assert.equal(row.tag, "a");
  assert.equal(row.href, "https://example.com/article");
  assert.match(row.textContent, /示例网站/);
  assert.match(row.textContent, /一篇真实文章/);
  assert.match(row.textContent, /2026\.03\.04/);

  ui.context.render({
    id: 12, from: "ai", kind: "reply", text: "没有来源", ts: "2026-11-15T01:01:00Z",
    meta: { conversation_id: "main", reply_status: "succeeded", reply_to_message_id: sourceMessageId },
  });
  assert.equal(ui.context.messageNodes.get(12).querySelector(".message-tools").children
    .some(item => item.className.includes("web-sources-trigger")), false);
});

test("avatar double taps save successive default actions in their own conversation", async () => {
  const {context, advance} = fixture();
  const nav = readFileSync(new URL("./src/10-navigation.js", import.meta.url), "utf8");
  const requests = [];
  Object.assign(context, {
    currentView: () => "chat", send: {disabled: false}, agentId: "codex", providerId: "codex",
    crypto: {randomUUID: () => "tap" + requests.length},
    chatDraft: () => context.draft, draft: {}, localStorage: { getItem: () => "抱了抱 Lucien" },
    fetch: async (_, options) => {
      requests.push(JSON.parse(options.body));
      return {ok: true, json: async () => ({messages: []})};
    },
  });
  vm.runInContext(nav.slice(nav.indexOf("const pokeChoices"), nav.indexOf("function messageAvatar")), context);
  const avatar = new Element();
  avatar.isConnected = true;
  context.bindPoke(avatar);
  const tap = avatar.listeners.click;
  await tap();
  advance(400);
  await tap();
  assert.equal(requests.length, 0);
  advance(150);
  await tap();
  await tap();
  await tap();
  advance(1800);
  context.conversationId = "other";
  await tap();
  await tap();
  assert.deepEqual(requests, [0, 1].map(i => ({poke: true, poke_action: "抱了抱 Lucien", turn_id: "tap" + i,
    conversation_id: "main", agent_id: "codex", provider_id: "codex"})));
  context.conversationId = "main";
  let opened = 0;
  context.openPokeSheet = () => opened++;
  const down = () => avatar.listeners.pointerdown({button: 0, isPrimary: true, clientX: 5, clientY: 5});
  down();
  avatar.listeners.pointermove({clientX: 5, clientY: 26});
  advance(550);
  assert.equal(opened, 0);
  down();
  advance(550);
  await tap();
  assert.equal(opened, 1);
  assert.equal(requests.length, 2);
});

test("only fresh on-screen pokes shake the chat, with separate prose", async () => {
  const {context, messages, emit} = fixture();
  const effects = [];
  context.currentView = () => "chat";
  context.document.visibilityState = "visible";
  context.navigator = {vibrate: duration => effects.push(duration)};
  messages.animate = (_, duration) => effects.push(duration);
  const poke = "Lucien 戳了戳 Sienna";
  const event = {from: "ai", kind: "reply", text: poke, id: 12,
    meta: {conversation_id: "main", presentation: {poke}}};
  context.fetch = async () => ({ok: true, json: async () => ({messages: [event]})});
  await context.history();
  emit("message", event);
  assert.deepEqual(effects, []);
  assert.equal(context.messageNodes.get(12).textContent, poke);
  emit("message", {...event, id: 13, text: poke + "\n\n早呀"});
  const row = context.messageNodes.get(13);
  assert.equal(row.querySelector(".poke-line").textContent, poke);
  assert.equal(row.querySelector(".message").textContent, "早呀");
  context.document.visibilityState = "hidden";
  emit("message", {...event, id: 14});
  assert.deepEqual(effects, [500, 35]);
  emit("message", {...event, id: 15, text: "", meta: {conversation_id: "main", presentation: {silent: true}}});
  assert.equal(context.messageNodes.get(15).hidden, true);
});

test("poke stays at its original boundary in live replies and history", async () => {
  const poke = "Lucien 戳了戳 Sienna";
  for (const [left, right] of [["", ""], ["", "早"], ["早🌱", "醒了吗"], ["早", ""]]) {
    const {context, emit, delta} = fixture();
    context.currentView = () => "chat";
    const parts = [left, poke, right].filter(Boolean);
    const event = {id: replyMessageId, from: "ai", kind: "reply", text: parts.join("\n\n"),
      meta: {conversation_id: "main", reply_to_message_id: sourceMessageId,
        presentation: {poke, poke_offset: left ? left.length + 2 : 0}}};
    if (left) delta(1, left);
    emit("message", event);
    function check() {
      const row = context.messageNodes.get(replyMessageId);
      const visible = [];
      function visit(node) {
        if (node.classList.contains("poke-line") || node.classList.contains("message")) visible.push(node.textContent.trim());
        else node.children.forEach(visit);
      }
      visit(row);
      assert.deepEqual(visible, parts);
    }
    check();
    context.fetch = async () => ({ok: true, json: async () => ({messages: [event]})});
    await context.history();
    check();
  }
});

test("empty composer submits saved interactions only in the active window", async () => {
  const {context, handlers, requestStarted, requestBody, failRequest} = composerFixture();
  const submit = () => handlers.submit({preventDefault() {}});
  await submit();
  assert.equal(requestBody(), undefined);
  const meta = {conversation_id: "other", presentation: {poke_pending: true}};
  context.messageCache.set(2, {message: {id: 2, meta}});
  await submit();
  assert.equal(requestBody(), undefined);
  meta.conversation_id = "main";
  const sending = submit();
  await requestStarted;
  assert.equal(requestBody().text, "");
  assert.equal(requestBody().poke, undefined);
  failRequest(new Error("offline"));
  await sending;
  assert.equal(meta.presentation.poke_pending, true);
});

test("interaction sheet previews quick and custom actions and persists a confirmed default", async () => {
  const { context } = fixture();
  const nav = readFileSync(new URL("./src/10-navigation.js", import.meta.url), "utf8");
  const dialog = new Element(), form = new Element(), choices = new Element(), preview = new Element();
  const field = { setCustomValidity(error) { this.error = error; } };
  form.elements = { phrase: field, remember: { checked: false } };
  const confirm = new Element();
  form.querySelector = key => ({ ".poke-choices": choices, output: preview, "button[type=submit]": confirm })[key];
  dialog.querySelector = key => key === "form" ? form : new Element();
  context.document.createElement = tag => tag === "dialog" ? dialog : new Element(tag);
  const defaults = new Map();
  context.localStorage = {getItem: key => defaults.get(key), setItem: (key, value) => defaults.set(key, value)};
  vm.runInContext(nav.slice(nav.indexOf("const pokeChoices"), nav.indexOf("function messageAvatar")), context);
  const saved = [];
  context.savePoke = async (_, id, action) => { saved.push([id, action]); return true; };
  context.openPokeSheet(new Element(), "main");
  assert.match(dialog.innerHTML, /确认互动/);
  assert.equal(choices.children.length, 6);
  choices.children[1].onclick();
  assert.equal(preview.textContent, "Sienna 捏了捏 Lucien 的脸");
  field.value = "靠在 Lucien 肩上";
  field.oninput();
  assert.equal(preview.textContent, "Sienna 靠在 Lucien 肩上");
  assert.equal(field.error, "");
  assert.equal(saved.length, 0);
  form.elements.remember.checked = true;
  await form.onsubmit({preventDefault() {}});
  assert.deepEqual(saved, [["main", field.value]]);
  assert.equal(context.defaultPoke(), field.value);
});
