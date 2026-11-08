// A lightweight conversation-scoped summary viewer/editor. It does not manage memories.
export function createSummaryUi({ api, button, readingButton, dialog, getConversationId, getReadingConversationId }) {
  const status = dialog.querySelector("#summaryStatus");
  const items = dialog.querySelector("#summaryItems");
  const bridge = dialog.querySelector("#summaryBridge");
  const compress = dialog.querySelector("#summaryCompress");
  const save = dialog.querySelector("#summarySave");
  const close = dialog.querySelector("#summaryClose");
  let current = null;
  let activeConversationId = "";

  async function request(url, options) {
    const response = await fetch(url, options);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || payload.detail || "请求失败");
    return payload;
  }

  function show(summary) {
    current = summary;
    items.replaceChildren();
    const hasSummary = Boolean(summary.updated_at && summary.items.length);
    save.disabled = !hasSummary;
    const label = summary.scope === "reading" ? "本书共读会话" : "当前聊天窗口";
    status.textContent = hasSummary
      ? `${label} · 估算摘要 ${summary.estimated_summary_tokens} Token · 最近更新 ${new Date(summary.updated_at).toLocaleString("zh-CN")}`
      : `${label}还没有生成摘要。较短的聊天会保留原文，无需压缩。`;
    if (summary.manually_edited) status.textContent += " · 参考人工修订";
    for (const [index, item] of summary.items.entries()) {
      const labelNode = document.createElement("label");
      labelNode.className = "summary-item";
      const title = document.createElement("span");
      title.textContent = `${index + 1}. ${({active:"当前话题",open:"待继续",decision:"已确定",correction:"更正"})[item.kind] || item.kind} · 来源消息 ${(item.source_message_ids || []).join(", ")}`;
      const field = document.createElement("textarea");
      field.rows = 3;
      field.maxLength = 2000;
      field.value = item.text;
      field.dataset.summaryItem = String(index);
      labelNode.append(title, field);
      items.append(labelNode);
    }
    bridge.value = summary.bridge || "";
    bridge.disabled = !hasSummary;
  }

  async function refresh() {
    status.textContent = "正在加载当前会话摘要…";
    try {
      const id = encodeURIComponent(activeConversationId);
      show(await request(`${api}/app/conversations/${id}/summary`));
    } catch (error) {
      current = null;
      items.replaceChildren();
      save.disabled = true;
      bridge.disabled = true;
      status.textContent = error.message.includes("会话不存在")
        ? "先在这个窗口发送消息，再来查看摘要。" : `读取失败：${error.message}`;
    }
  }

  async function openFor(id) {
    if (!id) return;
    activeConversationId = id;
    if (!dialog.open) dialog.showModal();
    await refresh();
  }
  button.addEventListener("click", () => openFor(getConversationId()));
  readingButton.addEventListener("click", () => openFor(getReadingConversationId()));
  close.addEventListener("click", () => dialog.close());
  compress.addEventListener("click", async () => {
    const id = activeConversationId;
    compress.disabled = true;
    save.disabled = true;
    status.textContent = "正在整理较早的聊天记录，当前页面请勿切换会话…";
    try {
      const result = await request(`${api}/app/conversations/${encodeURIComponent(id)}/summary/compress`, { method: "POST" });
      if (activeConversationId !== id) return;
      show(result);
      if (!result.changed) status.textContent = "目前没有足够的较早消息需要压缩，或压缩没有成功。原有摘要未被覆盖。";
    } catch (error) {
      status.textContent = `压缩未完成：${error.message}`;
    } finally {
      compress.disabled = false;
      if (current) save.disabled = !current.updated_at || !current.items.length;
    }
  });
  dialog.querySelector("#summaryEditForm").addEventListener("submit", async event => {
    event.preventDefault();
    if (!current?.updated_at) return;
    const id = activeConversationId;
    save.disabled = true;
    try {
      const updated = await request(`${api}/app/conversations/${encodeURIComponent(id)}/summary`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          updated_at: current.updated_at,
          items: [...items.querySelectorAll("[data-summary-item]")].map(field => field.value.trim()),
          bridge: bridge.value,
        }),
      });
      if (activeConversationId === id) show(updated);
      status.textContent += " · 修改已保存";
    } catch (error) {
      status.textContent = `保存失败：${error.message}`;
    } finally {
      save.disabled = false;
    }
  });
}
