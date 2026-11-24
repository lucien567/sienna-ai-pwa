// Summary management uses the same dialog, buttons and list rows as Home settings.
export function createSummaryUi({ api, entryButton, dialog, getConversationId, getReadingConversationId }) {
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
    compress.disabled = busy;
    regenerate.disabled = busy || !current?.updated_at;
    save.disabled = busy || !current?.updated_at;
    extraSave.disabled = busy || !activeId;
    acceptPreview.disabled = busy;
    back.disabled = busy;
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
    dialog.scrollTop = 0;
  }
  function display(data) {
    current = data;
    const hasSummary = Boolean(data.updated_at && data.text);
    text.value = data.text || "";
    text.disabled = !hasSummary;
    save.disabled = !hasSummary;
    regenerate.disabled = !hasSummary;
    extra.value = data.additional_prompt || "";
    extra.disabled = false;
    extraSave.disabled = false;
    const label = data.scope === "reading" ? "本书共读" : "普通聊天";
    const updated = hasSummary ? new Date(data.updated_at).toLocaleString("zh-CN") : "";
    status.textContent = hasSummary
      ? label + " · 约 " + data.estimated_summary_tokens + " Token · " + updated
      : label + "还没有生成摘要。最近聊天原文会照常保留。";
    if (data.manually_edited) status.textContent += " · 已参考人工修订";
    source.textContent = data.covered_through_message_id
      ? "已整理至原始消息 #" + data.covered_through_message_id
        + "（原始聊天仍保留，可以回去查看）"
      : "";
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
      status.textContent = "读取失败：" + error.message;
    }
  }
  function showDetail(item) {
    if (pending) return;
    activeId = item.id;
    current = null;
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
      row.append(name, meta, arrow);
      row.addEventListener("click", () => showDetail(item));
      container.append(row);
    }
  }
  async function openFromMemory() {
    if (!dialog.open) dialog.showModal();
    showList();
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
  back.addEventListener("click", () => { if (!pending) showList(); });
  el("summaryClose").addEventListener("click", () => window.homeCaramelCloseDialog ? window.homeCaramelCloseDialog(dialog) : dialog.close());
  dialog.addEventListener("close", () => {
    activeId = "";
    clearPreview();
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
      base_rules: el("summaryBaseRules").value.trim(),
    };
    if (next.trigger_tokens <= next.recent_tokens + next.target_tokens) {
      globalNotice.textContent = "触发阈值要大于最近原文与摘要目标长度之和。";
      return;
    }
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
        if (!data.changed) status.textContent = "没有足够的新旧消息需要压缩，或本次压缩未成功。";
      }
    } catch (error) {
      if (id === activeId) status.textContent = "压缩未完成：" + error.message;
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
      previewPanel.scrollIntoView({ block: "nearest" });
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
        status.textContent += " · 已确认替换";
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
        status.textContent += " · 修订已保存";
      }
    } catch (error) {
      if (id === activeId) status.textContent = "保存失败：" + error.message;
    } finally { setBusy(false); }
  });
}
