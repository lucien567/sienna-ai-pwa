// Conversation summary settings and presentation.
import { renderMarkdown } from "./markdown.js?v=5";
export function createSummaryUi({ api, entryButton, dialog, getConversationId, getReadingConversationId, chatEntry, ring, notify = () => {} }) {
  const el = id => dialog.querySelector("#" + id);
  const listView = el("summaryListView");
  const detailView = el("summaryDetailView");
  const title = el("summaryTitle");
  const back = el("summaryBack");
  const listStatus = el("summaryListStatus");
  const status = el("summaryStatus");
  const source = el("summarySource");
  const text = el("summaryText");
  const save = el("summarySave");
  const compress = el("summaryCompress");
  const regenerate = el("summaryRegenerate");
  const previewPanel = el("summaryPreviewPanel");
  const previewText = el("summaryPreviewText");
  const acceptPreview = el("summaryAcceptPreview");
  const extra = el("summaryAdditionalPrompt");
  const extraSave = el("summaryAdditionalSave");
  const globalForm = el("summaryGlobalForm");
  const globalNotice = el("summaryGlobalNotice");
  let activeId = "";
  let current = null;
  let settings = null;
  let defaultRules = "";
  let pending = false;
  let preview = null;
  const editToggle = el("summaryEditToggle");
  const editor = el("summaryEditor");
  const readText = el("summaryReadText");
  const settingsToggle = el("summarySettingsToggle");
  const extraRules = el("summaryExtraRules");
  const chatTab = el("summaryChatTab");
  const readingTab = el("summaryReadingTab");
  let listScroll = 0;
  let directEntry = false;
  let progressId = "";
  let progressSequence = 0;
  let progressAvailable = false;
  let progressTimer = null;

  function paintProgress(data = null) {
    if (!ring) return;
    const known = Number.isFinite(data?.working_tokens) && Number.isFinite(data?.trigger_tokens) && data.trigger_tokens > 0;
    const ratio = known ? Math.max(0, data.working_tokens / data.trigger_tokens) : 0;
    ring.dataset.level = !known ? "unknown" : ratio >= 1 ? "full" : ratio >= .8 ? "near" : "normal";
    ring.querySelector(".summary-ring-value").setAttribute("stroke-dasharray", Math.min(100, ratio * 100) + " 100");
    const label = known
      ? "摘要进度：" + data.working_tokens + " / " + data.trigger_tokens + " Token" + (data.automatic_enabled ? "" : "（自动摘要已关闭）") + "；点击压缩"
      : "摘要进度未知；点击尝试压缩";
    ring.title = label;
    ring.setAttribute("aria-label", label);
  }
  function updateProgressControls() {
    if (chatEntry) chatEntry.disabled = !progressAvailable || pending;
    if (ring) {
      ring.disabled = !progressAvailable || pending;
      ring.setAttribute("aria-busy", String(pending));
    }
  }
  function refreshProgress(available = progressAvailable) {
    if (!ring) return;
    const id = available ? getConversationId() : "";
    if (id !== progressId) paintProgress();
    progressId = id;
    progressAvailable = Boolean(id);
    updateProgressControls();
    const sequence = ++progressSequence;
    clearTimeout(progressTimer);
    if (!id) return;
    progressTimer = setTimeout(async () => {
      try {
        const data = await request("/app/conversations/" + encodeURIComponent(id) + "/summary/progress", { cache: "no-store" });
        if (sequence === progressSequence && id === getConversationId()) paintProgress(data);
      } catch {
        if (sequence === progressSequence && id === getConversationId()) paintProgress();
      }
    }, 120);
  }


  function setTab(scope) {
    const reading = scope === "reading";
    chatTab.setAttribute("aria-selected", String(!reading));
    readingTab.setAttribute("aria-selected", String(reading));
    chatTab.tabIndex = reading ? -1 : 0;
    readingTab.tabIndex = reading ? 0 : -1;
    el("summaryChatPanel").classList.toggle("hidden", reading);
    el("summaryReadingPanel").classList.toggle("hidden", !reading);
  }
  function showGlobal(open) {
    el("summaryLibrary").classList.toggle("hidden", open);
    el("summaryGlobalSettings").classList.toggle("hidden", !open);
    settingsToggle.setAttribute("aria-expanded", String(open));
    dialog.scrollTop = 0;
  }
  function setEditing(editing) {
    editor.classList.toggle("hidden", !editing);
    readText.classList.toggle("hidden", editing);
    editToggle.classList.toggle("hidden", editing);
    editToggle.setAttribute("aria-expanded", String(editing));
  }
  const segmentList = el("summarySegmentList");
  const segmentControls = el("summarySegmentControls");
  const number = new Intl.NumberFormat("zh-CN");
  const dateTime = value => value ? new Date(value).toLocaleString("zh-CN") : "—";

  function renderRead(segments, fallback) {
    segmentList.replaceChildren();
    segmentControls.classList.toggle("hidden", !segments.length);
    segmentList.classList.toggle("summary-empty", !segments.length);
    if (!segments.length) segmentList.textContent = fallback;
    for (const segment of [...segments].reverse()) {
      const card = document.createElement("details");
      card.className = "summary-segment";
      const header = document.createElement("summary");
      const range = document.createElement("strong");
      range.textContent = "#" + segment.start_message_id + "–#" + segment.end_message_id;
      const meta = document.createElement("small");
      meta.textContent = "覆盖至 " + dateTime(segment.covered_at) + " · " + number.format(segment.estimated_tokens) + " Token";
      header.append(range, meta);
      const body = document.createElement("div");
      body.className = "summary-read-text";
      card.addEventListener("toggle", () => {
        if (card.open && !body.hasChildNodes()) renderMarkdown(body, segment.text);
      });
      card.append(header, body);
      segmentList.append(card);
    }
  }
  for (const [button, open] of [[el("summaryExpandAll"), true], [el("summaryCollapseAll"), false]]) {
    button.addEventListener("click", () => {
      for (const card of segmentList.querySelectorAll(":scope > details")) card.open = open;
    });
  }
  function resetDetail() {
    setEditing(false);
    text.value = "";
    text.disabled = true;
    save.disabled = true;
    editToggle.disabled = true;
    regenerate.disabled = true;
    compress.disabled = true;
    extra.value = "";
    extra.disabled = true;
    extraSave.disabled = true;
    source.textContent = "";
    el("summaryMeta").classList.add("hidden");
    extraRules.open = false;
    renderRead([], "正在读取摘要…");
  }

  async function request(path, options = {}) {
    const response = await fetch(api + path, options);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || payload.detail || "请求失败");
    return payload;
  }
  function jsonPut(path, value) {
    return request(path, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(value),
    });
  }
  function renderGlobal() {
    if (!settings) return;
    el("summaryEnabled").checked = settings.enabled;
    el("summaryTriggerTokens").value = settings.trigger_tokens;
    el("summaryRecentTokens").value = settings.recent_tokens;
    el("summaryTargetTokens").value = settings.target_tokens;
    el("summaryCapacityTokens").value = settings.capacity_tokens;
    el("summaryChunkTokens").value = settings.chunk_tokens;
    el("summarySafetyTokens").value = settings.output_safety_tokens;
    el("summaryBaseRules").value = settings.base_rules;
  }
  async function loadGlobal() {
    const data = await request("/app/settings/summary");
    settings = data.summary;
    defaultRules = data.default_rules;
    renderGlobal();
  }
  function setBusy(busy) {
    pending = busy;
    updateProgressControls();
    compress.disabled = busy;
    regenerate.disabled = busy || !current?.updated_at;
    save.disabled = busy || !current?.updated_at;
    extraSave.disabled = busy || !activeId;
    acceptPreview.disabled = busy;
    back.disabled = busy;
    editToggle.disabled = busy || !current?.updated_at || !current?.text;
    el("summaryEditCancel").disabled = busy;
  }
  function clearPreview() {
    preview = null;
    previewText.value = "";
    previewPanel.classList.add("hidden");
  }
  function showList() {
    activeId = "";
    current = null;
    clearPreview();
    title.textContent = "会话摘要";
    back.classList.add("hidden");
    listView.classList.remove("hidden");
    detailView.classList.add("hidden");
    settingsToggle.classList.remove("hidden");
    showGlobal(false);
    dialog.scrollTop = listScroll;
  }
  function display(data) {
    current = data;
    const hasSummary = Boolean(data.updated_at && data.text);
    text.value = data.text || "";
    setEditing(false);
    renderRead(data.segments || [], "还没有生成摘要。最近聊天原文会照常保留。");
    editToggle.disabled = !hasSummary;
    el("summaryMeta").classList.remove("hidden");
    const tokens = data.estimated_summary_tokens;
    const capacity = data.capacity_tokens;
    el("summaryTokenCount").textContent = number.format(tokens) + " / " + number.format(capacity) + " Token";
    el("summarySegmentCount").textContent = number.format(data.segments.length);
    const progress = el("summaryCapacity");
    progress.max = capacity;
    progress.value = Math.min(tokens, capacity);
    progress.setAttribute("aria-valuetext", el("summaryTokenCount").textContent);
    el("summaryUpdatedAt").textContent = dateTime(data.updated_at);
    el("summaryEditedNote").classList.toggle("hidden", !data.manually_edited);
    compress.disabled = false;
    text.disabled = !hasSummary;
    save.disabled = !hasSummary;
    regenerate.disabled = !hasSummary;
    extra.value = data.additional_prompt || "";
    extra.disabled = false;
    extraSave.disabled = false;
    status.textContent = data.automatic_summary_error
      ? (data.automatic_summary_recovered ? "历史自动摘要异常（当前已恢复）：" : "最近自动摘要：") + data.automatic_summary_error
      : "";
    source.textContent = data.covered_through_message_id
      ? "原始消息 #" + data.source_start_message_id + "–#" + data.covered_through_message_id
      : "暂无已覆盖的原始消息";
  }
  async function refresh(id = activeId) {
    status.textContent = "正在读取摘要…";
    clearPreview();
    try {
      const data = await request("/app/conversations/" + encodeURIComponent(id) + "/summary");
      if (id === activeId) display(data);
    } catch (error) {
      if (id !== activeId) return;
      current = null;
      text.value = "";
      text.disabled = true;
      save.disabled = true;
      regenerate.disabled = true;
      extra.value = "";
      extra.disabled = true;
      extraSave.disabled = true;
      source.textContent = "";
      editToggle.disabled = true;
      compress.disabled = false;
      renderRead([], "暂时无法读取摘要。");
      status.textContent = "读取失败：" + error.message;
    }
  }
  function showDetail(item) {
    if (pending) return;
    listScroll = dialog.scrollTop;
    activeId = item.id;
    current = null;
    resetDetail();
    settingsToggle.classList.add("hidden");
    title.textContent = item.title;
    el("summaryDetailScope").textContent = item.scope === "reading" ? "共读摘要" : "普通聊天摘要";
    back.classList.remove("hidden");
    listView.classList.add("hidden");
    detailView.classList.remove("hidden");
    dialog.scrollTop = 0;
    refresh(item.id);
  }
  function renderGroup(container, items, preferred) {
    container.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("p");
      empty.className = "muted summary-hint";
      empty.textContent = "暂无会话";
      container.append(empty);
      return;
    }
    for (const item of items) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "conversation-item summary-list-item";
      row.dataset.cp = "tiny";
      if (item.id === preferred) row.setAttribute("aria-current", "true");
      const name = document.createElement("span");
      name.className = "conversation-title";
      name.textContent = item.title;
      const meta = document.createElement("span");
      meta.className = "conversation-meta";
      meta.textContent = item.scope === "reading" ? "查看本书摘要与额外规则" : "查看会话摘要与额外规则";
      const arrow = document.createElement("span");
      arrow.className = "summary-list-chevron";
      arrow.setAttribute("aria-hidden", "true");
      arrow.textContent = "›";
      const icon = document.createElement("span");
      icon.className = "summary-list-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.innerHTML = item.scope === "reading"
        ? '<svg viewBox="0 0 24 24"><path d="M12 6c-3-2-6-2-9-1v14c3-1 6-1 9 1 3-2 6-2 9-1V5c-3-1-6-1-9 1v14"/></svg>'
        : '<svg viewBox="0 0 24 24"><path d="M20 11a7 7 0 0 1-7 7H6l-4 3 1.5-5A7 7 0 0 1 10 4h3a7 7 0 0 1 7 7Z"/></svg>';
      const info = document.createElement("span");
      info.className = "summary-list-info";
      info.append(name, meta);
      row.append(icon, info, arrow);
      row.addEventListener("click", () => showDetail(item));
      container.append(row);
    }
  }
  async function openFromMemory() {
    if (pending) return;
    directEntry = false;
    if (!dialog.open) dialog.showModal();
    listScroll = 0;
    showList();
    setTab("chat");
    listStatus.textContent = "正在读取会话列表…";
    const [settingResult, chatResult, bookResult] = await Promise.allSettled([
      loadGlobal(), request("/app/conversations"), request("/app/reading/books"),
    ]);
    globalNotice.textContent = settingResult.status === "rejected"
      ? "全家设置读取失败：" + settingResult.reason.message : "";
    const chats = chatResult.status === "fulfilled" ? chatResult.value.conversations || [] : [];
    const books = bookResult.status === "fulfilled" ? bookResult.value.books || [] : [];
    const chatItems = chats.filter(item => typeof item.id === "string" && item.id)
      .map(item => ({ id: item.id, title: item.title || item.id, scope: "chat" }));
    const readingItems = books.filter(book => typeof book.conversation_id === "string" && book.conversation_id)
      .map(book => ({ id: book.conversation_id, title: book.title || "未命名书籍", scope: "reading" }));
    const preferred = getReadingConversationId() || getConversationId();
    renderGroup(el("summaryChatList"), chatItems, preferred);
    renderGroup(el("summaryReadingList"), readingItems, preferred);
    listStatus.textContent = chatResult.status === "rejected" || bookResult.status === "rejected"
      ? "部分会话列表读取失败，可以关闭后重试。"
      : chatItems.length || readingItems.length ? "" : "目前没有可管理的会话。";
  }

  entryButton.addEventListener("click", () => {
    openFromMemory().catch(error => { listStatus.textContent = "打开摘要失败：" + error.message; });
  });
  chatEntry?.addEventListener("click", () => {
    if (!progressAvailable || pending) return;
    const id = getConversationId();
    if (!id) return;
    directEntry = true;
    if (!dialog.open) dialog.showModal();
    showGlobal(false);
    showDetail({ id, title: "当前会话摘要", scope: "chat" });
  });
  back.addEventListener("click", () => {
    if (pending) return;
    if (directEntry) openFromMemory().catch(error => { listStatus.textContent = error.message; });
    else showList();
  });
  ring?.addEventListener("click", async () => {
    if (pending || !progressAvailable) return;
    const id = getConversationId();
    if (!id) return;
    setBusy(true);
    try {
      const data = await request("/app/conversations/" + encodeURIComponent(id) + "/summary/compress", { method: "POST" });
      notify(data.changed ? "摘要已更新" : "没有足够的较早消息需要压缩。");
    } catch (error) {
      notify("压缩未完成：" + error.message, true);
    } finally {
      setBusy(false);
      refreshProgress();
    }
  });
  chatTab.addEventListener("click", () => setTab("chat"));
  readingTab.addEventListener("click", () => setTab("reading"));
  for (const tab of [chatTab, readingTab]) tab.addEventListener("keydown", event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === "Home" ? chatTab : event.key === "End" ? readingTab : tab === chatTab ? readingTab : chatTab;
    setTab(next === readingTab ? "reading" : "chat");
    next.focus();
  });
  settingsToggle.addEventListener("click", () => showGlobal(settingsToggle.getAttribute("aria-expanded") !== "true"));
  editToggle.addEventListener("click", () => {
    if (!current?.updated_at || !current?.text || pending) return;
    setEditing(true);
    text.focus({ preventScroll: true });
  });
  el("summaryEditCancel").addEventListener("click", () => {
    if (pending) return;
    text.value = current?.text || "";
    setEditing(false);
    editToggle.focus({ preventScroll: true });
  });
  el("summaryClose").addEventListener("click", () => window.homeCaramelCloseDialog ? window.homeCaramelCloseDialog(dialog) : dialog.close());
  dialog.addEventListener("close", () => {
    activeId = "";
    clearPreview();
    refreshProgress();
  });
  el("summaryRestoreRules").addEventListener("click", () => {
    el("summaryBaseRules").value = defaultRules;
    globalNotice.textContent = "已填回默认规则，点击「保存全家设置」后才会生效。";
  });
  globalForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (!settings) return;
    const next = {
      ...settings,
      enabled: el("summaryEnabled").checked,
      trigger_tokens: Number(el("summaryTriggerTokens").value),
      recent_tokens: Number(el("summaryRecentTokens").value),
      target_tokens: Number(el("summaryTargetTokens").value),
      capacity_tokens: Number(el("summaryCapacityTokens").value),
      chunk_tokens: Number(el("summaryChunkTokens").value),
      output_safety_tokens: Number(el("summarySafetyTokens").value),
      base_rules: el("summaryBaseRules").value.trim(),
    };
    el("summaryGlobalSave").disabled = true;
    globalNotice.textContent = "正在保存…";
    try {
      const data = await jsonPut("/app/settings/summary", next);
      settings = data.summary;
      renderGlobal();
      globalNotice.textContent = "已保存。后续压缩和重新生成使用新设置；现有摘要不会立即重写。";
    } catch (error) {
      globalNotice.textContent = "保存失败：" + error.message;
    } finally {
      el("summaryGlobalSave").disabled = false;
    }
  });
  extraSave.addEventListener("click", async () => {
    if (!activeId || pending) return;
    const id = activeId;
    extraSave.disabled = true;
    status.textContent = "正在保存本会话要求…";
    try {
      const result = await jsonPut(
        "/app/conversations/" + encodeURIComponent(id) + "/summary/preferences",
        { additional_prompt: extra.value },
      );
      if (id === activeId) {
        extra.value = result.additional_prompt;
        if (current) current.additional_prompt = result.additional_prompt;
        clearPreview();
        status.textContent = "已保存本会话额外要求，只对这个会话生效。";
      }
    } catch (error) {
      if (id === activeId) status.textContent = "保存失败：" + error.message;
    } finally { extraSave.disabled = false; }
  });
  compress.addEventListener("click", async () => {
    if (!activeId || pending) return;
    const id = activeId;
    setBusy(true);
    clearPreview();
    status.textContent = "正在压缩新积累的较早聊天…";
    try {
      const data = await request("/app/conversations/" + encodeURIComponent(id) + "/summary/compress", { method: "POST" });
      if (id === activeId) {
        display(data);
        status.textContent = data.changed ? "摘要已更新。" : "没有需要压缩的较早消息。";
      }
    } catch (error) {
      if (id === activeId) {
        status.textContent = "压缩未完成：" + error.message;
      }
    } finally { setBusy(false); }
  });
  regenerate.addEventListener("click", async () => {
    if (!current?.updated_at || pending) return;
    const id = activeId;
    setBusy(true);
    clearPreview();
    status.textContent = "正在从原始聊天重新生成预览，原摘要不会被修改…";
    try {
      const data = await request("/app/conversations/" + encodeURIComponent(id) + "/summary/regenerate-preview", { method: "POST" });
      if (id !== activeId) return;
      preview = data;
      previewText.value = data.text;
      previewPanel.classList.remove("hidden");
      status.textContent = "预览已生成，约 " + data.estimated_summary_tokens + " Token。请核对后确认替换。";
    } catch (error) {
      if (id === activeId) status.textContent = "重新生成失败：" + error.message;
    } finally { setBusy(false); }
  });
  el("summaryDiscardPreview").addEventListener("click", () => {
    if (pending) return;
    clearPreview();
    status.textContent = "已放弃预览，旧摘要保持不变。";
  });
  acceptPreview.addEventListener("click", async () => {
    if (!preview || !activeId || pending) return;
    const id = activeId;
    setBusy(true);
    try {
      const updated = await jsonPut(
        "/app/conversations/" + encodeURIComponent(id) + "/summary",
        { updated_at: preview.updated_at, text: previewText.value },
      );
      if (id === activeId) {
        clearPreview();
        display(updated);
        status.textContent = "已确认替换";
      }
    } catch (error) {
      if (id === activeId) status.textContent = "替换失败，旧摘要未改动：" + error.message;
    } finally { setBusy(false); }
  });
  el("summaryEditForm").addEventListener("submit", async event => {
    event.preventDefault();
    if (!current?.updated_at || pending) return;
    const id = activeId;
    setBusy(true);
    try {
      const updated = await jsonPut(
        "/app/conversations/" + encodeURIComponent(id) + "/summary",
        { updated_at: current.updated_at, text: text.value },
      );
      if (id === activeId) {
        clearPreview();
        display(updated);
        status.textContent = "修订已保存";
      }
    } catch (error) {
      if (id === activeId) status.textContent = "保存失败：" + error.message;
    } finally { setBusy(false); }
  });
  return { refreshProgress };

}
