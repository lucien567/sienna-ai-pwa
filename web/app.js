const API = "/relay";
const SENDER_ID = "sienna";
const SECRET_KEY = "sienna_relay_secret";
const CONVERSATION_KEY = "sienna_conversation_id";
const ROUTES = [
  ["codex", "Codex / 本地 CLI", "codex"],
  ["claude_code_cli", "Claude Code CLI", "claude"],
  ["anthropic_compatible", "Anthropic Compatible", "claude"],
  ["openai_compatible", "OpenAI Compatible", "claude"],
];
const login = document.querySelector("#login");
const app = document.querySelector("#app");
const messages = document.querySelector("#messages");
const empty = document.querySelector("#empty");
const status = document.querySelector("#status");
const input = document.querySelector("#input");
const send = document.querySelector("#send");
const files = document.querySelector("#files");
const pendingFiles = document.querySelector("#pending");
const clearFiles = document.querySelector("#clearFiles");
const pushButton = document.querySelector("#pushButton");
const newChat = document.querySelector("#newChat");
const settingsProvider = document.querySelector("#settingsProvider");
const settingsMessage = document.querySelector("#settingsMessage");
const apiKey = document.querySelector("#apiKey");
let settingsData = [];
const conversationsButton = document.querySelector("#conversationsButton");
const conversationDialog = document.querySelector("#conversationDialog");
const conversationList = document.querySelector("#conversationList");
const chatMenuDialog = document.querySelector("#chatMenuDialog");
const views = {
  home: document.querySelector("#homeView"),
  chat: document.querySelector("#chatView"),
  settings: document.querySelector("#settingsView"),
};
const seen = new Set();
let conversationId = localStorage.getItem(CONVERSATION_KEY) || "main";
let agentId = "codex";
let providerId = "codex";
let conversationBound = false;
let selectedFiles = [];
let voices = [];
let uploadFeedback;
let stream;
let leavingDeleted = false;

// Same-origin fetch, EventSource and attachments share the HttpOnly session cookie.
const auth = () => ({});

