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
const memoryToast = document.createElement("div");
memoryToast.className = "memory-toast";
memoryToast.setAttribute("role", "status");
memoryToast.setAttribute("aria-live", "polite");
document.body.append(memoryToast);
const shownMemoryStatuses = new Set();
let memoryToastTimer;
let settingsData = [];
let memoryWriterSettings = {};
let memoryWriterRetryableCount = 0;
let codexModels = [];
let memoryWriterModels = [];
let memoryWriterModelRequest = 0;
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
let settingsReturnView = "home";
let lastHumanMessage;

// Same-origin fetch, EventSource and attachments share the HttpOnly session cookie.
const auth = () => ({});

function showMemoryToast(message, failed = false) {
  clearTimeout(memoryToastTimer);
  memoryToast.textContent = message;
  memoryToast.classList.toggle("memory-toast-failed", failed);
  memoryToast.classList.add("memory-toast-visible");
  memoryToastTimer = setTimeout(() => memoryToast.classList.remove("memory-toast-visible"), 3000);
}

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

function openSettings(returnView) {
  settingsReturnView = returnView;
  document.querySelector("#settingsHome").setAttribute("aria-label", returnView === "chat" ? "返回聊天" : "回家");
  go("settings");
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
  const profiles = config?.profiles || [];
  const profileOptions = profiles.map(profile => {
    const option = document.createElement("option");
    option.value = profile.id;
    let host = profile.base_url;
    try { host = new URL(profile.base_url).host; } catch {}
    option.textContent = `${host} · ${profile.model}`;
    return option;
  });
  const newOption = document.createElement("option");
  newOption.value = "";
  newOption.textContent = "＋ 新配置";
  document.querySelector("#settingsProfile").replaceChildren(...profileOptions, newOption);
  document.querySelector("#settingsProfile").value = config?.active_profile_id || "";
  showProfileFields();
  settingsMessage.textContent = provider === "codex"
    ? "使用这台电脑已有的 Codex 登录。"
    : provider === "claude_code_cli"
      ? "使用这台电脑的 Claude Code 登录；需先安装并登录 CLI。"
      : config?.ready ? "配置已保存；实际可用性取决于服务、Key 和模型权限。" : "请填写 Base URL、API Key 和 Model。";
}

function showProfileFields() {
  apiKey.value = "";
  const config = settingsData.find(item => item.provider_id === settingsProvider.value);
  const profile = config?.profiles?.find(item => item.id === document.querySelector("#settingsProfile").value);
  document.querySelector("#baseUrl").value = profile?.base_url || "";
  const model = document.querySelector("#apiModel");
  const modelOption = document.createElement("option");
  modelOption.value = profile?.model || "";
  modelOption.textContent = profile?.model || "请先获取模型";
  model.replaceChildren(modelOption);
  apiKey.placeholder = profile?.api_key_configured ? "已保存，留空保留原 Key" : "输入 API Key";
}

function isExternalProvider(provider) {
  return ["anthropic_compatible", "openai_compatible"].includes(provider);
}

function refreshMemoryWriterConsent() {
  const mode = document.querySelector("#memoryWriterMode").value;
  const target = mode === "follow" ? providerId : document.querySelector("#memoryWriterProvider").value;
  document.querySelector("#memoryWriterConsent").classList.toggle("hidden", !isExternalProvider(target));
  document.querySelector("#memoryWriterConsentCheck").checked = false;
}

function currentMemoryWriterModel() {
  return document.querySelector("#memoryWriterModelManualRow").classList.contains("hidden")
    ? document.querySelector("#memoryWriterModelSelect").value
    : document.querySelector("#memoryWriterModel").value.trim();
}

