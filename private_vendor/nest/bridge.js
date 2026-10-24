/* Private NEST experiment bridge. Copyright (c) 2026 Sienna × Lucien Home contributors.
 * Independent bridge logic; upstream NEST copyright remains in LICENSE.
 * Preview defaults to read-only; live-chat.js can sync reading position after explicit opt-in.
 * Annotation edits, deletions and imports stay blocked.
 */
(() => {
  "use strict";
  const API = "/relay/app/reading/books";
  const LIMIT = 20;
  const offsetsByBook = new Map();

  async function json(url) {
    const response = await fetch(url, { credentials: "same-origin", cache: "no-store" });
    if (!response.ok) throw new Error(response.status === 401 ? "请先在小家登录" : "读取书籍失败：" + response.status);
    return response.json();
  }

  function chaptersAndOffsets(content) {
    const paragraphs = String(content || "").split("\n");
    const starts = [];
    let offset = 0;
    for (const paragraph of paragraphs) {
      starts.push(offset);
      offset += Array.from(paragraph).length + 1;
    }
    return { paragraphs, starts };
  }

  function findParagraph(starts, offset) {
    let lo = 0, hi = starts.length - 1;
    while (lo < hi) {
      const mid = Math.ceil((lo + hi) / 2);
      if (starts[mid] <= offset) lo = mid;
      else hi = mid - 1;
    }
    return lo;
  }

  function toNestAnnotation(annotation, starts, paragraphs) {
    const begin = Number(annotation.start_offset);
    const end = Number(annotation.end_offset);
    const i = findParagraph(starts, begin);
    const localStart = begin - starts[i];
    const localEnd = end - starts[i];
    const paragraph = paragraphs[i] || "";
    // NEST draws one contiguous range per paragraph. Cross-paragraph marks
    // remain available in the original Home reader, not silently remapped.
    if (localStart < 0 || localEnd > Array.from(paragraph).length || localEnd <= localStart) return null;
    const start = Array.from(paragraph).slice(0, localStart).join("").length;
    const stop = Array.from(paragraph).slice(0, localEnd).join("").length;
    return {
      id: annotation.id, author: "me", chapter: 1, page: 1, paraIdx: i,
      rangeStart: start, rangeEnd: stop, color: "yellow",
      text: annotation.quote, note: annotation.note || "",
      date: String(annotation.created_at || "").slice(0, 10), comments: []
    };
  }

  async function getNestBook(meta, rank) {
    const id = encodeURIComponent(meta.id);
    const [bookResponse, annotationResponse] = await Promise.all([
      json(API + "/" + id),
      json(API + "/" + id + "/annotations")
    ]);
    const book = bookResponse.book;
    const { paragraphs, starts } = chaptersAndOffsets(book.content);
    offsetsByBook.set(book.id, starts);
    const position = Math.max(0, Math.min(Number(book.position) || 0, Array.from(book.content).length));
    const paragraphIndex = findParagraph(starts, position);
    // Reader positions use their own stable paragraph anchor, not old page numbers.
    const anchorKey = "nest_bookshelf_demo_reader_anchor_" + book.id;
    try {
      if (!localStorage.getItem(anchorKey)) {
        const prefix = Array.from(paragraphs[paragraphIndex] || "").slice(0, Math.max(0, position - starts[paragraphIndex])).join("");
        localStorage.setItem(anchorKey, JSON.stringify({ paraIdx: paragraphIndex, offset: prefix.length }));
      }
    } catch {
      // Browser storage may be disabled; the preview can still read the book.
    }
    const annotations = (annotationResponse.annotations || [])
      .map(a => toNestAnnotation(a, starts, paragraphs)).filter(Boolean);
    const toc = (book.toc || []).map(item => {
      const paraIdx = findParagraph(starts, Math.max(0, Number(item.position) || 0));
      return { title: item.title, paraIdx, page: 1 };
    });
    return {
      id: book.id, title: book.title, author: book.author || "",
      description: "由 Sienna × Lucien Home 私人书库读取（实验预览）",
      cover: ["slate", "sage", "rust", "rose", "ink", "cream"][rank % 6],
      status: position >= Array.from(book.content).length ? "finished" : "reading",
      progress: position / Math.max(1, Array.from(book.content).length),
      currentPage: 1, totalPages: 1,
      addedAt: String(book.updated_at || "").slice(0, 10),
      lastReadAt: String(book.updated_at || "").slice(0, 10),
      _lastReadMs: Date.parse(book.updated_at) || 0,
      toc, annotations, text: [{ chapter: 1, page: 1, paragraphs }],
      _homePosition: position, _homeLength: Array.from(book.content).length,
      _homeActive: Boolean(book.active),
      _homeConversation: book.conversation_id
    };
  }


  function anchorToPosition(book, anchor) {
    const starts = offsetsByBook.get(book?.id);
    const i = Math.floor(Number(anchor?.paraIdx));
    if (!starts || !Number.isInteger(i) || i < 0 || i >= starts.length) {
      return Number(book?._homePosition) || 0;
    }
    const paragraph = String(book.text?.[0]?.paragraphs?.[i] || "");
    const units = Math.max(0, Math.min(paragraph.length, Number(anchor?.offset) || 0));
    return starts[i] + Array.from(paragraph.slice(0, units)).length;
  }

  function errorScreen(message) {
    const root = document.getElementById("root");
    root.replaceChildren();
    const section = document.createElement("section");
    section.style.cssText = "padding:48px 24px;max-width:500px;margin:auto;font:15px/1.8 system-ui;color:#3c4148";
    const heading = document.createElement("h2");
    heading.textContent = "NEST 私人体验页暂不可用";
    const p = document.createElement("p");
    p.textContent = message;
    const a = document.createElement("a");
    a.href = "/#/reading";
    a.textContent = "返回小家原共读室";
    section.append(heading, p, a);
    root.append(section);
  }

  function showPreviewNotice(total, shown) {
    const bar = document.createElement("div");
    bar.setAttribute("role", "status");
    bar.id = "nest-private-preview-notice";
    bar.style.cssText = [
      "position:fixed", "z-index:200", "left:50%", "transform:translateX(-50%)",
      "top:calc(4px + env(safe-area-inset-top,0px))",
      "width:max-content", "max-width:calc(100vw - 28px)", "padding:7px 12px",
      "border-radius:14px", "background:rgba(32,34,38,.90)", "color:#fff",
      "font:11px/1.5 system-ui", "text-align:center",
      "box-shadow:0 3px 18px #1112"
    ].join(";");
    const truncated = total > shown ? " · 暂显示前 " + shown + " 本" : "";
    bar.textContent = "NEST 私人实验 · 真实书籍预览" + truncated + " · 修改批注/书籍已禁用；仅开启 Lucien 后同步进度";
    document.body.append(bar);
    const credit = document.createElement("a");
    credit.href = "https://github.com/nonchaiovo/nest-bookshelf-ui";
    credit.target = "_blank";
    credit.rel = "noopener noreferrer";
    credit.textContent = "NEST UI © nonchaiovo";
    credit.style.cssText = "position:fixed;z-index:202;right:8px;bottom:calc(5px + env(safe-area-inset-bottom,0px));font:10px/1.4 system-ui;color:var(--text2,#777);opacity:.7;text-decoration:none;pointer-events:auto";
    document.body.append(credit);
    const close = document.createElement("button");
    close.textContent = "×";
    close.setAttribute("aria-label", "关闭实验说明");
    close.style.cssText = "margin-left:9px;border:0;background:transparent;color:#fff;font-size:16px";
    close.onclick = () => bar.remove();
    bar.append(close);
  }

  window.NEST_PRIVATE_BRIDGE = {
    // Upstream NEST's demo persist method is disabled for the real-book snapshot.
    persist() { return true; },
    blocked(action) {
      window.alert("NEST 私人预览暂不保存" + action + "；请在小家的原共读室操作。");
      return false;
    },
    async start({ BOOKS, SHELF_AUTHORS, SHELF_PROFILES, ReactDOM, React, ShelfRoot }) {
      try {
        const response = await json(API);
        const selected = (response.books || []).slice(0, LIMIT);
        const mapped = [];
        for (let i = 0; i < selected.length; i += 4) {
          const batch = await Promise.all(selected.slice(i, i + 4)
            .map((book, n) => getNestBook(book, i + n)));
          mapped.push(...batch);
        }
        BOOKS.splice(0, BOOKS.length, ...mapped);
        SHELF_PROFILES.me.name = "Sienna";
        SHELF_PROFILES.ai.name = "Lucien";
        SHELF_AUTHORS.me.name = "Sienna";
        SHELF_AUTHORS.ai.name = "Lucien";
        ReactDOM.createRoot(document.getElementById("root"))
          .render(React.createElement(ShelfRoot, null));
        showPreviewNotice((response.books || []).length, mapped.length);
        window.NEST_PRIVATE_CHAT?.init();
      } catch (error) {
        errorScreen(error instanceof Error ? error.message : String(error));
      }
    },
    // Exposed for isolated tests; no private content leaves same-origin endpoints.
    mapping: { chaptersAndOffsets, findParagraph, toNestAnnotation, anchorToPosition }
  };
})();