function currentView() {
  return location.hash.match(/^#\/(home|chat|settings)$/)?.[1] || "home";
}

function showView() {
  const active = currentView();
  for (const [name, view] of Object.entries(views)) view.classList.toggle("hidden", name !== active);
  if (active !== "settings") apiKey.value = "";
  if (active === "chat" && !document.hidden) input.focus();
  if (active === "settings") loadSettings();
}

function go(view) {
  location.hash = `#/${view}`;
}

function updateHomeTime() {
  const now = new Date();
  document.querySelector("#homeDate").textContent = now.toLocaleDateString("zh-CN", { month: "long", day: "numeric", weekday: "short" });
  document.querySelector("#homeTime").textContent = now.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  const hour = now.getHours();
  document.querySelector("#homeGreeting").textContent = hour < 11 ? "早安，欢迎回家" : hour < 22 ? "回来了？" : "这么晚了，进来坐会儿吧";
}

function setRoute(nextAgent = "codex", nextProvider, bound = false) {
  const route = ROUTES.find(([id]) => id === nextProvider) || ROUTES.find(([, , owner]) => owner === nextAgent) || ROUTES[0];
  [providerId, , agentId] = route;
  conversationBound = bound;
  document.querySelector("#agentButton").textContent = `模型通道 · ${route[1]}`;
  empty.replaceChildren(
    "文字通道已准备好。",
    document.createElement("br"),
    "发给 Lucien 的第一句话吧。",
  );
}

function showSettingsProviders() {
  settingsProvider.replaceChildren(...ROUTES.map(([id, label]) => {
    const option = document.createElement("option");
    option.value = id;
    option.textContent = label;
    return option;
  }));
  settingsProvider.value = providerId;
  showProviderFields();
}

function showProviderFields() {
  apiKey.value = "";
  const provider = settingsProvider.value;
  const api = ["anthropic_compatible", "openai_compatible"].includes(provider);
  document.querySelector("#apiFields").classList.toggle("hidden", !api);
  const config = settingsData.find(item => item.provider_id === provider);
  document.querySelector("#baseUrl").value = config?.base_url || "";
  document.querySelector("#apiModel").value = config?.model || "";
  apiKey.placeholder = config?.api_key_configured ? "已保存，留空保留原 Key" : "输入 API Key";
  settingsMessage.textContent = provider === "codex"
    ? "使用这台电脑已有的 Codex 登录。"
    : !config?.memory_configured
      ? "Lucien 的心潮 / OB 尚未配置。API 配置可先保存，暂时不能聊天。"
      : provider === "claude_code_cli"
        ? "使用这台电脑的 Claude Code 登录；需先安装并登录 CLI。"
        : config?.ready ? "配置已保存；实际可用性取决于服务、Key 和模型权限。" : "请填写 Base URL、API Key 和 Model。";
}

async function loadSettings() {
  document.querySelector("#useProvider").disabled = true;
  document.querySelector("#saveSettings").disabled = true;
  settingsProvider.disabled = true;
  settingsMessage.textContent = "加载中…";
  try {
    const response = await fetch(`${API}/app/settings`);
    if (!response.ok) throw new Error("设置读取失败，请重新登录或稍后重试。");
    settingsData = (await response.json()).claude;
    showSettingsProviders();
    document.querySelector("#useProvider").disabled = false;
    document.querySelector("#saveSettings").disabled = false;
    settingsProvider.disabled = false;
  } catch (error) { settingsMessage.textContent = error.message; }
}
document.querySelector("#agentButton").addEventListener("click", () => {
  if (chatMenuDialog.open) chatMenuDialog.close();
  go("settings");
});
settingsProvider.addEventListener("change", showProviderFields);
document.querySelector("#settingsForm").addEventListener("submit", async event => {
  event.preventDefault();
  const save = document.querySelector("#saveSettings");
  save.disabled = true;
  settingsProvider.disabled = true;
  document.querySelector("#useProvider").disabled = true;
  try {
    const request = fetch(`${API}/app/settings/claude/${settingsProvider.value}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ base_url: document.querySelector("#baseUrl").value, api_key: apiKey.value, model: document.querySelector("#apiModel").value }),
    });
    apiKey.value = "";
    const response = await request;
    const result = await response.json();
    if (!response.ok) throw new Error(response.status === 409 ? "请等回复结束后再修改配置。" : result.error);
    settingsData = result.claude;
    showProviderFields();
    settingsMessage.textContent = `已保存到本机后端。${settingsMessage.textContent}`;
  } catch (error) { settingsMessage.textContent = `保存失败：${error.message}`; }
  finally {
    apiKey.value = "";
    save.disabled = false;
    settingsProvider.disabled = false;
    document.querySelector("#useProvider").disabled = false;
  }
});
document.querySelector("#useProvider").addEventListener("click", async () => {
  const nextProvider = settingsProvider.value;
  const nextAgent = ROUTES.find(([id]) => id === nextProvider)?.[2] || "codex";
  try {
    if (conversationBound) {
      const response = await fetch(`${API}/app/conversations/${encodeURIComponent(conversationId)}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ provider_id: nextProvider }),
      });
      if (!response.ok) throw new Error(response.status === 409 ? "正在回复，请稍后再切换。" : "切换失败，请稍后重试。");
    }
    setRoute(nextAgent, nextProvider, conversationBound);
    settingsMessage.textContent = "已切换。下一条消息会使用这条线路。";
  } catch (error) { settingsMessage.textContent = error.message; }
});

