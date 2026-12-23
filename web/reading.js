import { renderMarkdown, splitMarkdownBubbles } from "./markdown.js?v=5";

// Shared mobile/desktop visual bookshelf and floating Lucien co-reading.
const JSON_HEADERS = { "Content-Type": "application/json" };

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
// Keep persisted Unicode code-point offsets stable when page lengths change.
export function pageIndexForReadingOffset(pages, offset) {
  if (!pages.length) return 0;
  const target = Number.isFinite(offset) ? Math.max(0, offset) : 0;
  const index = pages.findIndex(item => target < item.end);
  return index < 0 ? pages.length - 1 : index;
}

export function paragraphsForReading(text) {
  const parts = String(text || "").match(/[^\n]+(?:\n+|$)|\n+/gu) || [""];
  let start = 0;
  return parts.map(value => {
    const length = Array.from(value).length;
    const paragraph = { start, end: start + length, text: value };
    start += length;
    return paragraph;
  });
}

export function createReadingProgressQueue(write) {
  const pending = new Map();
  let active = null;
  return value => {
    pending.set(value.id, value);
    if (!active) {
      active = (async () => {
        while (pending.size) {
          const current = pending.values().next().value;
          pending.delete(current.id);
          await write(current);
        }
      })().finally(() => { active = null; });
    }
    return active;
  };
}

export function readingCheckpointReached(position, lastPosition, distance = 520) {
  return position >= 200 && (lastPosition < 0 || Math.abs(position - lastPosition) >= distance);
}

export function readingSwipeIntent(dx, dy, { fromNotesEdge = false, paged = true } = {}) {
  if (Math.max(Math.abs(dx), Math.abs(dy)) < 7 || Math.abs(dx) <= Math.abs(dy) * 1.15) return null;
  if (fromNotesEdge && dx > 0) return "notes";
  if (!paged) return null;
  return dx < 0 ? "next" : "previous";
}

export function recentReadingAnnotations(items, limit = 3) {
  return [...items].sort((left, right) => {
    const leftTime = Date.parse(left.updated_at || left.created_at || "") || 0;
    const rightTime = Date.parse(right.updated_at || right.created_at || "") || 0;
    return rightTime - leftTime;
  }).slice(0, limit);
}

export function readingAnnotationSections(items, toc, length, currentPosition) {
  const maximum = Math.max(
    1, Number(length) || 0, Number(currentPosition) || 0,
    ...items.map(item => Number(item.end_offset) || 0),
  );
  const entries = [...(toc || [])]
    .filter(entry => Number.isFinite(Number(entry.position)) && Number(entry.position) >= 0)
    .sort((left, right) => Number(left.position) - Number(right.position));
  let sections;
  if (entries.length) {
    sections = entries.map((entry, entryIndex) => ({
      key: `toc:${entryIndex}:${entry.position}`,
      title: String(entry.title || "未命名目录项"),
      start: Number(entry.position),
      end: Number(entries[entryIndex + 1]?.position ?? maximum),
      annotations: [],
    }));
    if (sections[0].start > 0) {
      sections.unshift({ key: "toc:before", title: "目录之前", start: 0, end: sections[0].start, annotations: [] });
    }
  } else {
    sections = Array.from({ length: 5 }, (_, sectionIndex) => ({
      key: `position:${sectionIndex}`,
      title: `阅读位置 ${sectionIndex * 20}%–${(sectionIndex + 1) * 20}%`,
      start: Math.floor(maximum * sectionIndex / 5),
      end: Math.floor(maximum * (sectionIndex + 1) / 5),
      annotations: [],
    }));
  }
  const sectionAt = position => [...sections].reverse().find(section => Number(position) >= section.start) || sections[0];
  for (const item of items) sectionAt(item.start_offset).annotations.push(item);
  const current = sectionAt(currentPosition);
  return sections.filter(section => section.annotations.length || section === current).map(section => ({
    ...section,
    current: section === current,
  }));
}

function readerTextRects(paragraph) {
  const nodes = [];
  const walker = document.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);
  let node;
  let length = 0;
  while ((node = walker.nextNode())) {
    if (node.parentElement?.closest(".reading-mark-date")) continue;
    const chars = Array.from(node.data || "");
    if (!chars.length) continue;
    nodes.push({ node, chars, start: length, end: length + chars.length });
    length += chars.length;
  }
  const range = document.createRange();
  return { length, at(offset) {
    if (!length) return paragraph.getBoundingClientRect();
    const index = Math.max(0, Math.min(length - 1, offset));
    const part = nodes.find(item => item.end > index);
    const local = index - part.start;
    const utf16 = part.chars.slice(0, local).join("").length;
    range.setStart(part.node, utf16);
    range.setEnd(part.node, utf16 + part.chars[local].length);
    return range.getBoundingClientRect();
  }};
}

function readerOffsetAtPosition(rects, origin, position, scrollMode, step) {
  let low = 0;
  let high = Math.max(0, rects.length - 1);
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    const rect = rects.at(middle);
    const before = scrollMode
      ? rect.bottom - origin.top <= position + 1
      : Math.floor((rect.left - origin.left + 2) / step) < position;
    if (before) low = middle + 1;
    else high = middle;
  }
  return low;
}

