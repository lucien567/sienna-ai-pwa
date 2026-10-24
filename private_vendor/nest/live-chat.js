/* Private NEST experiment: independent live conversation integration.
 * Not part of the NEST UI license. This is original Home-only glue.
 * Writes only after a user expressly enables co-reading in this view.
 */
(() => {
  "use strict";
  const BASE = "/relay/app/reading/books/";
  const STREAM = "/relay/app/stream?conversation_id=";
  const ROUTES = [
    ["codex", "Codex", "codex"],
    ["claude_code_cli", "Claude Code CLI", "claude"],
    ["anthropic_compatible", "Anthropic Compatible", "claude"],
    ["openai_compatible", "OpenAI Compatible", "claude"]
  ];
  let ui = null;
  let activeBook = null;
  let canWrite = false;
  let currentPosition = 0;
  let progressTimer = null;
  let progressQueue = Promise.resolve();
  let stream = null;
  let refreshTimer = null;
  let busy = false;
  let buffered = new Map();

  const id = name => document.getElementById("nest-home-" + name);
  const endpoint = (bookId, suffix = "") => BASE + encodeURIComponent(bookId) + suffix;

  async function request(url, options = {}) {
    const response = await fetch(url, {
      credentials: "same-origin",
      cache: "no-store",
      ...options
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || data.detail || "请求失败：" + response.status);
    }
    return data;
  }
  function jsonOptions(method, data) {
    return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
  }
  function say(text, error = false) {
    if (!ui) return;
    id("status").textContent = text || "";
    id("status").style.color = error ? "#c35e58" : "";
  }
  function show(open) {
    if (!ui || !activeBook) return;
    id("panel").hidden = !open;
    id("fab").setAttribute("aria-expanded", String(open));
    if (open) {
      refresh().catch(e => say(e.message, true));
      connect();
      if (!refreshTimer) refreshTimer = setInterval(() => {
        if (activeBook && !id("panel").hidden) refresh().catch(() => {});
      }, 5000);
    } else {
      disconnect();
    }
  }
  function disconnect() {
    if (stream) stream.close();
    stream = null;
    if (refreshTimer) clearInterval(refreshTimer);
    refreshTimer = null;
    buffered = new Map();
  }
  function messageNode(item) {
    const node = document.createElement("div");
    const me = item.from === "human";
    node.className = "nest-home-message " + (me ? "mine" : "lucien");
    const name = document.createElement("small");
    name.textContent = me ? "你" : (item.origin === "auto" ? "Lucien · 主动分享" : "Lucien");
    const text = document.createElement("p");
    text.textContent = String(item.text || "");
    node.append(name, text);
    return node;
  }
  function present(messages) {
    const list = id("messages");
    if (!list) return;
    const following = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
    list.replaceChildren();
    for (const item of messages) {
      if (item.from !== "human" && item.from !== "ai") continue;
      if (item.text === "[SKIP]") continue;
      list.append(messageNode(item));
    }
    if (!list.childElementCount) {
      const empty = document.createElement("p");
      empty.className = "nest-home-empty";
      empty.textContent = "从正在读的这页开始，和 Lucien 聊聊。";
      list.append(empty);
    }
    if (following) list.scrollTop = list.scrollHeight;
  }
  async function refresh() {
    const book = activeBook;
    if (!book) return;
    const data = await request(endpoint(book.id, "/discussion"));
    if (activeBook !== book) return;
    present(data.messages || []);
  }
  function connect() {
    disconnect();
    const book = activeBook;
    if (!book || id("panel").hidden) return;
    stream = new EventSource(STREAM + encodeURIComponent(book._homeConversation || ("reading-" + book.id)));
    stream.onmessage = () => refresh().catch(() => {});
    stream.addEventListener("reply_delta", event => {
      if (activeBook !== book) return;
      let delta;
      try { delta = JSON.parse(event.data); } catch { return; }
      if (!Number.isInteger(delta.message_id) || typeof delta.delta !== "string") return;
      const current = buffered.get(delta.message_id) || { sequence: 0, text: "" };
      if (Number(delta.sequence) !== current.sequence + 1) return;
      current.sequence += 1;
      current.text += delta.delta;
      buffered.set(delta.message_id, current);
      say("Lucien 正在回复…");
    });
    stream.onerror = () => say("消息连接暂时中断，正在自动重连。", true);
  }
  async function routeFor(book) {
    try {
      const r = await request("/relay/app/history?conversation_id=" +
        encodeURIComponent(book._homeConversation || ("reading-" + book.id)) + "&limit=1");
      if (activeBook !== book) return;
      const provider = String(r.conversation?.provider_id || "codex");
      id("provider").value = ROUTES.some(([key]) => key === provider) ? provider : "codex";
    } catch {
      // The provider selector keeps its explicit default when this book has no conversation yet.
    }
  }
  function enqueueProgress(book, position) {
    progressQueue = progressQueue.catch(() => {}).then(async () => {
      const result = await request(endpoint(book.id, "/progress"),
        jsonOptions("PUT", { position }));
      book._homePosition = Number(result.book?.position ?? position);
    });
    return progressQueue;
  }
  async function flush() {
    if (!canWrite || !activeBook) return;
    if (progressTimer) clearTimeout(progressTimer);
    progressTimer = null;
    const book = activeBook;
    const at = Math.max(0, currentPosition);
    await enqueueProgress(book, at);
  }
  function onAnchor(book, anchor) {
    if (activeBook !== book) return;
    const offset = window.NEST_PRIVATE_BRIDGE?.mapping.anchorToPosition(book, anchor);
    if (!Number.isFinite(offset)) return;
    currentPosition = Math.max(0, Math.min(offset, Number(book._homeLength) || 0));
    if (!canWrite) return;
    if (progressTimer) clearTimeout(progressTimer);
    progressTimer = setTimeout(() => flush().catch(e => say("保存进度失败：" + e.message, true)), 900);
  }
  async function enable() {
    if (canWrite || !activeBook) return;
    const book = activeBook;
    if (!window.confirm("开启 NEST 实验共读后，将向小家的模型通道发送你主动输入的内容，并同步本书阅读位置到小家。批注与书籍修改仍然禁用。确定开启？")) return;
    id("enable").disabled = true;
    say("正在连接 Lucien…");
    try {
      if (!book._homeActive) {
        await request(endpoint(book.id, "/mode"), jsonOptions("PUT", { active: true }));
        book._homeActive = true;
      }
      if (book !== activeBook) return;
      // Read the current NEST anchor, including pages read before opting in.
      try {
        const anchor = JSON.parse(localStorage.getItem(
          "nest_bookshelf_demo_reader_anchor_" + book.id) || "null");
        if (anchor) currentPosition = Math.max(0, Math.min(
          window.NEST_PRIVATE_BRIDGE.mapping.anchorToPosition(book, anchor),
          Number(book._homeLength) || 0));
      } catch { /* Storage is optional. */ }
      canWrite = true;
      id("enable").hidden = true;
      id("form").hidden = false;
      await flush();
      say("已连接 · 仅在本页面主动开启后同步阅读位置");
      connect();
      if (!refreshTimer) refreshTimer = setInterval(() => {
        if (activeBook && !id("panel").hidden) refresh().catch(() => {});
      }, 5000);
      refresh().catch(() => {});
    } catch (error) {
      canWrite = false;
      id("enable").disabled = false;
      say(error.message, true);
    }
  }
  async function send(event) {
    event.preventDefault();
    if (!activeBook || !canWrite || busy) return;
    const text = id("input").value.trim();
    if (!text) return;
    const book = activeBook;
    const selected = ROUTES.find(([provider]) => provider === id("provider").value) || ROUTES[0];
    busy = true;
    id("send").disabled = true;
    say("正在发送…");
    try {
      await flush();
      if (book !== activeBook) return;
      await request(endpoint(book.id, "/talk"), jsonOptions("POST", {
        text, position: currentPosition,
        provider_id: selected[0], agent_id: selected[2]
      }));
      id("input").value = "";
      say("已发送 · Lucien 正在回复…");
      await refresh();
    } catch (error) {
      say("发送失败：" + error.message, true);
    } finally {
      busy = false;
      id("send").disabled = false;
    }
  }
  function init() {
    if (ui) return;
    const style = document.createElement("style");
    style.textContent = [
      "#nest-home-livechat{position:fixed;inset:0;z-index:300;pointer-events:none;font:14px/1.5 system-ui}",
      "#nest-home-livechat[hidden]{display:none}",
      "#nest-home-fab{position:absolute;right:18px;bottom:calc(94px + env(safe-area-inset-bottom,0px));width:54px;height:54px;border-radius:50%;border:1px solid #ffffffd9;background:linear-gradient(140deg,#f9fcff,#c9ddeb);box-shadow:0 7px 26px #314d6666;color:#41617b;font:600 24px Georgia;pointer-events:auto}",
      "#nest-home-panel{position:absolute;right:10px;bottom:calc(14px + env(safe-area-inset-bottom,0px));width:min(430px,calc(100vw - 20px));height:min(72dvh,580px);background:var(--bg,#f9f6f1);border:1px solid var(--line,#ddd);border-radius:23px;box-shadow:0 18px 60px #172b4866;display:flex;flex-direction:column;overflow:hidden;pointer-events:auto}",
      "#nest-home-panel[hidden]{display:none}",
      "#nest-home-panel header{display:flex;align-items:center;gap:10px;padding:12px 16px;background:var(--bg2,#eee);flex-shrink:0}",
      "#nest-home-panel header strong{flex:1}",
      "#nest-home-close{border:0;background:transparent;padding:6px;font-size:23px}",
      "#nest-home-messages{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain;padding:13px 14px;display:flex;flex-direction:column;gap:10px}",
      ".nest-home-message{max-width:86%;padding:9px 12px;border:1px solid var(--line,#ddd);border-radius:16px;background:var(--bg2,#eee);color:var(--text,#222);overflow-wrap:anywhere}",
      ".nest-home-message.mine{align-self:flex-end;background:#dbeaf5;border-radius:16px 16px 5px 16px;color:#314f6e}",
      ".nest-home-message.lucien{align-self:flex-start;border-radius:16px 16px 16px 5px}",
      ".nest-home-message small{display:block;font-size:10px;opacity:.65;margin-bottom:3px}",
      ".nest-home-message p{margin:0;white-space:pre-wrap}",
      ".nest-home-empty{margin:auto;text-align:center;color:var(--text2,#888)}",
      "#nest-home-status{font-size:11px;color:var(--text2,#777);padding:5px 14px;min-height:20px}",
      "#nest-home-enable{margin:12px 14px 16px;padding:13px;background:#587e9e;color:white;border:0;border-radius:15px}",
      "#nest-home-form{display:flex;align-items:end;gap:7px;padding:10px;border-top:1px solid var(--line,#ddd)}",
      "#nest-home-form[hidden],#nest-home-enable[hidden]{display:none}",
      "#nest-home-input{flex:1;min-width:0;max-height:100px;min-height:44px;resize:vertical;border:1px solid var(--line,#ddd);border-radius:13px;padding:10px;background:var(--bg,#fff);color:var(--text,#222);font:14px system-ui}",
      "#nest-home-send{padding:12px;background:#597f9f;color:white;border:0;border-radius:12px}",
      "#nest-home-provider{min-width:0;max-width:140px;background:transparent;border:0;color:var(--text2,#666);font-size:11px}",
      "@media(prefers-reduced-motion:reduce){#nest-home-livechat *{transition:none!important;animation:none!important}}"
    ].join("\n");
    document.head.append(style);
    ui = document.createElement("div");
    ui.id = "nest-home-livechat";
    ui.hidden = true;
    ui.innerHTML = '<button id="nest-home-fab" type="button" aria-label="打开 Lucien 实时共读" aria-expanded="false">L</button>' +
      '<section id="nest-home-panel" aria-label="Lucien 共读聊天" hidden>' +
      '<header><strong>Lucien · 实时共读</strong><select id="nest-home-provider" aria-label="模型通道">' +
      ROUTES.map(([key, label]) => '<option value="' + key + '">' + label + '</option>').join("") +
      '</select><button id="nest-home-close" type="button" aria-label="收起聊天">×</button></header>' +
      '<div id="nest-home-messages" aria-live="polite"></div>' +
      '<div id="nest-home-status">预览为只读。开启后才会写入本书的阅读进度与对话。</div>' +
      '<button id="nest-home-enable" type="button">开启 Lucien 实时共读</button>' +
      '<form id="nest-home-form" hidden><textarea id="nest-home-input" rows="2" maxlength="3000" aria-label="和 Lucien 聊天" placeholder="和 Lucien 聊聊这页…"></textarea>' +
      '<button id="nest-home-send" type="submit">发送</button></form></section>';
    document.body.append(ui);
    id("fab").addEventListener("click", () => show(id("panel").hidden));
    id("close").addEventListener("click", () => show(false));
    id("enable").addEventListener("click", () => enable());
    id("form").addEventListener("submit", send);
  }
  function enterReader(book) {
    if (!book) return;
    init();
    if (activeBook === book) return;
    disconnect();
    canWrite = false;
    activeBook = book;
    currentPosition = Number(book._homePosition) || 0;
    ui.hidden = false;
    id("panel").hidden = true;
    id("form").hidden = true;
    id("enable").hidden = false;
    id("enable").disabled = false;
    id("fab").setAttribute("aria-expanded", "false");
    say("预览只读。开启后才会同步阅读位置和对话。");
    routeFor(book).catch(() => {});
  }
  function exitReader(bookId) {
    if (!activeBook || activeBook.id !== bookId) return;
    if (canWrite) flush().catch(() => {});
    if (progressTimer) clearTimeout(progressTimer);
    progressTimer = null;
    disconnect();
    activeBook = null;
    canWrite = false;
    if (ui) ui.hidden = true;
  }
  window.NEST_PRIVATE_CHAT = { init, enterReader, exitReader, onAnchor };
})();