async function openConversations() {
  conversationList.textContent = "加载中…";
  if (!conversationDialog.open) conversationDialog.showModal();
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
        conversationDialog.close();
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

function refreshVoices() {
  voices = speechSynthesis.getVoices();
}

function cleanForSpeech(text) {
  return text
    .replace(/```[\s\S]*?```/g, " 代码块 ")
    .replace(/!\[([^\]]*)\]\([^)]+\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "链接")
    .replace(/[`*_~>#|]/g, "")
    .replace(/^\s*(?:[-+]|\d+[.)])\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

function speak(text) {
  if (!("speechSynthesis" in window) || document.hidden) return;
  const spokenText = cleanForSpeech(text);
  if (!spokenText) return;
  speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(spokenText);
  utterance.lang = "zh-CN";
  utterance.rate = 0.95;
  const voice = voices.find(item => /^zh(?:-|_)/i.test(item.lang));
  if (voice) utterance.voice = voice;
  speechSynthesis.speak(utterance);
}

function appendAttachment(bubble, attachment, url) {
  const link = document.createElement("a");
  link.className = "attachment";
  link.href = url;
  link.target = "_blank";
  link.rel = "noreferrer";
  link.download = attachment.name;
  link.textContent = `附件：${attachment.name}`;
  if (attachment.kind === "image") {
    const image = document.createElement("img");
    image.src = url;
    image.alt = attachment.name;
    image.loading = "lazy";
    link.append(image);
  }
  bubble.append(link);
}

function render(message) {
  if (message.meta?.conversation_id !== conversationId) return;
  if (message.type === "reply_delta" || message.kind === "reply_delta" || message.id == null || seen.has(message.id)) return;
  seen.add(message.id);
  empty.remove();
  const bubble = document.createElement("div");
  bubble.className = `message ${message.from === "human" ? "human" : "ai"}`;
  bubble.textContent = message.text;
  for (const attachment of message.meta?.attachments || []) {
    appendAttachment(bubble, attachment, attachment.url);
  }
  if (message.from === "ai" && message.kind === "reply") {
    const reply = document.createElement("div");
    reply.className = "ai-reply";
    const speaker = document.createElement("button");
    speaker.type = "button";
    speaker.className = "speak-message";
    speaker.textContent = "🔊";
    speaker.setAttribute("aria-label", "朗读这条回复");
    speaker.disabled = !("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window);
    speaker.addEventListener("click", () => speak(message.text));
    reply.append(bubble, speaker);
    messages.append(reply);
  } else messages.append(bubble);
  messages.scrollTop = messages.scrollHeight;
  if (message.from !== "human") status.textContent = "在家";
}

async function history() {
  const requestedId = conversationId;
  const params = new URLSearchParams({ conversation_id: conversationId });
  const response = await fetch(`${API}/app/history?${params}`, { headers: auth() });
  if (!response.ok) throw new Error(String(response.status));
  const result = await response.json();
  if (requestedId !== conversationId) return;
  for (const message of result.messages) render(message);
  return result.conversation;
}

function connectStream() {
  stream?.close();
  const params = new URLSearchParams({ conversation_id: conversationId });
  stream = new EventSource(`${API}/app/stream?${params}`);
  stream.onopen = () => status.textContent = "在家";
  stream.onmessage = event => render(JSON.parse(event.data));
  stream.onerror = () => status.textContent = "正在重新连接…";
  stream.addEventListener("conversation_deleted", () => leaveDeletedConversation().catch(() => status.textContent = "这个对话已经不在了"));
}

async function enter(forceHome = false) {
  await loadConversation();
  login.classList.add("hidden");
  app.classList.remove("hidden");
  if (forceHome || !/^#\/(home|chat|settings)$/.test(location.hash)) window.history.replaceState(null, "", "#/home");
  updateHomeTime();
  showView();
  refreshPushButton().catch(() => {
    pushButton.disabled = true;
    pushButton.title = "通知状态读取失败";
  });
}

async function loadConversation() {
  const requestedId = conversationId;
  send.disabled = true;
  stream?.close();
  if ("speechSynthesis" in window) speechSynthesis.cancel();
  seen.clear();
  messages.replaceChildren(empty);
  status.textContent = "连接中";
  try {
    const conversation = await history();
    if (requestedId !== conversationId) return;
    if (conversation) setRoute(conversation.agent_id, conversation.provider_id, true);
    connectStream();
  } finally { if (requestedId === conversationId) send.disabled = false; }
}

async function switchConversation(id) {
  conversationId = id;
  localStorage.setItem(CONVERSATION_KEY, conversationId);
  await loadConversation();
  input.focus();
}

function showSelectedFiles() {
  pendingFiles.classList.toggle("hidden", !selectedFiles.length);
  pendingFiles.querySelector("span").textContent = selectedFiles.map(file => file.name).join("、");
}

function showUploadFeedback(text, filesToSend) {
  uploadFeedback?.remove();
  empty.remove();
  const bubble = document.createElement("div");
  const state = document.createElement("span");
  const objectUrls = [];
  bubble.className = "message human pending-upload";
  bubble.textContent = text || "请查看我发送的附件。";
  for (const file of filesToSend) {
    const url = URL.createObjectURL(file);
    objectUrls.push(url);
    appendAttachment(bubble, { name: file.name, kind: file.type.startsWith("image/") ? "image" : "file" }, url);
  }
  state.className = "upload-state";
  state.textContent = "正在上传…";
  bubble.append(state);
  messages.append(bubble);
  messages.scrollTop = messages.scrollHeight;
  return {
    fail(message = "上传失败，请重试") {
      state.classList.add("upload-failed");
      state.textContent = message;
    },
    remove() {
      objectUrls.forEach(URL.revokeObjectURL);
      bubble.remove();
    },
  };
}

async function upload(file) {
  const size = `${(file.size / 1024 / 1024).toFixed(2)} MB`;
  let data;
  try {
    data = await file.arrayBuffer();
  } catch {
    throw new Error(`手机无法读取这张图片 · ${size} · 请重新选择原图`);
  }
  let response;
  try {
    response = await fetch(`${API}/app/upload?name=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": file.type || "application/octet-stream" },
      body: data,
    });
  } catch {
    throw new Error(`图片已读取 · ${size} · 网络发送中断`);
  }
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    const detail = result?.error || result?.detail || "服务器未提供错误说明";
    throw new Error(`上传被拒绝 · HTTP ${response.status} · ${detail}`);
  }
  return response.json();
}