function showMemoryWriterModelInput(manual, value = "") {
  const selectRow = document.querySelector("#memoryWriterModelSelectRow");
  const manualRow = document.querySelector("#memoryWriterModelManualRow");
  const toggle = document.querySelector("#toggleMemoryWriterModelInput");
  selectRow.classList.toggle("hidden", manual);
  manualRow.classList.toggle("hidden", !manual);
  toggle.classList.toggle("hidden", memoryWriterModels.length === 0);
  toggle.textContent = manual ? "使用模型列表" : "手动输入模型 ID";
  if (manual) {
    document.querySelector("#memoryWriterModel").value = value;
  } else if (value) {
    const select = document.querySelector("#memoryWriterModelSelect");
    if (![...select.options].some(option => option.value === value)) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = `${value}（手动输入）`;
      select.prepend(option);
    }
    select.value = value;
  }
}

async function loadMemoryWriterModels(preferredModel = "") {
  const requestId = ++memoryWriterModelRequest;
  const provider = document.querySelector("#memoryWriterProvider").value;
  const profileId = document.querySelector("#memoryWriterProfile").value;
  const refresh = document.querySelector("#refreshMemoryWriterModels");
  const message = document.querySelector("#memoryWriterModelMessage");
  refresh.disabled = true;
  message.textContent = "正在读取可用模型…";
  let models = [];
  let failure = "";
  if (provider === "codex") {
    models = codexModels;
  } else if (provider === "claude_code_cli") {
    failure = "Claude CLI 没有可复用的模型发现接口，请手动输入模型 ID。";
  } else {
    try {
      const response = await fetch(`${API}/app/settings/claude/${provider}/models`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile_id: profileId, base_url: "", api_key: "" }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "模型列表不可用");
      models = result.models || [];
    } catch (error) {
      failure = `无法获取模型列表：${error.message}。可手动输入模型 ID。`;
    }
  }
  if (requestId !== memoryWriterModelRequest) return;
  memoryWriterModels = [...new Set(models.filter(Boolean))];
  const preferredMissing = preferredModel && !memoryWriterModels.includes(preferredModel);
  if (preferredMissing) memoryWriterModels.unshift(preferredModel);
  const select = document.querySelector("#memoryWriterModelSelect");
  select.replaceChildren(...memoryWriterModels.map(model => {
    const option = document.createElement("option");
    option.value = model;
    option.textContent = preferredMissing && model === preferredModel
      ? `${model}（当前模型）`
      : model;
    return option;
  }));
  refresh.disabled = false;
  if (memoryWriterModels.length) {
    select.value = preferredModel || memoryWriterModels[0];
    showMemoryWriterModelInput(false, select.value);
    message.textContent = provider === "codex"
      ? "模型列表来自本机 Codex 目录。"
      : preferredMissing
        ? "当前模型不在最新列表中，已保留供继续使用。"
        : `已获取 ${memoryWriterModels.length} 个可用模型。`;
  } else {
    showMemoryWriterModelInput(true, preferredModel);
    message.textContent = failure || "没有可用模型列表，请手动输入模型 ID。";
  }
}

function showMemoryWriterProviderFields(useSavedSelection = false) {
  const provider = document.querySelector("#memoryWriterProvider").value;
  const config = settingsData.find(item => item.provider_id === provider);
  const profiles = config?.profiles || [];
  const profileSelect = document.querySelector("#memoryWriterProfile");
  profileSelect.replaceChildren(...profiles.map(profile => {
    const option = document.createElement("option");
    option.value = profile.id;
    let host = profile.base_url;
    try { host = new URL(profile.base_url).host; } catch {}
    option.textContent = `${host} · ${profile.model}`;
    return option;
  }));
  const api = isExternalProvider(provider);
  document.querySelector("#memoryWriterProfileRow").classList.toggle("hidden", !api);
  if (api) {
    const selected = useSavedSelection && memoryWriterSettings.provider_id === provider
      ? memoryWriterSettings.profile_id
      : config?.active_profile_id;
    profileSelect.value = selected || profiles[0]?.id || "";
  }
  const profile = profiles.find(item => item.id === profileSelect.value);
  const preferredModel = (
    useSavedSelection && memoryWriterSettings.provider_id === provider
      ? memoryWriterSettings.model
      : profile?.model || config?.model || ""
  );
  document.querySelector("#memoryWriterModel").placeholder = provider === "codex"
    ? "留空使用当前 Codex 模型"
    : "模型名称";
  refreshMemoryWriterConsent();
  loadMemoryWriterModels(preferredModel);
}

