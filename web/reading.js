// Shared mobile/desktop visual bookshelf and floating Lucien co-reading.
const JSON_HEADERS = { "Content-Type": "application/json" };
const PAGE_CHARS = 1500;

async function request(url, options = {}) {
  const response = await fetch(url, { credentials: "same-origin", ...options });
  let result = null;
  try { result = await response.json(); } catch {}
  if (!response.ok) {
    if (response.status === 405 && url.includes("/reading/")) {
      throw new Error("阅读接口返回 405：可能仍在运行旧版 FastAPI。请重启 8787 服务后重试。");
    }
    throw new Error(result?.error || result?.detail || "HTTP " + response.status);
  }
  return result || {};
}

function pagesFor(text, pageChars = PAGE_CHARS) {
  // Python's SQLite positions count Unicode code points, not UTF-16 code units.
  const chars = Array.from(text);
  const result = [];
  let start = 0;
  while (start < chars.length) {
    let end = Math.min(chars.length, start + pageChars);
    if (end < chars.length) {
      const stop = chars.lastIndexOf("\n", end);
      if (stop > start + Math.floor(pageChars * .46)) end = stop + 1;
    }
    result.push({ start, end, text: chars.slice(start, end).join("") });
    start = end;
  }
  return result.length ? result : [{ start: 0, end: 0, text: "" }];
}

// Keep persisted Unicode code-point offsets stable when page lengths change.
export function pageIndexForReadingOffset(pages, offset) {
  if (!pages.length) return 0;
  const target = Number.isFinite(offset) ? Math.max(0, offset) : 0;
  const index = pages.findIndex(item => target < item.end);
  return index < 0 ? pages.length - 1 : index;
}

// Explicit model boundaries take precedence. Short conversational paragraphs may
// also become separate bubbles without requiring a special model token.
function splitReadingBubbles(value) {
  const text = String(value || "").trim();
  if (!text) return [""];
  return text.split(/\r?\n[ \t]*\r?\n+/).map(s => s.trim()).filter(Boolean);
}

export function applyReadingReplyDelta(state, update) {
  if (!Number.isInteger(update?.message_id) || !Number.isInteger(update?.sequence) ||
      typeof update?.delta !== "string" || update.sequence < 1) {
    return { state, status: "invalid" };
  }
  if (!state || state.messageId !== update.message_id) {
    if (update.sequence !== 1) {
      return { state: { messageId: update.message_id, sequence: 0, text: "", gapped: true }, status: "gap" };
    }
    return {
      state: { messageId: update.message_id, sequence: 1, text: update.delta, gapped: false },
      status: "applied",
    };
  }
  if (state.gapped) return { state, status: "gap" };
  if (update.sequence !== state.sequence + 1) {
    return { state: { ...state, gapped: true }, status: "gap" };
  }
  return {
    state: { ...state, sequence: update.sequence, text: state.text + update.delta },
    status: "applied",
  };
}

export function completeReadingReply(state, message) {
  if (message?.from !== "ai" || !state) return state;
  const replyTo = Number(message?.meta?.reply_to_message_id);
  return Number.isInteger(replyTo) && replyTo !== state.messageId ? state : null;
}