function urlBase64ToUint8Array(value) {
  const padding = "=".repeat((4 - value.length % 4) % 4);
  const data = atob((value + padding).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(data, char => char.charCodeAt(0));
}

async function refreshPushButton() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    pushButton.disabled = true;
    pushButton.title = "这台设备不支持网页通知";
    return;
  }
  const subscription = await (await navigator.serviceWorker.ready).pushManager.getSubscription();
  pushButton.textContent = subscription ? "通知✓" : "通知";
  pushButton.title = subscription ? "关闭锁屏通知" : "开启锁屏通知";
}

async function togglePush() {
  pushButton.disabled = true;
  try {
    const registration = await navigator.serviceWorker.ready;
    const existing = await registration.pushManager.getSubscription();
    if (existing) {
      await fetch(`${API}/app/unsubscribe`, {
        method: "POST",
        headers: { ...auth(), "Content-Type": "application/json" },
        body: JSON.stringify({ endpoint: existing.endpoint }),
      }).catch(() => {});
      await existing.unsubscribe();
      status.textContent = "通知已关闭";
    } else {
      const ios = /iPhone|iPad|iPod/.test(navigator.userAgent);
      const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
      if (ios && !standalone) throw new Error("iPhone 请先添加到主屏幕，再从主屏图标打开");
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("通知权限未开启");
      const keyResponse = await fetch(`${API}/app/vapid_public`, { headers: auth() });
      if (!keyResponse.ok) throw new Error("无法读取通知公钥");
      const key = (await keyResponse.json()).key;
      if (!key) throw new Error("服务器通知尚未配置");
      const subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(key),
      });
      try {
        const saved = await fetch(`${API}/app/subscribe`, {
          method: "POST",
          headers: { ...auth(), "Content-Type": "application/json" },
          body: JSON.stringify(subscription.toJSON()),
        });
        if (!saved.ok) throw new Error("保存通知订阅失败");
      } catch (error) {
        await subscription.unsubscribe();
        throw error;
      }
      status.textContent = "通知已开启";
      await fetch(`${API}/app/push_test`, { method: "POST", headers: auth(), body: "{}" });
    }
    await refreshPushButton();
  } catch (error) {
    const message = String(error.message || "");
    status.textContent = /[\u3400-\u9fff]/.test(message) ? message : "通知开启失败，请在手机 PWA 中重试";
  } finally {
    pushButton.disabled = false;
  }
}

document.querySelector("#loginForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    const response = await fetch(`${API}/app/session`, {
      method: "POST", headers: { Authorization: `Bearer ${document.querySelector("#secret").value.trim()}` },
    });
    document.querySelector("#secret").value = "";
    if (!response.ok) throw new Error("login failed");
        await enter(true);
  } catch {
    document.querySelector("#loginError").textContent = "密钥不对，或 relay 尚未启动。";
  }
});

