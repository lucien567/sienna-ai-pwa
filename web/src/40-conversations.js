let drawerSettleTimer;

function resetConversationDrawerPosition(preserveReady = false) {
  clearTimeout(drawerSettleTimer);
  conversationDialog.classList.remove("drawer-dragging", "drawer-settling");
  if (!preserveReady) conversationDialog.classList.remove("drawer-ready");
  conversationDialog.style.removeProperty("--drawer-x");
  conversationDialog.style.removeProperty("--drawer-backdrop");
}

function showConversationDrawer() {
  if (conversationDialog.open) return;
  resetConversationDrawerPosition();
  conversationDialog.showModal();
  conversationsButton.setAttribute("aria-expanded", "true");
  conversationsButton.setAttribute("aria-label", "关闭会话列表");
}

function settleConversationDrawer(keepOpen) {
  if (!conversationDialog.open) return;
  clearTimeout(drawerSettleTimer);
  conversationDialog.classList.remove("drawer-dragging");
  conversationDialog.classList.add("drawer-settling");
  if (!conversationDialog.style.getPropertyValue("--drawer-x")) {
    conversationDialog.style.setProperty("--drawer-x", "0px");
    conversationDialog.style.setProperty("--drawer-backdrop", ".24");
    void conversationDialog.offsetWidth;
  }
  conversationDialog.style.setProperty("--drawer-x", keepOpen ? "0px" : `${-conversationDialog.offsetWidth}px`);
  conversationDialog.style.setProperty("--drawer-backdrop", keepOpen ? ".24" : "0");
  drawerSettleTimer = setTimeout(() => {
    if (!keepOpen && conversationDialog.open) conversationDialog.close();
    else {
      conversationDialog.classList.add("drawer-ready");
      resetConversationDrawerPosition(true);
    }
  }, 210);
}

function closeConversationDrawer(animate = true) {
  if (!conversationDialog.open) return;
  if (animate) settleConversationDrawer(false);
  else conversationDialog.close();
}

async function openConversations() {
  conversationList.textContent = "加载中…";
  showConversationDrawer();
  try {
    const response = await fetch(`${API}/app/conversations`, { headers: auth() });
    if (!response.ok) throw new Error(String(response.status));
    const items = (await response.json()).conversations;
    conversationList.replaceChildren(...items.map(item => {
      const row = document.createElement("div");
      row.className = "conversation-row";
      const button = document.createElement("button");
      const title = document.createElement("span");
      const meta = document.createElement("span");
      button.type = "button";
      button.className = "conversation-item";
      button.setAttribute("aria-current", String(item.id === conversationId));
      title.className = "conversation-title";
      title.textContent = item.title || item.id;
      meta.className = "conversation-meta";
      const time = item.last_message_at ? new Date(item.last_message_at).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" }) : "暂无消息";
      meta.textContent = `${ROUTES.find(([id]) => id === item.provider_id)?.[1] || item.provider_id} · ${time}`;
      button.append(title, meta);
      button.addEventListener("click", () => {
        setRoute(item.agent_id, item.provider_id, true);
        closeConversationDrawer(false);
        switchConversation(item.id);
      });
      const actions = document.createElement("details");
      actions.className = "conversation-actions";
      const summary = document.createElement("summary");
      summary.textContent = "⋯";
      summary.setAttribute("aria-label", `${item.title}的操作`);
      const menu = document.createElement("nav");
      for (const [label, method] of [["重命名", "PATCH"], ["删除对话", "DELETE"]]) {
        const action = document.createElement("button");
        action.type = "button";
        action.textContent = label;
        action.disabled = method === "DELETE" && item.id === "main";
        action.addEventListener("click", () => manageConversation(item, method));
        menu.append(action);
      }
      actions.append(summary, menu);
      row.append(button, actions);
      return row;
    }));
    if (!items.length) conversationList.textContent = "还没有历史会话。";
  } catch {
    conversationList.textContent = "会话列表加载失败。";
  }
}

async function manageConversation(item, method) {
  const title = method === "PATCH" ? prompt("会话名称", item.title) : null;
  if (method === "PATCH" && title === null) return;
  if (method === "DELETE" && !confirm(`删除“${item.title}”？聊天记录将被删除。`)) return;
  try {
    const response = await fetch(`${API}/app/conversations/${encodeURIComponent(item.id)}`, {
      method,
      headers: { ...auth(), "Content-Type": "application/json" },
      ...(method === "PATCH" ? { body: JSON.stringify({ title }) } : {}),
    });
    if (!response.ok) {
      const result = await response.json();
      throw new Error((result.error || result.detail) === "conversation is busy" ? "正在回复，请等回复结束后再删除。" : "操作失败，请检查名称或刷新后重试。");
    }
    if (method === "DELETE" && conversationId === item.id) await leaveDeletedConversation();
    await openConversations();
  } catch (error) { alert(error.message); }
}

async function leaveDeletedConversation() {
  if (leavingDeleted) return;
  leavingDeleted = true;
  try {
    stream?.close();
    setRoute("codex", "codex", false);
    // Drop the deleted ID immediately, even if fetching the list fails.
    conversationId = `chat-${crypto.randomUUID()}`;
    localStorage.setItem(CONVERSATION_KEY, conversationId);
    messages.replaceChildren(empty);
    const response = await fetch(`${API}/app/conversations`).catch(() => null);
    const items = response?.ok ? (await response.json()).conversations : [];
    await switchConversation(items[0]?.id || conversationId);
  } finally { leavingDeleted = false; }
}

setRoute();

