// Shared mobile/desktop visual bookshelf and floating Lucien co-reading.
const JSON_HEADERS = { "Content-Type": "application/json" };
const PAGE_CHARS = 1500;

async function request(url, options = {}) {
  const response = await fetch(url, { credentials: "same-origin", ...options });
  let result = null;
  try { result = await response.json(); } catch {}
  if (!response.ok) throw new Error(result?.error || result?.detail || "HTTP " + response.status);
  return result || {};
}

function pagesFor(text) {
  const result = [];
  let start = 0;
  while (start < text.length) {
    let end = Math.min(text.length, start + PAGE_CHARS);
    if (end < text.length) {
      const stop = text.lastIndexOf("\n", end);
      if (stop > start + 700) end = stop + 1;
    }
    result.push({ start, end, text: text.slice(start, end) });
    start = end;
  }
  return result.length ? result : [{ start: 0, end: 0, text: "" }];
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

  let books = [];
  let book = null;
  let pages = [];
  let index = 0;
  let entered = false;
  let initialized = false;
  let busy = false;
  let stream = null;
  let commentTimer = null;
  let generation = 0;
  let progressQueue = Promise.resolve();
  let lastMessageId = 0;
  let discussionLoaded = false;
  let panelOpen = false;
  let unreadCount = 0;
  let previewTimer = null;
  let lastManualAt = 0;
  let drag = null;
  let suppressFabClick = false;
  const fabPositionKey = "sienna-reading-fab-position-v1";

  function say(value) { notice.textContent = value; }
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
    zone.style.top = top + "px";
    zone.style.right = "auto";
    zone.style.bottom = "auto";
  }

  function restoreFabPosition() {
    let value = {};
    try { value = JSON.parse(localStorage.getItem(fabPositionKey) || "{}"); } catch {}
    locateFab(value.side === "left" ? "left" : "right",
      Number.isFinite(value.y) ? Math.max(0, Math.min(1, value.y)) : 0.56);
  }

  function finishFabDrag(event) {
    if (!drag || event.pointerId !== drag.id) return;
    const last = drag;
    drag = null;
    fab.releasePointerCapture?.(event.pointerId);
    if (!last.moved) return;
    suppressFabClick = true;
    const zone = el("readingFloatZone");
    const bounds = reader.getBoundingClientRect();
    const side = parseFloat(zone.style.left) + 27.5 < bounds.width / 2 ? "left" : "right";
    const y = parseFloat(zone.style.top) / Math.max(1, bounds.height);
    locateFab(side, y);
    localStorage.setItem(fabPositionKey, JSON.stringify({ side, y }));
  }

  function clearConnection() {
    clearTimeout(commentTimer);
    clearTimeout(previewTimer);
    bubble.classList.add("hidden");
    stream?.close();
    stream = null;
  }

  function setPanel(open) {
    panelOpen = Boolean(open && book?.active);
    companion.classList.toggle("reading-chat-open", panelOpen);
    backdrop.classList.toggle("hidden", !panelOpen);
    fab.setAttribute("aria-expanded", String(panelOpen));
    fab.setAttribute("aria-label", panelOpen ? "收起共读对话" : "打开共读对话");
    if (panelOpen) {
      unreadCount = 0;
      unread.classList.add("hidden");
      bubble.classList.add("hidden");
      thread.scrollTop = thread.scrollHeight;
      message.focus();
    }
  }

  function updateMode() {
    toggle.disabled = !book;
    toggle.setAttribute("aria-pressed", String(Boolean(book?.active)));
    toggle.textContent = book?.active ? "共读中 · 关闭" : "开启与 Lucien 共读";
    form.classList.toggle("hidden", !book?.active);
    fab.classList.toggle("hidden", !book?.active);
    el("readingCompanionCaption").textContent = book?.active
      ? "我会偶尔主动分享，也会回应你的问题" : "开启共读后可以随时讨论";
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
    setPanel(false);
    reader.classList.add("hidden");
    shelfView.classList.remove("hidden");
    if (book) localStorage.setItem("reading_book_id", book.id);
    book = null;
    ++generation;
    loadShelf(false).catch(error => say("书架无法读取：" + error.message));
  }

  function showPage() {
    if (!book) return;
    const visible = pages[index];
    title.textContent = book.title;
    page.textContent = visible.text.trim() || "（空白页）";
    progress.textContent = "第 " + (index + 1) + " / " + pages.length + " 页 · " +
      Math.round(visible.end / Math.max(1, book.length) * 100) + "%";
    previous.disabled = index === 0;
    next.disabled = index === pages.length - 1;
    updateMode();
    scheduleComment();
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

  function scheduleComment() {
    clearTimeout(commentTimer);
    if (!entered || document.hidden || !book?.active || panelOpen) return;
    const id = book.id;
    const originalPage = index;
    commentTimer = setTimeout(async () => {
      if (!entered || document.hidden || !book?.active || book.id !== id ||
          index !== originalPage || panelOpen || busy || !reachedPageEnd() ||
          Date.now() - lastManualAt < 180_000) return;
      try {
        await saveProgress(readingPosition());
        const route = getRoute();
        const result = await request(endpoint(id) + "/comment", {
          method: "POST", headers: JSON_HEADERS,
          body: JSON.stringify({
            position: readingPosition(), agent_id: route.agentId, provider_id: route.providerId
          })
        });
        if (result.started) say("Lucien 正在想这一页有什么值得讨论的地方…");
      } catch (error) { say("主动评论暂时不可用：" + error.message); }
    }, 45_000);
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
    if (item.origin === "auto") {
      bubble.textContent = "Lucien · 主动分享：" + item.text.trim().slice(0, 58);
    } else {
      bubble.textContent = "Lucien 回复你：" + item.text.trim().slice(0, 58);
    }
    bubble.classList.remove("hidden");
    clearTimeout(previewTimer);
    previewTimer = setTimeout(() => bubble.classList.add("hidden"), 8000);
  }

  async function refreshDiscussion(announce = false) {
    if (!book || !entered) return;
    const id = book.id;
    try {
      const result = await request(endpoint(id) + "/discussion");
      if (!entered || book?.id !== id) return;
      const incoming = result.messages.filter(x => Number(x.id) > lastMessageId && x.from === "ai");
      thread.replaceChildren();
      if (!result.messages.length) {
        const empty = document.createElement("p");
        empty.className = "reading-thread-empty";
        empty.textContent = "从这一页开始，我们慢慢聊。";
        thread.append(empty);
      }
      for (const item of result.messages) {
        const card = document.createElement("div");
        card.className = "reading-comment " + (item.from === "ai" ? "reading-lucien" : "reading-sienna");
        const label = document.createElement("strong");
        label.textContent = item.from !== "ai" ? "你" :
          item.origin === "auto" ? "Lucien · 主动分享" : "Lucien · 回复你的问题";
        if (item.from === "ai" && item.origin === "auto" && item.reading_position != null) {
          const note = document.createElement("small");
          note.textContent = " · 读至约 " + Math.round(item.reading_position / Math.max(1, book.length) * 100) + "%";
          label.append(note);
        }
        const text = document.createElement("p");
        text.textContent = item.text;
        card.append(label, text);
        thread.append(card);
      }
      const maxId = Math.max(0, ...result.messages.map(x => Number(x.id)));
      if (announce && discussionLoaded) incoming.forEach(previewReply);
      lastMessageId = Math.max(lastMessageId, maxId);
      discussionLoaded = true;
      thread.scrollTop = thread.scrollHeight;
    } catch (error) { say("共读讨论暂时加载失败：" + error.message); }
  }

  function connect() {
    stream?.close();
    stream = null;
    if (!entered || !book?.active || document.hidden) return;
    const id = book.id;
    stream = new EventSource(api + "/app/stream?conversation_id=" + encodeURIComponent(book.conversation_id));
    stream.onmessage = () => {
      if (book?.id === id && entered) refreshDiscussion(true);
    };
    stream.onerror = () => say("共读连接暂时中断，正在尝试恢复…");
  }

  async function openBook(id) {
    const run = ++generation;
    clearConnection();
    setPanel(false);
    say("正在打开书籍…");
    const result = await request(endpoint(id));
    if (run !== generation || !entered) return;
    book = result.book;
    pages = pagesFor(book.content);
    index = pages.findIndex(x => book.position < x.end);
    if (index === -1) index = pages.length - 1;
    lastMessageId = 0;
    discussionLoaded = false;
    unreadCount = 0;
    unread.classList.add("hidden");
    localStorage.setItem("reading_book_id", book.id);
    shelfView.classList.add("hidden");
    reader.classList.remove("hidden");
    showPage();
    restoreFabPosition();
    refreshDiscussion(false).catch(() => {});
    if (book.active) connect();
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
    busy = true;
    toggle.disabled = true;
    try {
      const result = await request(endpoint() + "/mode", {
        method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ active: !book.active })
      });
      book.active = result.book.active;
      updateMode();
      if (book.active) { connect(); scheduleComment(); say("共读已开启。Lucien 会在合适的阅读节点参与。"); }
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
      await request(endpoint(id) + "/talk", {
        method: "POST", headers: JSON_HEADERS,
        body: JSON.stringify({
          text, position: readingPosition(), agent_id: route.agentId, provider_id: route.providerId
        })
      });
      message.value = "";
      await refreshDiscussion();
      say("Lucien 正在回复你…");
    } catch (error) { say("发送失败：" + error.message); }
    finally { busy = false; send.disabled = false; }
  }

  function setup() {
    if (initialized) return;
    initialized = true;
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
    }
  };
}