document.querySelector("#composer").addEventListener("submit", async event => {
  event.preventDefault();
  if (send.disabled) return;
  const text = input.value.trim();
  if (!text && !selectedFiles.length) return;
  const filesToSend = [...selectedFiles];
  send.disabled = true;
  input.readOnly = true;
  for (const button of [newChat, conversationsButton, document.querySelector("#agentButton")]) button.disabled = true;
  files.disabled = true;
  clearFiles.disabled = true;
  send.setAttribute("aria-busy", "true");
  let phase = filesToSend.length ? "upload" : "send";
  try {
    if (filesToSend.length) uploadFeedback = showUploadFeedback(text, filesToSend);
    status.textContent = filesToSend.length ? "正在上传…" : "正在发送…";
    const attachments = await Promise.all(filesToSend.map(upload));
    phase = "send";
    const response = await fetch(`${API}/app/send`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        attachments,
        conversation_id: conversationId,
        sender_id: SENDER_ID,
        agent_id: agentId,
        provider_id: providerId,
      }),
    });
    if (!response.ok) {
      const result = await response.json().catch(() => null);
      throw new Error(result?.error || result?.detail || String(response.status));
    }
    const result = await response.json();
    uploadFeedback?.remove();
    uploadFeedback = null;
    render({
      id: result.id,
      from: "human",
      text,
      meta: { conversation_id: conversationId, attachments },
    });
    input.value = "";
    selectedFiles = [];
    files.value = "";
    showSelectedFiles();
    conversationBound = true;
    status.textContent = "Lucien 正在写…";
  } catch (error) {
    if (phase === "upload") {
      uploadFeedback?.fail(error.message);
      status.textContent = error.message;
    } else {
      uploadFeedback?.remove();
      uploadFeedback = null;
      status.textContent = error.message === "provider_id is not configured" ? "这条线路尚未配置" : "发送失败 · 重试";
    }
  } finally {
    send.disabled = false;
    input.readOnly = false;
    for (const button of [newChat, conversationsButton, document.querySelector("#agentButton")]) button.disabled = false;
    files.disabled = false;
    clearFiles.disabled = false;
    send.removeAttribute("aria-busy");
    send.textContent = "↑";
    input.focus();
  }
});

function startConversation() {
  setRoute(agentId, providerId, false);
  conversationDialog.close();
  if (chatMenuDialog.open) chatMenuDialog.close();
  go("chat");
  return switchConversation(`chat-${crypto.randomUUID()}`);
}
newChat.addEventListener("click", () => startConversation());
document.querySelector("#listNewChat").addEventListener("click", () => startConversation());
conversationsButton.addEventListener("click", () => {
  chatMenuDialog.close();
  openConversations();
});
document.querySelector("#closeConversations").addEventListener("click", () => conversationDialog.close());
document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => document.getElementById(button.dataset.close).close()));
pushButton.addEventListener("click", togglePush);
document.querySelector("#enterChat").addEventListener("click", () => go("chat"));
document.querySelector("#backHome").addEventListener("click", () => go("home"));
document.querySelector("#homeSettings").addEventListener("click", () => go("settings"));
document.querySelector("#settingsHome").addEventListener("click", () => go("home"));
document.querySelector("#chatMenuButton").addEventListener("click", () => chatMenuDialog.showModal());
window.addEventListener("hashchange", showView);
files.addEventListener("change", () => {
  selectedFiles = Array.from(files.files).slice(0, 4);
  showSelectedFiles();
});
clearFiles.addEventListener("click", () => {
  selectedFiles = [];
  files.value = "";
  showSelectedFiles();
});

input.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    document.querySelector("#composer").requestSubmit();
  }
});

document.addEventListener("visibilitychange", () => {
  if (app.classList.contains("hidden")) return;
  if (document.hidden) stream?.close();
  else history().then(connectStream).catch(() => status.textContent = "暂时离线");
});

if ("speechSynthesis" in window) {
  refreshVoices();
  speechSynthesis.addEventListener("voiceschanged", refreshVoices);
}
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js");
// One-time migration from the old browser-stored relay password.
const oldSecret = localStorage.getItem(SECRET_KEY);
localStorage.removeItem(SECRET_KEY);
localStorage.removeItem("sienna_speak_replies");
if (oldSecret) {
  fetch(`${API}/app/session`, { method: "POST", headers: { Authorization: `Bearer ${oldSecret}` } })
    .then(response => { if (!response.ok) throw new Error("login failed"); return enter(true); }).catch(() => {});
} else enter().catch(() => {});

updateHomeTime();
setInterval(updateHomeTime, 60_000);
