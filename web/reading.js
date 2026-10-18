// Co-reading room. One Lucien, a dedicated book discussion thread.

const JSON_HEADERS = { "Content-Type": "application/json" };
const PAGE_CHARS = 1500;

async function request(url, options = {}) {
  const response = await fetch(url, { credentials: "same-origin", ...options });
  let result = null;
  try { result = await response.json(); } catch {}
  if (!response.ok) throw new Error(result?.error || result?.detail || "请求失败 · HTTP " + response.status);
  return result || {};
}

function pagesFor(text) {
  const pages = [];
  let start = 0;
  while (start < text.length) {
    let end = Math.min(text.length, start + PAGE_CHARS);
    if (end < text.length) {
      const nextBreak = text.lastIndexOf("\n", end);
      if (nextBreak > start + 700) end = nextBreak + 1;
    }
    pages.push({ start, end, text: text.slice(start, end) });
    start = end;
  }
  return pages.length ? pages : [{ start: 0, end: 0, text: "" }];
}

export function createReadingRoom({ api, getRoute }) {
  const root = document.querySelector("#readingView");
  const shelf = document.querySelector("#readingShelf");
  const title = document.querySelector("#readingBookTitle");
  const page = document.querySelector("#readingPage");
  const progress = document.querySelector("#readingProgress");
  const previous = document.querySelector("#readingPrevious");
  const next = document.querySelector("#readingNext");
  const toggle = document.querySelector("#readingToggle");
  const thread = document.querySelector("#readingThread");
  const form = document.querySelector("#readingForm");
  const message = document.querySelector("#readingMessage");
  const send = document.querySelector("#readingSend");
  const notice = document.querySelector("#readingNotice");
  const importInput = document.querySelector("#readingImport");
  const importButton = document.querySelector("#readingImportButton");
  const deleteButton = document.querySelector("#readingDeleteButton");

  let book = null;
  let pages = [];
  let index = 0;
  let initialized = false;
  let entered = false;
  let busy = false;
  let stream = null;
  let commentTimer = null;
  let generation = 0;
  let progressQueue = Promise.resolve();

  function say(value) { notice.textContent = value; }

  function clearConnection() {
    clearTimeout(commentTimer);
    commentTimer = null;
    stream?.close();
    stream = null;
  }

  function pagePosition() { return pages[index]?.end ?? 0; }

  function reachedPageEnd() {
    return page.scrollTop + page.clientHeight >= page.scrollHeight - 32;
  }

  function updateMode() {
    const active = Boolean(book?.active);
    toggle.disabled = !book;
    deleteButton.disabled = !book;
    toggle.setAttribute("aria-pressed", String(active));
    toggle.textContent = active ? "共读中 · 关闭" : "开启与 Lucien 共读";
    form.classList.toggle("hidden", !active);
    document.querySelector("#readingCompanionCaption").textContent =
      !book ? "先打开一本书" : active ? "Lucien 已加入，可以随时和他聊" : "独自阅读 · Lucien 暂不主动发言";
  }

  function fillBooks(items) {
    shelf.replaceChildren();
    const prompt = document.createElement("option");
    prompt.value = "";
    prompt.textContent = items.length ? "选择一本书" : "书架还没有书";
    shelf.append(prompt);
    for (const item of items) {
      const option = document.createElement("option");
      option.value = item.id;
      option.textContent = item.title;
      shelf.append(option);
    }
    shelf.value = book?.id || "";
  }

  function showPage() {
    if (!book) {
      title.textContent = "选一本书，开始共读";
      page.textContent = "可以导入 EPUB、TXT 或 Markdown。书只保存在你的小家数据库里。";
      progress.textContent = "还没有打开书籍";
      previous.disabled = true;
      next.disabled = true;
      updateMode();
      return;
    }
    const visible = pages[index];
    title.textContent = book.title;
    page.textContent = visible.text.trim() || "（空白页）";
    progress.textContent = "第 " + (index + 1) + " / " + pages.length + " 页 · " +
      Math.round((visible.end / Math.max(1, book.length)) * 100) + "%";
    previous.disabled = index === 0;
    next.disabled = index >= pages.length - 1;
    updateMode();
    scheduleComment();
  }

  function saveProgress(position) {
    const id = book?.id;
    if (!id) return Promise.resolve();
    progressQueue = progressQueue.catch(() => {}).then(async () => {
      const result = await request(api + "/app/reading/books/" + id + "/progress", {
        method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ position })
      });
      if (book?.id === id) book.position = result.book.position;
    });
    return progressQueue.catch(error => say("阅读进度保存失败：" + error.message));
  }

  function scheduleComment() {
    clearTimeout(commentTimer);
    if (!entered || document.hidden || !book?.active) return;
    const expectedId = book.id;
    const expectedPage = index;
    commentTimer = setTimeout(async () => {
      if (!entered || document.hidden || !book?.active ||
          book.id !== expectedId || index !== expectedPage || busy || !reachedPageEnd()) return;
      const current = book;
      try {
        await saveProgress(pagePosition());
        const route = getRoute();
        const result = await request(api + "/app/reading/books/" + current.id + "/comment", {
          method: "POST",
          headers: JSON_HEADERS,
          body: JSON.stringify({
            position: pagePosition(), agent_id: route.agentId, provider_id: route.providerId
          })
        });
        if (result.started) say("Lucien 正在想这一页里有没有值得聊的地方…");
      } catch (error) {
        // Don't interrupt reading with an error every time the selected model is unavailable.
        say("主动共读暂时不可用：" + error.message);
      }
    }, 45_000);
  }

  async function movePage(delta) {
    if (!book) return;
    index = Math.max(0, Math.min(pages.length - 1, index + delta));
    showPage();
    page.scrollTop = 0;
    await saveProgress(pagePosition());
  }

  async function refreshDiscussion() {
    if (!book || !entered) return;
    const id = book.id;
    try {
      const result = await request(api + "/app/reading/books/" + id + "/discussion");
      if (!entered || book?.id !== id) return;
      thread.replaceChildren();
      if (!result.messages.length) {
        const empty = document.createElement("p");
        empty.className = "reading-thread-empty";
        empty.textContent = "从这一页开始，我们慢慢聊。";
        thread.append(empty);
      }
      for (const item of result.messages) {
        const bubble = document.createElement("div");
        bubble.className = "reading-comment " + (item.from === "ai" ? "reading-lucien" : "reading-sienna");
        const who = document.createElement("strong");
        who.textContent = item.from === "ai" ? "Lucien" : "你";
        const text = document.createElement("p");
        text.textContent = item.text;
        bubble.append(who, text);
        thread.append(bubble);
      }
      thread.scrollTop = thread.scrollHeight;
    } catch (error) {
      say("讨论记录暂时加载失败：" + error.message);
    }
  }

  function connect() {
    stream?.close();
    stream = null;
    if (!entered || !book?.active || document.hidden) return;
    const id = book.id;
    stream = new EventSource(api + "/app/stream?conversation_id=" +
      encodeURIComponent(book.conversation_id));
    stream.onmessage = () => {
      if (book?.id === id && entered) {
        refreshDiscussion();
        say("Lucien 正在共读");
      }
    };
    stream.onerror = () => say("共读连接中断，正在尝试恢复…");
    refreshDiscussion();
  }

  async function openBook(id) {
    if (!id) {
      book = null;
      clearConnection();
      showPage();
      return;
    }
    const run = ++generation;
    clearConnection();
    say("正在打开书籍…");
    const result = await request(api + "/app/reading/books/" + encodeURIComponent(id));
    if (run !== generation || !entered) return;
    book = result.book;
    pages = pagesFor(book.content);
    index = Math.max(0, pages.findIndex(item => book.position <= item.end));
    if (index >= pages.length) index = pages.length - 1;
    localStorage.setItem("reading_book_id", book.id);
    shelf.value = book.id;
    showPage();
    await saveProgress(pagePosition());
    thread.replaceChildren();
    await refreshDiscussion();
    if (book.active) connect();
    say(book.active ? "Lucien 正在共读" : "独自阅读中");
  }

  async function loadShelf() {
    const result = await request(api + "/app/reading/books");
    fillBooks(result.books);
    const stored = localStorage.getItem("reading_book_id");
    const chosen = (result.books.some(item => item.id === stored) ? stored : result.books[0]?.id);
    if (chosen) await openBook(chosen);
    else { book = null; showPage(); say("先导入一本书吧"); }
  }

  async function toggleReading() {
    if (!book || busy) return;
    busy = true;
    toggle.disabled = true;
    try {
      const result = await request(api + "/app/reading/books/" + book.id + "/mode", {
        method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ active: !book.active })
      });
      book.active = result.book.active;
      updateMode();
      if (book.active) {
        connect();
        scheduleComment();
        say("已开启共读。读书时我会偶尔主动聊聊。");
      } else {
        clearConnection();
        say("已关闭共读，可以安静阅读。");
      }
    } catch (error) { say(error.message); }
    finally { busy = false; updateMode(); }
  }

  async function removeBook() {
    if (!book || busy) return;
    if (!window.confirm("删除《" + book.title + "》及其共读讨论记录？删除后无法恢复。")) return;
    busy = true;
    deleteButton.disabled = true;
    try {
      await request(api + "/app/reading/books/" + book.id, { method: "DELETE" });
      clearConnection();
      book = null;
      pages = [];
      index = 0;
      localStorage.removeItem("reading_book_id");
      await loadShelf();
      say("书籍及对应的共读记录已删除。");
    } catch (error) { say("删除失败：" + error.message); }
    finally { busy = false; updateMode(); }
  }

  async function importBook() {
    const file = importInput.files?.[0];
    if (!file) return;
    if (file.size > 8 * 1024 * 1024) {
      say("书籍文件需小于 8 MB");
      return;
    }
    importButton.disabled = true;
    try {
      say("正在导入书籍…");
      const data = await file.arrayBuffer();
      const result = await request(api + "/app/reading/books?name=" +
        encodeURIComponent(file.name), {
        method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: data
      });
      const items = await request(api + "/app/reading/books");
      fillBooks(items.books);
      await openBook(result.book.id);
      say("书籍已导入，只保存在小家的本地数据库。");
    } catch (error) { say("导入失败：" + error.message); }
    finally { importButton.disabled = false; importInput.value = ""; }
  }

  async function talk(event) {
    event.preventDefault();
    const text = message.value.trim();
    if (!text || !book?.active || busy) return;
    busy = true;
    send.disabled = true;
    const current = book;
    try {
      await saveProgress(pagePosition());
      const route = getRoute();
      await request(api + "/app/reading/books/" + current.id + "/talk", {
        method: "POST", headers: JSON_HEADERS,
        body: JSON.stringify({
          text, position: pagePosition(), agent_id: route.agentId, provider_id: route.providerId
        })
      });
      message.value = "";
      await refreshDiscussion();
      say("Lucien 正在读你的想法…");
    } catch (error) { say("消息发送失败：" + error.message); }
    finally { busy = false; send.disabled = false; }
  }

  function setup() {
    if (initialized) return;
    initialized = true;
    shelf.addEventListener("change", () => openBook(shelf.value).catch(error => say(error.message)));
    importInput.addEventListener("change", importBook);
    importButton.addEventListener("click", () => importInput.click());
    deleteButton.addEventListener("click", removeBook);
    toggle.addEventListener("click", toggleReading);
    previous.addEventListener("click", () => movePage(-1));
    next.addEventListener("click", () => movePage(1));
    form.addEventListener("submit", talk);
    page.addEventListener("scroll", () => {
      if (reachedPageEnd()) scheduleComment();
    }, { passive: true });
    document.querySelector("#readingReturn").addEventListener("click", () => { location.hash = "#/home"; });
    document.addEventListener("visibilitychange", () => {
      if (!entered) return;
      if (document.hidden) clearConnection();
      else {
        if (book?.active) connect();
        scheduleComment();
      }
    });
    showPage();
  }

  return {
    async enter() {
      setup();
      if (entered) return;
      entered = true;
      say("正在打开书架…");
      try { await loadShelf(); }
      catch (error) { say("书架暂时无法打开：" + error.message); }
    },
    leave() {
      if (!entered) return;
      entered = false;
      ++generation;
      clearConnection();
    }
  };
}