export function createReadingRoom({ api, getRoute }) {
  const el = id => document.getElementById(id);
  const shelfView = el("readingLibrary");
  const shelf = el("readingShelfGrid");
  const reader = el("readingReader");
  const title = el("readingBookTitle");
  const page = el("readingPage");
  const progress = el("readingProgress");
  const previous = el("readingPrevious");
  const next = el("readingNext");
  const toggle = el("readingToggle");
  const thread = el("readingThread");
  const form = el("readingForm");
  const message = el("readingMessage");
  const toLatest = el("readingToLatest");
  const connection = el("readingConnection");
  const send = el("readingSend");
  const notice = el("readingNotice");
  const importInput = el("readingImport");
  const importButton = el("readingImportButton");
  const deleteButton = el("readingDeleteButton");
  const companion = el("readingCompanion");
  const fab = el("readingFab");
  const unread = el("readingUnread");
  const bubble = el("readingBubble");
  const backdrop = el("readingBackdrop");
  const editDialog = el("readingEditDialog");
  const editForm = el("readingEditForm");
  const selectionTools = el("readingSelectionTools");
  const tocDialog = el("readingTocDialog");
  const notesDialog = el("readingNotesDialog");
  const noteDialog = el("readingNoteDialog");
  const appearanceDialog = el("readingAppearanceDialog");
  const fontValue = el("readingFontValue");
  const fontDecrease = el("readingFontDecrease");
  const fontIncrease = el("readingFontIncrease");

  let books = [];
  let book = null;
  let pages = [];
  let index = 0;
  let entered = false;
  let initialized = false;
  let busy = false;
  let stream = null;
  let commentTimer = null;
  let lastCheckPosition = -1;
  let lastAutoCheckAt = 0;
  let lastSeenAnnotationAt = 0;
  let readingScrollFollowing = true;
  let generation = 0;
  let progressQueue = Promise.resolve();
  let lastMessageId = 0;
  let discussionLoaded = false;
  let panelOpen = false;
  let unreadCount = 0;
  let previewTimer = null;
  let lastManualAt = 0;
  let annotations = [];
  let contentChars = [];
  let noteSelection = null;
  let selectedRange = null;
  let editingNoteId = null;
  let currentPending = new Set();
  // Preserve one SSE sequence cursor for each concurrently generated reply.
  const liveReplyStates = new Map();
  let discussionRequest = 0;
  let pendingPoll = null;
  let statusTimer = null;
  let toolbarHidden = false;
  let fabDocked = false;
  let fabWasDockedOnDown = false;
  let tocTouchStart = null;
  let privacyAcknowledged = false;
  let drag = null;
  let suppressFabClick = false;
  const fabPositionKey = "sienna-reading-fab-position-v1";
  const appearanceKey = "sienna-reading-appearance-v1";
  const supportedThemes = new Set(["blue", "day", "warm"]);
  const FONT_MIN = 14;
  const FONT_MAX = 26;
  let readingAppearance = { theme: "blue", fontSize: 17 };
  let appearanceAnchor = null;
  try {
    const saved = JSON.parse(localStorage.getItem(appearanceKey) || "{}");
    if (supportedThemes.has(saved.theme)) readingAppearance.theme = saved.theme;
    if (Number.isInteger(saved.fontSize) && saved.fontSize >= FONT_MIN && saved.fontSize <= FONT_MAX) {
      readingAppearance.fontSize = saved.fontSize;
    }
  } catch {
    // Invalid local appearance data falls back to existing ice-blue reader.
  }

  function pageSizeForFont() {
    return Math.max(660, Math.min(1900, Math.round(PAGE_CHARS * Math.pow(17 / readingAppearance.fontSize, 1.55))));
  }

  function updateAppearance() {
    for (const theme of supportedThemes) reader.classList.toggle("reading-theme-" + theme, readingAppearance.theme === theme);
    page.style.fontSize = readingAppearance.fontSize + "px";
    fontValue.textContent = readingAppearance.fontSize + "px";
    fontDecrease.disabled = readingAppearance.fontSize <= FONT_MIN;
    fontIncrease.disabled = readingAppearance.fontSize >= FONT_MAX;
    appearanceDialog.querySelectorAll("[data-reading-theme]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.readingTheme === readingAppearance.theme));
    });
  }

  // Capture the first visible passage before a settings dialog covers the text.
  // Date chips are UI decoration and must not count toward persisted book offsets.
  function visibleReadingAnchor() {
    const visible = pages[index];
    if (!visible) return null;
    const bounds = page.getBoundingClientRect();
    const y = Math.min(bounds.bottom - 12, bounds.top + 38);
    const x = bounds.left + Math.min(bounds.width - 12, Math.max(28, bounds.width * .33));
    if (bounds.width < 24 || bounds.height < 24) return { offset: visible.start, y };
    try {
      const caret = document.caretPositionFromPoint?.(x, y);
      const range = caret ? null : document.caretRangeFromPoint?.(x, y);
      const node = caret?.offsetNode || range?.startContainer;
      const point = caret?.offset ?? range?.startOffset;
      if (node && page.contains(node) && !node.parentElement?.closest(".reading-mark-date")) {
        const prefix = document.createRange();
        prefix.selectNodeContents(page);
        prefix.setEnd(node, point);
        const fragment = prefix.cloneContents();
        fragment.querySelectorAll(".reading-mark-date").forEach(element => element.remove());
        return {
          offset: Math.max(visible.start, Math.min(visible.end - 1,
            visible.start + Array.from(fragment.textContent || "").length)),
          y
        };
      }
    } catch {
      // Fall back to the visible page's scroll position on browsers without caret hit testing.
    }
    const scrollable = Math.max(0, page.scrollHeight - page.clientHeight);
    const fraction = scrollable ? page.scrollTop / scrollable : 0;
    return { offset: visible.start + Math.floor(Math.max(0, visible.end - visible.start - 1) * fraction), y };
  }

  function restoreReadingAnchor(anchor) {
    if (!anchor || !pages[index]) return;
    let remaining = Math.max(0, anchor.offset - pages[index].start);
    const walker = document.createTreeWalker(page, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (node.parentElement?.closest(".reading-mark-date")) continue;
      const chars = Array.from(node.textContent || "");
      if (!chars.length) continue;
      if (remaining >= chars.length) { remaining -= chars.length; continue; }
      const start = chars.slice(0, remaining).join("").length;
      const range = document.createRange();
      range.setStart(node, start);
      range.setEnd(node, start + chars[remaining].length);
      const rect = range.getBoundingClientRect();
      if (rect.height > 0) page.scrollTop += rect.top - anchor.y;
      return;
    }
  }

  function setAppearance({ theme = readingAppearance.theme, fontSize = readingAppearance.fontSize }) {
    if (!supportedThemes.has(theme) || !Number.isInteger(fontSize) ||
        fontSize < FONT_MIN || fontSize > FONT_MAX) return;
    const changedFont = fontSize !== readingAppearance.fontSize;
    const anchor = changedFont && book ? (appearanceAnchor || visibleReadingAnchor()) : null;
    readingAppearance = { theme, fontSize };
    localStorage.setItem(appearanceKey, JSON.stringify(readingAppearance));
    updateAppearance();
    if (book && changedFont) {
      pages = pagesFor(book.content, pageSizeForFont());
      index = pageIndexForReadingOffset(pages, anchor?.offset ?? 0);
      page.scrollTop = 0;
      showPage({ allowAutoComment: false });
      restoreReadingAnchor(anchor);
      // A visual font change never overwrites the persisted reading progress.
    }
  }


  function say(value, duration = 2700) {
    clearTimeout(statusTimer);
    notice.textContent = value;
    notice.classList.toggle("hidden", !value);
    if (value && duration > 0) statusTimer = setTimeout(() => {
      notice.textContent = "";
      notice.classList.add("hidden");
    }, duration);
  }

  function setReplyPending(value, id) {
    if (value) currentPending.add(id);
    else currentPending.delete(id);
    fab.classList.toggle("reading-thinking", currentPending.size > 0);
    fab.setAttribute("aria-busy", String(currentPending.size > 0));
    renderReplyIndicator();
  }

  function setConnection(state) {
    connection.dataset.state = state;
    const descriptions = {
      idle: "共读尚未连接", connecting: "共读连接中",
      connected: "消息连接正常（不代表模型一定可用）",
      disconnected: "消息连接中断，正在尝试重连",
      failed: "模型回复失败"
    };
    connection.title = descriptions[state] || descriptions.idle;
    connection.setAttribute("aria-label", connection.title);
  }

  function isNearThreadEnd() {
    return thread.scrollHeight - thread.scrollTop - thread.clientHeight <= 70;
  }

  function updateLatestButton() {
    const atEnd = isNearThreadEnd();
    readingScrollFollowing = atEnd;
    toLatest.classList.toggle("hidden", atEnd);
  }

  function renderReplyIndicator() {
    thread.querySelector(".reading-pending-bubble")?.remove();
    if (!currentPending.size) return;
    const pending = document.createElement("div");
    pending.className = "reading-comment reading-lucien reading-pending-bubble";
    pending.setAttribute("role", "status");
    pending.setAttribute("aria-label", "Lucien 正在回复");
    for (let i = 0; i < 3; i++) {
      const dot = document.createElement("span");
      dot.className = "reading-pending-dot";
      pending.append(dot);
    }
    thread.append(pending);
    if (readingScrollFollowing) thread.scrollTop = thread.scrollHeight;
    updateLatestButton();
  }

  function updateToolbar() {
    el("readingToolbar").classList.toggle("reading-toolbar-collapsed", toolbarHidden);
    el("readingReader").classList.toggle("reading-immersive", toolbarHidden);
  }

  function setPosition(position) {
    index = pageIndexForReadingOffset(pages, position);
    page.scrollTop = 0;
    showPage();
    return saveProgress(position);
  }

  function hideSelection() {
    selectionTools.classList.add("hidden");
    selectedRange = null;
  }

  function getSelectionOffsets() {
    if (!book) return null;
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
    const range = selection.getRangeAt(0);
    if (!page.contains(range.commonAncestorContainer)) return null;
    const prefix = range.cloneRange();
    prefix.selectNodeContents(page);
    prefix.setEnd(range.startContainer, range.startOffset);
    const start = pages[index].start + Array.from(prefix.toString()).length;
    const end = start + Array.from(range.toString()).length;
    const quote = range.toString();
    if (!quote.trim() || Array.from(quote).length > 2000 || contentChars.slice(start, end).join("") !== quote) return null;
    return { start_offset: start, end_offset: end, quote };
  }

  function showSelectionTools() {
    const selected = getSelectionOffsets();
    if (!selected) { hideSelection(); return; }
    selectedRange = selected;
    selectionTools.classList.remove("hidden");
  }

  function readingDate(value, full = false) {
    if (!value) return "";
    const date = new Date(typeof value === "number" ? value * 1000 : value);
    if (!Number.isFinite(date.getTime())) return "";
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return full ? date.getFullYear() + "-" + month + "-" + day : month + "." + day;
  }

  function jumpToAnnotation(item) {
    notesDialog.close();
    setPosition(item.start_offset).then(() => {
      requestAnimationFrame(() => {
        const marked = [...page.querySelectorAll(".reading-highlight")]
          .find(node => node.dataset.annotationId === item.id);
        if (!marked) return;
        marked.scrollIntoView({ block: "center", behavior: "smooth" });
        marked.classList.add("reading-highlight-target");
        setTimeout(() => marked.classList.remove("reading-highlight-target"), 2400);
      });
    }).catch(e => say(e.message, 6000));
  }

  function discussAnnotation(item) {
    if (!book?.active) { say("先开启共读，再讨论批注"); return; }
    if (notesDialog.open) notesDialog.close();
    if (noteDialog.open) noteDialog.close();
    setPanel(true);
    message.value = "我想听听你对这条批注的看法。\n【原文摘录】\n「" +
      item.quote + "」\n【我的批注】\n" + (item.note || "这里只是划线，没有写文字批注。");
    message.focus();
  }

  function renderAnnotations() {
    if (!book || !pages.length) return;
    const visible = pages[index];
    const relevant = annotations.filter(a => a.end_offset > visible.start &&
      a.start_offset < visible.end).sort((a,b) => a.start_offset-b.start_offset);
    page.replaceChildren();
    let cursor = visible.start;
    for (const item of relevant) {
      const start = Math.max(cursor, visible.start, item.start_offset);
      const end = Math.min(visible.end, item.end_offset);
      if (end <= start) continue;
      if (start > cursor) page.append(document.createTextNode(contentChars.slice(cursor, start).join("")));
      const marked = document.createElement("mark");
      marked.className = "reading-highlight";
      marked.dataset.annotationId = item.id;
      marked.textContent = contentChars.slice(start,end).join("");
      marked.title = item.note || "我的划线";
      marked.addEventListener("click", event => {
        event.stopPropagation();
        openNote(item);
      });
      page.append(marked);
      if (item.note?.trim() && end === item.end_offset) {
        const date = document.createElement("button");
        date.type = "button";
        date.className = "reading-mark-date";
        date.dataset.annotationId = item.id;
        date.textContent = readingDate(item.created_at);
        date.title = "查看批注";
        date.addEventListener("click", event => { event.stopPropagation(); openNote(item); });
        page.append(date);
      }
      cursor = end;
    }
    if (cursor < visible.end) page.append(document.createTextNode(contentChars.slice(cursor, visible.end).join("")));
    if (!page.childNodes.length) page.textContent = "（空白页）";
  }

  function openNote(item = null) {
    editingNoteId = item?.id || null;
    noteSelection = item ? null : selectedRange && { ...selectedRange };
    el("readingNoteTitle").textContent = item ? "编辑批注" : "给这段文字写批注";
    el("readingNoteQuote").textContent = item?.quote || selectedRange?.quote || "";
    el("readingNoteText").value = item?.note || "";
    noteDialog.showModal();
  }

  async function createAnnotation(note = "") {
    const chosen = selectedRange || noteSelection;
    if (!chosen || !book) return;
    const response = await request(endpoint() + "/annotations", {
      method: "POST", headers: JSON_HEADERS,
      body: JSON.stringify({ ...chosen, note })
    });
    annotations.push(response.annotation);
    window.getSelection()?.removeAllRanges();
    hideSelection();
    noteSelection = null;
    renderAnnotations();
    say(note ? "批注已保存" : "划线已保存");
    if (note.trim()) considerAnnotation(response.annotation);
  }

  async function loadAnnotations() {
    if (!book) return;
    const id = book.id;
    const result = await request(endpoint(id) + "/annotations");
    if (book?.id !== id) return;
    annotations = result.annotations;
    renderAnnotations();
  }

  function showToc() {
    if (!book) return;
    const list = el("readingTocList");
    list.replaceChildren();
    for (const entry of book.toc || []) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "reading-chapter";
      button.textContent = entry.title;
      button.dataset.position = entry.position;
      button.addEventListener("click", () => {
        tocDialog.close();
        setPosition(entry.position).catch(e => say(e.message, 6000));
      });
      list.append(button);
    }
    if (!list.childElementCount) {
      const p = document.createElement("p");
      p.textContent = "这本书暂无可识别章节，可以在当前阅读位置手动添加。";
      list.append(p);
    }
    const current = (book.toc || []).filter(x => x.position <= pages[index].start).at(-1);
    const active = [...list.querySelectorAll(".reading-chapter")].find(x => Number(x.dataset.position) === current?.position);
    if (active) { active.classList.add("is-current"); requestAnimationFrame(() => active.scrollIntoView({block:"center"})); }
    tocDialog.showModal();
  }

  function showNotes() {
    const list = el("readingNotesList");
    list.replaceChildren();
    for (const item of annotations) {
      const card = document.createElement("div");
      card.className = "reading-note-card";
      const quote = document.createElement("button");
      quote.type = "button";
      quote.textContent = item.quote.slice(0, 110);
      quote.addEventListener("click", () => {
        notesDialog.close();
        jumpToAnnotation(item);
      });
      const note = document.createElement("p");
      note.textContent = item.note || "已划线";
      const date = document.createElement("small");
      date.className = "reading-note-date";
      date.textContent = readingDate(item.created_at, true);
      const discuss = document.createElement("button");
      discuss.type = "button";
      discuss.textContent = "听听 Lucien 的看法";
      discuss.addEventListener("click", () => discussAnnotation(item));
      const edit = document.createElement("button");
      edit.type = "button";
      edit.textContent = "编辑";
      edit.addEventListener("click", () => { notesDialog.close(); openNote(item); });
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "删除";
      remove.addEventListener("click", async () => {
        if (!window.confirm("删除这条划线及批注？")) return;
        try {
          await request(endpoint() + "/annotations/" + item.id, { method: "DELETE" });
          annotations = annotations.filter(a => a.id !== item.id);
          renderAnnotations();
          showNotes();
        } catch (e) { say(e.message, 6000); }
      });
      card.append(quote, date, note, discuss, edit, remove);
      list.append(card);
    }
    if (!annotations.length) list.textContent = "还没有划线或笔记。选中文字就可以开始。";
    if (!notesDialog.open) notesDialog.showModal();
  }
  function endpoint(id = book?.id) { return api + "/app/reading/books/" + encodeURIComponent(id); }
  function readingPosition() { return pages[index]?.end ?? 0; }
  function reachedPageEnd() { return page.scrollTop + page.clientHeight >= page.scrollHeight - 32; }

  // Keep the bubble and its preview together; only the circular handle moves.
  function locateFab(side = "right", fraction = 0.56) {
    const zone = el("readingFloatZone");
    if (!zone || !reader || reader.classList.contains("hidden")) return;
    const width = reader.clientWidth;
    const height = reader.clientHeight;
    const margin = 10;
    const diameter = 55;
    const top = Math.max(70, Math.min(Math.max(70, height - diameter - 92), Math.round(fraction * height)));
    zone.style.left = (side === "left" ? margin : Math.max(margin, width - diameter - margin)) + "px";
    zone.classList.toggle("at-left", side === "left");
    zone.classList.toggle("at-right", side !== "left");
    zone.style.top = top + "px";
    zone.style.right = "auto";
    zone.style.bottom = "auto";
  }

  function dockFab(dock = true) {
    fabDocked = dock;
    el("readingFloatZone").classList.toggle("is-docked", dock && !panelOpen);
  }

  function restoreFabPosition() {
    let value = {};
    try { value = JSON.parse(localStorage.getItem(fabPositionKey) || "{}"); } catch {}
    locateFab(value.side === "left" ? "left" : "right",
      Number.isFinite(value.y) ? Math.max(0, Math.min(1, value.y)) : 0.56);
    dockFab(true);
  }

  function finishFabDrag(event) {
    if (!drag || event.pointerId !== drag.id) return;
    const last = drag;
    drag = null;
    fab.releasePointerCapture?.(event.pointerId);
    if (!last.moved) return;
    fabWasDockedOnDown = false;
    suppressFabClick = true;
    const zone = el("readingFloatZone");
    const bounds = reader.getBoundingClientRect();
    const side = parseFloat(zone.style.left) + 27.5 < bounds.width / 2 ? "left" : "right";
    const y = parseFloat(zone.style.top) / Math.max(1, bounds.height);
    locateFab(side, y);
    localStorage.setItem(fabPositionKey, JSON.stringify({ side, y }));
    dockFab(true);
  }

  function clearConnection() {
    clearTimeout(commentTimer);
    clearTimeout(previewTimer);
    clearInterval(pendingPoll);
    pendingPoll = null;
    bubble.classList.add("hidden");
    stream?.close();
    stream = null;
    setConnection("idle");
  }

  function setPanel(open, { focusInput = false } = {}) {
    panelOpen = Boolean(open && book?.active);
    if (!panelOpen && book?.active) dockFab(true);
    if (panelOpen) dockFab(false);
    companion.classList.toggle("reading-chat-open", panelOpen);
    backdrop.classList.toggle("hidden", !panelOpen);
    fab.setAttribute("aria-expanded", String(panelOpen));
    fab.setAttribute("aria-label", panelOpen ? "收起共读对话" : "打开共读对话");
    if (panelOpen) {
      unreadCount = 0;
      unread.classList.add("hidden");
      bubble.classList.add("hidden");
      if (readingScrollFollowing) thread.scrollTop = thread.scrollHeight;
      updateLatestButton();
      if (focusInput || !window.matchMedia("(max-width: 760px)").matches) {
        message.focus({ preventScroll: true });
      }
    } else if (companion.contains(document.activeElement)) {
      document.activeElement.blur();
    }
  }

  function updateMode() {
    toggle.disabled = !book;
    toggle.setAttribute("aria-checked", String(Boolean(book?.active)));
    toggle.setAttribute("aria-label", book?.active ? "关闭与 Lucien 共读" : "开启与 Lucien 共读");
    toggle.title = book?.active ? "关闭共读" : "开启共读";
    form.classList.toggle("hidden", !book?.active);
    fab.classList.toggle("hidden", !book?.active);
    if (!book?.active) { currentPending.clear(); fab.classList.remove("reading-thinking"); }
    if (!book?.active) setConnection("idle");
    if (!book?.active) setPanel(false);
  }

  function makeCover(item) {
    const cover = document.createElement("div");
    cover.className = "reading-cover" + (item.cover_url ? " with-art" : "");
    if (item.cover_url) {
      const img = document.createElement("img");
      img.src = item.cover_url;
      img.alt = "";
      img.loading = "lazy";
      cover.append(img);
    } else {
      const mark = document.createElement("span");
      mark.className = "reading-cover-mark";
      mark.textContent = "S × L LIBRARY";
      const name = document.createElement("span");
      name.className = "reading-cover-title";
      name.textContent = item.title;
      const author = document.createElement("span");
      author.className = "reading-cover-author";
      author.textContent = item.author || "私藏读本";
      cover.append(mark, name, author);
    }
    return cover;
  }

  function renderShelf() {
    shelf.replaceChildren();
    if (!books.length) {
      const empty = document.createElement("p");
      empty.className = "reading-shelf-empty";
      empty.textContent = "书架还是空的。点右上角的「添加书籍」，把第一本书放进来。";
      shelf.append(empty);
      return;
    }
    for (const item of books) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "reading-book-card";
      card.setAttribute("aria-label", "阅读《" + item.title + "》");
      card.append(makeCover(item));
      const name = document.createElement("strong");
      name.className = "reading-book-card-title";
      name.textContent = item.title;
      const author = document.createElement("span");
      author.className = "reading-book-card-author";
      author.textContent = item.author || " ";
      const percent = Math.min(100, Math.round(item.position / Math.max(1, item.length) * 100));
      const status = document.createElement("span");
      status.className = "reading-book-card-status";
      status.textContent = item.position === 0 ? "未开始" :
        item.position >= item.length ? "已读完" : "正在阅读 · " + percent + "%";
      const track = document.createElement("span");
      track.className = "reading-progress-track";
      const fill = document.createElement("span");
      fill.style.width = percent + "%";
      track.append(fill);
      card.append(name, author, status, track);
      card.addEventListener("click", () => openBook(item.id).catch(e => say(e.message)));
      shelf.append(card);
    }
  }

  function showShelf() {
    clearConnection();
    liveReplyStates.clear();
    ++discussionRequest;
    setPanel(false);
    reader.classList.add("hidden");
    el("readingView").classList.remove("reading-has-book");
    shelfView.classList.remove("hidden");
    if (book) localStorage.setItem("reading_book_id", book.id);
    book = null;
    ++generation;
    loadShelf(false).catch(error => say("书架无法读取：" + error.message));
  }

  function showPage({ allowAutoComment = true } = {}) {
    if (!book) return;
    const visible = pages[index];
    title.textContent = book.title;
    renderAnnotations();
    progress.textContent = "第 " + (index + 1) + " / " + pages.length + " 页 · " +
      Math.round(visible.end / Math.max(1, book.length) * 100) + "%";
    previous.disabled = index === 0;
    next.disabled = index === pages.length - 1;
    updateMode();
    if (allowAutoComment) scheduleComment();
  }

  function saveProgress(position) {
    const id = book?.id;
    if (!id) return Promise.resolve();
    progressQueue = progressQueue.catch(() => {}).then(async () => {
      const result = await request(endpoint(id) + "/progress", {
        method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ position })
      });
      if (book?.id === id) book.position = result.book.position;
    });
    return progressQueue.catch(error => say("进度保存失败：" + error.message));
  }

  // Use reading-progress checkpoints instead of a mandatory timed literary comment.
  function scheduleComment() {
    clearTimeout(commentTimer);
    if (!entered || document.hidden || !book?.active || panelOpen) return;
    const position = readingPosition();
    if (position < 200 || (lastCheckPosition >= 0 && position < lastCheckPosition + 520)) return;
    if (Date.now() - lastAutoCheckAt < 70_000) return;
    const id = book.id;
    commentTimer = setTimeout(() => requestAutoComment(id, position), 1700);
  }

  async function requestAutoComment(id, position, annotationId = "") {
    if (!entered || document.hidden || !book?.active || book.id !== id ||
        panelOpen || busy || currentPending.size || Date.now() - lastManualAt < 180_000) return;
    lastAutoCheckAt = Date.now();
    lastCheckPosition = position;
    try {
      await saveProgress(Math.max(readingPosition(), position));
      if (book?.id !== id) return;
      const route = getRoute();
      const result = await request(endpoint(id) + "/comment", {
        method: "POST", headers: JSON_HEADERS,
        body: JSON.stringify({
          position, annotation_id: annotationId,
          agent_id: route.agentId, provider_id: route.providerId
        })
      });
      if (result.started) { setReplyPending(true, result.id); beginPendingPoll(); }
    } catch (error) { say("主动评论暂时不可用：" + error.message); }
  }

  function considerAnnotation(item) {
    if (!book?.active || panelOpen || currentPending.size || !item?.note?.trim()) return;
    if (Date.now() - lastSeenAnnotationAt < 120_000) return;
    lastSeenAnnotationAt = Date.now();
    const id = book.id;
    setTimeout(() => {
      if (book?.id === id) requestAutoComment(id, Math.max(readingPosition(), item.end_offset), item.id);
    }, 2600);
  }

  async function movePage(delta) {
    if (!book) return;
    if (delta > 0) await saveProgress(readingPosition());
    index = Math.max(0, Math.min(pages.length - 1, index + delta));
    page.scrollTop = 0;
    showPage();
    if (delta < 0) await saveProgress(pages[index].start);
  }

  function previewReply(item) {
    if (panelOpen || !book?.active || item.from !== "ai" ||
        item.meta?.reply_status === "failed") return;
    unreadCount += 1;
    unread.textContent = String(Math.min(9, unreadCount));
    unread.classList.remove("hidden");
    dockFab(false);
    clearTimeout(previewTimer);
    if (item.origin === "auto") {
      bubble.textContent = "Lucien · 主动分享：" + item.text.trim().slice(0, 58);
    } else {
      bubble.textContent = "Lucien 回复你：" + item.text.trim().slice(0, 58);
    }
    bubble.classList.remove("hidden");
    el("readingFloatZone").classList.add("reading-has-preview");
    clearTimeout(previewTimer);
    previewTimer = setTimeout(() => {
      bubble.classList.add("hidden");
      el("readingFloatZone").classList.remove("reading-has-preview");
      if (!panelOpen) dockFab(true);
    }, 8000);
  }

  async function refreshDiscussion(announce = false) {
    if (!book || !entered) return;
    const id = book.id;
    const requestId = ++discussionRequest;
    try {
      const result = await request(endpoint(id) + "/discussion");
      if (!entered || book?.id !== id || requestId !== discussionRequest) return;
      const incoming = result.messages.filter(x => Number(x.id) > lastMessageId && x.from === "ai");
      const followBefore = readingScrollFollowing;
      const oldTop = thread.scrollTop;
      thread.replaceChildren();
      if (!result.messages.length) {
        const empty = document.createElement("p");
        empty.className = "reading-thread-empty";
        empty.textContent = "从这一页开始，我们慢慢聊。";
        thread.append(empty);
      }
      for (const item of result.messages) {
        if (item.origin === "auto" && item.text?.trim() === "[SKIP]") continue;
        const portions = item.from === "ai" && item.meta?.reply_status !== "failed"
          ? splitReadingBubbles(item.text) : [item.text];
        const card = document.createElement("div");
        card.className = "reading-comment " + (item.from === "ai" ? "reading-lucien" : "reading-sienna");
        const automatic = item.from === "ai" && item.origin === "auto";
        const autoMarker = document.createElement("span");
        autoMarker.className = "reading-auto-marker";
        autoMarker.textContent = "♧";
        autoMarker.title = "Lucien 主动分享";
        autoMarker.setAttribute("aria-label", "Lucien 主动分享");
        for (const [partIndex, part] of portions.entries()) {
          const segment = partIndex ? document.createElement("div") : card;
          if (partIndex) segment.className = card.className + " reading-followup";
          // Only animate truly new model messages, never replay history on reopening.
          if (item.from === "ai" && Number(item.id) > lastMessageId && discussionLoaded) {
            segment.classList.add("reading-new-bubble");
            segment.style.animationDelay = Math.min(partIndex, 2) * 320 + "ms";
          }
          const text = document.createElement("p");
          text.textContent = part.trim();
          if (partIndex === 0 && automatic) segment.append(autoMarker);
          segment.append(text);
          thread.append(segment);
        }
        if (item.from === "ai" && item.meta?.reply_status === "failed") {
          const retry = document.createElement("button");
          retry.type = "button";
          retry.className = "reading-retry";
          retry.textContent = "↻ 重试";
          retry.setAttribute("aria-label", "重新尝试失败的回复");
          retry.addEventListener("click", () => retryReadingReply(item.id, retry));
          card.append(retry);
        }
      }
      const maxId = Math.max(0, ...result.messages.map(x => Number(x.id)));
      if (incoming.length) {
        for (const item of incoming) {
          const sourceId = Number(item.meta?.reply_to_message_id);
          if (Number.isInteger(sourceId) && sourceId > 0) {
            currentPending.delete(sourceId);
            liveReplyStates.delete(sourceId);
          }
        }
        fab.classList.toggle("reading-thinking", currentPending.size > 0);
        if (incoming.some(x => x.meta?.reply_status === "failed")) setConnection("failed");
      }
      if (announce && discussionLoaded) incoming.filter(x => x.text?.trim() !== "[SKIP]").forEach(previewReply);
      lastMessageId = Math.max(lastMessageId, maxId);
      discussionLoaded = true;
      renderReplyIndicator();
      renderLiveReply();
      if (followBefore) thread.scrollTop = thread.scrollHeight;
      else thread.scrollTop = oldTop;
      updateLatestButton();
    } catch (error) { say("共读讨论暂时加载失败：" + error.message); }
  }

  async function retryReadingReply(messageId, button) {
    if (busy || currentPending.size) return;
    button.disabled = true;
    try {
      const result = await request(api + "/app/messages/" + messageId + "/retry", {
        method: "POST", headers: JSON_HEADERS,
        body: JSON.stringify({ mode: "failure_retry" })
      });
      setConnection("connected");
      setReplyPending(true, result?.id || "retry-" + messageId);
      beginPendingPoll();
      await refreshDiscussion();
    } catch (error) {
      say("重试失败：" + error.message, 6500);
      button.disabled = false;
    }
  }

  function beginPendingPoll() {
    clearInterval(pendingPoll);
    pendingPoll = setInterval(async () => {
      if (!entered || !book?.active || !currentPending.size) {
        clearInterval(pendingPoll); pendingPoll = null; return;
      }
      const id = book.id;
      try {
        const result = await request(endpoint(id) + "/status");
        if (book?.id !== id) return;
        if (!result.busy) {
          currentPending.clear();
          fab.classList.remove("reading-thinking");
          await refreshDiscussion(true);
          clearInterval(pendingPoll); pendingPoll = null;
        }
      } catch {
        // Keep the pending indicator until the connection recovers.
      }
    }, 3200);
  }

  function connect() {
    stream?.close();
    stream = null;
    if (!entered || !book?.active || document.hidden) return;
    const id = book.id;
    setConnection("connecting");
    stream = new EventSource(api + "/app/stream?conversation_id=" + encodeURIComponent(book.conversation_id));
    stream.onopen = () => {
      if (book?.id === id && entered) {
        setConnection("connected");
        refreshDiscussion(false);
      }
    };
    stream.onmessage = event => {
      if (book?.id !== id || !entered) return;
      let incoming = {};
      try { incoming = JSON.parse(event.data); } catch {}
      if (incoming.from === "ai") {
        const sourceId = Number(incoming.meta?.reply_to_message_id);
        if (Number.isInteger(sourceId) && sourceId > 0) {
          liveReplyStates.delete(sourceId);
          currentPending.delete(sourceId);
        }
        renderLiveReply();
        renderReplyIndicator();
        if (incoming.meta?.reply_status === "failed") setConnection("failed");
      }
      refreshDiscussion(true);
    };
    stream.addEventListener("reply_delta", event => {
      if (book?.id !== id || !entered) return;
      let delta;
      try { delta = JSON.parse(event.data); } catch { return; }
      const applied = applyReadingReplyDelta(liveReplyStates.get(delta.message_id) || null, delta);
      if (applied.status === "invalid") return;
      liveReplyStates.set(delta.message_id, applied.state);
      renderLiveReply();
    });
    stream.onerror = () => { setConnection("disconnected"); say("共读连接暂时中断，正在尝试恢复…"); };
  }

  function renderLiveReply() {
    thread.querySelectorAll(".reading-live-preview").forEach(node => node.remove());
    for (const state of liveReplyStates.values()) {
      if (!state?.text) continue;
      const preview = document.createElement("div");
      preview.className = "reading-live-preview";
      preview.dataset.messageId = String(state.messageId);
      const parts = splitReadingBubbles(state.text);
      preview.replaceChildren(...parts.map(part => {
        const node = document.createElement("div");
        node.className = "reading-comment reading-lucien";
        node.textContent = part;
        return node;
      }));
      thread.append(preview);
    }
    if (readingScrollFollowing) thread.scrollTop = thread.scrollHeight;
  }

  async function openBook(id) {
    const run = ++generation;
    clearConnection();
    liveReplyStates.clear();
    ++discussionRequest;
    setPanel(false);
    toolbarHidden = false;
    updateToolbar();
    annotations = [];
    contentChars = [];
    noteSelection = null;
    currentPending.clear();
    readingScrollFollowing = true;
    fab.classList.remove("reading-thinking");
    setConnection("idle");
    say("正在打开书籍…");
    const result = await request(endpoint(id));
    if (run !== generation || !entered) return;
    book = result.book;
    contentChars = Array.from(book.content);
    pages = pagesFor(book.content, pageSizeForFont());
    index = pageIndexForReadingOffset(pages, book.position);
    lastMessageId = 0;
    readingScrollFollowing = true;
    lastCheckPosition = Math.max(0, (book.position || 0) - 520);
    lastAutoCheckAt = 0;
    discussionLoaded = false;
    unreadCount = 0;
    unread.classList.add("hidden");
    localStorage.setItem("reading_book_id", book.id);
    shelfView.classList.add("hidden");
    reader.classList.remove("hidden");
    el("readingView").classList.add("reading-has-book");
    // Opening a saved book is not fresh reading progress.
    showPage({ allowAutoComment: false });
    restoreFabPosition();
    loadAnnotations().catch(e => say("批注加载失败：" + e.message, 6000));
    refreshDiscussion(false).catch(() => {});
    if (book.active) {
      connect();
      request(endpoint(id) + "/status").then(x => {
        if (book?.id === id && x.busy) {
          setReplyPending(true, "restored");
          beginPendingPoll();
        }
      }).catch(() => {});
    }
    say(book.active ? "Lucien 已加入共读" : "独自阅读中");
  }

  async function loadShelf(autoOpen = false) {
    const result = await request(api + "/app/reading/books");
    books = result.books;
    renderShelf();
    if (autoOpen && books.length) {
      const stored = localStorage.getItem("reading_book_id");
      if (stored && books.some(x => x.id === stored)) await openBook(stored);
    }
  }

  async function toggleReading() {
    if (!book || busy) return;
    if (!book.active && !localStorage.getItem("reading_privacy_confirmed")) {
      if (!window.confirm("开启共读后，当前已读片段会发送到你所选的模型通道用于讨论。是否开启？")) return;
      localStorage.setItem("reading_privacy_confirmed", "yes");
    }
    busy = true;
    toggle.disabled = true;
    try {
      const result = await request(endpoint() + "/mode", {
        method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ active: !book.active })
      });
      book.active = result.book.active;
      updateMode();
      if (book.active) { connect(); say("共读已开启。Lucien 会在合适的阅读节点参与。"); }
      else { clearConnection(); setPanel(false); say("已关闭共读。"); }
    } catch (error) { say(error.message); }
    finally { busy = false; updateMode(); }
  }

  async function removeBook() {
    if (!book || busy) return;
    if (!window.confirm("删除《" + book.title + "》及全部共读记录？此操作不可撤销。")) return;
    busy = true;
    try {
      await request(endpoint() , { method: "DELETE" });
      editDialog.close();
      localStorage.removeItem("reading_book_id");
      showShelf();
      say("已删除书籍及对应的共读记录");
    } catch (error) { say("删除失败：" + error.message); }
    finally { busy = false; }
  }

  async function saveDetails(event) {
    event.preventDefault();
    if (!book || busy) return;
    busy = true;
    try {
      const result = await request(endpoint(), {
        method: "PATCH", headers: JSON_HEADERS,
        body: JSON.stringify({ title: el("readingEditTitle").value, author: el("readingEditAuthor").value })
      });
      book.title = result.book.title;
      book.author = result.book.author;
      const cover = el("readingEditCover").files?.[0];
      if (cover) {
        if (cover.size > 1024 * 1024) throw new Error("封面图片不能超过 1 MB");
        const upload = await request(endpoint() + "/cover", {
          method: "PUT", headers: { "Content-Type": "application/octet-stream" },
          body: await cover.arrayBuffer()
        });
        book.cover_url = upload.book.cover_url;
      }
      title.textContent = book.title;
      editDialog.close();
      say("书名、作者与封面已更新");
    } catch (error) { say("保存失败：" + error.message); }
    finally { busy = false; }
  }

  async function importBook() {
    const file = importInput.files?.[0];
    if (!file) return;
    if (file.size > 8 * 1024 * 1024) { say("书籍文件需小于 8 MB"); return; }
    importButton.disabled = true;
    try {
      say("正在把书放上书架…");
      const data = await file.arrayBuffer();
      const result = await request(api + "/app/reading/books?name=" + encodeURIComponent(file.name), {
        method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: data
      });
      await loadShelf();
      await openBook(result.book.id);
      say("已添加到私人书架");
    } catch (error) { say("导入失败：" + error.message); }
    finally { importButton.disabled = false; importInput.value = ""; }
  }

  async function talk(event) {
    event.preventDefault();
    const text = message.value.trim();
    if (!text || !book?.active || busy) return;
    busy = true;
    send.disabled = true;
    lastManualAt = Date.now();
    clearTimeout(commentTimer);
    const id = book.id;
    try {
      await saveProgress(readingPosition());
      const route = getRoute();
      const response = await request(endpoint(id) + "/talk", {
        method: "POST", headers: JSON_HEADERS,
        body: JSON.stringify({
          text, position: readingPosition(), agent_id: route.agentId, provider_id: route.providerId
        })
      });
      message.value = "";
      readingScrollFollowing = true;
      setReplyPending(true, response.id);
      beginPendingPoll();
      await refreshDiscussion();
    } catch (error) { say("发送失败：" + error.message, 6500); }
    finally { busy = false; send.disabled = false; }
  }

  function setup() {
    if (initialized) return;
    initialized = true;
    updateAppearance();
    thread.addEventListener("scroll", updateLatestButton, { passive: true });
    toLatest.addEventListener("click", () => { readingScrollFollowing = true; thread.scrollTo({ top: thread.scrollHeight, behavior: "smooth" }); toLatest.classList.add("hidden"); });
    el("readingAppearanceButton").addEventListener("click", () => {
      appearanceAnchor = visibleReadingAnchor();
      appearanceDialog.showModal();
    });
    appearanceDialog.addEventListener("close", () => { appearanceAnchor = null; });
    el("readingAppearanceClose").addEventListener("click", () => appearanceDialog.close());
    appearanceDialog.addEventListener("click", event => { if (event.target === appearanceDialog) appearanceDialog.close(); });
    appearanceDialog.querySelectorAll("[data-reading-theme]").forEach(button => {
      button.addEventListener("click", () => setAppearance({ theme: button.dataset.readingTheme }));
    });
    fontDecrease.addEventListener("click", () => setAppearance({ fontSize: Math.max(FONT_MIN, readingAppearance.fontSize - 1) }));
    fontIncrease.addEventListener("click", () => setAppearance({ fontSize: Math.min(FONT_MAX, readingAppearance.fontSize + 1) }));
    el("readingTocButton").addEventListener("click", showToc);
    el("readingNotesButton").addEventListener("click", showNotes);
    el("readingTocClose").addEventListener("click", () => tocDialog.close());
    tocDialog.addEventListener("click", event => { if (event.target === tocDialog) tocDialog.close(); });
    tocDialog.addEventListener("touchstart", event => { tocTouchStart = event.touches[0]?.clientX ?? null; }, { passive: true });
    tocDialog.addEventListener("touchend", event => {
      if (tocTouchStart != null && tocTouchStart - (event.changedTouches[0]?.clientX ?? tocTouchStart) > 75) tocDialog.close();
      tocTouchStart = null;
    }, { passive: true });
    el("readingNotesClose").addEventListener("click", () => notesDialog.close());
    el("readingTocForm").addEventListener("submit", async event => {
      event.preventDefault();
      if (!book) return;
      try {
        const response = await request(endpoint() + "/toc", {
          method: "POST", headers: JSON_HEADERS,
          body: JSON.stringify({title: el("readingTocTitle").value, position: pages[index].start})
        });
        book.toc = response.toc;
        tocDialog.close();
        el("readingTocTitle").value = "";
        say("章节已加入目录");
      } catch (e) { say(e.message, 6000); }
    });
    selectionTools.addEventListener("pointerdown", event => event.preventDefault());
    el("readingHighlight").addEventListener("click", () => {
      createAnnotation().catch(error => say(error.message, 6500));
    });
    el("readingAnnotate").addEventListener("click", () => {
      if (selectedRange) openNote();
    });
    el("readingQuoteChat").addEventListener("click", () => {
      if (!selectedRange || !book?.active) {
        say("先打开共读，再来讨论选中的原文"); return;
      }
      const quote = selectedRange.quote;
      hideSelection();
      window.getSelection()?.removeAllRanges();
      setPanel(true);
      message.value = "我想和你讨论这段原文：\n「" + quote + "」\n";
      message.focus();
    });
    el("readingNoteCancel").addEventListener("click", () => noteDialog.close());
    el("readingNoteForm").addEventListener("submit", async event => {
      event.preventDefault();
      const note = el("readingNoteText").value;
      try {
        if (editingNoteId) {
          await request(endpoint() + "/annotations/" + editingNoteId, {
            method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify({ note })
          });
          const item = annotations.find(a => a.id === editingNoteId);
          if (item) item.note = note;
          renderAnnotations();
          if (item && note.trim()) considerAnnotation(item);
          say("批注已更新");
        } else await createAnnotation(note);
        noteDialog.close();
      } catch (error) { say("批注保存失败：" + error.message, 6500); }
    });
    page.addEventListener("contextmenu", event => {
      if (getSelectionOffsets()) { event.preventDefault(); showSelectionTools(); }
    });
    page.addEventListener("pointerup", () => setTimeout(showSelectionTools, 0));
    page.addEventListener("touchend", () => setTimeout(showSelectionTools, 110), {passive:true});
    document.addEventListener("selectionchange", () => {
      if (!entered || !book || reader.classList.contains("hidden")) return;
      if (window.getSelection()?.isCollapsed) return;
      setTimeout(showSelectionTools, 0);
    });
    page.addEventListener("click", event => {
      if (event.target.closest("mark")) return;
      if (window.getSelection()?.toString().trim()) return;
      if (!selectionTools.classList.contains("hidden")) { hideSelection(); return; }
      toolbarHidden = !toolbarHidden;
      updateToolbar();
    });
    importInput.addEventListener("change", importBook);
    importButton.addEventListener("click", () => importInput.click());
    el("readingReturn").addEventListener("click", () => { location.hash = "#/home"; });
    el("readingBackShelf").addEventListener("click", showShelf);
    el("readingEditBook").addEventListener("click", () => {
      if (!book) return;
      el("readingEditTitle").value = book.title;
      el("readingEditAuthor").value = book.author || "";
      el("readingEditCover").value = "";
      editDialog.showModal();
    });
    el("readingEditCancel").addEventListener("click", () => editDialog.close());
    editForm.addEventListener("submit", saveDetails);
    deleteButton.addEventListener("click", removeBook);
    toggle.addEventListener("click", toggleReading);
    previous.addEventListener("click", () => movePage(-1));
    next.addEventListener("click", () => movePage(1));
    form.addEventListener("submit", talk);
    fab.addEventListener("pointerdown", event => {
      if (event.button !== 0 || !book?.active) return;
      fabWasDockedOnDown = fabDocked;
      dockFab(false);
      const zone = el("readingFloatZone");
      drag = {
        id: event.pointerId, x: event.clientX, y: event.clientY,
        left: zone.offsetLeft, top: zone.offsetTop, moved: false
      };
      fab.setPointerCapture(event.pointerId);
    });
    fab.addEventListener("pointermove", event => {
      if (!drag || drag.id !== event.pointerId) return;
      const dx = event.clientX - drag.x;
      const dy = event.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) <= 7) return;
      drag.moved = true;
      const zone = el("readingFloatZone");
      zone.style.left = Math.min(Math.max(10, drag.left + dx), reader.clientWidth - 65) + "px";
      zone.style.top = Math.min(Math.max(70, drag.top + dy), Math.max(70, reader.clientHeight - 147)) + "px";
      zone.style.right = "auto";
      zone.style.bottom = "auto";
    });
    fab.addEventListener("pointerup", finishFabDrag);
    fab.addEventListener("pointercancel", finishFabDrag);
    fab.addEventListener("click", () => {
      if (suppressFabClick) { suppressFabClick = false; return; }
      if (fabWasDockedOnDown) { fabWasDockedOnDown = false; dockFab(false); return; }
      setPanel(!panelOpen);
    });
    window.addEventListener("resize", restoreFabPosition);
    bubble.addEventListener("click", () => setPanel(true));
    backdrop.addEventListener("click", () => setPanel(false));
    el("readingCloseChat").addEventListener("click", () => setPanel(false));
    page.addEventListener("scroll", () => {
      if (reachedPageEnd()) scheduleComment();
    }, { passive: true });
    document.addEventListener("visibilitychange", () => {
      if (!entered) return;
      if (document.hidden) clearConnection();
      else if (book?.active) { connect(); scheduleComment(); }
    });
  }

  return {
    async enter() {
      setup();
      if (entered) return;
      entered = true;
      shelfView.classList.remove("hidden");
      reader.classList.add("hidden");
      say("正在打开书架…");
      try { await loadShelf(false); say(""); }
      catch (error) { say("书架暂时无法打开：" + error.message); }
    },
    leave() {
      if (!entered) return;
      entered = false;
      ++generation;
      setPanel(false);
      clearConnection();
      liveReplyStates.clear();
      ++discussionRequest;
    }
  };
}
