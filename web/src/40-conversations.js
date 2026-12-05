const DRAWER_BACKDROP_OPACITY = .1;
let drawerSettleTimer;
let conversationListSignature = null;
let conversationRefreshId = 0;
let conversationItems = null;
const activeConversationList = document.querySelector("#activeConversationList");
const archivedConversationList = document.querySelector("#archivedConversationList");
const archivedConversationCount = document.querySelector("#archivedConversationCount");

function updateCabinTargetButton(isTarget, available = conversationBound) {
  cabinTargetButton.dataset.active = String(Boolean(isTarget));
  cabinTargetButton.setAttribute("aria-pressed", String(Boolean(isTarget)));
  cabinTargetButton.setAttribute("aria-label", isTarget
    ? "当前是小屋收件窗口"
    : "将当前对话设为小屋收件窗口");
  cabinTargetButton.title = isTarget ? "当前是小屋收件窗口" : "设为小屋收件窗口";
  cabinTargetButton.disabled = !available;
}

async function selectCurrentConversationForCabin() {
  if (!conversationBound || cabinTargetButton.dataset.active === "true") return;
  cabinTargetButton.disabled = true;
  try {
    const response = await fetch(`${API}/app/xinchao/cabin-target`, {
      method: "PUT",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: conversationId }),
    });
    const result = await response.json().catch(() => null);
    if (!response.ok) throw new Error(result?.error || "小屋收件窗口切换失败");
    updateCabinTargetButton(true, true);
    showMemoryToast("以后的小屋来信会送到这里", false, 2600);
  } catch (error) {
    cabinTargetButton.disabled = false;
    showMemoryToast(error.message, true, 2600);
  }
}

cabinTargetButton.addEventListener("click", selectCurrentConversationForCabin);

function drawerButton(dialog) {
  return dialog === conversationDialog ? conversationsButton : chatSettingsButton;
}

function drawerClosedX(dialog) {
  return (dialog.dataset.drawerSide === "left" ? -1 : 1) * dialog.offsetWidth;
}

function resetDrawerPosition(dialog, preserveReady = false) {
  clearTimeout(drawerSettleTimer);
  dialog.classList.remove("drawer-dragging", "drawer-settling");
  if (!preserveReady) dialog.classList.remove("drawer-ready");
  dialog.style.removeProperty("--drawer-x");
  dialog.style.removeProperty("--drawer-backdrop");
}

function syncDrawerButton(dialog, open) {
  const button = drawerButton(dialog);
  button.setAttribute("aria-expanded", String(open));
  button.setAttribute("aria-label", open
    ? `关闭${dialog === conversationDialog ? "会话列表" : "设置分类"}`
    : `打开${dialog === conversationDialog ? "会话列表" : "设置分类"}`);
}

function showDrawer(dialog) {
  for (const other of [conversationDialog, settingsDrawer]) {
    if (other !== dialog && other.open) other.close();
  }
  if (dialog.open) return;
  resetDrawerPosition(dialog);
  dialog.showModal();
  syncDrawerButton(dialog, true);
}

function settleDrawer(dialog, keepOpen) {
  if (!dialog.open) return;
  clearTimeout(drawerSettleTimer);
  dialog.classList.remove("drawer-dragging");
  dialog.classList.add("drawer-settling");
  if (!dialog.style.getPropertyValue("--drawer-x")) {
    dialog.style.setProperty("--drawer-x", "0px");
    dialog.style.setProperty("--drawer-backdrop", String(DRAWER_BACKDROP_OPACITY));
    void dialog.offsetWidth;
  }
  dialog.style.setProperty("--drawer-x", keepOpen ? "0px" : `${drawerClosedX(dialog)}px`);
  dialog.style.setProperty("--drawer-backdrop", keepOpen ? String(DRAWER_BACKDROP_OPACITY) : "0");
  const duration = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 210;
  drawerSettleTimer = setTimeout(() => {
    if (!keepOpen && dialog.open) dialog.close();
    else {
      dialog.classList.add("drawer-ready");
      resetDrawerPosition(dialog, true);
    }
  }, duration);
}