// Explicit model boundaries take precedence. Short conversational paragraphs may
// also become separate bubbles without requiring a special model token.
function splitReadingBubbles(value) {
  return splitMarkdownBubbles(value);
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

export function createReadingRoom({ api, getRoute, onReaderChange, beforeExchange }) {
  const el = id => document.getElementById(id);
  const shelfView = el("readingLibrary");
  const shelf = el("readingShelfGrid");
  const shelfContinue = el("readingContinue");
  const detail = el("readingDetail");
  const reader = el("readingReader");
  const title = el("readingBookTitle");
  const page = el("readingPage");
  const viewport = el("readingViewport");
  const progress = el("readingProgress");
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
  const privacyDialog = el("readingPrivacyDialog");
  const fontValue = el("readingFontValue");
  const fontDecrease = el("readingFontDecrease");
  const fontIncrease = el("readingFontIncrease");

  let books = [];
  let book = null;
  let detailBook = null;
  let detailAnnotations = [];
  let pages = [];
  let index = 0;
  let entered = false;
  let initialized = false;
  let busy = false;
  let stream = null;
  let commentTimer = null;
  let lastCheckPosition = -1;
  let lastAutoCheckAt = 0;
  let autoCheckPending = false;
  let readingScrollFollowing = true;
  let generation = 0;
  let lastMessageId = 0;
  let discussionLoaded = false;
  let panelOpen = false;
  let unreadCount = 0;
  let previewTimer = null;
  let lastManualAt = 0;
  let annotations = [];
  let contentChars = [];
  let paragraphs = [];
  let readerGeometry = { entries: [], step: 1, count: 1, mode: "paged" };
  let readerAnchorOffset = 0;
  let readerResizeObserver = null;
  let readerResizeTimer = null;
  let readerResizeAnchor = null;
  let readerScrollFrame = null;
  let scrollProgressTimer = null;
  let readerSwipe = null;
  let notesDrawerGesture = null;
  let notesDrawerTimer = null;
  let suppressReaderClick = false;
  let suppressNotesDrawerClick = false;
  let layoutReady = false;
  let noteSelection = null;
  let selectedRange = null;
  let editingNoteId = null;
  let currentPending = new Set();
  const pendingAnnotationEvents = new Map();
  let annotationDrainTimer = null;
  let annotationDrainActive = false;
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
  let noteColor = "blue";
  let readingAppearance = { theme: "blue", fontSize: 17, mode: "paged" };
  let entryReturnView = "home";
  let pendingEntry = null;
  const queueProgress = createReadingProgressQueue(async ({ id, position }) => {
    try {
      const result = await request(endpoint(id) + "/progress", {
        method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ position })
      });
      if (book?.id === id) book.position = result.book.position;
    } catch (error) {
      say("进度保存失败：" + error.message);
    }
  });
  let appearanceAnchor = null;
  try {
    const saved = JSON.parse(localStorage.getItem(appearanceKey) || "{}");
    if (supportedThemes.has(saved.theme)) readingAppearance.theme = saved.theme;
    if (Number.isInteger(saved.fontSize) && saved.fontSize >= FONT_MIN && saved.fontSize <= FONT_MAX) {
      readingAppearance.fontSize = saved.fontSize;
    }
    if (saved.mode === "scroll") readingAppearance.mode = "scroll";
  } catch {
    // Invalid local appearance data falls back to existing ice-blue reader.
  }

  function updateAppearance() {
    for (const theme of supportedThemes) reader.classList.toggle("reading-theme-" + theme, readingAppearance.theme === theme);
    page.style.fontSize = readingAppearance.fontSize + "px";
    viewport.dataset.readingMode = readingAppearance.mode;
    reader.classList.toggle("reading-scroll-mode", readingAppearance.mode === "scroll");
    fontValue.textContent = readingAppearance.fontSize + "px";
    fontDecrease.disabled = readingAppearance.fontSize <= FONT_MIN;
    fontIncrease.disabled = readingAppearance.fontSize >= FONT_MAX;
    appearanceDialog.querySelectorAll("[data-reading-theme]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.readingTheme === readingAppearance.theme));
    });
    appearanceDialog.querySelectorAll("[data-reading-mode]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.readingMode === readingAppearance.mode));
    });
  }

  function offsetAtVisualPosition(position) {
    const entry = readerGeometry.entries.find(item => item.end > position + .01) || readerGeometry.entries.at(-1);
    const paragraph = entry && page.querySelector(`[data-reading-paragraph="${entry.paragraphIndex}"]`);
    if (!entry || !paragraph) return pages[index]?.start || 0;
    const local = readerOffsetAtPosition(
      readerTextRects(paragraph), page.getBoundingClientRect(), position,
      readingAppearance.mode === "scroll", readerGeometry.step,
    );
    return Math.min(entry.textEnd, entry.textStart + local);
  }

  function visibleReadingAnchor() {
    if (!book || !layoutReady) return { offset: book?.position || 0 };
    return { offset: readerAnchorOffset };
  }

  function measureReaderLayout(anchor = visibleReadingAnchor()) {
    if (!book || reader.classList.contains("hidden") || !viewport.clientWidth || !viewport.clientHeight) return;
    layoutReady = false;
    const scrollMode = readingAppearance.mode === "scroll";
    page.style.transition = "none";
    page.style.transform = "none";
    viewport.scrollLeft = 0;
    viewport.scrollTop = 0;
    const styles = getComputedStyle(viewport);
    const width = viewport.clientWidth - parseFloat(styles.paddingLeft) - parseFloat(styles.paddingRight);
    const gap = 64;
    page.style.columnWidth = scrollMode ? "auto" : width + "px";
    const step = scrollMode ? viewport.clientHeight : width + gap;
    const count = Math.max(1, scrollMode
      ? Math.ceil(page.scrollHeight / Math.max(1, step))
      : Math.round((page.scrollWidth + gap) / Math.max(1, step)));
    const pageBounds = page.getBoundingClientRect();
    const entries = [...page.querySelectorAll("[data-reading-paragraph]")].map(paragraph => {
      const rects = [...paragraph.getClientRects()];
      const first = rects[0] || paragraph.getBoundingClientRect();
      const last = rects.at(-1) || first;
      return {
        paragraphIndex: Number(paragraph.dataset.readingParagraph),
        textStart: Number(paragraph.dataset.start),
        textEnd: Number(paragraph.dataset.end),
        start: scrollMode ? first.top - pageBounds.top : Math.max(0, Math.floor((first.left - pageBounds.left + 2) / step)),
        end: scrollMode ? last.bottom - pageBounds.top : Math.floor((last.left - pageBounds.left + 2) / step) + 1,
      };
    });
    readerGeometry = { entries, step, count, mode: readingAppearance.mode };
    pages = Array.from({ length: count }, (_, pageIndex) => ({
      start: offsetAtVisualPosition(scrollMode ? pageIndex * step : pageIndex),
      end: pageIndex + 1 < count
        ? offsetAtVisualPosition(scrollMode ? (pageIndex + 1) * step : pageIndex + 1)
        : contentChars.length,
    }));
    const targetOffset = Math.max(0, Math.min(contentChars.length, Number(anchor?.offset) || 0));
    const targetEntry = entries.find(item => item.textEnd > targetOffset) || entries.at(-1);
    const targetParagraph = targetEntry && page.querySelector(`[data-reading-paragraph="${targetEntry.paragraphIndex}"]`);
    let visual = 0;
    if (targetEntry && targetParagraph) {
      const rect = readerTextRects(targetParagraph).at(Math.max(0, targetOffset - targetEntry.textStart));
      visual = scrollMode ? rect.top - pageBounds.top : Math.floor((rect.left - pageBounds.left + 2) / step);
    }
    index = Math.max(0, Math.min(count - 1, Math.floor(scrollMode ? visual / step : visual)));
    readerAnchorOffset = targetOffset;
    if (scrollMode) viewport.scrollTop = Math.max(0, visual);
    else page.style.transform = `translateX(${-index * step}px)`;
    layoutReady = true;
    showPage({ allowAutoComment: false, animate: false });
  }

  function setAppearance({
    theme = readingAppearance.theme,
    fontSize = readingAppearance.fontSize,
    mode = readingAppearance.mode,
  }) {
    if (!supportedThemes.has(theme) || !Number.isInteger(fontSize) ||
        fontSize < FONT_MIN || fontSize > FONT_MAX || !["paged", "scroll"].includes(mode)) return;
    const reflow = fontSize !== readingAppearance.fontSize || mode !== readingAppearance.mode;
    const anchor = reflow && book ? (appearanceAnchor || visibleReadingAnchor()) : null;
    readingAppearance = { theme, fontSize, mode };
    localStorage.setItem(appearanceKey, JSON.stringify(readingAppearance));
    updateAppearance();
    if (book && reflow) requestAnimationFrame(() => measureReaderLayout(anchor));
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
    measureReaderLayout({ offset: position });
    return saveProgress(position);
  }

  function hideSelection() {
    selectedRange = null;
    if (selectionTools.classList.contains("hidden") || selectionTools.classList.contains("cp-out")) return;
    if (!window.CaramelPudding) { selectionTools.classList.add("hidden"); return; }
    window.CaramelPudding.out(selectionTools).then(() => {
      if (selectedRange) return;
      selectionTools.classList.add("hidden");
      selectionTools.classList.remove("cp-out", "cp-menu");
    });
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
    const fragment = prefix.cloneContents();
    fragment.querySelectorAll?.(".reading-mark-date").forEach(element => element.remove());
    const start = Array.from(fragment.textContent || "").length;
    const end = start + Array.from(range.toString()).length;
    const quote = range.toString();
    if (!quote.trim() || Array.from(quote).length > 2000 || contentChars.slice(start, end).join("") !== quote) return null;
    return { start_offset: start, end_offset: end, quote };
  }

  function showSelectionTools(selected = getSelectionOffsets()) {
    if (!selected) { hideSelection(); return; }
    const opening = selectionTools.classList.contains("hidden") || selectionTools.classList.contains("cp-out");
    selectedRange = selected;
    selectionTools.classList.remove("hidden", "cp-out");
    if (opening) window.CaramelPudding?.menu(selectionTools);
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
    closeNotesDrawer();
    setPosition(item.start_offset).then(() => {
      requestAnimationFrame(() => {
        const marked = [...page.querySelectorAll(".reading-highlight")]
          .find(node => node.dataset.annotationId === item.id);
        if (!marked) return;
        if (readingAppearance.mode === "scroll") {
          marked.scrollIntoView({ block: "center", behavior: "smooth" });
        }
        marked.classList.add("reading-highlight-target");
        setTimeout(() => marked.classList.remove("reading-highlight-target"), 2400);
      });
    }).catch(e => say(e.message, 6000));
  }

  function discussAnnotation(item) {
    if (!book?.active) { say("先开启共读，再讨论批注"); return; }
    if (notesDialog.open) closeNotesDrawer();
    if (noteDialog.open) closeReadingDialog(noteDialog);
    setTimeout(() => {
      setPanel(true);
      message.value = "我想听听你对这条批注的看法。\n【原文摘录】\n「" +
        item.quote + "」\n【页边批注】\n" + (item.note || "这里只是划线，没有写文字批注。");
      message.focus({ preventScroll: true });
    }, noteDialog.open || notesDialog.open ? 220 : 0);
  }

  function renderAnnotations(anchorOverride = null) {
    if (!book) return;
    const anchor = anchorOverride || (layoutReady ? visibleReadingAnchor() : { offset: book.position || 0 });
    page.replaceChildren();
    for (const [paragraphIndex, paragraph] of paragraphs.entries()) {
      const element = document.createElement("p");
      element.dataset.readingParagraph = String(paragraphIndex);
      element.dataset.start = String(paragraph.start);
      element.dataset.end = String(paragraph.end);
      if (!paragraph.text.trim()) element.className = "reading-empty-paragraph";
      const relevant = annotations.filter(item => item.end_offset > paragraph.start && item.start_offset < paragraph.end);
      const boundaries = [...new Set([
        paragraph.start, paragraph.end,
        ...relevant.flatMap(item => [
          Math.max(paragraph.start, item.start_offset),
          Math.min(paragraph.end, item.end_offset),
        ]),
      ])].sort((a, b) => a - b);
      for (let boundaryIndex = 0; boundaryIndex < boundaries.length - 1; boundaryIndex++) {
        const start = boundaries[boundaryIndex];
        const end = boundaries[boundaryIndex + 1];
        if (end <= start) continue;
        const active = relevant.filter(item => item.start_offset <= start && item.end_offset >= end);
        if (!active.length) {
          element.append(document.createTextNode(contentChars.slice(start, end).join("")));
          continue;
        }
        const marked = document.createElement("mark");
        const authors = new Set(active.map(item => item.author || "sienna"));
        marked.className = "reading-highlight " + active.map(item => "reading-highlight-" + (item.color || "blue")).join(" ");
        if (authors.size > 1) marked.classList.add("reading-highlight-dual");
        marked.dataset.annotationId = active[0].id;
        marked.textContent = contentChars.slice(start, end).join("");
        marked.title = active.map(item => `${item.author === "lucien" ? "Lucien" : "Sienna"}：${item.note || "划线"}`).join("\n");
        marked.addEventListener("click", event => { event.stopPropagation(); openNote(active[0]); });
        element.append(marked);
      }
      for (const item of relevant.filter(note => note.note?.trim() && note.end_offset <= paragraph.end)) {
        const date = document.createElement("button");
        date.type = "button";
        date.className = "reading-mark-date reading-mark-" + (item.author || "sienna");
        date.dataset.annotationId = item.id;
        date.textContent = (item.author === "lucien" ? "L·" : "S·") + readingDate(item.created_at);
        date.title = `查看 ${item.author === "lucien" ? "Lucien" : "Sienna"} 的批注`;
        date.addEventListener("click", event => { event.stopPropagation(); openNote(item); });
        element.append(date);
      }
      page.append(element);
    }
    if (!page.childNodes.length) page.textContent = "（空白页）";
    requestAnimationFrame(() => measureReaderLayout(anchor));
  }

  function openNote(item = null) {
    editingNoteId = item?.id || null;
    noteSelection = item ? null : selectedRange && { ...selectedRange };
    const mine = !item || item.author !== "lucien";
    noteColor = item?.color || "blue";
    el("readingNoteTitle").textContent = item ? "页边批注" : "给这段文字写批注";
    el("readingNoteAuthor").textContent = item ? `${mine ? "Sienna" : "Lucien"} · ${readingDate(item.created_at, true)}` : "Sienna";
    el("readingNoteQuote").textContent = item?.quote || selectedRange?.quote || "";
    el("readingNoteText").value = item?.note || "";
    el("readingNoteText").readOnly = !mine;
    el("readingNoteSave").classList.toggle("hidden", !mine);
    el("readingNoteDelete").classList.toggle("hidden", !item || !mine);
    el("readingReplyForm").classList.toggle("hidden", !item);
    el("readingDiscussNote").classList.toggle("hidden", !item);
    el("readingNoteColors").querySelectorAll("[data-note-color]").forEach(button => {
      button.disabled = !mine;
      button.setAttribute("aria-pressed", String(button.dataset.noteColor === noteColor));
    });
    const replies = el("readingNoteReplies");
    replies.replaceChildren(...(item?.replies || []).map(reply => {
      const card = document.createElement("div");
      card.className = "reading-note-reply reading-note-reply-" + reply.author;
      const meta = document.createElement("strong");
      meta.textContent = `${reply.author === "lucien" ? "Lucien" : "Sienna"} · ${readingDate(reply.created_at)}`;
      const text = document.createElement("p");
      text.textContent = reply.text;
      card.append(meta, text);
      return card;
    }));
    el("readingReplyText").value = "";
    if (!noteDialog.open) noteDialog.showModal();
    const noteContent = el("readingNoteContent");
    requestAnimationFrame(() => {
      const latest = replies.lastElementChild;
      const latestTop = latest
        ? latest.getBoundingClientRect().top - noteContent.getBoundingClientRect().top + noteContent.scrollTop
        : 0;
      noteContent.scrollTop = latest ? Math.max(0, latestTop - noteContent.clientHeight + latest.offsetHeight + 24) : 0;
    });
  }

  async function createAnnotation(note = "") {
    const chosen = selectedRange || noteSelection;
    if (!chosen || !book) return;
    const response = await request(endpoint() + "/annotations", {
      method: "POST", headers: JSON_HEADERS,
      body: JSON.stringify({ ...chosen, note, color: noteColor })
    });
    annotations.push(response.annotation);
    window.getSelection()?.removeAllRanges();
    hideSelection();
    noteSelection = null;
    renderAnnotations();
    say(note ? "批注已保存" : "划线已保存");
    if (note.trim()) {
      considerAnnotation(
        response.annotation,
        `annotation:${response.annotation.id}:${response.annotation.updated_at}`,
      );
    }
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
      button.dataset.cp = "tiny";
      button.textContent = entry.title;
      button.dataset.position = entry.position;
      button.addEventListener("click", () => {
        closeReadingDialog(tocDialog);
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

  function resetNotesDrawerPosition(preserveReady = false) {
    clearTimeout(notesDrawerTimer);
    notesDialog.classList.remove("drawer-dragging", "drawer-settling");
    if (!preserveReady) notesDialog.classList.remove("drawer-ready");
    notesDialog.style.removeProperty("--drawer-x");
    notesDialog.style.removeProperty("--drawer-backdrop");
  }

  function settleNotesDrawer(keepOpen) {
    if (!notesDialog.open) return;
    clearTimeout(notesDrawerTimer);
    notesDialog.classList.remove("drawer-dragging");
    notesDialog.classList.add("drawer-settling");
    if (!notesDialog.style.getPropertyValue("--drawer-x")) {
      notesDialog.style.setProperty("--drawer-x", "0px");
      notesDialog.style.setProperty("--drawer-backdrop", ".1");
      void notesDialog.offsetWidth;
    }
    notesDialog.style.setProperty("--drawer-x", keepOpen ? "0px" : `${-notesDialog.offsetWidth}px`);
    notesDialog.style.setProperty("--drawer-backdrop", keepOpen ? ".1" : "0");
    const duration = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 210;
    notesDrawerTimer = setTimeout(() => {
      if (!keepOpen && notesDialog.open) notesDialog.close();
      else {
        notesDialog.classList.add("drawer-ready");
        resetNotesDrawerPosition(true);
      }
    }, duration);
  }

  function closeNotesDrawer(animate = true) {
    if (!notesDialog.open) return;
    if (animate) settleNotesDrawer(false);
    else notesDialog.close();
  }

  function showNotes(items = annotations) {
    const list = el("readingNotesList");
    list.replaceChildren();
    const currentPosition = !reader.classList.contains("hidden") && layoutReady
      ? visibleReadingAnchor().offset : Number(book?.position) || 0;
    const sections = readingAnnotationSections(items, book?.toc, book?.length, currentPosition);
    for (const section of sections) {
      const group = document.createElement("details");
      group.className = "reading-note-group";
      group.open = section.current;
      const heading = document.createElement("summary");
      const name = document.createElement("span");
      name.textContent = section.title;
      const count = document.createElement("small");
      count.textContent = `${section.annotations.length} 条`;
      heading.append(name, count);
      const notes = document.createElement("div");
      notes.className = "reading-note-group-list";
      for (const item of section.annotations) {
        const card = document.createElement("div");
        card.className = "reading-note-card reading-note-card-" + (item.author || "sienna");
        const view = document.createElement("button");
        view.type = "button";
        view.className = "reading-note-card-main";
        const meta = document.createElement("span");
        meta.className = "reading-note-card-meta";
        meta.textContent = `${item.author === "lucien" ? "Lucien" : "Sienna"} · ${(item.replies || []).length} 条回复`;
        const quote = document.createElement("q");
        quote.textContent = item.quote.slice(0, 86);
        const note = document.createElement("span");
        note.className = "reading-note-card-preview";
        note.textContent = item.note || "已划线";
        view.append(meta, quote, note);
        view.addEventListener("click", () => {
          const id = book?.id;
          const inReader = !reader.classList.contains("hidden") && contentChars.length > 0;
          closeNotesDrawer();
          setTimeout(() => {
            if (!id) return;
            if (inReader && book?.id === id) openNote(item);
            else openBook(id, item.start_offset, item.id).catch(error => say(error.message, 6000));
          }, 220);
        });
        const locate = document.createElement("button");
        locate.type = "button";
        locate.className = "reading-note-locate";
        locate.textContent = "定位";
        locate.setAttribute("aria-label", "定位到批注原文");
        locate.addEventListener("click", () => {
          const id = book?.id;
          const inReader = !reader.classList.contains("hidden") && contentChars.length > 0;
          closeNotesDrawer();
          setTimeout(() => {
            if (!id) return;
            if (inReader && book?.id === id) jumpToAnnotation(item);
            else openBook(id, item.start_offset).catch(error => say(error.message, 6000));
          }, 220);
        });
        card.append(view, locate);
        notes.append(card);
      }
      if (!section.annotations.length) {
        const empty = document.createElement("p");
        empty.className = "reading-note-group-empty";
        empty.textContent = items.length ? "当前章节还没有批注。" : "还没有划线或笔记。选中文字就可以开始。";
        notes.append(empty);
      }
      group.append(heading, notes);
      list.append(group);
    }
    if (!notesDialog.open) {
      resetNotesDrawerPosition();
      notesDialog.showModal();
    }
    requestAnimationFrame(() => list.querySelector(".reading-note-group[open]")?.scrollIntoView({ block: "start" }));
  }

  function startReaderSwipe(event) {
    const control = event.target.closest("button,a,input,textarea,mark,[contenteditable='true']");
    if (!event.isPrimary || (event.pointerType === "mouse" && event.button !== 0) ||
        panelOpen || [appearanceDialog, tocDialog, notesDialog, noteDialog, editDialog, privacyDialog].some(dialog => dialog.open) ||
        (control && !control.classList.contains("reading-page-edge")) || window.getSelection()?.toString()) return;
    const bounds = viewport.getBoundingClientRect();
    readerSwipe = {
      pointerId: event.pointerId,
      captureTarget: event.currentTarget,
      startX: event.clientX,
      startY: event.clientY,
      startTime: event.timeStamp,
      lastX: event.clientX,
      lastTime: event.timeStamp,
      velocity: 0,
      fromNotesEdge: event.clientX <= bounds.left + bounds.width * .28,
      active: false,
      intent: null,
      progress: 0,
    };
  }

  function moveReaderSwipe(event) {
    const gesture = readerSwipe;
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    const dx = event.clientX - gesture.startX;
    const dy = event.clientY - gesture.startY;
    if (!gesture.active) {
      const intent = readingSwipeIntent(dx, dy, {
        fromNotesEdge: gesture.fromNotesEdge,
        paged: readingAppearance.mode === "paged",
      });
      if (!intent) {
        if (Math.max(Math.abs(dx), Math.abs(dy)) >= 7) readerSwipe = null;
        return;
      }
      gesture.active = true;
      gesture.intent = intent;
      gesture.captureTarget.setPointerCapture(event.pointerId);
      suppressReaderClick = true;
      if (intent === "notes") {
        showNotes();
        clearTimeout(notesDrawerTimer);
        notesDialog.classList.remove("drawer-settling");
        notesDialog.classList.add("drawer-dragging");
        notesDialog.style.setProperty("--drawer-x", `${-notesDialog.offsetWidth}px`);
        notesDialog.style.setProperty("--drawer-backdrop", "0");
      }
    }
    event.preventDefault();
    if (gesture.intent === "notes") {
      const width = Math.max(1, notesDialog.offsetWidth);
      gesture.progress = Math.max(0, Math.min(1, dx / width));
      notesDialog.style.setProperty("--drawer-x", `${(1 - gesture.progress) * -width}px`);
      notesDialog.style.setProperty("--drawer-backdrop", String(gesture.progress * .1));
      const elapsed = event.timeStamp - gesture.lastTime;
      if (elapsed > 0) gesture.velocity = (event.clientX - gesture.lastX) / elapsed;
      gesture.lastX = event.clientX;
      gesture.lastTime = event.timeStamp;
    }
  }

  function finishReaderSwipe(event, cancelled = false) {
    const gesture = readerSwipe;
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    if (gesture.captureTarget.hasPointerCapture(event.pointerId)) gesture.captureTarget.releasePointerCapture(event.pointerId);
    readerSwipe = null;
    if (!gesture.active) return;
    if (gesture.intent === "notes") {
      const keepOpen = !cancelled && (gesture.velocity > .45 ||
        (gesture.velocity >= -.45 && gesture.progress >= .35));
      settleNotesDrawer(keepOpen);
    } else if (!cancelled && event.timeStamp - gesture.startTime < 600) {
      const dx = event.clientX - gesture.startX;
      if (Math.abs(dx) > 50) movePage(gesture.intent === "next" ? 1 : -1);
    }
    setTimeout(() => { suppressReaderClick = false; }, 0);
  }

  function startNotesDrawerClose(event) {
    if (!event.isPrimary || (event.pointerType === "mouse" && event.button !== 0) ||
        event.target.closest("textarea,input,[contenteditable='true']") || window.getSelection()?.toString()) return;
    const bounds = notesDialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) return;
    notesDrawerGesture = {
      pointerId: event.pointerId,
      captureTarget: event.currentTarget,
      startX: event.clientX,
      startY: event.clientY,
      lastX: event.clientX,
      lastTime: event.timeStamp,
      velocity: 0,
      active: false,
      progress: 1,
    };
  }

  function moveNotesDrawerClose(event) {
    const gesture = notesDrawerGesture;
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    const dx = event.clientX - gesture.startX;
    const dy = event.clientY - gesture.startY;
    if (!gesture.active) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) < 7) return;
      if (Math.abs(dx) <= Math.abs(dy) * 1.15 || dx >= 0) {
        notesDrawerGesture = null;
        return;
      }
      gesture.active = true;
      gesture.captureTarget.setPointerCapture(event.pointerId);
      clearTimeout(notesDrawerTimer);
      notesDialog.classList.remove("drawer-settling");
      notesDialog.classList.add("drawer-dragging");
      notesDialog.style.setProperty("--drawer-x", "0px");
      notesDialog.style.setProperty("--drawer-backdrop", ".1");
    }
    event.preventDefault();
    const width = Math.max(1, notesDialog.offsetWidth);
    gesture.progress = Math.max(0, Math.min(1, 1 + dx / width));
    notesDialog.style.setProperty("--drawer-x", `${(1 - gesture.progress) * -width}px`);
    notesDialog.style.setProperty("--drawer-backdrop", String(gesture.progress * .1));
    const elapsed = event.timeStamp - gesture.lastTime;
    if (elapsed > 0) gesture.velocity = (event.clientX - gesture.lastX) / elapsed;
    gesture.lastX = event.clientX;
    gesture.lastTime = event.timeStamp;
  }

  function finishNotesDrawerClose(event, cancelled = false) {
    const gesture = notesDrawerGesture;
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    if (gesture.captureTarget.hasPointerCapture(event.pointerId)) gesture.captureTarget.releasePointerCapture(event.pointerId);
    notesDrawerGesture = null;
    if (!gesture.active) return;
    suppressNotesDrawerClick = true;
    const keepOpen = cancelled || gesture.velocity > .45 ||
      (gesture.velocity >= -.45 && gesture.progress >= .65);
    settleNotesDrawer(keepOpen);
    setTimeout(() => { suppressNotesDrawerClick = false; }, 0);
  }
  function endpoint(id = book?.id) { return api + "/app/reading/books/" + encodeURIComponent(id); }
  function readingPosition() { return pages[index]?.end ?? 0; }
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
    if (!panelOpen) scheduleAnnotationDrain();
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
    shelfContinue.replaceChildren();
    el("readingShelfCount").textContent = books.length ? books.length + " 本" : "";
    if (!books.length) {
      shelfContinue.classList.add("hidden");
      const empty = document.createElement("p");
      empty.className = "reading-shelf-empty";
      empty.textContent = "书架还是空的。点右上角的「添加书籍」，把第一本书放进来。";
      shelf.append(empty);
      return;
    }
    const resume = books.find(item => item.position > 0 && item.position < item.length) || books[0];
    const resumeCover = makeCover(resume);
    resumeCover.classList.add("reading-continue-cover");
    const resumeCopy = document.createElement("div");
    resumeCopy.className = "reading-continue-copy";
    const eyebrow = document.createElement("span");
    eyebrow.textContent = resume.position ? "继续阅读" : "从这本开始";
    const heading = document.createElement("h3");
    heading.textContent = resume.title;
    const byline = document.createElement("p");
    byline.textContent = resume.author || "私藏读本";
    const resumeBottom = document.createElement("div");
    const resumeProgress = document.createElement("span");
    resumeProgress.textContent = "已读 " + Math.round(resume.position / Math.max(1, resume.length) * 100) + "%";
    const resumeButton = document.createElement("button");
    resumeButton.type = "button";
    resumeButton.textContent = "接着读";
    resumeButton.addEventListener("click", event => {
      event.stopPropagation();
      openBook(resume.id).catch(error => say(error.message, 6000));
    });
    resumeBottom.append(resumeProgress, resumeButton);
    resumeCopy.append(eyebrow, heading, byline, resumeBottom);
    shelfContinue.append(resumeCover, resumeCopy);
    shelfContinue.classList.remove("hidden");
    shelfContinue.onclick = () => showDetail(resume, resumeCover);
    for (const item of books) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "reading-book-card";
      card.dataset.cp = "pudding";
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
      card.addEventListener("click", () => showDetail(item, card.querySelector(".reading-cover")));
      shelf.append(card);
    }
  }

  function transitionReadingSurface(update) {
    if (document.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return document.startViewTransition(update).finished;
    }
    update();
    return Promise.resolve();
  }

  async function showDetail(item, sourceCover = null) {
    clearConnection();
    detailBook = item;
    detailAnnotations = [];
    book = item;
    if (sourceCover) sourceCover.style.viewTransitionName = "reading-book-cover";
    const detailCover = makeCover(item);
    detailCover.style.viewTransitionName = "reading-book-cover";
    el("readingDetailCover").replaceChildren(detailCover);
    el("readingDetailTitle").textContent = item.title;
    el("readingDetailAuthor").textContent = item.author || "私藏读本";
    const percent = Math.round(item.position / Math.max(1, item.length) * 100);
    el("readingDetailStatus").textContent = item.position === 0 ? "尚未开始" : item.position >= item.length ? "已经读完" : "正在阅读 · " + percent + "%";
    el("readingDetailProgress").textContent = percent + "%";
    el("readingDetailChapters").textContent = String((item.toc || []).length);
    el("readingDetailNotes").textContent = "…";
    el("readingDetailAllNotes").disabled = true;
    const toc = el("readingDetailToc");
    toc.replaceChildren(...(item.toc || []).slice(0, 8).map((entry, tocIndex) => {
      const row = document.createElement("button");
      row.type = "button";
      row.innerHTML = `<span>${String(tocIndex + 1).padStart(2, "0")}</span><strong></strong>`;
      row.querySelector("strong").textContent = entry.title;
      row.addEventListener("click", () => openBook(item.id, entry.position).catch(error => say(error.message, 6000)));
      return row;
    }));
    if (!toc.childElementCount) toc.textContent = "暂无可识别目录";
    el("readingDetailAnnotations").textContent = "正在读取双方批注…";
    await transitionReadingSurface(() => {
      shelfView.classList.add("hidden");
      reader.classList.add("hidden");
      onReaderChange?.();
      detail.classList.remove("hidden");
      el("readingView").classList.add("reading-has-book");
    });
    if (sourceCover) sourceCover.style.viewTransitionName = "";
    detailCover.style.viewTransitionName = "";
    try {
      const result = await request(endpoint(item.id) + "/annotations");
      if (detailBook?.id !== item.id || detail.classList.contains("hidden")) return;
      detailAnnotations = result.annotations;
      el("readingDetailNotes").textContent = String(result.annotations.length);
      el("readingDetailAllNotes").disabled = false;
      const recent = el("readingDetailAnnotations");
      const recentNotes = recentReadingAnnotations(result.annotations);
      if (!recentNotes.length) {
        recent.textContent = "还没有页边批注。";
        return;
      }
      const carousel = document.createElement("div");
      carousel.className = "reading-detail-note-carousel";
      const stack = document.createElement("div");
      stack.className = "reading-detail-note-stack";
      const flowers = [
        ["reading-note-babys-breath.png", "满天星"],
        ["reading-note-lily-of-the-valley.png", "铃兰"],
        ["reading-note-forget-me-not.png", "勿忘我"],
      ];
      const cards = recentNotes.map((note, noteIndex) => {
        const card = document.createElement("button");
        card.type = "button";
        card.className = "reading-detail-note-card";
        card.innerHTML = '<q></q><span></span><img class="reading-detail-note-flower" alt=""><small class="reading-detail-note-signature"></small>';
        card.querySelector("q").textContent = note.quote.slice(0, 160);
        card.querySelector("span").textContent = note.note || "划线";
        const flower = card.querySelector("img");
        flower.src = flowers[noteIndex][0];
        flower.title = flowers[noteIndex][1];
        flower.draggable = false;
        card.querySelector("small").textContent = note.author === "lucien" ? "L" : "S";
        stack.append(card);
        return card;
      });
      let currentIndex = 0;
      let noteGesture = null;
      let noteFlipping = false;
      let ignoreNoteClickUntil = 0;
      const arrangeCards = (step = 1) => {
        cards.forEach((card, cardIndex) => {
          const depth = step > 0
            ? (cardIndex - currentIndex + cards.length) % cards.length
            : (currentIndex - cardIndex + cards.length) % cards.length;
          card.dataset.noteDepth = String(depth);
          card.tabIndex = depth === 0 ? 0 : -1;
          card.setAttribute("aria-hidden", depth === 0 ? "false" : "true");
        });
      };
      const clearNoteDrag = card => {
        card.classList.remove("reading-detail-note-dragging");
        card.style.removeProperty("--note-drag-x");
        card.style.removeProperty("--note-drag-y");
        card.style.removeProperty("--note-drag-rotate");
        card.style.removeProperty("--note-drag-tilt");
      };
      cards.forEach((card, cardIndex) => card.addEventListener("click", event => {
        if (performance.now() < ignoreNoteClickUntil || card.dataset.noteDepth !== "0") {
          event.preventDefault();
          event.stopPropagation();
          return;
        }
        const note = recentNotes[cardIndex];
        openBook(item.id, note.start_offset, note.id).catch(error => say(error.message, 6000));
      }));
      stack.addEventListener("pointerdown", event => {
        const card = event.target.closest(".reading-detail-note-card[data-note-depth='0']");
        if (!card || cards.length < 2 || noteFlipping || !event.isPrimary ||
            (event.pointerType === "mouse" && event.button !== 0)) return;
        noteGesture = {
          pointerId: event.pointerId, card, startX: event.clientX, startY: event.clientY,
          lastX: event.clientX, lastTime: event.timeStamp, velocity: 0, horizontal: false, step: 1,
        };
      });
      stack.addEventListener("pointermove", event => {
        if (!noteGesture || noteGesture.pointerId !== event.pointerId) return;
        const dx = event.clientX - noteGesture.startX;
        const dy = event.clientY - noteGesture.startY;
        if (!noteGesture.horizontal) {
          if (Math.max(Math.abs(dx), Math.abs(dy)) < 7) return;
          if (Math.abs(dx) <= Math.abs(dy) * 1.15) {
            noteGesture = null;
            return;
          }
          noteGesture.horizontal = true;
          stack.setPointerCapture(event.pointerId);
          noteGesture.card.classList.add("reading-detail-note-dragging");
        }
        event.preventDefault();
        noteGesture.step = dx < 0 ? 1 : -1;
        arrangeCards(noteGesture.step);
        const elapsed = Math.max(1, event.timeStamp - noteGesture.lastTime);
        noteGesture.velocity = (event.clientX - noteGesture.lastX) / elapsed;
        noteGesture.lastX = event.clientX;
        noteGesture.lastTime = event.timeStamp;
        noteGesture.card.style.setProperty("--note-drag-x", `${dx}px`);
        noteGesture.card.style.setProperty("--note-drag-y", `${-Math.min(8, Math.abs(dx) * .08)}px`);
        noteGesture.card.style.setProperty("--note-drag-rotate", `${Math.max(-5, Math.min(5, dx / 24))}deg`);
        noteGesture.card.style.setProperty("--note-drag-tilt", `${Math.max(-3, Math.min(3, -dx / 40))}deg`);
      });
      const finishNoteGesture = (event, cancelled = false) => {
        if (!noteGesture || noteGesture.pointerId !== event.pointerId) return;
        const gesture = noteGesture;
        noteGesture = null;
        if (stack.hasPointerCapture(event.pointerId)) stack.releasePointerCapture(event.pointerId);
        if (!gesture.horizontal) return;
        const dx = event.clientX - gesture.startX;
        const threshold = Math.min(52, stack.clientWidth * .15);
        const shouldFlip = !cancelled && (Math.abs(dx) >= threshold ||
          (Math.abs(dx) > 18 && Math.abs(gesture.velocity) > .35));
        ignoreNoteClickUntil = performance.now() + 420;
        clearNoteDrag(gesture.card);
        if (!shouldFlip) {
          arrangeCards();
          return;
        }
        noteFlipping = true;
        gesture.card.classList.add(gesture.step > 0 ? "reading-detail-note-flip-left" : "reading-detail-note-flip-right");
        const duration = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 240;
        setTimeout(() => {
          gesture.card.classList.remove("reading-detail-note-flip-left", "reading-detail-note-flip-right");
          currentIndex = (currentIndex + gesture.step + cards.length) % cards.length;
          arrangeCards();
          noteFlipping = false;
        }, duration);
      };
      stack.addEventListener("pointerup", event => finishNoteGesture(event));
      stack.addEventListener("pointercancel", event => finishNoteGesture(event, true));
      carousel.append(stack);
      recent.replaceChildren(carousel);
      arrangeCards();
    } catch (error) {
      el("readingDetailAnnotations").textContent = "批注暂时无法读取。";
    }
  }

  function showShelf() {
    if (privacyDialog.open) privacyDialog.close();
    clearConnection();
    clearTimeout(annotationDrainTimer);
    pendingAnnotationEvents.clear();
    liveReplyStates.clear();
    ++discussionRequest;
    setPanel(false);
    transitionReadingSurface(() => {
      reader.classList.add("hidden");
      onReaderChange?.();
      detail.classList.add("hidden");
      el("readingView").classList.remove("reading-has-book");
      shelfView.classList.remove("hidden");
    });
    if (book) localStorage.setItem("reading_book_id", book.id);
    book = null;
    detailBook = null;
    ++generation;
    loadShelf(false).catch(error => say("书架无法读取：" + error.message));
  }

  function showPage({ allowAutoComment = true, animate = true } = {}) {
    if (!book) return;
    const visible = pages[index] || { start: 0, end: 0 };
    title.textContent = book.title;
    progress.textContent = (readingAppearance.mode === "scroll"
      ? Math.round(visible.end / Math.max(1, book.length) * 100) + "%"
      : "第 " + (index + 1) + " / " + pages.length + " 页 · " + Math.round(visible.end / Math.max(1, book.length) * 100) + "%");
    if (readingAppearance.mode === "paged") {
      page.style.transition = animate ? "transform 240ms cubic-bezier(.2,.75,.25,1)" : "none";
      page.style.transform = `translateX(${-index * readerGeometry.step}px)`;
    }
    el("readingPreviousEdge").disabled = index === 0;
    el("readingNextEdge").disabled = index === pages.length - 1;
    updateMode();
    if (allowAutoComment) scheduleComment();
  }

  function saveProgress(position) {
    const id = book?.id;
    if (!id) return Promise.resolve();
    return queueProgress({ id, position });
  }

  // Use reading-progress checkpoints instead of a mandatory timed literary comment.
  function scheduleComment() {
    clearTimeout(commentTimer);
    if (!entered || document.hidden || !book?.active || panelOpen) return;
    const position = readingPosition();
    if (!readingCheckpointReached(position, lastCheckPosition)) return;
    if (Date.now() - lastAutoCheckAt < 70_000) return;
    const id = book.id;
    commentTimer = setTimeout(() => requestAutoComment(id, position), 1700);
  }

  async function requestAutoComment(id, position, annotationId = "", annotationEventId = "") {
    const focusedAnnotation = Boolean(annotationId);
    if (!entered || document.hidden || !book?.active || book.id !== id ||
        panelOpen || busy || currentPending.size || autoCheckPending ||
        (!focusedAnnotation && Date.now() - lastManualAt < 180_000)) {
      return { started: false, reason: "client_blocked" };
    }
    if (!focusedAnnotation) lastAutoCheckAt = Date.now();
    autoCheckPending = true;
    try {
      await saveProgress(Math.max(readingPosition(), position));
      if (book?.id !== id || Number(book.position) < position) return;
      const route = getRoute();
      await beforeExchange?.();
      const result = await request(endpoint(id) + "/comment", {
        method: "POST", headers: JSON_HEADERS,
        body: JSON.stringify({
          position, annotation_id: annotationId, annotation_event_id: annotationEventId,
          agent_id: route.agentId, provider_id: route.providerId
        })
      });
      if (result.started) {
        if (!focusedAnnotation) lastCheckPosition = position;
        setReplyPending(true, result.id);
        beginPendingPoll();
      } else {
        console.debug("Co-reading check not started:", result.reason || "unknown");
      }
      return result;
    } catch (error) {
      console.debug("Co-reading check failed:", error);
      say("主动评论暂时不可用：" + error.message);
      return { started: false, reason: "request_failed" };
    } finally {
      autoCheckPending = false;
      if (!focusedAnnotation) scheduleAnnotationDrain();
    }
  }

  function scheduleAnnotationDrain(delay = 0) {
    clearTimeout(annotationDrainTimer);
    if (!pendingAnnotationEvents.size) return;
    annotationDrainTimer = setTimeout(() => { void drainAnnotationEvents(); }, delay);
  }

  async function drainAnnotationEvents() {
    if (annotationDrainActive || !pendingAnnotationEvents.size || !entered || document.hidden ||
        !book?.active || panelOpen || busy || currentPending.size || autoCheckPending) return;
    const pending = pendingAnnotationEvents.values().next().value;
    if (pending.bookId !== book.id) {
      pendingAnnotationEvents.delete(pending.eventId);
      scheduleAnnotationDrain();
      return;
    }
    annotationDrainActive = true;
    try {
      const result = await requestAutoComment(
        pending.bookId, pending.position, pending.annotationId, pending.eventId,
      );
      if (result?.started || result?.reason === "duplicate_event") {
        pendingAnnotationEvents.delete(pending.eventId);
      } else if (result?.reason === "busy") {
        scheduleAnnotationDrain(3200);
      } else if (result?.reason === "request_failed" && pending.attempts++ < 1) {
        scheduleAnnotationDrain(5000);
      }
    } finally {
      annotationDrainActive = false;
    }
  }

  function considerAnnotation(item, eventId) {
    if (!book?.active || !item || !eventId) return;
    pendingAnnotationEvents.set(eventId, {
      bookId: book.id,
      position: Math.max(readingPosition(), item.end_offset),
      annotationId: item.id,
      eventId,
      attempts: 0,
    });
    scheduleAnnotationDrain(2600);
  }

  function movePage(delta) {
    if (!book || readingAppearance.mode === "scroll" || !layoutReady) return;
    const target = Math.max(0, Math.min(pages.length - 1, index + delta));
    if (target === index) return;
    const position = delta > 0 ? readingPosition() : pages[target].start;
    index = target;
    readerAnchorOffset = pages[index]?.start || 0;
    showPage();
    void saveProgress(position);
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
        if (item.origin === "annotation" || item.origin === "annotation_reply") continue;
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
          const text = document.createElement("div");
          renderMarkdown(text, part.trim());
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
      if (announce && discussionLoaded) incoming.filter(x =>
        x.text?.trim() !== "[SKIP]" && x.origin !== "annotation" && x.origin !== "annotation_reply"
      ).forEach(previewReply);
      if (incoming.some(item => item.origin === "annotation" || item.origin === "annotation_reply")) {
        loadAnnotations().catch(error => say("Lucien 的批注刷新失败：" + error.message, 6000));
        say("Lucien 在页边留下了新内容");
      }
      lastMessageId = Math.max(lastMessageId, maxId);
      discussionLoaded = true;
      renderReplyIndicator();
      renderLiveReply();
      if (followBefore) thread.scrollTop = thread.scrollHeight;
      else thread.scrollTop = oldTop;
      updateLatestButton();
      scheduleAnnotationDrain();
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
          scheduleAnnotationDrain();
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
        scheduleAnnotationDrain();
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

  async function openBook(id, requestedPosition = null, annotationId = "") {
    const run = ++generation;
    clearConnection();
    clearTimeout(annotationDrainTimer);
    pendingAnnotationEvents.clear();
    liveReplyStates.clear();
    ++discussionRequest;
    setPanel(false);
    toolbarHidden = true;
    updateToolbar();
    annotations = [];
    contentChars = [];
    paragraphs = [];
    pages = [{ start: 0, end: 0 }];
    layoutReady = false;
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
    paragraphs = paragraphsForReading(book.content);
    const initialPosition = Number.isInteger(requestedPosition) ? requestedPosition : book.position;
    pages = [{ start: 0, end: contentChars.length }];
    index = 0;
    lastMessageId = 0;
    readingScrollFollowing = true;
    lastCheckPosition = Math.max(0, initialPosition || 0);
    lastAutoCheckAt = 0;
    autoCheckPending = false;
    discussionLoaded = false;
    unreadCount = 0;
    unread.classList.add("hidden");
    localStorage.setItem("reading_book_id", book.id);
    await transitionReadingSurface(() => {
      shelfView.classList.add("hidden");
      detail.classList.add("hidden");
      reader.classList.remove("hidden");
      onReaderChange?.();
      el("readingView").classList.add("reading-has-book");
    });
    renderAnnotations({ offset: initialPosition });
    readerResizeObserver?.disconnect();
    clearTimeout(readerResizeTimer);
    readerResizeAnchor = null;
    readerResizeObserver = new ResizeObserver(() => {
      if (message === document.activeElement || noteDialog.contains(document.activeElement)) return;
      if (!layoutReady) return;
      readerResizeAnchor ||= visibleReadingAnchor();
      clearTimeout(readerResizeTimer);
      readerResizeTimer = setTimeout(() => {
        const anchor = readerResizeAnchor;
        readerResizeAnchor = null;
        requestAnimationFrame(() => measureReaderLayout(anchor));
      }, 90);
    });
    readerResizeObserver.observe(viewport);
    restoreFabPosition();
    loadAnnotations().then(() => {
      if (!annotationId || book?.id !== id) return;
      const item = annotations.find(note => note.id === annotationId);
      if (item) { jumpToAnnotation(item); openNote(item); }
    }).catch(e => say("批注加载失败：" + e.message, 6000));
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

  function confirmReadingPrivacy() {
    privacyDialog.returnValue = "";
    return new Promise(resolve => {
      privacyDialog.addEventListener("close", () => resolve(privacyDialog.returnValue === "confirm"), { once: true });
      privacyDialog.showModal();
    });
  }

  async function toggleReading() {
    if (!book || busy || privacyDialog.open) return;
    const activeBook = book;
    const requestGeneration = generation;
    if (!book.active && !localStorage.getItem("reading_privacy_confirmed")) {
      if (!(await confirmReadingPrivacy()) || book !== activeBook || generation !== requestGeneration) return;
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
      if (!detail.classList.contains("hidden") && detailBook?.id === book.id) {
        detailBook = book;
        el("readingDetailCover").replaceChildren(makeCover(book));
        el("readingDetailTitle").textContent = book.title;
        el("readingDetailAuthor").textContent = book.author || "私藏读本";
      }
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
    if (window.matchMedia("(max-width: 760px)").matches) message.blur();
    busy = true;
    send.disabled = true;
    lastManualAt = Date.now();
    clearTimeout(commentTimer);
    const id = book.id;
    try {
      await saveProgress(readingPosition());
      const route = getRoute();
      await beforeExchange?.();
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
    finally { busy = false; send.disabled = false; scheduleAnnotationDrain(); }
  }

  function closeReadingDialog(dialog) {
    if (!dialog?.open || dialog.classList.contains("reading-dialog-closing")) return;
    if (dialog.classList.contains("cp-pop") && window.homeCaramelCloseDialog) {
      window.homeCaramelCloseDialog(dialog);
      return;
    }
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { dialog.close(); return; }
    dialog.classList.add("reading-dialog-closing");
    setTimeout(() => { dialog.classList.remove("reading-dialog-closing"); dialog.close(); }, 220);
  }

  function openBookEditor() {
    if (!book) return;
    el("readingEditTitle").value = book.title;
    el("readingEditAuthor").value = book.author || "";
    el("readingEditCover").value = "";
    editDialog.showModal();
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
    el("readingAppearanceClose").addEventListener("click", () => closeReadingDialog(appearanceDialog));
    appearanceDialog.addEventListener("click", event => { if (event.target === appearanceDialog) closeReadingDialog(appearanceDialog); });
    appearanceDialog.querySelectorAll("[data-reading-theme]").forEach(button => {
      button.addEventListener("click", () => setAppearance({ theme: button.dataset.readingTheme }));
    });
    appearanceDialog.querySelectorAll("[data-reading-mode]").forEach(button => {
      button.addEventListener("click", () => setAppearance({ mode: button.dataset.readingMode }));
    });
    fontDecrease.addEventListener("click", () => setAppearance({ fontSize: Math.max(FONT_MIN, readingAppearance.fontSize - 1) }));
    fontIncrease.addEventListener("click", () => setAppearance({ fontSize: Math.min(FONT_MAX, readingAppearance.fontSize + 1) }));
    el("readingTocButton").addEventListener("click", showToc);
    el("readingTocClose").addEventListener("click", () => closeReadingDialog(tocDialog));
    tocDialog.addEventListener("click", event => { if (event.target === tocDialog) closeReadingDialog(tocDialog); });
    tocDialog.addEventListener("touchstart", event => { tocTouchStart = event.touches[0]?.clientX ?? null; }, { passive: true });
    tocDialog.addEventListener("touchend", event => {
      if (tocTouchStart != null && tocTouchStart - (event.changedTouches[0]?.clientX ?? tocTouchStart) > 75) closeReadingDialog(tocDialog);
      tocTouchStart = null;
    }, { passive: true });
    el("readingNotesClose").addEventListener("click", () => closeNotesDrawer());
    notesDialog.addEventListener("pointerdown", startNotesDrawerClose);
    notesDialog.addEventListener("pointermove", moveNotesDrawerClose);
    notesDialog.addEventListener("pointerup", event => finishNotesDrawerClose(event));
    notesDialog.addEventListener("pointercancel", event => finishNotesDrawerClose(event, true));
    notesDialog.addEventListener("click", event => {
      if (suppressNotesDrawerClick) {
        event.preventDefault();
        event.stopImmediatePropagation();
        suppressNotesDrawerClick = false;
        return;
      }
      const bounds = notesDialog.getBoundingClientRect();
      const outside = event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom;
      if (event.target === notesDialog && outside) closeNotesDrawer();
    }, true);
    notesDialog.addEventListener("cancel", event => { event.preventDefault(); closeNotesDrawer(); });
    notesDialog.addEventListener("close", () => resetNotesDrawerPosition());
    el("readingTocForm").addEventListener("submit", async event => {
      event.preventDefault();
      if (!book) return;
      try {
        const response = await request(endpoint() + "/toc", {
          method: "POST", headers: JSON_HEADERS,
          body: JSON.stringify({title: el("readingTocTitle").value, position: pages[index].start})
        });
        book.toc = response.toc;
        closeReadingDialog(tocDialog);
        el("readingTocTitle").value = "";
        say("章节已加入目录");
      } catch (e) { say(e.message, 6000); }
    });
    selectionTools.addEventListener("pointerdown", event => event.preventDefault());
    selectionTools.addEventListener("contextmenu", event => event.preventDefault());
    el("readingCopySelection").addEventListener("click", async () => {
      const quote = selectedRange?.quote;
      if (!quote) return;
      let copied = false;
      if (window.getSelection()?.toString() === quote) {
        try { copied = document.execCommand("copy"); } catch { /* Use Clipboard API below. */ }
      }
      if (!copied && navigator.clipboard?.writeText) {
        try { await navigator.clipboard.writeText(quote); copied = true; } catch { /* Keep native copy available. */ }
      }
      say(copied ? "已复制选中的原文" : "请使用系统选区菜单复制");
    });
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
    el("readingNoteCancel").addEventListener("click", () => closeReadingDialog(noteDialog));
    el("readingNoteColors").querySelectorAll("[data-note-color]").forEach(button => {
      button.addEventListener("click", () => {
        noteColor = button.dataset.noteColor;
        el("readingNoteColors").querySelectorAll("[data-note-color]").forEach(choice => {
          choice.setAttribute("aria-pressed", String(choice.dataset.noteColor === noteColor));
        });
      });
    });
    el("readingNoteForm").addEventListener("submit", async event => {
      event.preventDefault();
      const note = el("readingNoteText").value;
      try {
        if (editingNoteId) {
          const item = annotations.find(a => a.id === editingNoteId);
          const previousNote = item?.note?.trim() || "";
          const response = await request(endpoint() + "/annotations/" + editingNoteId, {
            method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify({ note, color: noteColor })
          });
          if (item) Object.assign(item, response.annotation);
          renderAnnotations();
          if (item && note.trim() && note.trim() !== previousNote) {
            considerAnnotation(item, `annotation:${item.id}:${item.updated_at}`);
          }
          say("批注已更新");
        } else await createAnnotation(note);
        closeReadingDialog(noteDialog);
      } catch (error) { say("批注保存失败：" + error.message, 6500); }
    });
    el("readingNoteDelete").addEventListener("click", async () => {
      if (!editingNoteId || !window.confirm("删除这条划线、批注及其回复？")) return;
      try {
        await request(endpoint() + "/annotations/" + editingNoteId, { method: "DELETE" });
        annotations = annotations.filter(item => item.id !== editingNoteId);
        closeReadingDialog(noteDialog);
        renderAnnotations();
        say("批注已删除");
      } catch (error) { say(error.message, 6000); }
    });
    el("readingReplyForm").addEventListener("submit", async event => {
      event.preventDefault();
      const item = annotations.find(annotation => annotation.id === editingNoteId);
      const text = el("readingReplyText").value.trim();
      if (!item || !text) return;
      try {
        const result = await request(endpoint() + "/annotations/" + item.id + "/replies", {
          method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ text }),
        });
        item.replies = [...(item.replies || []), result.reply];
        openNote(item);
        considerAnnotation(item, `reply:${result.reply.id}`);
      } catch (error) { say("回复保存失败：" + error.message, 6000); }
    });
    el("readingDiscussNote").addEventListener("click", () => {
      const item = annotations.find(annotation => annotation.id === editingNoteId);
      if (item) discussAnnotation(item);
    });
    page.addEventListener("contextmenu", event => {
      const selected = getSelectionOffsets();
      if (!selected) return;
      event.preventDefault();
      showSelectionTools(selected);
    }, { capture: true });
    page.addEventListener("pointerup", () => setTimeout(showSelectionTools, 0));
    page.addEventListener("touchend", () => setTimeout(showSelectionTools, 110), {passive:true});
    let selectionFrame = 0;
    document.addEventListener("selectionchange", () => {
      if (!entered || !book || reader.classList.contains("hidden") || selectionFrame) return;
      selectionFrame = requestAnimationFrame(() => {
        selectionFrame = 0;
        if (entered && book && !reader.classList.contains("hidden")) showSelectionTools();
      });
    });
    page.addEventListener("click", event => {
      if (event.target.closest("mark")) return;
      if (event.target.closest("button,a,input,textarea,select")) return;
      if (window.getSelection()?.toString().trim()) return;
      if (!selectionTools.classList.contains("hidden")) { hideSelection(); return; }
      toolbarHidden = !toolbarHidden;
      updateToolbar();
    });
    importInput.addEventListener("change", importBook);
    importButton.addEventListener("click", () => importInput.click());
    el("readingReturn").addEventListener("click", () => { location.hash = "#/" + entryReturnView; });
    el("readingBackShelf").addEventListener("click", showShelf);
    el("readingDetailBack").addEventListener("click", showShelf);
    el("readingDetailContinue").addEventListener("click", () => {
      if (detailBook) openBook(detailBook.id).catch(error => say(error.message, 6000));
    });
    el("readingDetailAllNotes").addEventListener("click", () => showNotes(detailAnnotations));
    el("readingDetailEdit").addEventListener("click", openBookEditor);
    el("readingEditBook").addEventListener("click", openBookEditor);
    el("readingEditCancel").addEventListener("click", () => closeReadingDialog(editDialog));
    editForm.addEventListener("submit", saveDetails);
    deleteButton.addEventListener("click", removeBook);
    toggle.addEventListener("click", toggleReading);
    el("readingPreviousEdge").addEventListener("click", event => { event.stopPropagation(); movePage(-1); });
    el("readingNextEdge").addEventListener("click", event => { event.stopPropagation(); movePage(1); });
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
      if (fabWasDockedOnDown) {
        fabWasDockedOnDown = false;
        dockFab(false);
        setPanel(true);
        return;
      }
      setPanel(!panelOpen);
    });
    window.addEventListener("resize", restoreFabPosition);
    bubble.addEventListener("click", () => setPanel(true));
    backdrop.addEventListener("click", () => setPanel(false));
    el("readingCloseChat").addEventListener("click", () => setPanel(false));
    viewport.addEventListener("scroll", () => {
      if (readingAppearance.mode !== "scroll" || !layoutReady || readerScrollFrame != null) return;
      readerScrollFrame = requestAnimationFrame(() => {
        readerScrollFrame = null;
        index = Math.max(0, Math.min(pages.length - 1, Math.floor(viewport.scrollTop / readerGeometry.step)));
        readerAnchorOffset = offsetAtVisualPosition(viewport.scrollTop + 1);
        showPage({ allowAutoComment: false, animate: false });
        const remaining = Math.max(0, viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop);
        reader.style.setProperty("--reading-soft-top", String(Math.min(1, viewport.scrollTop / 32)));
        reader.style.setProperty("--reading-soft-bottom", String(Math.min(1, remaining / 32)));
        clearTimeout(scrollProgressTimer);
        scrollProgressTimer = setTimeout(() => {
          saveProgress(readingPosition());
          scheduleComment();
        }, 420);
      });
    }, { passive: true });
    viewport.addEventListener("pointerdown", startReaderSwipe);
    viewport.addEventListener("pointermove", moveReaderSwipe);
    viewport.addEventListener("pointerup", event => finishReaderSwipe(event));
    viewport.addEventListener("pointercancel", event => finishReaderSwipe(event, true));
    viewport.addEventListener("click", event => {
      if (!suppressReaderClick) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    }, true);
    window.addEventListener("keydown", event => {
      if (readingAppearance.mode === "scroll" || reader.classList.contains("hidden") ||
          event.target.closest?.("input,textarea,[contenteditable=true]") ||
          [appearanceDialog, tocDialog, notesDialog, noteDialog, editDialog, privacyDialog].some(dialog => dialog.open)) return;
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        movePage(event.key === "ArrowRight" ? 1 : -1);
      }
    });
    shelfView.addEventListener("scroll", () => {
      const remaining = Math.max(0, shelfView.scrollHeight - shelfView.clientHeight - shelfView.scrollTop);
      shelfView.style.setProperty("--soft-top", String(Math.min(1, shelfView.scrollTop / 32)));
      shelfView.style.setProperty("--soft-bottom", String(Math.min(1, remaining / 32)));
    }, { passive: true });
    const updateVisualViewport = () => {
      const visual = window.visualViewport;
      document.documentElement.style.setProperty("--reading-visual-height", (visual?.height || window.innerHeight) + "px");
    };
    window.visualViewport?.addEventListener("resize", updateVisualViewport);
    updateVisualViewport();
    document.addEventListener("visibilitychange", () => {
      if (!entered) return;
      if (document.hidden) clearConnection();
      else if (book?.active) { connect(); scheduleComment(); scheduleAnnotationDrain(); }
    });
  }

  return {
    activeConversationId() { return entered && book && !reader.classList.contains("hidden") ? `reading-${book.id}` : null; },
    async enter() {
      setup();
      if (entered) return;
      entered = true;
      shelfView.classList.remove("hidden");
      detail.classList.add("hidden");
      reader.classList.add("hidden");
      onReaderChange?.();
      say("正在打开书架…");
      try {
        await loadShelf(false);
        const entry = pendingEntry;
        pendingEntry = null;
        if (entry?.bookId) await openBook(entry.bookId, entry.position, entry.annotationId || "");
        say("");
      }
      catch (error) { say("书架暂时无法打开：" + error.message); }
    },
    openFrom({ bookId, position = null, annotationId = "", returnView = "chat" }) {
      entryReturnView = returnView;
      el("readingReturn").setAttribute("aria-label", returnView === "chat" ? "返回聊天" : "返回小家");
      pendingEntry = { bookId, position, annotationId };
      if (entered) {
        const entry = pendingEntry;
        pendingEntry = null;
        openBook(entry.bookId, entry.position, entry.annotationId).catch(error => say(error.message, 6000));
      }
    },
    leave() {
      if (!entered) return;
      entered = false;
      ++generation;
      if (privacyDialog.open) privacyDialog.close();
      setPanel(false);
      clearConnection();
      readerResizeObserver?.disconnect();
      clearTimeout(readerResizeTimer);
      readerResizeAnchor = null;
      clearTimeout(scrollProgressTimer);
      clearTimeout(annotationDrainTimer);
      pendingAnnotationEvents.clear();
      liveReplyStates.clear();
      ++discussionRequest;
      entryReturnView = "home";
      el("readingReturn").setAttribute("aria-label", "返回小家");
    }
  };
}
