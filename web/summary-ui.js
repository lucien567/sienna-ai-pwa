// One summary editor for ordinary chats and per-book co-reading conversations.
export function createSummaryUi({ api, entryButton, dialog, getConversationId, getReadingConversationId }) {
  const el = id => dialog.querySelector("#" + id);
  const status = el("summaryStatus");
  const source = el("summarySource");
  const text = el("summaryText");
  const save = el("summarySave");
  const compress = el("summaryCompress");
  const select = el("summaryConversationSelect");
  const extra = el("summaryAdditionalPrompt");
  const extraSave = el("summaryAdditionalSave");
  const globalForm = el("summaryGlobalForm");
  const globalNotice = el("summaryGlobalNotice");
  let activeId = "";
  let current = null;
  let settings = null;
  let defaultRules = "";
  let pending = false;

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
  function display(data) {
    current = data;
    const hasSummary = Boolean(data.updated_at && data.text);
    text.value = data.text || "";
    text.disabled = !hasSummary;
    save.disabled = !hasSummary;
    extra.value = data.additional_prompt || "";
    extra.disabled = false;
    extraSave.disabled = false;
    const label = data.scope === "reading" ? "本书共读" : "普通聊天";
    const updated = hasSummary ? new Date(data.updated_at).toLocaleString("zh-CN") : "";
    status.textContent = hasSummary
      ? label + " · 约 " + data.estimated_summary_tokens + " Token · " + updated
      : label + "还没有生成摘要。近期原文会照常保留。";
    if (data.manually_edited) status.textContent += " · 已参考人工修订";
    source.textContent = data.covered_through_message_id
      ? "已整理至原始消息 #" + data.covered_through_message_id
        + "（历史聊天仍保留，可以回去查看原文）"
      : "";
  }
  async function refresh(id = activeId) {
    status.textContent = "正在读取摘要…";
    try {
      const data = await request("/app/conversations/" + encodeURIComponent(id) + "/summary");
      if (id === activeId) display(data);
    } catch (error) {
      if (id !== activeId) return;
      current = null;
      text.value = "";
      text.disabled = true;
      save.disabled = true;
      extra.value = "";
      extra.disabled = true;
      extraSave.disabled = true;
      source.textContent = "";
      status.textContent = "读取失败：" + error.message;
    }
  }
  async function openFromMemory() {
    if (!dialog.open) dialog.showModal();
    select.disabled = true;
    select.replaceChildren();
    status.textContent = "正在读取会话列表…";
    const [settingResult, chatResult, bookResult] = await Promise.allSettled([
      loadGlobal(),
      request("/app/conversations"),
      request("/app/reading/books"),
    ]);
    if (settingResult.status === "rejected") {
      globalNotice.textContent = "全家设置读取失败：" + settingResult.reason.message;
    } else globalNotice.textContent = "";
    const chats = chatResult.status === "fulfilled" ? chatResult.value.conversations || [] : [];
    const books = bookResult.status === "fulfilled" ? bookResult.value.books || [] : [];
    const choices = [
      ...chats.map(item => ({id: item.id, title: item.title || item.id})),
      ...books.map(book => ({id: book.conversation_id, title: "共读 · " + (book.title || "未命名书籍")})),
    ].filter(item => typeof item.id === "string" && item.id);
    if (!choices.length) {
      status.textContent = "没有可查看的会话，或者会话列表暂时无法读取。";
      return;
    }
    select.replaceChildren(...choices.map(item => {
      const option = document.createElement("option");
      option.value = item.id;
      option.textContent = item.title;
      return option;
    }));
    select.disabled = false;
    const preferred = getReadingConversationId() || getConversationId();
    activeId = choices.some(item => item.id === preferred) ? preferred : choices[0].id;
    select.value = activeId;
    await refresh(activeId);
  }

  entryButton.addEventListener("click", () => { openFromMemory().catch(error => {
    status.textContent = "打开摘要失败：" + error.message;
  }); });
  select.addEventListener("change", () => {
    activeId = select.value;
    refresh(activeId);
  });
  el("summaryClose").addEventListener("click", () => dialog.close());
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
      globalNotice.textContent = "已保存。后续压缩使用新设置，已有摘要不会立即重写。";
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
        status.textContent = "已保存本会话额外要求，只对这个会话生效。";
      }
    } catch (error) {
      if (id === activeId) status.textContent = "保存失败：" + error.message;
    } finally { extraSave.disabled = false; }
  });

  compress.addEventListener("click", async () => {
    if (!activeId || pending) return;
    const id = activeId;
    pending = true;
    compress.disabled = true;
    save.disabled = true;
    status.textContent = "正在压缩较早的聊天…";
    try {
      const data = await request("/app/conversations/" + encodeURIComponent(id) + "/summary/compress", {method: "POST"});
      if (id === activeId) {
        display(data);
        if (!data.changed) status.textContent = "还没有足够的较早原文需要压缩，或本次压缩未成功。";
      }
    } catch (error) {
      if (id === activeId) status.textContent = "压缩未完成：" + error.message;
    } finally {
      pending = false;
      compress.disabled = false;
      save.disabled = !current?.updated_at || !current?.text;
    }
  });

  el("summaryEditForm").addEventListener("submit", async event => {
    event.preventDefault();
    if (!current?.updated_at || pending) return;
    const id = activeId;
    save.disabled = true;
    try {
      const updated = await jsonPut(
        "/app/conversations/" + encodeURIComponent(id) + "/summary",
        {updated_at: current.updated_at, text: text.value},
      );
      if (id === activeId) {
        display(updated);
        status.textContent += " · 修订已保存";
      }
    } catch (error) {
      if (id === activeId) status.textContent = "保存失败：" + error.message;
    } finally {
      save.disabled = !current?.updated_at || !current?.text;
    }
  });
}