function showMemoryWriterSettings() {
  const mode = memoryWriterSettings.mode || "dedicated";
  const modeSelect = document.querySelector("#memoryWriterMode");
  const providerSelect = document.querySelector("#memoryWriterProvider");
  modeSelect.value = mode;
  providerSelect.replaceChildren(...ROUTES.map(([id, label]) => {
    const option = document.createElement("option");
    option.value = id;
    option.textContent = label;
    return option;
  }));
  providerSelect.value = memoryWriterSettings.provider_id || "codex";
  document.querySelector("#memoryWriterDedicated").classList.toggle("hidden", mode !== "dedicated");
  showMemoryWriterProviderFields(true);
  const retry = document.querySelector("#retryMemoryWriter");
  retry.disabled = memoryWriterRetryableCount === 0;
  retry.textContent = memoryWriterRetryableCount
    ? `重试待处理任务（${memoryWriterRetryableCount}）`
    : "没有待重试任务";
  document.querySelector("#memoryWriterMessage").textContent = memoryWriterSettings.legacy_default
    ? "当前沿用原有 Codex Writer；保存后才会切换。"
    : mode === "follow" ? "每轮使用实际生成该回复的模型。" : "使用独立指定的模型整理记忆。";
}

async function loadSettings() {
  document.querySelector("#useProvider").disabled = true;
  document.querySelector("#saveSettings").disabled = true;
  settingsProvider.disabled = true;
  settingsMessage.textContent = "加载中…";
  try {
    const response = await fetch(`${API}/app/settings`);
    if (!response.ok) throw new Error("设置读取失败，请重新登录或稍后重试。");
    const result = await response.json();
    settingsData = result.claude;
    memoryWriterSettings = result.memory_writer || {};
    memoryWriterRetryableCount = result.memory_writer_retryable_count || 0;
    codexModels = result.codex_models || [];
    showSettingsProviders();
    showMemoryWriterSettings();
    document.querySelector("#useProvider").disabled = false;
    document.querySelector("#saveSettings").disabled = false;
    settingsProvider.disabled = false;
  } catch (error) { settingsMessage.textContent = error.message; }
}
document.querySelector("#agentButton").addEventListener("click", () => {
  if (chatMenuDialog.open) chatMenuDialog.close();
  openSettings("chat");
});
settingsProvider.addEventListener("change", showProviderFields);
document.querySelector("#settingsProfile").addEventListener("change", showProfileFields);
document.querySelector("#memoryWriterMode").addEventListener("change", event => {
  document.querySelector("#memoryWriterDedicated").classList.toggle("hidden", event.target.value !== "dedicated");
  refreshMemoryWriterConsent();
});
document.querySelector("#memoryWriterProvider").addEventListener("change", () => showMemoryWriterProviderFields());
document.querySelector("#memoryWriterProfile").addEventListener("change", event => {
  const config = settingsData.find(item => item.provider_id === document.querySelector("#memoryWriterProvider").value);
  const profile = config?.profiles?.find(item => item.id === event.target.value);
  loadMemoryWriterModels(profile?.model || config?.model || "");
});
document.querySelector("#refreshMemoryWriterModels").addEventListener("click", () => {
  loadMemoryWriterModels(currentMemoryWriterModel());
});
document.querySelector("#toggleMemoryWriterModelInput").addEventListener("click", () => {
  const manual = document.querySelector("#memoryWriterModelManualRow").classList.contains("hidden");
  showMemoryWriterModelInput(manual, currentMemoryWriterModel());
});
document.querySelector("#loadModels").addEventListener("click", async () => {
  const button = document.querySelector("#loadModels");
  button.disabled = true;
  settingsMessage.textContent = "正在获取模型…";
  try {
    const response = await fetch(`${API}/app/settings/claude/${settingsProvider.value}/models`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: document.querySelector("#settingsProfile").value, base_url: document.querySelector("#baseUrl").value, api_key: apiKey.value }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "获取模型失败");
    const options = result.models.map(model => {
      const option = document.createElement("option");
      option.value = model;
      option.textContent = model;
      return option;
    });
    const model = document.querySelector("#apiModel");
    const previous = model.value;
    model.replaceChildren(...options);
    model.value = result.models.includes(previous) ? previous : result.models[0];
    settingsMessage.textContent = `已获取 ${result.models.length} 个模型，请选择后保存。`;
  } catch (error) {
    settingsMessage.textContent = `获取失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
});
document.querySelector("#settingsForm").addEventListener("submit", async event => {
  event.preventDefault();
  const save = document.querySelector("#saveSettings");
  save.disabled = true;
  settingsProvider.disabled = true;
  document.querySelector("#useProvider").disabled = true;
  try {
    const request = fetch(`${API}/app/settings/claude/${settingsProvider.value}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: document.querySelector("#settingsProfile").value, base_url: document.querySelector("#baseUrl").value, api_key: apiKey.value, model: document.querySelector("#apiModel").value }),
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
    const profileId = document.querySelector("#settingsProfile").value;
    if (["anthropic_compatible", "openai_compatible"].includes(nextProvider) && profileId) {
      const profileResponse = await fetch(`${API}/app/settings/claude/${nextProvider}/profiles/${profileId}/use`, { method: "POST" });
      if (!profileResponse.ok) throw new Error("配置切换失败，请稍后重试。");
      settingsData = (await profileResponse.json()).claude;
    }
    if (conversationBound) {
      const response = await fetch(`${API}/app/conversations/${encodeURIComponent(conversationId)}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ provider_id: nextProvider }),
      });
      if (!response.ok) throw new Error(response.status === 409 ? "正在回复，请稍后再切换。" : "切换失败，请稍后重试。");
    }
    setRoute(nextAgent, nextProvider, conversationBound);
    refreshMemoryWriterConsent();
    settingsMessage.textContent = "已切换。下一条消息会使用这条线路。";
  } catch (error) { settingsMessage.textContent = error.message; }
});

document.querySelector("#memoryWriterForm").addEventListener("submit", async event => {
  event.preventDefault();
  const button = document.querySelector("#saveMemoryWriter");
  const message = document.querySelector("#memoryWriterMessage");
  const mode = document.querySelector("#memoryWriterMode").value;
  let targetProvider = document.querySelector("#memoryWriterProvider").value;
  let profileId = document.querySelector("#memoryWriterProfile").value;
  let model = currentMemoryWriterModel();
  if (mode === "follow") {
    if (isExternalProvider(providerId)) {
      const config = settingsData.find(item => item.provider_id === providerId);
      const profile = config?.profiles?.find(item => item.id === config?.active_profile_id);
      targetProvider = providerId;
      profileId = profile?.id || "";
      model = profile?.model || config?.model || "";
    } else {
      targetProvider = "";
      profileId = "";
      model = "";
    }
  }
  button.disabled = true;
  message.textContent = "正在保存…";
  try {
    const response = await fetch(`${API}/app/settings/memory-writer`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        provider_id: targetProvider,
        profile_id: profileId,
        model,
        confirm_external_evidence: document.querySelector("#memoryWriterConsentCheck").checked,
      }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "保存失败");
    memoryWriterSettings = result.memory_writer;
    showMemoryWriterSettings();
    message.textContent = "记忆整理设置已保存。";
  } catch (error) {
    message.textContent = error.message === "external memory evidence confirmation is required"
      ? "请勾选确认第三方 evidence 传输范围后再保存。"
      : `保存失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#retryMemoryWriter").addEventListener("click", async () => {
  const button = document.querySelector("#retryMemoryWriter");
  const message = document.querySelector("#memoryWriterMessage");
  button.disabled = true;
  try {
    const response = await fetch(`${API}/app/settings/memory-writer/retry`, { method: "POST" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "重试启动失败");
    message.textContent = result.accepted
      ? `已开始重试 ${result.accepted} 个任务；原聊天内容不会扩展到任务边界之后。`
      : "目前没有可重试任务。";
    memoryWriterRetryableCount = 0;
    button.textContent = "没有待重试任务";
  } catch (error) {
    message.textContent = `重试启动失败：${error.message}`;
    button.disabled = false;
  }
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

function putMessageInComposer(message, sendNow) {
  input.value = message?.text || "";
  selectedFiles = [];
  files.value = "";
  showSelectedFiles();
  input.focus();
  if (sendNow) document.querySelector("#composer").requestSubmit();
}

function messageTool(label, icon, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "message-tool";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${icon}</svg>`;
  button.addEventListener("click", action);
  return button;
}

const EDIT_ICON = '<path d="m4 20 4.2-1 10.9-10.9a2.1 2.1 0 0 0-3-3L5.2 16 4 20Z"/><path d="m14.8 6.4 3 3"/>';
const RETRY_ICON = '<path d="M20 7v5h-5"/><path d="M19 12a7 7 0 1 0-1.9 4.8"/>';
const SPEAK_ICON = '<path d="M11 5 7 9H4v6h3l4 4V5Z"/><path d="M15 9a4 4 0 0 1 0 6"/><path d="M18 6a8 8 0 0 1 0 12"/>';

function render(message) {
  if (message.meta?.conversation_id !== conversationId) return;
  if (message.type === "reply_delta" || message.kind === "reply_delta" || message.id == null || seen.has(message.id)) return;
  seen.add(message.id);
  empty.remove();
  const bubble = document.createElement("div");
  bubble.className = `message ${message.from === "human" ? "human" : "ai"}`;
  bubble.textContent = message.text;
  const sourceMessage = lastHumanMessage;
  if (message.from === "human") lastHumanMessage = message;
  for (const attachment of message.meta?.attachments || []) {
    appendAttachment(bubble, attachment, attachment.url);
  }
  const group = document.createElement("div");
  group.className = `message-group ${message.from === "human" ? "human-group" : "ai-reply"}`;
  const tools = document.createElement("div");
  tools.className = "message-tools";
  if (message.from === "human") {
    tools.append(
      messageTool("编辑", EDIT_ICON, () => putMessageInComposer(message, false)),
      messageTool("重新发送", RETRY_ICON, () => putMessageInComposer(message, true)),
    );
  } else if (message.kind === "reply") {
    const speaker = messageTool("朗读这条回复", SPEAK_ICON, () => speak(message.text));
    speaker.disabled = !("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window);
    tools.append(speaker);
    if (sourceMessage) tools.append(messageTool("重新生成", RETRY_ICON, () => putMessageInComposer(sourceMessage, true)));
  }
  group.append(bubble, tools);
  messages.append(group);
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
  stream.addEventListener("memory_status", event => {
    const memory = JSON.parse(event.data);
    if (!["written", "failed"].includes(memory.status)) return;
    const key = `${memory.message_id}:${memory.status}`;
    if (shownMemoryStatuses.has(key)) return;
    shownMemoryStatuses.add(key);
    showMemoryToast(
      memory.status === "written" ? "记忆保存成功" : "记忆保存失败",
      memory.status === "failed",
    );
  });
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
  lastHumanMessage = undefined;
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
    document.querySelector("#loginError").textContent = "家门密码不对，或电脑后台尚未启动。";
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
document.querySelector("#homeSettings").addEventListener("click", () => openSettings("home"));
document.querySelector("#settingsHome").addEventListener("click", () => go(settingsReturnView));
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