function closeDrawer(dialog, animate = true) {
  if (!dialog.open) return;
  if (animate) settleDrawer(dialog, false);
  else dialog.close();
}

function showConversationDrawer() {
  showDrawer(conversationDialog);
}

function closeConversationDrawer(animate = true) {
  closeDrawer(conversationDialog, animate);
}

function showSettingsDrawer() {
  showDrawer(settingsDrawer);
}

async function openConversations() {
  const refreshId = ++conversationRefreshId;
  if (conversationListSignature === null) activeConversationList.textContent = "加载中…";
  conversationList.querySelectorAll(".conversation-item").forEach(button => {
    button.setAttribute("aria-current", String(button.dataset.conversationId === conversationId));
  });
  showConversationDrawer();
  try {
    const response = await fetch(`${API}/app/conversations`, { headers: auth() });
    if (!response.ok) throw new Error(String(response.status));
    const items = (await response.json()).conversations;
    if (refreshId !== conversationRefreshId) return;
    conversationItems = items;
    renderConversationList();
  } catch {
    if (refreshId === conversationRefreshId && conversationListSignature === null) activeConversationList.textContent = "会话列表加载失败。";
  }
}

function renderConversationList() {
  const signature = JSON.stringify(conversationItems);
  if (signature === conversationListSignature) return;
  const scrollTop = conversationList.scrollTop;
  const activeRows = [];
  const archivedRows = [];
  for (const item of conversationItems) {
    const row = document.createElement("div");
    row.className = "conversation-row";
    const button = document.createElement("button");
    const title = document.createElement("span");
    const meta = document.createElement("span");
    button.type = "button";
    button.className = "conversation-item";
    button.dataset.cp = "tiny";
    button.dataset.conversationId = item.id;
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
      go("chat");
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
      action.disabled = method === "DELETE" && (item.id === "main" || item.xinchao_cabin_target);
      action.addEventListener("click", () => manageConversation(item, method));
      menu.append(action);
    }
    const archiveAction = document.createElement("button");
    archiveAction.type = "button";
    archiveAction.textContent = item.archived ? "取消归档" : "归档";
    archiveAction.addEventListener("click", () => setConversationArchived(item, archiveAction));
    menu.append(archiveAction);
    actions.append(summary, menu);
    row.append(button, actions);
    (item.archived ? archivedRows : activeRows).push(row);
  }
  activeConversationList.replaceChildren(...activeRows);
  archivedConversationList.replaceChildren(...archivedRows);
  if (!activeRows.length) activeConversationList.textContent = "还没有历史会话。";
  if (!archivedRows.length) archivedConversationList.textContent = "还没有已归档会话。";
  archivedConversationCount.textContent = String(archivedRows.length);
  conversationList.scrollTop = scrollTop;
  conversationListSignature = signature;
}

async function setConversationArchived(item, action) {
  const archived = !item.archived;
  action.disabled = true;
  try {
    const response = await fetch(`${API}/app/conversations/${encodeURIComponent(item.id)}`, {
      method: "PATCH",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify({ archived }),
    });
    if (!response.ok) throw new Error(String(response.status));
    ++conversationRefreshId;
    conversationItems = conversationItems.map(row => row.id === item.id ? { ...row, archived } : row);
    renderConversationList();
  } catch {
    alert(archived ? "归档失败，请重试。" : "取消归档失败，请重试。");
  } finally {
    action.disabled = false;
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
      const reason = result.error || result.detail;
      throw new Error(reason === "conversation is busy"
        ? "正在回复，请等回复结束后再删除。"
        : reason === "xinchao cabin target cannot be deleted"
          ? "请先把小屋收件窗口切换到其他对话。"
          : "操作失败，请检查名称或刷新后重试。");
    }
    if (method === "DELETE") {
      ++conversationRefreshId;
      conversationItems = conversationItems.filter(row => row.id !== item.id);
      renderConversationList();
      if (conversationId === item.id) await leaveDeletedConversation();
    }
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
    await switchConversation(items.find(item => !item.archived)?.id || conversationId);
  } finally { leavingDeleted = false; }
}

setRoute();

