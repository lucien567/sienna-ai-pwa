function updateHomeTime() {
  const now = new Date();
  document.querySelector("#homeDate").textContent = now.toLocaleDateString("zh-CN", { month: "long", day: "numeric", weekday: "short" });
  document.querySelector("#homeTime").textContent = now.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  const hour = now.getHours();
  const phase = hour >= 5 && hour < 8 ? "dawn" : hour >= 8 && hour < 17 ? "day" : hour >= 17 && hour < 19 ? "dusk" : "night";
  document.querySelector("#homeView").dataset.windowPhase = phase;
  document.querySelector("#windowNote").textContent = ({ dawn: "清晨的光，慢慢照进来。", day: "", dusk: "天色渐晚，窗边见。", night: "夜深了，家里的灯还亮着。" })[phase];
  document.querySelector("#homeGreeting").textContent = hour < 11 ? "早安，欢迎回家" : hour < 22 ? "回来了？" : "这么晚了，进来坐会儿吧";
}

function setRoute(nextAgent = "codex", nextProvider, bound = false) {
  const route = ROUTES.find(([id]) => id === nextProvider) || ROUTES.find(([, , owner]) => owner === nextAgent) || ROUTES[0];
  [providerId, , agentId] = route;
  conversationBound = bound;
  updateModelPill();
  empty.replaceChildren(
    "文字通道已准备好。",
    document.createElement("br"),
    "发给 Lucien 的第一句话吧。",
  );
}

const REASONING_LABELS = {
  none: "无", minimal: "极低", low: "低", medium: "中", high: "高",
  xhigh: "极高", max: "最高", ultra: "极致",
};
const SETTINGS_TITLES = {
  connections: "连接与服务",
  capabilities: "能力中心",
  imagen: "图像生成",
  "capability-input": "模型输入结构",
  model: "模型管理",
  memory: "记忆与摘要",
  personalization: "个性化",
  notifications: "通知",
  voice: "语音服务",
  advanced: "诊断与高级设置",
  updates: "版本与更新",
};
const chatTimeGapSelect = document.querySelector("#chatTimeGap");
if (chatTimeGapSelect) {
  chatTimeGapSelect.value = String(chatTimeGap);
  chatTimeGapSelect.addEventListener("change",()=>{chatTimeGap=Number(chatTimeGapSelect.value);localStorage.setItem(CHAT_TIME_GAP_KEY,String(chatTimeGap));rebuildMessageTimeline();});
}
const chatBubbleStyleSelect = document.querySelector("#chatBubbleStyle");
chatBubbleStyleSelect.value = chatBubbleStyle;
chatBubbleStyleSelect.addEventListener("change", () => {
  if (!CHAT_BUBBLE_STYLES.includes(chatBubbleStyleSelect.value)) return;
  chatBubbleStyle = chatBubbleStyleSelect.value;
  localStorage.setItem(CHAT_BUBBLE_STYLE_KEY, chatBubbleStyle);
  reportNotificationPresence();
  const scrollTop = messages.scrollTop;
  for (const { message } of messageCache.values()) {
    if (message.from === "human" || message.from === "ai") {
      render(message, { autoScroll: false, animate: false });
    }
  }
  const preview = document.querySelector("#liveReplyPreview");
  if (preview) {
    cancelLiveReplyPaint();
    preview.className = `message-group ai-reply bubble-style-${chatBubbleStyle}`;
    paintLiveReply(preview);
  }
  if (followLatest) schedulePinToLatest();
  else messages.scrollTop = scrollTop;
});
let modelSheetSignature = null;
let modelProviderFilter = "";
let localCliStatus = null;
let modelManagerKind = "llm";
let modelManagerMode="use";
function syncModelEditorPresentation(){
  const editing=modelManagerMode==="manage"&&document.querySelector("#modelEditDrawer").open;
  document.querySelector("#modelEditorPanel").classList.toggle("hidden",!editing);
  document.querySelector("#modelProfilesPanel").classList.toggle("hidden",editing);
  document.querySelector(".model-mode-pills").classList.toggle("hidden",editing);
}
function setModelEditorOpen(open){
  document.querySelector("#modelEditDrawer").open=open;
  document.querySelector("#modelProfilesDrawer").open=!open;
  if(!open)apiKey.value="";
  syncModelEditorPresentation();
}
function openModelEditor(provider,profileId){
  navigateSubpage({...captureHomePage("settings"),editor:{provider,profileId}});
  settingsProvider.value=provider;
  showProviderFields(profileId);
  settingsMessage.textContent="";
  setModelEditorOpen(true);
}
function setModelManagerMode(mode,refresh=true){
  modelManagerMode=mode==="manage"?"manage":"use";
  const manage=modelManagerMode==="manage";
  document.querySelectorAll("[data-model-mode]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.modelMode===modelManagerMode)));
  for(const id of ["modelUseKinds","modelUsePanel"])document.querySelector("#"+id).classList.toggle("hidden",manage);
  syncModelEditorPresentation();
  document.querySelector("#modelNewConfig").classList.toggle("hidden",!manage);
  document.querySelector("#modelProfilesTitle").textContent=manage?"已保存的服务商与连接":"可用模型";
  document.querySelector("#chooseChatModel").classList.toggle("hidden",modelManagerKind!=="llm");
  if(refresh){setModelEditorOpen(false);renderModelConnectionOverview();}
}
let memoryRecallSettingsData = {};

function localCliHint(provider) {
  const status = localCliStatus?.[provider];
  return {
    missing: "未安装或找不到 CLI",
    not_logged_in: "尚未登录",
    unavailable: "CLI 无法启动或检查超时",
  }[status] || "";
}

function applySettingsPayload(result) {
  settingsData = result.claude || settingsData;
  localCliStatus = result.local_cli ?? null;
  chatModelSettings = result.chat_model || chatModelSettings;
  summarySettingsData = result.summary_settings || summarySettingsData;
  memoryRecallSettingsData = result.memory_recall || memoryRecallSettingsData;
  codexModels = (result.codex_models || codexModels).filter(model => typeof model === "string" && model);
  codexModelCapabilities = Array.isArray(result.codex_model_capabilities)
    ? result.codex_model_capabilities
    : codexModelCapabilities;
  updateModelPill();
}

function codexCapability(model) {
  return codexModelCapabilities.find(item => item.id === model);
}

function reasoningForModel(model) {
  const capability = codexCapability(model);
  const supported = capability?.supported_reasoning_efforts || [];
  const saved = chatModelSettings.reasoning_efforts?.[model];
  if (supported.includes(saved)) return saved;
  return supported.includes(capability?.default_reasoning_effort)
    ? capability.default_reasoning_effort
    : "";
}

function activeExternalProfile(provider) {
  const config = settingsData.find(item => item.provider_id === provider);
  return config?.profiles?.find(item => item.id === config.active_profile_id) || (config?.active_profile_id ? {id: config.active_profile_id, display_name: "已删除，请重新选择"} : config);
}

function activeChatModel() {
  if (providerId === "codex") {
    const model = chatModelSettings.resolved_model || chatModelSettings.default_model || chatModelSettings.model || "Codex";
    const capability = codexCapability(model);
    return {
      provider_id: "codex",
      model,
      display_name: capability?.display_name || model,
      provider_label: "Codex",
      reasoning_effort: reasoningForModel(model),
    };
  }
  const profile = activeExternalProfile(providerId);
  const route = ROUTES.find(([id]) => id === providerId);
  return {
    provider_id: providerId,
    profile_id: profile?.id || "",
    model: profile?.model || "",
    display_name: profile?.display_name || profile?.model || (providerId === "claude_code_cli" ? "Claude Code 默认" : "模型默认"),
    provider_label: route?.[1] || providerId,
    reasoning_effort: providerId === "siwc" ? profile?.reasoning_effort || profile?.default_reasoning_effort || "" : "",
  };
}

function updateModelPill() {
  if (!modelPillLabel) return;
  const selected = activeChatModel();
  const effort = selected.reasoning_effort ? REASONING_LABELS[selected.reasoning_effort] || selected.reasoning_effort : "默认";
  const label = `${selected.display_name} · ${localCliHint(selected.provider_id) || effort}`;
  modelPillLabel.textContent = label;
  document.querySelector("#modelPill").title = label;
}

function modelConnectionLabel(config, profile) {
  if (profile.connection_name) return profile.connection_name;
  try { return new URL(profile.base_url).host; } catch { return profile.base_url; }
}

const MODEL_KIND_LABELS = { llm: "对话", embedding: "向量检索", reranker: "重排" };

function siwcModelLabel(profile) {
  const status = [];
  if (profile.visibility === "hide") status.push("服务端隐藏");
  if (profile.supported_in_api === false) status.push("目录标记不支持 API");
  else if (profile.supported_in_api !== true) status.push("API 支持未声明");
  return [profile.display_name || profile.model, ...status].join(" · ");
}

function siwcModelOptions(profiles) {
  return [false, true].flatMap(hidden => {
    const items = profiles.filter(profile => (profile.visibility === "hide") === hidden);
    if (!items.length) return [];
    const group = document.createElement("optgroup");
    group.label = hidden ? "服务端隐藏模型" : "服务端模型目录";
    group.append(...items.map(profile => new Option(siwcModelLabel(profile), profile.id)));
    return [group];
  });
}

function availableChatModels(purpose = "chat") {
  // Codex retains its existing discovery rules; SIWC uses the full service catalog below.
  const configured = purpose === "chat" ? [
    chatModelSettings.resolved_model, chatModelSettings.default_model,
    ...Object.keys(chatModelSettings.reasoning_efforts || {}),
  ].filter(model => codexCapability(model)) : [];
  const models = [...new Set([...codexModels, ...configured])];
  const items = (localCliHint("codex") ? [] : models).map(model => {
    const capability = codexCapability(model);
    return {
      provider_id: "codex",
      model,
      display_name: capability?.display_name || model,
      provider_label: "Codex",
    };
  });
  for (const config of settingsData.filter(item => !localCliHint(item.provider_id))) {
    if (config.provider_id === "claude_code_cli") {
      if (!config.ready) continue;
      items.push({
        provider_id: config.provider_id,
        model: config.model || "",
        display_name: config.model || "Claude Code 默认",
        provider_label: "Claude Code",
      });
      continue;
    }
    for (const profile of config.profiles || []) {
      if (!profile.model || !(config.provider_id === "siwc" ? config.authorization?.sharing : profile.api_key_configured) || (profile.model_kind && profile.model_kind !== "llm") || (purpose && !(profile.model_purposes || ["chat", "summary", "organizer"]).includes(purpose))) continue;
      items.push({
        provider_id: config.provider_id,
        profile_id: profile.id,
        model: profile.model,
        display_name: config.provider_id === "siwc" ? siwcModelLabel(profile) : profile.display_name || profile.model,
        ...(config.provider_id === "siwc" ? {visibility: profile.visibility, supported_in_api: profile.supported_in_api} : {}),
        purpose: profile.purpose,
        provider_label: ROUTES.find(([id]) => id === config.provider_id)?.[1] || config.provider_id,
        connection_label: modelConnectionLabel(config, profile),
        connection_id: profile.connection_id || profile.id,
      });
    }
  }
  return items;
}

function textModelSelection(value) {
  return value === "follow"
    ? {model_provider: "follow", model: "", profile_id: ""}
    : JSON.parse(value);
}

function renderTextModelSelect(field, settings, followLabel, items = availableChatModels(null)) {
  const selection = item => JSON.stringify({
    model_provider: item.provider_id,
    model: item.profile_id ? "" : item.model || "",
    profile_id: item.profile_id || "",
  });
  field.replaceChildren(new Option(followLabel, "follow"), ...items.map(item =>
    new Option([item.display_name, item.connection_label || item.provider_label].filter(Boolean).join(" · "), selection(item)),
  ));
  const provider = settings.model_provider || "follow";
  if (provider === "follow") {
    field.value = "follow";
    return;
  }
  const matched = items.find(item => item.provider_id === provider
    && (item.profile_id || "") === (settings.profile_id || "")
    && ((!settings.model && settings.profile_id) || (item.model || "") === (settings.model || "")));
  const selected = matched ? selection(matched) : JSON.stringify({
    model_provider: provider, model: settings.model || "", profile_id: settings.profile_id || "",
  });
  if (![...field.options].some(option => option.value === selected)) {
    field.append(new Option(settings.model ? `先前选择 · ${settings.model}` : "先前选择的模型", selected));
  }
  field.value = selected;
}

function renderSummaryModelSettings() {
  const field = document.querySelector("#summaryModelSelect");
  if (field) renderTextModelSelect(field, summarySettingsData, "跟随当前会话模型", availableChatModels("summary"));
}

document.querySelector("#saveSummaryModel").addEventListener("click", async () => {
  const button = document.querySelector("#saveSummaryModel");
  const field = document.querySelector("#summaryModelSelect");
  const notice = document.querySelector("#summaryModelNotice");
  button.disabled = true;
  notice.textContent = "正在保存摘要模型…";
  try {
    const selection = textModelSelection(field.value);
    // Read the latest settings so this selection never overwrites rules
    // saved from the separate memory-summary screen.
    const original = await fetch(`${API}/app/settings/summary`);
    const originalData = await original.json();
    if (!original.ok) throw new Error(originalData.error || "无法读取摘要设置");
    const response = await fetch(`${API}/app/settings/summary`, {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...originalData.summary, ...selection}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || result.detail || "保存失败");
    summarySettingsData = result.summary;
    renderSummaryModelSettings();
    notice.textContent = "已保存摘要专用模型。之后生成摘要时生效。";
  } catch (error) {
    notice.textContent = "保存失败：" + error.message;
  } finally {
    button.disabled = false;
  }
});

function isActiveChatModel(item, active) {
  if (item.provider_id !== active.provider_id) return false;
  if (item.provider_id === "codex") return item.model === active.model;
  return item.profile_id ? item.profile_id === active.profile_id : item.model === active.model;
}

function renderModelSheet(filter = "") {
  const active = activeChatModel();
  const items = availableChatModels();
  const query = filter.trim().toLocaleLowerCase("zh-CN");
  const groups = new Map();
  for (const item of items) {
    const hidden = item.provider_id === "siwc" && item.visibility === "hide";
    const key = (item.connection_id ? `${item.provider_id}:${item.connection_id}` : item.provider_id) + (hidden ? ":hidden" : "");
    if (!groups.has(key)) groups.set(key, {label: (item.connection_label || item.provider_label) + (hidden ? " · 服务端隐藏" : ""), items: []});
    groups.get(key).items.push(item);
  }
  if (!groups.has(modelProviderFilter)) modelProviderFilter = "";
  const capability = active.provider_id === "codex" ? codexCapability(active.model) : active.provider_id === "siwc" ? activeExternalProfile("siwc") : null;
  const efforts = capability?.supported_reasoning_efforts || [];
  const signature = JSON.stringify([query, active, items, efforts, modelProviderFilter]);
  if (signature === modelSheetSignature) return;
  modelSheetSignature = signature;
  const filters = document.querySelector("#modelProviderFilters");
  const scroll = filters.scrollLeft;
  filters.replaceChildren(...[["", "全部"], ...Array.from(groups, ([key, group]) => [key, group.label])].map(([key, label]) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `reasoning-choice${key === modelProviderFilter ? " selected" : ""}`;
    button.textContent = label;
    button.setAttribute("aria-pressed", String(key === modelProviderFilter));
    button.addEventListener("click", () => {
      modelProviderFilter = key;
      renderModelSheet(document.querySelector("#modelSearch").value);
      document.querySelector("#modelChoiceList").scrollTop = 0;
    });
    return button;
  }));
  filters.scrollLeft = scroll;
  const list = document.querySelector("#modelChoiceList");
  list.replaceChildren();
  for (const [key, group] of groups) {
    if (modelProviderFilter && key !== modelProviderFilter) continue;
    const visible = group.items.filter(item => `${item.display_name} ${item.model} ${item.provider_label} ${group.label}`.toLocaleLowerCase("zh-CN").includes(query));
    if (!visible.length) continue;
    const section = document.createElement("div");
    section.className = "model-picker-group";
    section.role = "group";
    section.setAttribute("aria-label", group.label);
    const heading = document.createElement("div");
    heading.className = "model-picker-heading";
    const name = document.createElement("span");
    name.textContent = group.label;
    const count = document.createElement("span");
    count.textContent = `${visible.length} 个模型`;
    heading.append(name, count);
    section.append(heading);
    for (const item of visible) {
      const button = document.createElement("button");
      const selected = isActiveChatModel(item, active);
      button.type = "button";
      button.className = "model-choice";
      button.dataset.cp = "tiny";
      button.setAttribute("role", "option");
      button.setAttribute("aria-selected", String(selected));
      button.innerHTML = `<span><strong></strong></span><span class="model-check" aria-hidden="true">${selected ? "✓" : ""}</span>`;
      button.querySelector("strong").textContent = item.display_name;
      button.addEventListener("click", () => selectChatModel(item, button));
      section.append(button);
    }
    list.append(section);
  }
  if (!list.childElementCount) list.textContent = query ? "没有匹配的模型。" : "还没有已配置且可用的模型。";

  const reasoning = document.querySelector("#reasoningChoices");
  const hint = document.querySelector("#reasoningHint");
  if (!efforts.length) {
    hint.textContent = active.provider_id === "codex"
      ? "暂时没有可靠的模型能力信息，将使用模型默认值。"
      : active.provider_id === "siwc" ? "服务端目录未声明该模型的思考档位，将使用服务端默认值。"
      : "这个 Provider 暂未接入可验证的思考强度，保持模型默认。";
    const button = document.createElement("button");
    button.type = "button";
    button.disabled = true;
    button.className = "reasoning-choice selected";
    button.textContent = "模型默认";
    reasoning.replaceChildren(button);
    return;
  }
  hint.textContent = active.provider_id === "siwc"
    ? `仅显示目录为 ${active.display_name} 声明的档位，下一轮生效；实际调用权限以服务端返回为准。`
    : `仅显示 ${active.display_name} 实际支持的档位，选择将在下一轮回复生效。`;
  reasoning.replaceChildren(...efforts.map(effort => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `reasoning-choice${effort === active.reasoning_effort ? " selected" : ""}`;
    button.dataset.cp = "tiny";
    button.dataset.reasoningEffort = effort;
    button.setAttribute("aria-pressed", String(effort === active.reasoning_effort));
    button.textContent = REASONING_LABELS[effort] || effort;
    button.addEventListener("click", () => saveReasoningEffort(effort, button));
    return button;
  }));
}

async function switchChatProvider(item) {
  if (item.provider_id === "codex") {
    const response = await fetch(`${API}/app/settings/chat-model`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: item.model }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "模型切换失败");
    chatModelSettings = result.chat_model;
  }
  if (["anthropic_compatible", "openai_compatible", "siwc"].includes(item.provider_id) && item.profile_id) {
    const response = await fetch(`${API}/app/settings/claude/${item.provider_id}/profiles/${item.profile_id}/use`, { method: "POST" });
    if (!response.ok) throw new Error("模型配置切换失败。");
    settingsData = (await response.json()).claude;
  }
  if (conversationBound && item.provider_id !== providerId) {
    const response = await fetch(`${API}/app/conversations/${encodeURIComponent(conversationId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider_id: item.provider_id }),
    });
    if (!response.ok) throw new Error(response.status === 409 ? "正在回复，请稍后再切换模型。" : "聊天通道切换失败。");
  }
  const nextAgent = ROUTES.find(([id]) => id === item.provider_id)?.[2] || "codex";
  setRoute(nextAgent, item.provider_id, conversationBound);
}

let modelSwitchPending = false;

async function selectChatModel(item, button) {
  if (modelSwitchPending) return;
  modelSwitchPending = true;
  button.disabled = true;
  try {
    await switchChatProvider(item);
    renderModelSheet(document.querySelector("#modelSearch").value);
    if(currentView()==="settings"&&activeSettingsCategory==="model")renderModelConnectionOverview();
  } catch (error) {
    showMemoryToast(error.message, true, 2600);
  } finally {
    modelSwitchPending = false;
    button.disabled = false;
  }
}

async function saveReasoningEffort(effort, button) {
  if (modelSwitchPending) return;
  modelSwitchPending = true;
  const active = activeChatModel();
  const previous = active.provider_id === "siwc" ? active.reasoning_effort : chatModelSettings.reasoning_effort;
  button.disabled = true;
  try {
    if (active.provider_id === "siwc") {
      await siwcRequest("/reasoning", "PUT", {model: active.model, effort});
    } else {
      const response = await fetch(`${API}/app/settings/chat-model`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reasoning_effort: effort }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "思考强度保存失败");
      chatModelSettings = result.chat_model;
    }
    updateModelPill();
    renderModelSheet(document.querySelector("#modelSearch").value);
    // Selection only changes after the server confirms it; the library watcher has a short window.
    const choices = [...document.querySelectorAll("#reasoningChoices [data-reasoning-effort]")];
    const oldChoice = choices.find(choice => choice.dataset.reasoningEffort === previous);
    const newChoice = choices.find(choice => choice.getAttribute("aria-pressed") === "true");
    window.CaramelPudding?.flow(oldChoice, newChoice);
  } catch (error) {
    showMemoryToast(error.message, true, 2600);
  } finally {
    modelSwitchPending = false;
    button.disabled = false;
  }
}

async function refreshModelPickerSettings() {
  const response = await fetch(`${API}/app/settings`);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "模型列表不可用");
  applySettingsPayload(result);
}

async function openModelSheet() {
  document.querySelector("#modelSearch").value = "";
  modelProviderFilter = "";
  renderModelSheet();
  showSurfaceDialog(modelSheet, modelPill);
  try {
    await refreshModelPickerSettings();
    renderModelSheet();
  } catch (error) {
    modelSheetSignature = null;
    document.querySelector("#modelChoiceList").textContent = `模型列表读取失败：${error.message}`;
  }
}

function showSettingsCategory(category = "") {
  if (category === "capabilities" && !capabilityData) loadCapabilityCenter();
  if (category === "capability-input") renderCapabilityInput();
  if (category === "voice") voiceSettings.load();
  if (category === "imagen") loadImageProfiles();
  if (category === "advanced") {
    loadUsageSettings();
    loadBackgroundModelCalls();
    refreshReplyDiagnostics();
  }
  if (category === "updates") loadMobileUpdates();
  if(currentView()==="settings")settleSurfaceTransition();
  const previous=activeSettingsCategory;
  if(currentView()==="settings"&&category!==previous)navigateSubpage({...captureHomePage("settings"),category});
  const view = document.querySelector("#settingsView");
  settingsScrollPositions.set(previous, view.scrollTop);
  const direction = !category || (category === "capabilities" && previous === "capability-input") || (category==="connections"&&["model","voice","imagen"].includes(previous)) ? "back" : "forward";
  const update = () => {
    activeSettingsCategory = category;
    document.querySelector("#settingsCategories").classList.toggle("hidden", Boolean(category));
    document.querySelectorAll("[data-settings-category]").forEach(section => {
      section.classList.toggle("hidden", section.dataset.settingsCategory !== category
        || (section.id==="summaryModelSettings"&&(modelManagerKind!=="llm"||modelManagerMode!=="use")));
    });
    document.querySelector("#settingsTitle").textContent = SETTINGS_TITLES[category] || "设置";
    document.querySelector("#settingsHome").setAttribute("aria-label", category === "capability-input" ? "返回能力中心" : category === "model" && settingsReturnView === "memory" ? "返回记忆配置" : ["model", "voice", "imagen"].includes(category) ? "返回连接与服务" : category ? "返回设置" : settingsReturnView === "chat" ? "返回聊天" : "回家");
    view.scrollTop = settingsScrollPositions.get(category) || 0;
  };
  if (currentView() === "settings" && previous!==category && !view.classList.contains("hidden")) transitionSurface(update,{direction,target:view});
  else update();
}

const memoryRecallForm = document.querySelector("#memoryRecallForm");
const recallModelFields = ["embedding", "reranker"];
const recallNumberFields = ["min_relevance", "token_budget", "timeout_ms"];

function syncRelativeRecallMargin() {
  const fields = memoryRecallForm.elements;
  document.querySelector("#relativeRecallMargin").classList.toggle("hidden", !fields.relative_enabled.checked);
  fields.relative_margin.disabled = !fields.relative_enabled.checked;
}
memoryRecallForm?.elements.relative_enabled?.addEventListener("change", syncRelativeRecallMargin);

document.querySelector("#resetRecallSimilarity")?.addEventListener("click", () => {
  const field = memoryRecallForm.elements.min_relevance;
  field.value = field.defaultValue;
  const margin = memoryRecallForm.elements.relative_margin;
  margin.value = margin.defaultValue;
  document.querySelector("#memoryRecallStatus").textContent = "已恢复默认阈值，请保存设置";
});

async function loadMemoryRecallSettings() {
  const fieldset = memoryRecallForm.querySelector("fieldset");
  const status = document.querySelector("#memoryRecallStatus");
  fieldset.disabled = true;
  status.textContent = "加载中…";
  try {
    const response = await fetch(`${API}/app/settings/memory-recall`);
    if (!response.ok) throw new Error("读取记忆检索设置失败");
    const { memory_recall: saved, connections } = await response.json();
    memoryRecallSettingsData = saved;
    const fields = memoryRecallForm.elements;
    fields.enabled.checked = saved.enabled;
    fields.scope.value = saved.scope;
    fields.relative_enabled.checked = saved.relative_enabled !== false;
    fields.relative_margin.value = saved.relative_margin ?? .05;
    syncRelativeRecallMargin();
    recallNumberFields.forEach(key => { fields[key].value = saved[key]; });
    for (const key of recallModelFields) {
      renderRecallModelSelect(fields[key], key, saved[key], connections);
    }
    fieldset.disabled = false;
    status.textContent = "";
  } catch (error) { status.textContent = error.message; }
}

function renderRecallModelSelect(field, kind, stored, connections) {
  const routeValue = (item, model = "") => JSON.stringify({
    provider: item.provider, profile_id: item.profile_id || "", model,
  });
  const choices = connections.filter(connection => connection.model_kind === kind);
  field.replaceChildren(
    new Option(kind === "embedding" ? "仅字面检索" : "关闭 · 使用本地排序", ""),
    ...choices.map(connection => new Option(memoryModelOptionLabel(connection), routeValue(connection))),
  );
  if (!stored) return;
  const match = choices.find(connection => connection.provider === stored.provider
    && connection.profile_id === (stored.profile_id || "") && (!stored.model || connection.model === stored.model));
  const value = routeValue(stored, stored.model || "");
  if (!match || stored.model) field.append(new Option(stored.model ? `先前选择 · ${stored.model}` : "先前选择的模型", value));
  field.value = value;
}

memoryRecallForm?.addEventListener("submit", async event => {
  event.preventDefault();
  const fields = memoryRecallForm.elements;
  const fieldset = memoryRecallForm.querySelector("fieldset");
  const status = document.querySelector("#memoryRecallStatus");
  const settings = { enabled: fields.enabled.checked, scope: fields.scope.value, relative_enabled: fields.relative_enabled.checked };
  settings.relative_margin = Number.isFinite(fields.relative_margin.valueAsNumber) ? fields.relative_margin.valueAsNumber : memoryRecallSettingsData.relative_margin ?? .05;
  for (const key of recallNumberFields) settings[key] = fields[key].valueAsNumber;
  for (const key of recallModelFields) {
    settings[key] = fields[key].value ? JSON.parse(fields[key].value) : null;
  }
  fieldset.disabled = true;
  status.textContent = "正在保存…";
  try {
    const response = await fetch(`${API}/app/settings/memory-recall`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "保存失败，请检查设置");
    memoryRecallSettingsData = result.memory_recall;
    status.textContent = "已保存";
  } catch (error) { status.textContent = error.message; }
  finally { fieldset.disabled = false; }
});

function renderModelConnectionOverview() {
  const summary = document.querySelector("#modelCurrentSummary");
  const cards = document.querySelector("#modelSavedProfiles");
  if (!summary || !cards) return;
  const active = activeChatModel();
  const activeConfig = settingsData.find(item => item.provider_id === providerId);
  const activeProfile = activeConfig?.profiles?.find(profile => profile.id === activeConfig.active_profile_id);
  const activeRoute = ROUTES.find(([id]) => id === (activeProfile?.protocol || providerId));
  const activeName = providerId === "codex" ? "Codex 本地"
    : providerId === "claude_code_cli" ? "Claude Code CLI"
    : activeProfile ? modelConnectionLabel(activeConfig, activeProfile) : activeConfig?.base_url || "未配置";
  const currentRecall = memoryRecallSettingsData[modelManagerKind];
  const recallConfig = settingsData.find(item => item.provider_id === currentRecall?.provider);
  const recallProfile = recallConfig?.profiles?.find(item => item.id === currentRecall.profile_id);
  const recallModel = currentRecall?.model || recallProfile?.model;
  document.querySelector("#modelCurrentTitle").textContent = `当前${MODEL_KIND_LABELS[modelManagerKind]}使用`;
  document.querySelector("#summaryModelSettings").classList.toggle("hidden",activeSettingsCategory!=="model"||modelManagerKind!=="llm"||modelManagerMode!=="use");
  setModelManagerMode(modelManagerMode,false);
  const disable = document.querySelector("#disableRecallModel");
  disable.classList.toggle("hidden", !currentRecall);
  disable.disabled = modelSwitchPending;
  document.querySelectorAll("[data-model-kind]").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.modelKind === modelManagerKind));
  });
  const fields = modelManagerKind === "llm" ? [
    ["接入类型", activeRoute?.[1] || providerId],
    ["当前连接", activeName],
    ["当前模型", localCliHint(providerId) || active.display_name || "默认模型"],
  ] : [
    ["当前模型", recallModel || (currentRecall ? "先前保存的配置" : "未启用")],
    ["当前连接", recallProfile ? modelConnectionLabel(recallConfig, recallProfile) :
      ROUTES.find(([id]) => id === currentRecall?.provider)?.[1]],
  ];
  summary.replaceChildren();
  for (const [label, value] of fields.filter(([, value]) => value)) {
    const field = document.createElement("div");
    field.className = "model-current-field";
    const caption = document.createElement("small");
    caption.textContent = label;
    const content = document.createElement("strong");
    content.textContent = value;
    field.append(caption, content);
    summary.append(field);
  }
  const selectedProvider = settingsProvider.value;
  const selectedProfile = document.querySelector("#settingsProfile").value;
  const profiles = [];
  const connections = new Map();
  for (const [id, label] of ROUTES) {
    if (id === "siwc") {
      if (modelManagerKind === "llm" || modelManagerMode === "manage") profiles.push({provider:id, type:label, id:"", name:"ChatGPT 订阅 · SIWC", sub:settingsData.find(item => item.provider_id === id)?.authorization?.sharing ? "已授权 · 管理模型和推理级别" : "登录或重新授权", current:providerId === id});
    } else if (["openai_compatible", "anthropic_compatible"].includes(id)) {
      const saved = settingsData.find(item => item.provider_id === id);
      for (const profile of saved?.profiles || []) {
        if (modelManagerMode === "use" && (profile.model_kind || "llm") !== modelManagerKind) continue;
        const connectionId = id + ":" + (profile.connection_id || profile.id);
        connections.set(connectionId, modelConnectionLabel(saved, profile));
        profiles.push({ provider: id, type: label, id: profile.id, connectionId, protocol: profile.protocol || id, connectionKey: profile.connection_id || profile.id, chatEnabled: (profile.model_purposes || ["chat"]).includes("chat"), baseUrl: profile.base_url, providerGroup: profile.provider_group || `url:${profile.base_url}`, providerName: modelConnectionLabel(saved, profile),
          name: profile.display_name || profile.model || "未命名模型",
          sub: [(profile.model_kind || "llm") === "llm" ? (profile.model_purposes || ["chat", "summary", "organizer"]).map(p => ({chat:"对话", summary:"摘要", organizer:"自动整理"})[p]).join(" · ") : MODEL_KIND_LABELS[profile.model_kind], profile.purpose].filter(Boolean).join(" · "),
          current: modelManagerKind === "llm" ? providerId === id && saved.active_profile_id === profile.id
            : currentRecall?.provider === id && recallProfile?.id === profile.id && (!currentRecall.model || currentRecall.model === profile.model) });
      }
    } else if(modelManagerKind==="llm"||modelManagerMode==="manage"){
      const hint = localCliHint(id);
      if (id === "claude_code_cli" && localCliStatus?.[id] === "missing") continue;
      profiles.push({ provider: id, type: label, id: "",
        name: id === "codex" ? "Codex 本地" : "Claude Code CLI",
        sub: hint || (id === "codex" ? (chatModelSettings.resolved_model || chatModelSettings.model || chatModelSettings.default_model || "默认模型") : "本机连接"),
        current: providerId === id && !hint });
    }
  }
  document.querySelector("#modelProfileCount").textContent = `${connections.size} 个 API 连接 · ${profiles.length} 个选项`;
  const groups = new Map();
  for (const profile of profiles) {
    const selected = modelManagerMode==="use"?profile.current:selectedProvider===profile.provider
      && (!["openai_compatible", "anthropic_compatible"].includes(profile.provider)
        || selectedProfile === profile.id);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "model-profile-card" + (selected ? " selected" : "");
    button.dataset.cp = "pudding";
    button.setAttribute("aria-pressed", String(selected));
    if (modelManagerMode === "use" && modelManagerKind === "llm" && profile.id && !profile.chatEnabled) {
      button.disabled = true;
      button.title = "此模型未启用对话用途";
    }
    const type = document.createElement("span");
    type.className = "model-profile-type";
    type.textContent = profile.type;
    const name = document.createElement("strong");
    name.textContent = profile.name;
    const sub = document.createElement("small");
    sub.textContent = profile.sub || "";
    button.append(name);
    if (!profile.id) button.prepend(type);
    if (profile.sub) button.append(sub);
    if (profile.current) {
      const status = document.createElement("span");
      status.className = "model-profile-current";
      status.textContent = "正在使用";
      button.append(status);
    }
    button.addEventListener("click",async()=>{
      if(settingsProvider.disabled||modelSwitchPending)return;
      if(modelManagerMode==="use"){
        if(profile.provider==="codex"){await openModelSheet();return;}
        if(profile.provider==="siwc"){openModelEditor("siwc");return;}
        modelSwitchPending=true;button.disabled=true;
        const status=document.querySelector("#modelSelectionStatus");
        try{
          const hint=localCliHint(profile.provider);if(hint)throw Error(hint);
          if(modelManagerKind==="llm"){await switchChatProvider({provider_id:profile.provider,profile_id:profile.id});status.textContent="已切换，下一条回复生效";}
          else await saveRecallModelSelection(modelManagerKind,{provider:profile.provider,profile_id:profile.id,model:""});
        }catch(error){status.textContent=error.message;}
        finally{modelSwitchPending=false;renderModelConnectionOverview();}
        return;
      }
      openModelEditor(profile.provider,profile.id);
    });
    const groupId = profile.connectionId || "";
    if (!groups.has(groupId)) {
      const group=document.createElement(modelManagerMode==="manage"?"details":"section");group.className="model-connection-group";
      const heading=document.createElement(modelManagerMode==="manage"?"summary":"p");
      heading.className = "muted";
      heading.textContent = modelManagerMode === "manage" && profile.id ? [ROUTES.find(([id]) => id === profile.protocol)?.[1] || profile.protocol, profile.baseUrl].join(" · ") : connections.get(groupId) || "本机模型";
      const grid = document.createElement("div");
      grid.className = "model-saved-profiles";
      group.append(heading, grid);
      if (modelManagerMode === "manage" && profile.id) {
        group.append(modelDeleteButton("删除 API 连接", profile.provider, "connection", profile.connectionKey));
      }
      groups.set(groupId, { group, grid, protocol: profile.protocol, providerGroup: profile.providerGroup, providerName: profile.providerName, provider: profile.provider });
    }
    const row = document.createElement("div");
    row.className = "model-profile-row";
    row.append(button);
    if (profile.id) row.append(modelDeleteButton("删除模型", profile.provider, "model", profile.id));
    groups.get(groupId).grid.append(row);
  }
  cards.replaceChildren();
  if (modelManagerMode === "manage") {
    const providers = new Map();
    for (const item of groups.values()) {
      if (!item.providerGroup) continue;
      if (!providers.has(item.providerGroup)) providers.set(item.providerGroup, []);
      providers.get(item.providerGroup).push(item);
    }
    for (const [identifier, members] of providers) {
      const section = document.createElement("details");
      section.className = "model-connection-group";
      const heading = document.createElement("summary");
      heading.textContent = members[0].providerName;
      section.append(heading, ...members.map(item => item.group), modelDeleteButton("删除整组服务商", members[0].provider, "group", identifier));
      cards.append(section);
    }
    cards.append(...[...groups.values()].filter(item => !item.protocol).map(item => item.group));
  } else cards.append(...Array.from(groups.values(), item => item.group));
  if (!profiles.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "暂无此用途的模型";
    cards.append(empty);
  }
  const isNew = ["openai_compatible", "anthropic_compatible"].includes(selectedProvider) && !selectedProfile;
  const add = document.querySelector("#modelNewConfig");
  add.textContent="＋ 添加 API 连接或模型";
  add.setAttribute("aria-pressed", String(isNew));
  const selected = settingsData.find(item => item.provider_id === selectedProvider)
    ?.profiles?.find(profile => profile.id === selectedProfile);
  const useButton = document.querySelector("#useProvider");
  useButton.classList.toggle("hidden", isNew);
  useButton.textContent = selected?.model_kind && selected.model_kind !== "llm"
    ? `设为${MODEL_KIND_LABELS[selected.model_kind]}模型` : "切换对话到此模型";
  useButton.disabled = (selectedProvider === "siwc" && (!selected || !settingsData.find(item => item.provider_id === "siwc")?.authorization?.sharing)) || settingsProvider.disabled || modelSwitchPending || isNew || Boolean(localCliHint(selectedProvider)) || (selected?.model_kind === "llm" && !(selected.model_purposes || ["chat"]).includes("chat"));
}

function modelDeleteButton(label, provider, scope, identifier) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "secondary-button model-delete-button";
  button.textContent = label;
  button.addEventListener("click", async () => {
    if (modelSwitchPending || settingsProvider.disabled) return;
    modelSwitchPending = true;
    try {
      const url = `${API}/app/settings/claude/${provider}`;
      const preview = await fetch(`${url}/deletion?${new URLSearchParams({scope, identifier})}`);
      const data = await preview.json();
      if (!preview.ok) throw new Error(data.error || "读取删除范围失败");
      const descriptions = data.items.map(item => `${item.connection_name} · ${item.name}${item.uses.length ? `（正在配置使用：${item.uses.join("、")}）` : ""}`);
      if (!confirm(`${label}，共 ${data.items.length} 个模型？\n${descriptions.join("\n")}\n删除后，引用这些模型的配置将不可用，需要手动重新选择模型。历史对话、记忆和费用记录保留。`)) return;
      const response = await fetch(url, {method: "DELETE", headers: {"Content-Type": "application/json"}, body: JSON.stringify({scope, identifier, confirmed_ids: data.items.map(item => item.id)})});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "删除失败");
      settingsData = result.claude;
      showProviderFields("");
      updateModelPill();
      renderSummaryModelSettings();
      showMemoryToast("已删除所选配置");
    } catch (error) { showMemoryToast(error.message, true); }
    finally { modelSwitchPending = false; renderModelConnectionOverview(); }
  });
  return button;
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

function currentChatModel() {
  return document.querySelector("#chatModelManualRow").classList.contains("hidden")
    ? document.querySelector("#chatModelSelect").value
    : document.querySelector("#chatModel").value.trim();
}

function showChatModelInput(manual, value = "") {
  document.querySelector("#chatModelSelectRow").classList.toggle("hidden", manual);
  document.querySelector("#chatModelManualRow").classList.toggle("hidden", !manual);
  const toggle = document.querySelector("#toggleChatModelInput");
  toggle.classList.toggle("hidden", codexModels.length === 0);
  toggle.textContent = manual ? "使用模型列表" : "手动输入模型 ID";
  if (manual) {
    document.querySelector("#chatModel").value = value;
  } else {
    document.querySelector("#chatModelSelect").value = value;
  }
}

function showChatModelSettings(preferredModel = chatModelSettings.model || "") {
  const defaultModel = chatModelSettings.default_model || "当前 Codex 默认模型";
  const models = [...new Set(codexModels.filter(Boolean))];
  const preferredMissing = preferredModel && !models.includes(preferredModel);
  if (preferredMissing) models.unshift(preferredModel);
  const defaultOption = document.createElement("option");
  defaultOption.value = "";
  defaultOption.textContent = `默认（${defaultModel}）`;
  const options = models.map(model => {
    const option = document.createElement("option");
    option.value = model;
    option.textContent = preferredMissing && model === preferredModel
      ? `${model}（当前模型）`
      : model;
    return option;
  });
  document.querySelector("#chatModelSelect").replaceChildren(defaultOption, ...options);
  if (models.length) {
    showChatModelInput(false, preferredModel);
    document.querySelector("#chatModelMessage").textContent = "";
  } else {
    showChatModelInput(true, preferredModel);
    document.querySelector("#chatModelMessage").textContent = "本机模型列表暂不可用，可手动输入模型 ID，留空则沿用默认模型。";
  }
}

function showProviderFields(profileId) {
  apiKey.value = "";
  const provider = settingsProvider.value;
  const api = ["anthropic_compatible", "openai_compatible"].includes(provider);
  document.querySelector("#codexStreamRow").classList.toggle("hidden", provider !== "codex");
  document.querySelector("#claudeStreamRow").classList.toggle("hidden", provider !== "claude_code_cli");
  document.querySelector("#apiFields").classList.toggle("hidden", !api);
  document.querySelector("#codexModelFields").classList.toggle("hidden", provider !== "codex");
  if (provider === "codex") showChatModelSettings();
  const config = settingsData.find(item => item.provider_id === provider);
  const profiles = config?.profiles || [];
  const profileOptions = profiles.map(profile => {
    const option = document.createElement("option");
    option.value = profile.id;
    let host = profile.base_url;
    try { host = new URL(profile.base_url).host; } catch {}
    option.textContent = `${profile.connection_name || host} · ${profile.display_name || profile.model}`;
    return option;
  });
  const newOption = document.createElement("option");
  newOption.value = "";
  newOption.textContent = "＋ 新配置";
  document.querySelector("#settingsProfile").replaceChildren(...profileOptions, newOption);
  document.querySelector("#settingsProfile").value = profileId ?? config?.active_profile_id ?? "";
  showProfileFields();
  document.querySelector("#siwcFields").classList.toggle("hidden", provider !== "siwc");
  if (provider === "siwc") renderSIWC();
  settingsMessage.textContent = "";
}

let sourceModelProfileId = "";
const apiModelId = document.querySelector("#apiModelId");
const apiConnectionProtocol = document.querySelector("#apiConnectionProtocol");
const apiModelKind = document.querySelector("#apiModelKind");
const purposeButtons = [...document.querySelectorAll("[data-model-purpose]")];
apiConnectionProtocol.addEventListener("change", () => {
  document.querySelector("#apiPrefixCacheRow").classList.toggle("hidden", apiConnectionProtocol.value !== "anthropic_compatible");
});
apiModelKind.addEventListener("change", () => document.querySelector("#apiTextPurposes").classList.toggle("hidden", apiModelKind.value !== "llm"));
for (const button of purposeButtons) button.addEventListener("click", () => button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true")));
const addConnectionModel = document.querySelector("#addConnectionModel");
const sharedModelConnection = document.querySelector("#apiSharedConnection");

function modelConnectionOptions() {
  const connections = new Map();
  for (const config of settingsData) {
    if (!isExternalProvider(config.provider_id)) continue;
    for (const profile of config.profiles || []) {
      if (!profile.api_key_configured || !profile.base_url) continue;
      const value = `${config.provider_id}:${profile.connection_id || profile.id}`;
      if (!connections.has(value)) connections.set(value, {config, profile});
    }
  }
  return connections;
}

function selectSharedModelConnection(value) {
  const shared = modelConnectionOptions().get(value);
  sourceModelProfileId = shared?.profile.id || "";
  if (shared) settingsProvider.value = shared.config.provider_id;
  const baseUrl = document.querySelector("#baseUrl");
  baseUrl.value = shared?.profile.base_url || "";
  baseUrl.readOnly = Boolean(shared);
  document.querySelector("#apiConnectionName").value = shared?.profile.connection_name || "";
  document.querySelector("#apiConnectionFields").classList.toggle("hidden", Boolean(shared));
  apiConnectionProtocol.value = shared?.profile.protocol || settingsProvider.value;
  document.querySelector("#apiPrefixCacheRow").classList.toggle("hidden", apiConnectionProtocol.value !== "anthropic_compatible");
  document.querySelector("#apiPrefixCacheEnabled").checked = shared?.profile.prefix_cache_enabled !== false;
  document.querySelector("#settingsProviderRow").classList.toggle("hidden", Boolean(shared));
  document.querySelector("#modelConnectionInfo").textContent = shared ? modelConnectionLabel(shared.config, shared.profile) : "";
  document.querySelector("#saveSettings").textContent = shared ? "保存新模型" : "保存连接和模型";
  apiKey.value = "";
  apiKey.disabled = Boolean(shared);
}

function showProfileFields() {
  document.querySelector("#siwcFields").classList.toggle("hidden", settingsProvider.value !== "siwc");
  document.querySelector("#saveSettings").classList.toggle("hidden", settingsProvider.value === "siwc");
  if (settingsProvider.value === "siwc") {
    document.querySelector("#settingsProviderRow").classList.remove("hidden");
    document.querySelector("#modelEditTitle").textContent = "ChatGPT 订阅授权";
    renderSIWC();
    renderModelConnectionOverview();
    return;
  }
  sourceModelProfileId = "";
  apiKey.value = "";
  const config = settingsData.find(item => item.provider_id === settingsProvider.value);
  const profile = config?.profiles?.find(item => item.id === document.querySelector("#settingsProfile").value);
  const baseUrl = document.querySelector("#baseUrl");
  baseUrl.value = profile?.base_url || "";
  document.querySelector("#apiConnectionName").value = profile?.connection_name || "";
  document.querySelector("#apiModelName").value = profile?.display_name || "";
  document.querySelector("#apiModelPurpose").value = profile?.purpose || "";
  apiModelKind.value = profile?.model_kind || modelManagerKind;
  document.querySelector("#apiTextPurposes").classList.toggle("hidden", apiModelKind.value !== "llm");
  for (const button of purposeButtons) button.setAttribute("aria-pressed", String((profile?.model_purposes || ["chat", "summary", "organizer"]).includes(button.dataset.modelPurpose)));
  apiConnectionProtocol.value = profile?.protocol || settingsProvider.value;
  document.querySelector("#apiConnectionProtocolRow").classList.toggle("hidden", !profile);
  document.querySelector("#apiSharedConnectionRow").classList.toggle("hidden", Boolean(profile));
  if (!profile && isExternalProvider(settingsProvider.value)) {
    sharedModelConnection.replaceChildren(new Option("单独配置 URL 和密钥", ""),
      ...Array.from(modelConnectionOptions(), ([value, {config, profile}]) =>
        new Option(`共用 · ${modelConnectionLabel(config, profile)}`, value)));
  }
  document.querySelector("#saveApiConnection").classList.toggle("hidden", !profile);
  document.querySelector("#saveSettings").textContent = profile ? "保存模型配置" : "保存连接和首个模型";
  baseUrl.readOnly = false;
  apiKey.disabled = false;
  document.querySelector("#apiConnectionFields").open = !profile;
  document.querySelector("#apiConnectionFields").classList.remove("hidden");
  document.querySelector("#apiPrefixCacheRow").classList.toggle("hidden", apiConnectionProtocol.value !== "anthropic_compatible");
  document.querySelector("#apiPrefixCacheEnabled").checked = profile?.prefix_cache_enabled !== false;
  document.querySelector("#settingsProviderRow").classList.toggle("hidden", Boolean(profile) || !isExternalProvider(settingsProvider.value));
  document.querySelector("#modelEditTitle").textContent = profile ? `编辑模型 · ${profile.display_name || profile.model}`
    : isExternalProvider(settingsProvider.value) ? "新建 API 连接" : "本机接入设置";
  document.querySelector("#modelConnectionInfo").textContent = profile ? modelConnectionLabel(config, profile) : "";
  apiModelId.value = profile?.model || "";
  addConnectionModel.classList.toggle("hidden", !profile);
  const model = document.querySelector("#apiModel");
  const modelOption = document.createElement("option");
  modelOption.value = profile?.model || "";
  modelOption.textContent = profile?.model || "获取后选择模型";
  model.replaceChildren(modelOption);
  apiKey.placeholder = profile?.api_key_configured ? "已保存，留空保留原 Key" : "输入 API Key";
  document.querySelector("#visionEnabled").checked = profile?.vision_enabled === true;
  document.querySelector("#apiStreamEnabled").checked = profile?.stream_enabled === true;
  renderModelConnectionOverview();
}

async function ensureSelectedProviderVision(filesToSend) {
  const hasImage = filesToSend.some(file => imageType(file));
  if (!hasImage || !isExternalProvider(providerId)) return;
  if (!settingsData.length) {
    const response = await fetch(`${API}/app/settings`);
    if (!response.ok) throw new Error("无法确认当前模型是否支持图片，请稍后重试。");
    settingsData = (await response.json()).claude || [];
  }
  const config = settingsData.find(item => item.provider_id === providerId);
  const profile = config?.profiles?.find(item => item.id === config.active_profile_id);
  if (profile?.vision_enabled !== true) {
    throw new Error("当前模型未配置为支持图片输入，请先在设置中确认。");
  }
}

function isExternalProvider(provider) {
  return ["anthropic_compatible", "openai_compatible"].includes(provider);
}

async function loadSettings() {
  document.querySelector("#useProvider").disabled = true;
  document.querySelector("#saveSettings").disabled = true;
  settingsProvider.disabled = true;
  settingsMessage.textContent = "加载中…";
  loadAvatars().catch(error => {
    document.querySelectorAll("[data-avatar-status]").forEach(node => { node.textContent = `头像读取失败：${error.message}`; });
  });
  try {
    const response = await fetch(`${API}/app/settings`);
    if (!response.ok) throw new Error("设置读取失败，请重新登录或稍后重试。");
    const result = await response.json();
    settingsData = result.claude;
    localCliStatus = result.local_cli ?? null;
    chatModelSettings = result.chat_model || {};
    summarySettingsData = result.summary_settings || {};
    memoryRecallSettingsData = result.memory_recall || {};
    const codexStreamToggle = document.querySelector("#codexStreamEnabled");
    if (codexStreamToggle) codexStreamToggle.checked = chatModelSettings.stream_enabled === true;
    document.querySelector("#claudeStreamEnabled").checked = chatModelSettings.claude_stream_enabled === true;
    codexModels = result.codex_models || [];
    codexModelCapabilities = result.codex_model_capabilities || [];
    updateModelPill();
    document.querySelector("#personalizationText").value = result.personalization?.instructions || "";
    document.querySelector("#personalizationMessage").textContent = "";
    showSettingsProviders();
    renderSummaryModelSettings();
    document.querySelector("#useProvider").disabled = false;
    document.querySelector("#saveSettings").disabled = false;
    settingsProvider.disabled = false;
    renderModelConnectionOverview();
  } catch (error) { settingsMessage.textContent = error.message; }
}
document.querySelector("#personalizationForm").addEventListener("submit", async event => {
  event.preventDefault();
  const button = document.querySelector("#savePersonalization");
  const notice = document.querySelector("#personalizationMessage");
  const instructions = document.querySelector("#personalizationText").value;
  button.disabled = true;
  notice.textContent = "正在保存…";
  try {
    const response = await fetch(`${API}/app/settings/personalization`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instructions }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || result.detail || "保存失败");
    notice.textContent = "已保存，下一轮回复生效。";
  } catch (error) {
    notice.textContent = `保存失败：${error.message}`;
  } finally {
    button.disabled = false;
  }
});

function avatarOwnerLabel(owner) {
  return owner === "sienna" ? "Sienna" : "Lucien";
}

function applyAvatarPayload(payload) {
  for (const owner of ["sienna", "lucien"]) {
    const profile = payload?.[owner];
    avatarProfiles[owner] = {
      current_id: typeof profile?.current_id === "string" ? profile.current_id : "",
      items: Array.isArray(profile?.items) ? profile.items : [],
    };
  }
  refreshAvatarImages();
  renderAvatarSettings();
}

const avatarExpanded = { lucien: false, sienna: false };
document.querySelectorAll("[data-avatar-expand]").forEach(button => {
  button.addEventListener("click", () => {
    const owner = button.dataset.avatarExpand;
    avatarExpanded[owner] = !avatarExpanded[owner];
    renderAvatarSettings();
  });
});

function renderAvatarSettings() {
  for (const owner of ["lucien", "sienna"]) {
    const gallery = document.querySelector(`[data-avatar-gallery="${owner}"]`);
    if (!gallery) continue;
    const profile = avatarProfiles[owner];
    // Newest uploads first; show a short row unless the user opens the gallery.
    const ordered = [...profile.items].reverse();
    const items = avatarExpanded[owner] ? ordered : ordered.slice(0, 4);
    const expand = document.querySelector(`[data-avatar-expand="${owner}"]`);
    gallery.parentElement.classList.toggle("expanded", avatarExpanded[owner]);
    if (expand) {
      expand.classList.toggle("hidden", ordered.length <= 4);
      expand.textContent = avatarExpanded[owner] ? "收起" : `查看全部（${ordered.length}）`;
      expand.setAttribute("aria-expanded", String(avatarExpanded[owner]));
    }
    gallery.replaceChildren(...items.map(item => {
      const favorite = document.createElement("div");
      favorite.className = "avatar-favorite";
      const select = document.createElement("button");
      select.type = "button";
      select.className = "avatar-favorite-select";
      select.setAttribute("aria-pressed", String(item.id === profile.current_id));
      select.setAttribute("aria-label", item.id === profile.current_id ? "当前头像" : `使用这张 ${avatarOwnerLabel(owner)} 头像`);
      const image = document.createElement("img");
      image.src = item.url;
      image.alt = "";
      select.append(image);
      select.addEventListener("click", () => selectAvatar(owner, item.id, select));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "avatar-favorite-delete";
      remove.textContent = "×";
      remove.setAttribute("aria-label", "删除收藏头像");
      remove.addEventListener("click", () => removeAvatar(owner, item.id, item.id === profile.current_id, remove));
      favorite.append(select, remove);
      return favorite;
    }));
    const note = document.querySelector(`[data-avatar-generation-note="${owner}"]`);
    if (note) note.textContent = avatarGeneration.reason || "尚未接入图片生成服务。";
  }
}

async function loadAvatars() {
  const response = await fetch(`${API}/app/avatars`, { headers: auth() });
  const result = await response.json().catch(() => null);
  if (!response.ok) throw new Error(result?.error || result?.detail || "服务不可用");
  avatarGeneration = result.generation || avatarGeneration;
  applyAvatarPayload(result.avatars);
}

function avatarStatus(owner, text) {
  const node = document.querySelector(`[data-avatar-status="${owner}"]`);
  if (node) node.textContent = text;
}

async function selectAvatar(owner, avatarId, button) {
  if (avatarProfiles[owner]?.current_id === avatarId) return;
  button.disabled = true;
  avatarStatus(owner, "正在切换…");
  try {
    const response = await fetch(`${API}/app/avatars/${owner}/${avatarId}/current`, { method: "PUT", headers: auth() });
    const result = await response.json().catch(() => null);
    if (!response.ok) throw new Error(result?.error || result?.detail || "切换失败");
    applyAvatarPayload(result.avatars);
    avatarStatus(owner, "已设为当前头像。历史聊天会统一显示这张头像。");
  } catch (error) {
    avatarStatus(owner, `切换失败：${error.message}`);
  } finally {
    button.disabled = false;
  }
}

async function removeAvatar(owner, avatarId, isCurrent, button) {
  const suffix = isCurrent ? "；当前头像会切换到收藏夹中的上一张，或恢复默认头像" : "";
  if (!confirm(`从 ${avatarOwnerLabel(owner)} 的头像收藏夹删除这张头像${suffix}？`)) return;
  button.disabled = true;
  avatarStatus(owner, "正在删除…");
  try {
    const response = await fetch(`${API}/app/avatars/${owner}/${avatarId}`, { method: "DELETE", headers: auth() });
    const result = await response.json().catch(() => null);
    if (!response.ok) throw new Error(result?.error || result?.detail || "删除失败");
    applyAvatarPayload(result.avatars);
    avatarStatus(owner, "已从收藏夹删除。");
  } catch (error) {
    avatarStatus(owner, `删除失败：${error.message}`);
    button.disabled = false;
  }
}

const avatarEditor = document.querySelector("#avatarEditor");
const avatarCanvas = document.querySelector("#avatarCropCanvas");
const avatarZoom = document.querySelector("#avatarZoom");
let avatarCropState = null;

function drawAvatarCrop() {
  if (!avatarCropState) return;
  const { image } = avatarCropState;
  const context = avatarCanvas.getContext("2d");
  const scale = Math.max(avatarCanvas.width / image.naturalWidth, avatarCanvas.height / image.naturalHeight) * Number(avatarZoom.value);
  const width = image.naturalWidth * scale;
  const height = image.naturalHeight * scale;
  const maxX = Math.max(0, (width - avatarCanvas.width) / 2);
  const maxY = Math.max(0, (height - avatarCanvas.height) / 2);
  avatarCropState.offsetX = Math.max(-maxX, Math.min(maxX, avatarCropState.offsetX));
  avatarCropState.offsetY = Math.max(-maxY, Math.min(maxY, avatarCropState.offsetY));
  context.fillStyle = "#e8f0f4";
  context.fillRect(0, 0, avatarCanvas.width, avatarCanvas.height);
  context.drawImage(
    image,
    (avatarCanvas.width - width) / 2 + avatarCropState.offsetX,
    (avatarCanvas.height - height) / 2 + avatarCropState.offsetY,
    width,
    height,
  );
}

function discardAvatarCrop(close = true) {
  if (avatarCropState?.objectUrl) URL.revokeObjectURL(avatarCropState.objectUrl);
  avatarCropState = null;
  if (close) closeSurfaceDialog(avatarEditor);
}

function openAvatarEditor(owner, file) {
  if (!/^image\/(png|jpeg|webp)$/.test(file.type)) {
    avatarStatus(owner, "请选择 PNG、JPEG 或 WebP 图片。");
    return;
  }
  discardAvatarCrop();
  const objectUrl = URL.createObjectURL(file);
  const image = new Image();
  image.onload = () => {
    avatarCropState = { owner, image, objectUrl, offsetX: 0, offsetY: 0, drag: null };
    avatarZoom.value = "1";
    document.querySelector("#avatarEditorTitle").textContent = `调整 ${avatarOwnerLabel(owner)} 头像`;
    drawAvatarCrop();
    showSurfaceDialog(avatarEditor);
  };
  image.onerror = () => {
    URL.revokeObjectURL(objectUrl);
    avatarStatus(owner, "图片读取失败，请重新选择。");
  };
  image.src = objectUrl;
}

avatarCanvas.addEventListener("pointerdown", event => {
  if (!avatarCropState || !event.isPrimary) return;
  avatarCropState.drag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY };
  avatarCanvas.setPointerCapture(event.pointerId);
});
avatarCanvas.addEventListener("pointermove", event => {
  const drag = avatarCropState?.drag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  event.preventDefault();
  const ratio = avatarCanvas.width / avatarCanvas.getBoundingClientRect().width;
  avatarCropState.offsetX += (event.clientX - drag.x) * ratio;
  avatarCropState.offsetY += (event.clientY - drag.y) * ratio;
  drag.x = event.clientX;
  drag.y = event.clientY;
  drawAvatarCrop();
});
function finishAvatarDrag(event) {
  if (!avatarCropState?.drag || avatarCropState.drag.pointerId !== event.pointerId) return;
  if (avatarCanvas.hasPointerCapture(event.pointerId)) avatarCanvas.releasePointerCapture(event.pointerId);
  avatarCropState.drag = null;
}
avatarCanvas.addEventListener("pointerup", finishAvatarDrag);
avatarCanvas.addEventListener("pointercancel", finishAvatarDrag);
avatarZoom.addEventListener("input", drawAvatarCrop);
document.querySelectorAll("[data-avatar-upload]").forEach(inputNode => {
  inputNode.addEventListener("change", event => {
    const file = event.target.files?.[0];
    if (file) openAvatarEditor(inputNode.dataset.avatarUpload, file);
    event.target.value = "";
  });
});
document.querySelector("#avatarEditorClose").addEventListener("click", () => discardAvatarCrop());
document.querySelector("#avatarEditorCancel").addEventListener("click", () => discardAvatarCrop());
avatarEditor.addEventListener("cancel", event => {
  event.preventDefault();
  discardAvatarCrop();
});
avatarEditor.addEventListener("close", () => {
  resetSurfaceDialog(avatarEditor);
  discardAvatarCrop(false);
});
document.querySelector("#avatarEditorSave").addEventListener("click", async event => {
  if (!avatarCropState) return;
  const { owner } = avatarCropState;
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = "正在保存…";
  try {
    const blob = await new Promise((resolve, reject) => avatarCanvas.toBlob(
      value => value ? resolve(value) : reject(new Error("无法生成裁剪图片")),
      "image/jpeg",
      .9,
    ));
    const response = await fetch(`${API}/app/avatars/${owner}`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": "image/jpeg" },
      body: blob,
    });
    const result = await response.json().catch(() => null);
    if (!response.ok) throw new Error(result?.error || result?.detail || "保存失败");
    applyAvatarPayload(result.avatars);
    discardAvatarCrop();
    avatarStatus(owner, "已保存到收藏夹并设为当前头像。");
  } catch (error) {
    showMemoryToast(`头像保存失败：${error.message}`, true, 2600);
  } finally {
    button.disabled = false;
    button.textContent = "保存并使用";
  }
});
async function mobileManagerRequest(path, method = "GET", body) {
  const response = await fetch(`/relay/mobile-manager${path}`, {
    method, cache: "no-store",
    signal: method === "GET" && path !== "/targets" ? AbortSignal.timeout(15000) : undefined,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.error || result.detail || `版本管理请求失败（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return result;
}

const updatePull = document.querySelector("#updatePull");
let updateRequest = 0;
let targetsRequest = 0;
let runningVersion;
let latestTargets = { pull_requests: [] };
let mainObservation;
let targetError = "";
let checkingTargets = false;
let versionReady = false;
let versionPreview = false;
let versionOperation = false;
let versionProgress = {};
let versionStatusRetry;
let historyJob;
let startingSelectedPreview = false;
let frontendRequest = 0;

async function checkFrontendVersion() {
  const request = ++frontendRequest;
  const status = document.querySelector("#frontendVersionStatus");
  const refresh = document.querySelector("#refreshFrontend");
  try {
    const response = await fetch("/relay/app/frontend-version", {
      cache: "no-store", headers: auth(), signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) throw new Error("无法核对前端版本");
    const release = await response.json();
    if (!release.frontend) throw new Error("无法核对前端版本");
    if (request !== frontendRequest) return;
    const matches = release.frontend === FRONTEND_BUILD;
    status.textContent = matches ? "前端与后端配套版本一致"
      : `当前页面仍是旧前端${release.backend ? `，服务已运行 ${release.backend.slice(0, 12)}` : ""}。`;
    refresh.hidden = matches;
  } catch {
    if (request === frontendRequest) status.textContent = "暂时无法核对前端版本";
  }
}

document.querySelector("#refreshFrontend")?.addEventListener("click", async event => {
  const button = event.currentTarget;
  const status = document.querySelector("#frontendVersionStatus");
  const busy = () => versionOperation || versionTaskRunning() || startingSelectedPreview
    || send.disabled || typingIndicator || editingMessage || input.value || selectedFiles.length;
  if (busy()) {
    status.textContent = "请等当前任务结束，并先发送或保存聊天草稿。";
    return;
  }
  button.disabled = true;
  try {
    const registration = await navigator.serviceWorker?.getRegistration();
    if (registration) await registration.update();
    if (!busy()) location.reload();
    else status.textContent = "当前有未完成的操作，请稍后再刷新。";
  } catch {
    status.textContent = "暂时无法下载新版，请检查连接后重试。";
  } finally {
    button.disabled = false;
  }
});

function selectedMobileTarget() {
  const raw = updatePull?.value;
  return raw ? JSON.parse(raw) : null;
}

function selectedPullInfo() {
  const target = selectedMobileTarget();
  return target?.kind === "pr" ? latestTargets.pull_requests.find(pr => pr.number === target.number) : null;
}

function deploymentInProgress(job) {
  return job?.status === "running" || job?.manager_update?.status === "restarting";
}

function versionTaskRunning() {
  return deploymentInProgress(versionProgress.job) || versionProgress.update?.status === "running"
    || Object.values(versionProgress.operations || {}).some(operation => operation.status === "running");
}

function syncVersionActions() {
  const awaiting = versionProgress.update?.status === "confirm";
  const busy = versionOperation || versionTaskRunning() || startingSelectedPreview;
  const ready = versionReady && !versionPreview && !busy && !awaiting;
  const pr = selectedPullInfo();
  document.querySelector("#deployUpdate").disabled = !ready || !pr;
  document.querySelector("#previewUpdate").disabled = !ready || !pr;
  document.querySelector("#mergeUpdate").disabled = !ready || pr?.baseRefName !== "main"
    || pr.state !== "OPEN" || pr.isDraft || !/^[0-9a-f]{40,64}$/.test(pr.headRefOid || "");
  for (const id of ["updateMain", "deployMain", "syncWorkspace", "cleanupUpdate"]) {
    document.getElementById(id).disabled = !ready;
  }
  document.querySelectorAll("#rollbackBackups button").forEach(button => { button.disabled = !ready; });
  document.querySelector("#mainCleanupDecision").hidden = !awaiting;
  for (const id of ["reviewMainCleanup", "cancelMainCleanup"]) {
    document.getElementById(id).disabled = !versionReady || busy;
  }
}

updatePull?.addEventListener("change", syncVersionActions);

function renderMobileTargets() {
  const selected = updatePull.value;
  const merged = versionProgress.operations?.merge;
  const open = latestTargets.pull_requests.filter(pr => pr.state === "OPEN" &&
    !(merged?.status === "completed" && pr.number === merged.number));
  updatePull.replaceChildren(new Option("选择待验收 PR", ""), ...open.map(pr =>
    new Option(`#${pr.number} · ${pr.title}`, JSON.stringify({ kind: "pr", number: pr.number }))));
  if ([...updatePull.options].some(option => option.value === selected)) updatePull.value = selected;
  document.querySelector("#versionPullCount").textContent = String(open.length);
  syncVersionActions();
}

function observeMain(commit, checkedAt) {
  if (commit && (!mainObservation || checkedAt >= mainObservation.checkedAt)) {
    mainObservation = { commit, checkedAt };
  }
}

function renderGitHubSync() {
  const comparison = mainObservation && runningVersion
    ? `上次核对 ${mainObservation.commit.slice(0, 12)} · ${mainObservation.commit === runningVersion ? "与 GitHub main 一致" : "与 GitHub main 不同"}`
    : "尚未核对 GitHub main";
  document.querySelector("#githubSyncStatus").textContent = versionPreview ? "隔离预览未连接 GitHub"
    : [comparison, checkingTargets ? "正在刷新…" : targetError].filter(Boolean).join(" · ");
}

async function refreshMobileTargets() {
  const request = ++targetsRequest;
  const checkedAt = Date.now();
  const refresh = document.querySelector("#checkUpdates");
  refresh.disabled = checkingTargets = true;
  targetError = "";
  renderGitHubSync();
  try {
    const targets = await mobileManagerRequest("/targets");
    if (request !== targetsRequest) return;
    const errors = targets.target_errors || [];
    if (!errors.some(error => error.startsWith("GitHub PR"))) latestTargets = targets;
    observeMain(targets.main_commit, checkedAt);
    renderMobileTargets();
    targetError = errors.join(" ");
  } catch (error) {
    if (request === targetsRequest) targetError = error.message;
  } finally {
    if (request === targetsRequest) {
      refresh.disabled = checkingTargets = false;
      renderGitHubSync();
    }
  }
}

function renderDeploymentHistory(version) {
  const history = document.querySelector("#deploymentHistory");
  const backups = document.querySelector("#rollbackBackups");
  history.replaceChildren();
  backups.replaceChildren();
  let count = 0;
  for (const item of (version.history || []).slice().reverse()) {
    const row = document.createElement("div");
    row.className = "version-entry";
    const label = document.createElement("span");
    label.textContent = `${item.status === "completed" ? "已部署" : "未完成"} · ${(item.deployed_commit || item.previous_commit || "").slice(0, 12)} · ${item.message || ""}`;
    if (item.stage_labels) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      const list = document.createElement("ol");
      summary.textContent = label.textContent + (item.manager_update?.message || "");
      list.className = "deployment-stages";
      renderDeploymentStages(list, item);
      details.append(summary, list);
      row.append(details);
    } else row.append(label);
    history.append(row);
    const commit = item.rollback_commit;
    if (!commit) continue;
    count += 1;
    const backup = document.createElement("div");
    backup.className = "version-entry";
    const name = document.createElement("span");
    name.textContent = `切换前 · ${commit.slice(0, 12)}`;
    const rollback = document.createElement("button");
    rollback.type = "button";
    rollback.textContent = "回退";
    rollback.addEventListener("click", () => runVersionOperation("/rollback", { commit },
      `确认回退到 ${commit.slice(0, 12)}？小家会备份当前数据库、切换代码并短暂重启。`));
    backup.append(name, rollback);
    backups.append(backup);
  }
  document.querySelector("#versionBackupCount").textContent = `${count} 份可用`;
  if (!count) {
    const empty = document.createElement("p");
    empty.className = "version-note";
    empty.textContent = version.preview ? "隔离预览不读取正式回退备份。" : "暂无可用回退备份。";
    backups.append(empty);
  }
}

function renderDeploymentStages(list, job) {
  const labels = { completed: "✓ 已完成", running: "◉ 进行中", failed: "× 失败", waiting: "○ 等待" };
  list.replaceChildren(...Object.entries(job.stage_labels || {}).map(([key, label]) => {
    const row = document.createElement("li");
    const state = job.stages?.[key] || "waiting";
    row.dataset.status = state;
    row.textContent = `${labels[state]} · ${label}${key === job.failed_stage && job.failure ? ` · ${job.failure}` : ""}`;
    return row;
  }));
}

const versionTaskLabels = {
  running: "进行中", completed: "完成", skipped: "已跳过", confirm: "待确认",
  failed: "失败", interrupted: "已中断", recovery_required: "需要恢复", waiting: "等待", cancelled: "已取消",
};

const currentVersionStates = new Set(["running", "confirm", "interrupted", "recovery_required", "waiting"]);
const dismissedVersionFailures = new Map();
const mainUpdateTasks = { deploy: "deploy", sync: "sync", plan: "cleanup", clean: "cleanup" };

function versionFailureVisible(kind, id, button) {
  const key = `sienna.version.dismissed.${kind}`;
  let dismissed = dismissedVersionFailures.get(key);
  if (!dismissed) {
    try { dismissed = localStorage.getItem(key); } catch {}
  }
  const visible = Boolean(id && dismissed !== id);
  button.hidden = !visible;
  button.onclick = visible ? () => {
    dismissedVersionFailures.set(key, id);
    try { localStorage.setItem(key, id); } catch {}
    renderVersionProgress(versionProgress);
  } : null;
  return visible;
}

function mainUpdateFailureSuperseded(update, job, operations) {
  const kind = mainUpdateTasks[update.phase];
  const retry = kind === "deploy" ? job : operations[kind];
  if (!["completed", "skipped"].includes(retry?.status)) return false;
  // Starting a main update replaces its deployment and clears the prior sync and cleanup tasks.
  if (kind === "deploy") {
    return retry.id !== update.id && retry.target?.kind === "branch" && retry.target.name === "main"
      && !["failed", "restarting"].includes(retry.manager_update?.status);
  }
  if (update.phase === "clean" && (retry.phase !== "clean" || retry.status !== "completed")) return false;
  return retry.update_id !== update.id;
}

function renderVersionTask(kind, title, task, superseded = false) {
  const panel = document.getElementById(`${kind}Progress`);
  const state = deploymentInProgress(task) ? "running" : task?.status;
  const current = currentVersionStates.has(state);
  const parent = document.getElementById(current ? "versionProgress" : "versionOperationHistory");
  if (panel.parentElement !== parent) parent.append(panel);
  panel.hidden = !state;
  const update = versionProgress.update;
  const partOfFailedUpdate = update?.status === "failed" && mainUpdateTasks[update.phase] === kind
    && (kind === "deploy" ? task?.id === update.id : task?.update_id === update.id);
  const failureId = state === "failed" && !superseded ? (partOfFailedUpdate ? update.id : task.id) : null;
  const dismiss = panel.querySelector(".version-dismiss");
  const failureKey = partOfFailedUpdate || kind === "mainUpdate" ? "main-update" : kind;
  const failureVisible = versionFailureVisible(failureKey, failureId, dismiss);
  const list = panel.querySelector("ol");
  const rows = task?.branches || [];
  const count = rows.filter(branch => ["completed", "failed"].includes(branch.status)).length;
  const message = [task?.message, task?.manager_update?.message].filter(Boolean).join(" ");
  const signature = JSON.stringify([title, task, failureVisible]);
  if (panel.dataset.signature === signature) return current;
  panel.dataset.signature = signature;
  if (panel.dataset.taskId !== task?.id || panel.dataset.status !== state
      || panel.dataset.failureVisible !== String(failureVisible)) {
    panel.open = current || failureVisible;
  }
  panel.dataset.taskId = task?.id || "";
  panel.dataset.status = state || "";
  panel.dataset.failureVisible = String(failureVisible);
  const summary = [title, versionTaskLabels[state] || "暂无任务"];
  if (state === "running") {
    const stage = task.manager_update?.status === "restarting"
      ? "重启版本管理服务" : task.stage_labels?.[task.phase];
    if (stage) summary.push(stage);
  }
  if (rows.length) summary.push(`${count}/${rows.length} 个`);
  panel.querySelector("summary").textContent = summary.join(" · ");
  renderDeploymentStages(list, task || {});
  if (message) {
    const row = document.createElement("li");
    row.className = "version-note";
    row.textContent = message;
    list.prepend(row);
  }
  for (const branch of rows) {
    const row = document.createElement("li");
    row.dataset.status = branch.status;
    row.textContent = `${versionTaskLabels[branch.status]} · ${branch.name}${branch.message ? ` · ${branch.message}` : ""}`;
    list.append(row);
  }
  return current;
}

function renderVersionProgress(data) {
  const previousMerge = versionProgress.operations?.merge;
  versionProgress = data;
  const { job, update, operations = {} } = data;
  observeMain(data.main_commit, Date.parse(data.main_checked_at));
  if (operations.merge?.status === "completed" && operations.merge.id !== previousMerge?.id) {
    renderMobileTargets();
  }
  renderGitHubSync();
  const deployTitle = job?.target?.kind === "pr" ? "试用部署"
    : job?.target?.kind === "rollback" ? "版本回退"
    : job?.target?.kind === "local" ? "本地部署" : "部署 main";
  const active = [
    renderVersionTask("merge", "合并 PR", operations.merge),
    renderVersionTask("deploy", deployTitle, job),
    renderVersionTask("sync", "同步工作区", operations.sync),
    renderVersionTask("cleanup", "清理分支", operations.cleanup || data.cleanup),
  ].includes(true);
  const step = { deploy: "部署 main", sync: "同步工作区", plan: "核对分支", clean: "清理分支" };
  const updating = currentVersionStates.has(update?.status);
  document.getElementById("versionProgressEmpty").hidden = active || updating;
  document.querySelector("#mainUpdateStatus").textContent = update?.status === "running"
    ? `一键更新正在进行 · ${step[update.phase]}`
    : update?.status === "confirm" ? "部署和同步已核验，请确认清理清单。" : "";
  const historyMessage = update?.status === "failed"
    ? `一键更新停在「${step[update.phase]}」。${update.message || ""}`
    : update?.status === "cancelled" ? "部署和同步已核验，已跳过清理。" : update?.message;
  renderVersionTask("mainUpdate", "一键更新", update && !updating ? { ...update, message: historyMessage } : null,
    update?.status === "failed" && mainUpdateFailureSuperseded(update, job, operations));
  syncVersionActions();
}

function showRunningVersion(version) {
  runningVersion = version.version;
  versionPreview = Boolean(version.preview);
  document.querySelector("#runningVersion").textContent = version.version.slice(0, 12);
  document.querySelector("#runningBranch").textContent = versionPreview ? "隔离预览" : version.branch;
  renderGitHubSync();
  renderDeploymentHistory(version);
}

async function refreshVersionHistory(jobId) {
  try {
    const version = await mobileManagerRequest("/status");
    if (versionProgress.job?.id !== jobId || version.job?.id !== jobId) return;
    showRunningVersion(version);
    syncVersionActions();
  } catch {
    // The latest task state remains available and a manual refresh can retry history.
  }
}

function versionUpdatesVisible() {
  return !document.hidden && !document.querySelector("#mobileUpdates").classList.contains("hidden")
    && !document.querySelector("#settingsView").classList.contains("hidden");
}

function scheduleVersionStatus(delay) {
  clearTimeout(versionStatusRetry);
  if (versionPreview || !versionUpdatesVisible()) return;
  versionStatusRetry = setTimeout(() => {
    if (versionUpdatesVisible()) return loadMobileUpdates({ refreshTargets: false, progressOnly: true });
  }, delay);
}

async function loadMobileUpdates({ refreshTargets = true, progressOnly = false } = {}) {
  if (!updatePull) return;
  clearTimeout(versionStatusRetry);
  const request = ++updateRequest;
  if (refreshTargets) void refreshMobileTargets();
  if (!progressOnly) void checkFrontendVersion();
  const status = document.querySelector("#updateStatus");
  try {
    const data = await mobileManagerRequest(progressOnly && !versionPreview ? "/progress" : "/status");
    if (request !== updateRequest) return;
    const nextHistoryJob = data.job && !deploymentInProgress(data.job)
      ? `${data.job.id}:${data.job.status}` : null;
    if (data.version) {
      showRunningVersion(data);
      historyJob = nextHistoryJob;
    } else if (!runningVersion || nextHistoryJob && nextHistoryJob !== historyJob) {
      historyJob = nextHistoryJob;
      if (["completed", "skipped"].includes(data.job?.status) && data.job.deployed_commit) {
        runningVersion = data.job.deployed_commit;
        document.querySelector("#runningVersion").textContent = runningVersion.slice(0, 12);
        if (data.job.status === "completed") document.querySelector("#runningBranch").textContent = "(detached)";
      }
      void refreshVersionHistory(data.job?.id);
      void checkFrontendVersion();
    }
    versionReady = true;
    if (status.dataset.reconnecting) {
      status.textContent = "";
      delete status.dataset.reconnecting;
    }
    renderVersionProgress(data);
    // A task may be started from another page or device while this view is open.
    scheduleVersionStatus(versionTaskRunning() || versionOperation ? 1000 : 5000);
  } catch (error) {
    if (request !== updateRequest) return;
    versionReady = false;
    status.dataset.reconnecting = "true";
    status.textContent = `暂时无法读取任务状态，正在重连。 ${error.message}`;
    syncVersionActions();
    scheduleVersionStatus(3000);
  }
}

document.addEventListener("visibilitychange", () => {
  clearTimeout(versionStatusRetry);
  if (versionUpdatesVisible()) void loadMobileUpdates({ refreshTargets: false });
});
window.addEventListener("pageshow", event => {
  if (event.persisted && versionUpdatesVisible()) void loadMobileUpdates({ refreshTargets: false });
});

async function submitVersionOperation(operation) {
  if (versionOperation) return;
  versionOperation = true;
  syncVersionActions();
  const status = document.querySelector("#updateStatus");
  status.textContent = "";
  scheduleVersionStatus(350);
  try {
    await operation();
  } catch (error) {
    status.textContent = error.message;
    delete status.dataset.reconnecting;
  } finally {
    versionOperation = false;
    // If the connection dropped before the reply, the manager's persisted state is authoritative.
    await loadMobileUpdates({ refreshTargets: false, progressOnly: true });
    syncVersionActions();
  }
}

function runVersionOperation(path, body, message) {
  if (!versionReady || versionOperation || versionTaskRunning() || !window.confirm(message)) return;
  return submitVersionOperation(() => mobileManagerRequest(path, "POST", body));
}

document.querySelector("#mergeUpdate")?.addEventListener("click", () => {
  const pr = selectedPullInfo();
  if (!pr) return;
  void runVersionOperation("/merge", { number: pr.number, expected: pr.headRefOid },
    `确认已验收 PR #${pr.number}「${pr.title}」，将提交 ${pr.headRefOid.slice(0, 12)} 合并到 GitHub main？`);
});
document.querySelector("#updateMain")?.addEventListener("click", () => {
  void runVersionOperation("/update-main", undefined,
    "将获取最新 main，依次部署正式小家、同步开发工作区、核对已合并分支。已最新的步骤会跳过，有分支可清理时会列出清单供你确认。部署可能短暂重启小家。");
});
document.querySelector("#deployMain")?.addEventListener("click", () => {
  void runVersionOperation("/deploy", { kind: "branch", name: "main" },
    "确认部署 GitHub 最新 main？如需更新，小家会备份数据库并短暂重启。");
});
document.querySelector("#syncWorkspace")?.addEventListener("click", () => {
  void runVersionOperation("/workspace/sync", undefined,
    "将开发工作区同步到最新 main？当前分支及其提交会保留。未提交修改会阻止同步。");
});

const cleanupDialog = document.querySelector("#cleanupConfirm");
function confirmBranchList(plan) {
  document.querySelector("#cleanupPlanBranches").replaceChildren(...plan.branches.map(branch => {
    const row = document.createElement("li");
    const locations = [branch.local && "本地", branch.remote && "远程"].filter(Boolean);
    row.textContent = `${branch.name} · ${locations.join("、")}`;
    return row;
  }));
  cleanupDialog.returnValue = "";
  cleanupDialog.showModal();
  return new Promise(resolve => cleanupDialog.addEventListener("close",
    () => resolve(cleanupDialog.returnValue === "confirm"), { once: true }));
}

document.querySelector("#cleanupUpdate")?.addEventListener("click", () => void submitVersionOperation(async () => {
  const plan = await mobileManagerRequest("/workspace/cleanup/plan", "POST");
  if (!plan.branches.length) return;
  if (await confirmBranchList(plan)) {
    await mobileManagerRequest("/workspace/cleanup/confirm", "POST", { plan_id: plan.plan_id });
  } else {
    await mobileManagerRequest("/workspace/cleanup/cancel", "POST", { plan_id: plan.plan_id });
  }
}));
document.querySelector("#reviewMainCleanup")?.addEventListener("click", () => void submitVersionOperation(async () => {
  const plan = versionProgress.update.plan;
  if (await confirmBranchList(plan)) {
    await mobileManagerRequest("/update-main/confirm", "POST", { plan_id: plan.plan_id });
  }
}));
document.querySelector("#cancelMainCleanup")?.addEventListener("click", () => {
  const plan_id = versionProgress.update.plan.plan_id;
  void submitVersionOperation(() => mobileManagerRequest("/update-main/cancel", "POST", { plan_id }));
});

document.querySelector("#checkUpdates")?.addEventListener("click", () => void loadMobileUpdates());
document.querySelector("#deployUpdate")?.addEventListener("click", () => {
  const target = selectedMobileTarget();
  if (!target) return;
  void runVersionOperation("/deploy", target, `确认试用部署 PR #${target.number}？小家会备份数据库并短暂重启。`);
});
document.querySelector("#previewUpdate")?.addEventListener("click", async () => {
  const status = document.querySelector("#updateStatus");
  const target = selectedMobileTarget();
  if (!target || startingSelectedPreview) return;
  const requestId = crypto.randomUUID().replaceAll("-", "");
  let lastStage = "正在等待版本管理进程接收预览请求…";
  let pollTimer;
  let active = true;
  startingSelectedPreview = true;
  syncVersionActions();
  status.textContent = lastStage;

  async function pollProgress() {
    try {
      const progress = await mobileManagerRequest(`/preview/progress/${requestId}`);
      if (active && progress.message) {
        lastStage = progress.message;
        status.textContent = lastStage;
      }
    } catch {
      // The startup request still returns its own result when polling is unavailable.
    }
    if (active) pollTimer = window.setTimeout(pollProgress, 500);
  }

  try {
    pollTimer = window.setTimeout(pollProgress, 300);
    const preview = await mobileManagerRequest("/preview/start", "POST", { ...target, request_id: requestId });
    location.href = `/workroom/preview.html?preview=${encodeURIComponent(preview.id)}&target=${encodeURIComponent(JSON.stringify(target))}&return=settings&back=${encodeURIComponent(location.search)}`;
  } catch (error) {
    status.textContent = error.message.startsWith("等待预览启动响应超时")
      ? `等待预览启动响应超时。最后阶段为「${lastStage.replace(/…$/, "")}」。`
      : error.message;
  } finally {
    active = false;
    startingSelectedPreview = false;
    window.clearTimeout(pollTimer);
    syncVersionActions();
  }
});

document.querySelectorAll("[data-settings-target]").forEach(button => {
  button.addEventListener("click", () => showSettingsCategory(button.dataset.settingsTarget));
});
document.querySelector("#modelPill").addEventListener("click", openModelSheet);
document.querySelector("#modelSearch").addEventListener("input", event => renderModelSheet(event.target.value));
document.querySelector("#manageModels").addEventListener("click", () => {
  closeSurfaceDialog(modelSheet);
  openSettings("chat", "model");
});
settingsProvider.addEventListener("change", () => showProviderFields(""));
document.querySelector("#settingsProfile").addEventListener("change", showProfileFields);
document.querySelectorAll("[data-model-mode]").forEach(button=>button.addEventListener("click",()=>{
  if(!settingsProvider.disabled&&!modelSwitchPending)setModelManagerMode(button.dataset.modelMode);
}));
document.querySelector("#chooseChatModel").addEventListener("click",openModelSheet);
document.querySelector("#modelEditorBack").addEventListener("click",()=>{
  apiKey.value="";
  navigationBack(()=>setModelEditorOpen(false));
});
document.querySelector("#modelEditDrawer > summary").addEventListener("click",event=>event.preventDefault());
document.querySelectorAll("[data-model-kind]").forEach(button => button.addEventListener("click", () => {
  if (settingsProvider.disabled || modelSwitchPending) return;
  modelManagerKind = button.dataset.modelKind;
  document.querySelector("#modelProfilesDrawer").open = true;
  document.querySelector("#modelEditDrawer").open = false;
  renderModelConnectionOverview();
}));
sharedModelConnection.addEventListener("change", () => selectSharedModelConnection(sharedModelConnection.value));
document.querySelector("#modelNewConfig").addEventListener("click", () => {
  if (settingsProvider.disabled) return;
  const preferred = ["openai_compatible", "anthropic_compatible"].includes(settingsProvider.value)
    ? settingsProvider.value : "openai_compatible";
  openModelEditor(preferred,"");
  document.querySelector("#baseUrl").focus();
  settingsMessage.textContent = "";
});
document.querySelector("#refreshChatModels").addEventListener("click", async () => {
  const button = document.querySelector("#refreshChatModels");
  const preferred = currentChatModel();
  button.disabled = true;
  document.querySelector("#chatModelMessage").textContent = "正在读取本机 Codex 模型目录…";
  try {
    const response = await fetch(`${API}/app/settings`);
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "模型列表不可用");
    applySettingsPayload(result);
    showChatModelSettings(preferred);
  } catch (error) {
    showChatModelInput(true, preferred);
    document.querySelector("#chatModelMessage").textContent = `刷新失败：${error.message}。仍可手动输入模型 ID。`;
  } finally {
    button.disabled = false;
  }
});
document.querySelector("#toggleChatModelInput").addEventListener("click", () => {
  const manual = document.querySelector("#chatModelManualRow").classList.contains("hidden");
  showChatModelInput(manual, currentChatModel());
});
addConnectionModel.addEventListener("click", () => {
  const config = settingsData.find(item => item.provider_id === settingsProvider.value);
  const profile = config?.profiles?.find(item => item.id === document.querySelector("#settingsProfile").value);
  if (!profile) return;
  const value = `${config.provider_id}:${profile.connection_id || profile.id}`;
  showProviderFields("");
  sharedModelConnection.value = value;
  selectSharedModelConnection(sharedModelConnection.value);
  apiModelId.focus();
});
document.querySelector("#apiModel").addEventListener("change", event => {
  apiModelId.value = event.target.value;
});
apiModelId.addEventListener("input", () => {
  document.querySelector("#apiModel").value = apiModelId.value;
});
document.querySelector("#loadModels").addEventListener("click", async () => {
  const button = document.querySelector("#loadModels");
  button.disabled = true;
  const provider = settingsProvider.value;
  const profileId = sourceModelProfileId || document.querySelector("#settingsProfile").value;
  const baseUrl = profileId ? "" : document.querySelector("#baseUrl").value;
  const requestedKey = profileId ? "" : apiKey.value;
  const stillEditing = () => provider === settingsProvider.value
    && profileId === (sourceModelProfileId || document.querySelector("#settingsProfile").value)
    && (profileId || (baseUrl === document.querySelector("#baseUrl").value && requestedKey === apiKey.value));
  settingsMessage.textContent = "正在获取模型…";
  try {
    const response = await fetch(`${API}/app/settings/claude/${provider}/models`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: profileId, base_url: baseUrl, api_key: requestedKey }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "获取模型失败");
    if (!stillEditing()) return;
    const options = result.models.map(model => {
      const option = document.createElement("option");
      option.value = model;
      option.textContent = model;
      return option;
    });
    const model = document.querySelector("#apiModel");
    model.replaceChildren(...options);
    model.value = apiModelId.value || result.models[0];
    if (!apiModelId.value) apiModelId.value = model.value;
    settingsMessage.textContent = `已获取 ${result.models.length} 个模型，可选择或手动填写模型 ID。`;
  } catch (error) {
    if (!stillEditing()) return;
    settingsMessage.textContent = `获取模型失败：${error.message}。可以手动填写模型 ID 后保存。`;
  } finally {
    button.disabled = false;
  }
});
document.querySelector("#codexStreamEnabled").addEventListener("change", async event => {
  const checkbox = event.target;
  checkbox.disabled = true;
  try {
    const response = await fetch(`${API}/app/settings/chat-model`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        stream_enabled: checkbox.checked,
      }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "保存失败");
    chatModelSettings = result.chat_model;
    settingsMessage.textContent = "Codex 流式设置已保存。";
  } catch (error) {
    checkbox.checked = !checkbox.checked;
    settingsMessage.textContent = `流式设置保存失败：${error.message}`;
  } finally {
    checkbox.disabled = false;
  }
});
document.querySelector("#claudeStreamEnabled").addEventListener("change", async event => {
  const checkbox = event.target;
  checkbox.disabled = true;
  try {
    const response = await fetch(`${API}/app/settings/chat-model`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        claude_stream_enabled: checkbox.checked,
      }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "保存失败");
    chatModelSettings = result.chat_model;
    settingsMessage.textContent = "Claude CLI 流式设置已保存。";
  } catch (error) {
    checkbox.checked = !checkbox.checked;
    settingsMessage.textContent = `流式设置保存失败：${error.message}`;
  } finally {
    checkbox.disabled = false;
  }
});
/* The diagnostics screen is a short, readable view of per-reply metadata.
   Detailed timing remains available, without putting raw technical logs on the page. */
const usageNumber = number => Number.isFinite(number) ? Number(number).toLocaleString("zh-CN") : "未提供";
const usageSeconds = ms => Number.isFinite(ms) ? (ms / 1000).toFixed(1) + " 秒" : "未提供";
const usagePercent = rate => Number.isFinite(rate) ? rate.toFixed(1) + "%" : "未提供";

function usageTime(iso, full = false) {
  if (!iso) return "时间未记录";
  const date = new Date(iso);
  if (Number.isNaN(date.valueOf())) return "时间未记录";
  const opts = { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false };
  const now = new Date();
  if (full) return date.toLocaleString("zh-CN", { year: "numeric", ...opts, second: "2-digit" });
  const rendered = date.toLocaleString("zh-CN", opts);
  return date.toDateString() === now.toDateString()
    ? date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })
    : rendered;
}
function usageProviderLabel(id, model) {
  const label = ROUTES.find(([route]) => route === id)?.[1] || id || "未知通道";
  return model ? `${label} · ${model}` : label;
}
function usageField(label, value) {
  const field = document.createElement("div");
  field.className = "usage-data-field";
  const name = document.createElement("span");
  name.textContent = label;
  const detail = document.createElement("strong");
  detail.textContent = value;
  field.append(name, detail);
  return field;
}

async function refreshReplyDiagnostics() {
  const target = document.querySelector("#replyDiagnostics");
  target.textContent = "正在读取…";
  try {
    const response = await fetch(`${API}/app/reply-diagnostics`);
    if (!response.ok) throw new Error("诊断数据不可用");
    const { items = [] } = await response.json();
    target.replaceChildren();
    if (!items.length) { target.textContent = "还没有可用的回复诊断。新的回复会持续记录。"; return; }
    const more = document.createElement("details");
    more.className = "reply-diagnostics-more";
    const moreLabel = document.createElement("summary");
    moreLabel.textContent = `更多回复记录（${Math.max(0, items.length - 3)}）`;
    const moreList = document.createElement("div");
    moreList.className = "reply-diagnostics-more-list";
    more.append(moreLabel, moreList);
    for (const [index, item] of items.entries()) {
      const card = document.createElement("article");
      card.className = "reply-diagnostic-card";
      const header = document.createElement("div");
      header.className = "reply-diagnostic-head";
      const title = document.createElement("strong");
      title.textContent = `${item.status === "succeeded" ? "✓" : "!"} ${usageProviderLabel(item.provider_id || item.provider, item.model_id)}`;
      const date = document.createElement("time");
      date.textContent = usageTime(item.recorded_at);
      date.dateTime = item.recorded_at || "";
      header.append(title, date);
      const row = document.createElement("div");
      row.className = "reply-diagnostic-metrics";
      const elapsed = item.elapsed_ms ?? (Number.isFinite(item.queue_ms) && Number.isFinite(item.total_ms) ? item.queue_ms + item.total_ms : null);
      const inputDescription = Number.isFinite(item.input_tokens) ? usageNumber(item.input_tokens) : Number.isFinite(item.estimated_input_tokens) ? usageNumber(item.estimated_input_tokens) + "（估算）" : "未提供";
      row.append(usageField("完整等待", usageSeconds(elapsed)), usageField("缓存命中", usagePercent(item.cache_hit_percent)), usageField("输入 Token", inputDescription));
      const detail = document.createElement("details");
      detail.className = "usage-details";
      const summary = document.createElement("summary");
      summary.textContent = "技术详情";
      detail.append(summary);
      const fields = document.createElement("div");
      fields.className = "usage-details-grid";
      const turnUsage = item.turn_usage;
      const turnNumber = field => {
        if (!turnUsage) return "未提供";
        if (Number.isFinite(turnUsage[field])) return usageNumber(turnUsage[field]);
        const reported = turnUsage.reported?.[field];
        return reported > 0 ? `${usageNumber(turnUsage.reported_tokens?.[field])}（仅 ${reported}/${turnUsage.requests} 次上报）` : "未提供";
      };
      for (const [label, value] of [
        ["完整时间", usageTime(item.recorded_at, true)],
        ["回复状态", item.status || "未提供"],
        ["输出 Token", usageNumber(item.output_tokens)],
        ["缓存读取 Token", usageNumber(item.cached_input_tokens)],
        ["缓存创建 Token", usageNumber(item.cache_creation_input_tokens)],
        ["整轮模型请求", turnUsage ? `${turnUsage.requests} 次（摘要 ${item.summary_requests ?? 0} 次）` : "未记录"],
        ["整轮输入 Token", turnNumber("input_tokens")],
        ["整轮缓存读取 Token", turnNumber("cached_input_tokens")],
        ["整轮缓存创建 Token", turnNumber("cache_creation_input_tokens")],
        ["整轮输出 Token", turnNumber("output_tokens")],
        ["整轮合计 Token", turnNumber("total_tokens")],
        ["执行", usageSeconds(item.total_ms)],
        ["排队", usageSeconds(item.queue_ms)],
        ["工具执行", usageSeconds(item.tool_ms)],
        ["模型续调", usageSeconds(item.continuation_ms)],
        ["记忆", usageSeconds(item.memory_ms)],
        ["上下文", usageSeconds(item.context_ms)],
        ["App Server 启动", usageSeconds(item.app_server_start_ms)],
        ["请求提交", usageSeconds(item.request_submit_ms)],
        ["原始首字", usageSeconds(item.first_raw_text_ms)],
        ["发布首字", usageSeconds(item.first_published_delta_ms ?? item.first_delta_ms)],
        ["通道总计", usageSeconds(item.provider_total_ms)],
        ["重连", item.reconnect_count == null ? "未记录" : `${item.reconnect_count} 次`],
        ["投影模式", item.projection_mode || "未记录"],
        ["自动摘要", item.summary_detail || ({
          not_needed: "无需压缩", disabled: "未启用", saved: "已生成并保存", generated: "已生成",
        }[item.summary_status] || "未记录")],
        ["摘要实际长度（估算 Token）", usageNumber(item.summary_estimated_tokens)],
        ["摘要覆盖消息数", usageNumber(item.summary_covered_messages)],
        ["最后覆盖消息 ID", usageNumber(item.summary_covered_through_id)],
        ["未覆盖消息数（含当前消息）", usageNumber(item.uncovered_messages)],
        ["输入字符", usageNumber(item.input_chars)],
        ["估算输入 Token", usageNumber(item.estimated_input_tokens)],
        ["完成回复的请求序号", usageNumber(item.request_attempt)],
        ["系统指令字符数", usageNumber(item.request_system_chars)],
        ["工具", Array.isArray(item.request_tool_names) ? item.request_tool_names.join("、") || "无" : "未记录"],
      ]) fields.append(usageField(label, value));
      for (const [key, label] of Object.entries({
        instructions: "系统指令", tools: "工具定义", summary: "摘要", history: "历史",
        turn_context: "当轮背景", current_message: "当前消息", tool_continuation: "工具续调",
      })) {
        const fingerprint = item.context_fingerprints?.[key];
        if (fingerprint) fields.append(usageField(`${label}指纹`, fingerprint));
      }
      detail.append(fields);
      card.append(header, row, detail);
      (index < 3 ? target : moreList).append(card);
    }
    if (items.length > 3) target.append(more);
  } catch (error) {
    target.textContent = `读取失败：${error.message}`;
  }
}
document.querySelector("#refreshReplyDiagnostics").addEventListener("click", refreshReplyDiagnostics);
document.querySelector("#openUsageStats").addEventListener("click", () => go("stats"));
document.querySelector("#showChatTokenUsage").checked = showChatTokenUsage;
document.querySelector("#showChatTokenUsage").addEventListener("change", event => {
  showChatTokenUsage = event.target.checked;
  localStorage.setItem(SHOW_CHAT_TOKEN_KEY, showChatTokenUsage ? "1" : "0");
  const scrollTop = messages.scrollTop;
  for (const { message } of messageCache.values()) {
    if (message.from === "ai") render(message, { autoScroll: false, animate: false });
  }
  messages.scrollTop = scrollTop;
});
const backgroundModelCalls = document.querySelector("#backgroundModelCalls");
const backgroundModelCallsStatus = document.querySelector("#backgroundModelCallsStatus");

async function loadBackgroundModelCalls(enabled) {
  if (!backgroundModelCalls) return;
  const saving = typeof enabled === "boolean";
  backgroundModelCalls.disabled = true;
  try {
    const response = await fetch(`${API}/app/settings/background-model-calls`, saving ? {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    } : undefined);
    if (!response.ok) throw new Error(saving ? "后台调用开关保存失败" : "后台调用设置读取失败");
    const state = await response.json();
    backgroundModelCalls.checked = state.enabled;
    const paused = state.paused_connections?.length;
    backgroundModelCallsStatus.textContent = [
      saving ? (state.enabled ? "后台调用已开启。" : "后台调用已暂停。") : "",
      paused ? `${paused} 个连接因认证、权限或额度错误暂停。连接恢复后，发起一次手动调用可解除暂停。` : "",
    ].filter(Boolean).join(" ");
    backgroundModelCalls.disabled = false;
  } catch (error) {
    backgroundModelCallsStatus.textContent = error.message;
    if (saving) {
      backgroundModelCalls.checked = !enabled;
      backgroundModelCalls.disabled = false;
    }
  }
}
backgroundModelCalls?.addEventListener("change", event => loadBackgroundModelCalls(event.target.checked));

async function loadUsageSettings() {
  try {
    const response = await fetch(`${API}/app/usage-settings`);
    if (!response.ok) throw new Error("设置读取失败");
    const { detail_logging } = await response.json();
    document.querySelector("#detailLoggingToggle").checked = detail_logging === true;
  } catch (error) {
    document.querySelector("#usageSettingsStatus").textContent = error.message;
  }
}
document.querySelector("#detailLoggingToggle").addEventListener("change", async event => {
  const element = event.target;
  const value = element.checked;
  element.disabled = true;
  try {
    const response = await fetch(`${API}/app/usage-settings`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: value }),
    });
    if (!response.ok) throw new Error("保存失败");
    document.querySelector("#usageSettingsStatus").textContent = value
      ? "已开启新回复的详细诊断记录。" : "已关闭新回复的详细诊断记录；基本统计仍保存。";
  } catch (error) {
    element.checked = !value;
    document.querySelector("#usageSettingsStatus").textContent = error.message;
  } finally { element.disabled = false; }
});
document.querySelector("#settingsForm").addEventListener("submit", event => {
  event.preventDefault();
  saveModelSettings();
});
document.querySelector("#saveApiConnection").addEventListener("click", () => saveModelSettings(true));

async function saveModelSettings(connectionOnly = false) {
  if (settingsProvider.disabled || modelSwitchPending || !isExternalProvider(settingsProvider.value)) return;
  const save = document.querySelector("#saveSettings");
  save.disabled = true;
  settingsProvider.disabled = true;
  document.querySelector("#useProvider").disabled = true;
  try {
    const profileId = document.querySelector("#settingsProfile").value;
    const newConnection = !profileId && !sourceModelProfileId;
    const body = { profile_id: profileId, source_profile_id: sourceModelProfileId };
    if (newConnection || connectionOnly) {
      const name = document.querySelector("#apiConnectionName");
      if (newConnection && !name.value.trim()) throw new Error("请填写连接名称。");
      Object.assign(body, {
        connection_name: name.value.trim(),
        base_url: document.querySelector("#baseUrl").value,
        api_key: apiKey.value,
      });
      if (connectionOnly) body.protocol = apiConnectionProtocol.value;
      if ((body.protocol || settingsProvider.value) === "anthropic_compatible") {
        body.prefix_cache_enabled = document.querySelector("#apiPrefixCacheEnabled").checked;
      }
    }
    if (!connectionOnly) {
      Object.assign(body, {
        model: apiModelId.value.trim(),
        display_name: document.querySelector("#apiModelName").value.trim(),
        purpose: document.querySelector("#apiModelPurpose").value.trim(),
        model_kind: apiModelKind.value,
        model_purposes: apiModelKind.value === "llm" ? purposeButtons.filter(button => button.getAttribute("aria-pressed") === "true").map(button => button.dataset.modelPurpose) : null,
        vision_enabled: document.querySelector("#visionEnabled").checked,
        stream_enabled: document.querySelector("#apiStreamEnabled").checked,
      });
    }
    if (body.model_purposes && !body.model_purposes.length) throw new Error("请至少选择一项用途。");
    const request = fetch(`${API}/app/settings/claude/${settingsProvider.value}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if ("api_key" in body) apiKey.value = "";
    const response = await request;
    const result = await response.json();
    if (!response.ok) throw new Error(response.status === 409 ? "请等回复结束后再修改配置。" : result.error);
    settingsData = result.claude;
    const savedConfig = settingsData.find(item => item.provider_id === settingsProvider.value);
    const savedId = profileId || savedConfig?.profiles?.at(-1)?.id || "";
    if (!connectionOnly) modelManagerKind = body.model_kind;
    if (profileId) {
      const saved = savedConfig.profiles.find(profile => profile.id === profileId);
      if (connectionOnly) {
        apiConnectionProtocol.value = saved.protocol || settingsProvider.value;
        document.querySelector("#apiPrefixCacheRow").classList.toggle("hidden", apiConnectionProtocol.value !== "anthropic_compatible");
      }
      document.querySelector("#modelConnectionInfo").textContent = modelConnectionLabel(savedConfig, saved);
      document.querySelector("#modelEditTitle").textContent = `编辑模型 · ${saved.display_name || saved.model}`;
    } else {
      showProviderFields(savedId);
    }
    updateModelPill();
    renderSummaryModelSettings();
    settingsMessage.textContent = connectionOnly ? "连接设置已保存。" : "模型配置已保存。";
  } catch (error) { settingsMessage.textContent = `保存失败：${error.message}`; }
  finally {
    save.disabled = false;
    settingsProvider.disabled = false;
    document.querySelector("#useProvider").disabled = false;
    renderModelConnectionOverview();
  }
}
document.querySelector("#useProvider").addEventListener("click", async () => {
  if (settingsProvider.disabled || modelSwitchPending) return;
  const nextProvider = settingsProvider.value;
  const profileId = document.querySelector("#settingsProfile").value;
  modelSwitchPending = true;
  renderModelConnectionOverview();
  try {
    const unavailable = localCliHint(nextProvider);
    if (unavailable) throw new Error(unavailable);
    if (isExternalProvider(nextProvider) && !profileId) throw new Error("请先保存新配置。");
    const profile = settingsData.find(item => item.provider_id === nextProvider)?.profiles?.find(item => item.id === profileId);
    if (recallModelFields.includes(profile?.model_kind)) {
      await saveRecallModelSelection(profile.model_kind, {provider: nextProvider, profile_id: profileId, model: ""});
      return;
    }
    await switchChatProvider({
      provider_id: nextProvider, profile_id: profileId,
      model: nextProvider === "codex" ? currentChatModel() : undefined,
    });
    settingsMessage.textContent = "已切换对话模型，下一条回复生效。";
  } catch (error) {
    settingsMessage.textContent = error.message;
  } finally {
    modelSwitchPending = false;
    renderModelConnectionOverview();
  }
});

async function saveRecallModelSelection(kind, route) {
  const response = await fetch(`${API}/app/settings/memory-recall`, {
    method: "PUT", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({[kind]: route}),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "检索模型保存失败");
  memoryRecallSettingsData = result.memory_recall;
  settingsMessage.textContent = `${MODEL_KIND_LABELS[kind]}模型已${route ? "启用" : "停用"}。`;
  document.querySelector("#modelSelectionStatus").textContent = settingsMessage.textContent;
}

document.querySelector("#disableRecallModel").addEventListener("click", async () => {
  if (modelSwitchPending || !memoryRecallSettingsData[modelManagerKind]) return;
  modelSwitchPending = true;
  renderModelConnectionOverview();
  try { await saveRecallModelSelection(modelManagerKind, null); }
  catch (error) { document.querySelector("#modelSelectionStatus").textContent = error.message; }
  finally { modelSwitchPending = false; renderModelConnectionOverview(); }
});

const memoryOrganizerForm = document.querySelector("#memoryOrganizerForm");
const conversationOrganizerForm = document.querySelector("#conversationOrganizerForm");
const organizerPath = "/app/settings/memory-organizer";
let organizerReturnSelection = "", organizerPollTimer, organizerRequestSequence=0, catchupPollTimer;
function organizerVisible() {return currentView()==="memory"&&memoryPage==="organizer"&&!document.hidden;}

async function organizerRequest(path, method = "GET", body) {
  const response = await fetch(API + path, {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "操作失败，请检查设置");
  return data;
}

function memoryModelOptionLabel(connection) {
  return [connection.display_name || connection.model, connection.connection_name || connection.base_url].filter(Boolean).join(" · ");
}

async function loadMemoryOrganizerSettings() {
  const fields = memoryOrganizerForm.elements;
  const fieldset = memoryOrganizerForm.querySelector("fieldset");
  const status = document.querySelector("#memoryOrganizerStatus");
  const picker = conversationOrganizerForm.elements.conversation;
  fieldset.disabled = picker.disabled = true;
  conversationOrganizerForm.querySelector("fieldset").disabled = true;
  status.textContent = "加载中…";
  try {
    const [{ settings, conversations }] = await Promise.all([
      organizerRequest(organizerPath), refreshModelPickerSettings(),
    ]);
    fields.enabled.checked = settings.enabled;
    fields.rules.value = settings.rules;
    const items = availableChatModels("organizer");
    if (!localCliHint("codex")) items.unshift({provider_id: "codex", display_name: "Codex 默认模型"});
    renderTextModelSelect(fields.route, settings, "跟随会话模型", items);
    const selected = organizerReturnSelection || picker.value || conversationId;
    organizerReturnSelection = "";
    picker.replaceChildren(...conversations.map(row => new Option(row.title, row.id)));
    if (conversations.some(row => row.id === selected)) picker.value = selected;
    fieldset.disabled = false;
    status.textContent = "";
    const scope = document.querySelector("#catchupScope");
    if (scope) {
      const selectedScope = scope.value;
      scope.replaceChildren(new Option("全部会话", ""), ...conversations.map(row => new Option(row.title, row.id)));
      if (conversations.some(row => row.id === selectedScope)) scope.value = selectedScope;
    }
    await updateConversationOrganizer();
    void loadCatchupStatus();
  } catch (error) { status.textContent = error.message; }
}

memoryOrganizerForm?.addEventListener("submit", async event => {
  event.preventDefault();
  const fields = memoryOrganizerForm.elements;
  const fieldset = memoryOrganizerForm.querySelector("fieldset");
  const status = document.querySelector("#memoryOrganizerStatus");
  const selection = textModelSelection(fields.route.value);
  fieldset.disabled = true;
  status.textContent = "正在保存…";
  try {
    await organizerRequest(organizerPath, "PUT", {
      enabled: fields.enabled.checked, ...selection,
      rules: fields.rules.value,
    });
    status.textContent = "已保存";
    await updateConversationOrganizer();
  } catch (error) { status.textContent = error.message; }
  finally { fieldset.disabled = false; }
});

async function updateConversationOrganizer(method = "GET") {
  clearTimeout(organizerPollTimer);
  const polling=method==="POLL";
  const sequence=++organizerRequestSequence;
  const fields = conversationOrganizerForm.elements;
  const fieldset = conversationOrganizerForm.querySelector("fieldset");
  const status = document.querySelector("#conversationOrganizerStatus");
  const list = document.querySelector("#memoryOrganizerRuns");
  const progressBar = document.querySelector("#conversationOrganizerProgress");
  const progressText = document.querySelector("#conversationOrganizerProgressText");
  const id = fields.conversation.value;
  if(!polling)fieldset.disabled=true;
  if (!id) {
    list.replaceChildren();
    fields.conversation.disabled=false;
    progressText.textContent = "";
    progressBar.value = 0;
    status.textContent = "暂无可整理的会话";
    return;
  }
  if(!polling){fields.conversation.disabled=true;status.textContent="正在读取…";}
  const path = "/app/conversations/" + encodeURIComponent(id) + "/memory-organizer";
  try {
    if (method === "PUT") await organizerRequest(path, method, { instructions: fields.instructions.value });
    if (method === "POST" || method === "DELETE") await organizerRequest(path, method);
    const { instructions, runs, progress } = await organizerRequest(path);
    if(sequence!==organizerRequestSequence||id!==fields.conversation.value)return;
    const active=runs.find(run=>["queued","running"].includes(run.status));
    fields.run.disabled = Boolean(active) || progress.manual_active || !progress.pending_turns;
    fields.pause.disabled = !progress.manual_active;
    list.replaceChildren();
    const completed = progress.manual_total_turns - progress.manual_remaining_turns;
    progressBar.max = Math.max(1, progress.manual_total_turns);
    progressBar.value = completed;
    progressBar.classList.toggle("hidden", !progress.manual_total_turns);
    const dateRange = progress.next_date === progress.last_date ? progress.next_date
      : progress.next_date + " 至 " + progress.last_date;
    const pending = progress.pending_turns
      ? `待整理 ${progress.pending_days} 天 · ${progress.pending_turns} 轮 · 约 ${progress.pending_tokens} Token`
      : "没有待整理内容";
    const series = progress.manual_total_turns ? `本次进度 ${completed} / ${progress.manual_total_turns} 轮` : "";
    progressText.textContent = [pending, dateRange, series].filter(Boolean).join(" · ");
    if(method==="GET"||method==="PUT")fields.instructions.value=instructions;
    const labels = { queued: "排队中", running: "整理中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };
    for (const run of runs) {
      const item = document.createElement("li");
      const time = new Date(run.finished_at || run.started_at || run.queued_at).toLocaleString();
      item.textContent = time + " · " + (labels[run.status] || run.status);
      if (run.organizer_day) item.textContent += " · 聊天日期 " + run.organizer_day;
      if (run.status === "succeeded") item.textContent += " · " + run.processed_count + " 轮对话，" + run.changed_count + " 条记忆变更";
      if (run.error) item.textContent += " · " + run.error;
      list.append(item);
    }
    const latest=runs[0];
    const date = active?.organizer_day || progress.next_date;
    status.textContent = active && date ? "正在整理 " + date
      + (!progress.manual_active && active.trigger_kind === "manual_series" ? " · 本批完成后暂停" : "")
      : progress.manual_active ? "等待整理 " + (date || "")
      : method === "DELETE" ? "已暂停"
      : method === "PUT" ? "已保存"
      : latest?.status === "succeeded" ? "最近整理完成 · " + latest.changed_count + " 条记忆变更"
      : ["failed", "cancelled"].includes(latest?.status) ? "整理已停止 · " + (latest.error || "可手动继续")
      : runs.length ? "当前无运行任务" : "暂无整理记录";
    if ((active || progress.manual_active) && organizerVisible())organizerPollTimer=setTimeout(()=>{
      if(organizerVisible()&&sequence===organizerRequestSequence)void updateConversationOrganizer("POLL");
    },1800);
  } catch(error) {
    if(sequence!==organizerRequestSequence)return;
    status.textContent="读取或提交失败："+error.message;
    fields.run.disabled=false;
  } finally {
    if(sequence===organizerRequestSequence){fieldset.disabled=false;fields.conversation.disabled=false;}
  }
}

conversationOrganizerForm?.elements.conversation.addEventListener("change", () => updateConversationOrganizer());
conversationOrganizerForm?.elements.refresh.addEventListener("click", () => updateConversationOrganizer());
conversationOrganizerForm?.elements.run.addEventListener("click", () => updateConversationOrganizer("POST"));
conversationOrganizerForm?.elements.pause.addEventListener("click", () => updateConversationOrganizer("DELETE"));
conversationOrganizerForm?.addEventListener("submit", event => {
  event.preventDefault();
  updateConversationOrganizer("PUT");
});

async function loadCatchupStatus(action = "") {
  clearTimeout(catchupPollTimer);
  const status = document.querySelector("#catchupStatus");
  const scope = document.querySelector("#catchupScope");
  const progress = document.querySelector("#catchupProgress");
  const start = document.querySelector("#catchupStart");
  const run = document.querySelector("#catchupRun");
  const refresh = document.querySelector("#catchupRefresh");
  start.disabled = run.disabled = refresh.disabled = scope.disabled = true;
  try {
    const data = await organizerRequest("/app/memory-center/catchup", action ? "POST" : "GET",
      action ? { action, conversation_id: scope.value } : undefined);
    progress.max = Math.max(1, data.total);
    progress.value = data.done;
    const state = { queued: "已排队", running: "正在整理一批" }[data.run_status];
    const counts = `全局已整理 ${data.done} / ${data.total} 轮 · 未纳入 ${data.available} 轮`;
    const refreshed="读取于 "+new Date().toLocaleTimeString("zh-CN",{hour12:false});
    status.textContent = [state,counts,data.error,refreshed].filter(Boolean).join(" · ");
    run.disabled=data.running||!data.pending;
    run.textContent=data.running?"正在整理…":"整理一批";
    if(data.running&&organizerVisible())catchupPollTimer=setTimeout(()=>{if(organizerVisible())void loadCatchupStatus();},2000);
  } catch (error) {
    status.textContent = error.message;
    run.disabled = false;
  } finally {
    start.disabled = refresh.disabled = scope.disabled = false;
  }
}

for (const [id, action] of [["catchupStart", "start"], ["catchupRun", "run"], ["catchupRefresh", ""]]) {
  document.querySelector("#" + id)?.addEventListener("click", () => loadCatchupStatus(action));
}

const imageRouteForm = document.querySelector("#imagenRouteForm");
const imageChannel = document.querySelector("#imagenChannel");
const imageRouteSelect = document.querySelector("#imagenRoute");
let imageRouteData = {routes:{}, native_channels:[]};
function renderImageRoute() {
  imageRouteSelect.value = imageRouteData.routes[imageChannel.value] || "";
  updateImageRouteHint();
}
function updateImageRouteHint() {
  const native = imageRouteSelect.value === "native";
  document.querySelector("#imagenRouteHint").textContent = native
    ? imageRouteData.native_channels.includes(imageChannel.value)
      ? "由模型自主使用渠道原生生图；小家保存并交付原图。是否支持以当前模型和渠道实际工具为准，失败不会切换服务。"
      : "当前渠道适配尚未接入原生生图，选择后生成不可用；不会改用外接服务。"
    : imageRouteSelect.value === "external"
      ? imageChannel.value === "claude_code_cli"
        ? "Claude CLI 当前未接入小家生图工具，生成不可用；不会切换为原生生图。"
        : imageChannel.value === "codex"
          ? "使用下方默认外接服务，关闭 Codex 原生生图。配置或执行失败不会切换渠道。"
          : "使用下方默认外接服务。配置或执行失败不会切换渠道。"
      : "该模型渠道未设置生图方式，保持原有行为。每个模型渠道分别保存，设置从下一次调用生效。";
  if (typeof updateImageTestControls === "function") updateImageTestControls();
}
async function loadImageRoutes() {
  try {
    const response = await fetch(API + "/app/imagen/routes", {headers:auth()});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "读取生图方式失败");
    imageRouteData = result;
    renderImageRoute();
  } catch (error) { document.querySelector("#imagenRouteStatus").textContent = error.message; }
}
imageChannel.addEventListener("change", renderImageRoute);
imageRouteSelect.addEventListener("change", updateImageRouteHint);
imageRouteForm.addEventListener("submit", async event => {
  event.preventDefault();
  const button = imageRouteForm.querySelector("button");
  button.disabled = true;
  try {
    const channel = imageChannel.value, mode = imageRouteSelect.value;
    const response = await fetch(API + "/app/imagen/routes", {
      method:"PUT", headers:{...auth(), "Content-Type":"application/json"}, body:JSON.stringify({channel, mode}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "保存生图方式失败");
    imageRouteData = result;
    renderImageRoute();
    document.querySelector("#imagenRouteStatus").textContent = "已保存，下一次调用生效";
    capabilityData = null;
  } catch (error) { document.querySelector("#imagenRouteStatus").textContent = error.message; }
  finally { button.disabled = false; }
});

const imageForm = document.querySelector("#imagenForm");
const imageProfiles = document.querySelector("#imagenProfiles");
const imageModels = document.querySelector("#imagenModels");
let imageConfigData = {items: [], active: ""};
let imageModelRows = new Map();

function currentImageMode() {
  const {provider, protocol, task_mode} = imageForm.elements;
  if (task_mode.value !== "auto") return task_mode.value;
  return provider.value === "huanling" && protocol.value !== "chat" ? "async" : "sync";
}
function currentImageModelInfo() {
  return imageModelRows.get(imageForm.elements.model.value) || {image_capability: {}, parameter_options: {}};
}
function updateImageParameters() {
  const {provider, protocol, task_mode} = imageForm.elements;
  const mode = currentImageMode();
  document.querySelector("#imagenMode").textContent = mode === "sync" ? "同步" : protocol.value === "mj" ? "异步 · Midjourney" : "异步";
  task_mode.querySelector('option[value="async"]').disabled = protocol.value === "chat";
  const info = currentImageModelInfo();
  const known = Object.keys(info.image_capability || {}).length > 0;
  let options = info.parameter_options || {};
  if (!known) {
    if (protocol.value === "gemini") options = {aspect_ratio: [], resolution: []};
    else if (provider.value === "custom") options = {size: [], resolution: [], aspect_ratio: [], quality: []};
  }
  for (const label of imageForm.querySelectorAll("[data-image-param]")) {
    const key = label.dataset.imageParam;
    const input = imageForm.elements[key];
    const select = label.querySelector("select");
    const supported = Object.hasOwn(options, key);
    const values = supported ? options[key] : [];
    label.classList.toggle("hidden", !supported);
    select.disabled = !supported || !values.length;
    select.classList.toggle("hidden", select.disabled);
    input.classList.toggle("hidden", !select.disabled);
    if (values.length) {
      select.replaceChildren(new Option("自动", "auto"), ...values.filter(value => value !== "auto").map(value => new Option(value, value)));
      if (input.value !== "auto" && !values.includes(input.value)) input.value = "auto";
      select.value = input.value || "auto";
    }
  }
  document.querySelector("#imagenModelCapability").textContent = known
    ? `已获取模型能力 · 最多 ${info.reference_limit ?? 1} 张参考图`
    : imageModelRows.has(imageForm.elements.model.value) ? "当前模型没有返回能力信息。"
    : provider.value === "huanling" && protocol.value !== "gemini" ? "获取模型后可选择上游支持的尺寸等参数。" : "";
  if (typeof updateImageTestReferenceState === "function") updateImageTestReferenceState();
}
function clearImageModelRows() {
  imageModelRows = new Map();
  imageModels.replaceChildren(new Option("获取后选择模型", ""));
  updateImageParameters();
}
function fillImageProfile(id) {
  const item = imageConfigData.items.find(profile => profile.id === id);
  const defaults = {provider:"huanling", base_url:"https://api.huanling.icu/v1", protocol:"images", task_mode:"auto",
    size:"auto", quality:"auto", aspect_ratio:"auto", resolution:"auto"};
  for (const key of ["label", "provider", "base_url", "protocol", "task_mode", "url", "edit_url", "models_url", "tasks_url", "model",
    "size", "quality", "aspect_ratio", "resolution", "positive_prompt", "negative_prompt"]) {
    imageForm.elements[key].value = item?.[key] ?? defaults[key] ?? "";
  }
  imageForm.elements.key.value = "";
  imageForm.elements.edit_enabled.checked = item?.edit_enabled ?? true;
  clearImageModelRows();
  if (item) {
    imageModelRows.set(item.model, {id:item.model, image_capability:item.image_capability, parameter_options:item.parameter_options, reference_limit:item.reference_limit});
  }
  updateImageParameters();
  document.querySelector("#imagenUse").classList.toggle("hidden", !item || id === imageConfigData.active);
  document.querySelector("#imagenDelete").classList.toggle("hidden", !item);
  document.querySelector("#imagenDisable").classList.toggle("hidden", !item || id !== imageConfigData.active);
}
async function imageConfigRequest(path = "", method = "GET", body) {
  const response = await fetch(API + "/app/imagen/config" + path, {
    method, headers: {...auth(), "Content-Type":"application/json"}, ...(body ? {body:JSON.stringify(body)} : {}),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || result.detail || "配置操作失败");
  imageConfigData = result;
  imageProfiles.replaceChildren(new Option("新增配置", ""), ...result.items.map(item => new Option(item.label + (item.id === result.active ? " · 默认" : ""), item.id)));
  imageProfiles.value = result.active || result.items[0]?.id || "";
  fillImageProfile(imageProfiles.value);
}
async function loadImageProfiles() {
  imageChannel.value = ["codex", "openai_compatible", "anthropic_compatible", "claude_code_cli"].includes(providerId) ? providerId : "codex";
  await loadImageRoutes();
  imageTestButton.disabled = true;
  try { await imageConfigRequest(); }
  catch (error) { document.querySelector("#imagenStatus").textContent = error.message; }
  await loadImageTest();
}
async function updateImageProfile(path, method, body) {
  try {
    await imageConfigRequest(path, method, body);
    document.querySelector("#imagenStatus").textContent = "已保存";
    capabilityData = null;
  } catch (error) { document.querySelector("#imagenStatus").textContent = error.message; }
}
imageProfiles.addEventListener("change", () => fillImageProfile(imageProfiles.value));
imageModels.onchange = () => {
  if (imageModels.value) imageForm.elements.model.value = imageModels.value;
  updateImageParameters();
};
imageForm.elements.model.addEventListener("input", () => {
  imageModels.value = imageForm.elements.model.value;
  updateImageParameters();
});
for (const key of ["provider", "protocol", "base_url", "models_url"]) {
  imageForm.elements[key].addEventListener("change", () => {
    if (key === "provider" && imageForm.elements.provider.value === "huanling" && !imageForm.elements.base_url.value) {
      imageForm.elements.base_url.value = "https://api.huanling.icu/v1";
    }
    if (imageForm.elements.protocol.value === "chat" && imageForm.elements.task_mode.value === "async") imageForm.elements.task_mode.value = "auto";
    clearImageModelRows();
  });
}
imageForm.elements.task_mode.addEventListener("change", updateImageParameters);
for (const select of imageForm.querySelectorAll("[data-image-options]")) {
  select.addEventListener("change", () => { imageForm.elements[select.dataset.imageOptions].value = select.value; });
}
document.querySelector("#imagenLoadModels").addEventListener("click", async event => {
  const button = event.currentTarget;
  const status = document.querySelector("#imagenModelCapability");
  if (button.disabled) return;
  button.disabled = true;
  button.textContent = "正在获取模型…";
  status.textContent = "正在获取模型列表…";
  try {
    const fields = () => ({
      id: imageProfiles.value, base_url: imageForm.elements.base_url.value, models_url: imageForm.elements.models_url.value,
      key: imageForm.elements.key.value, provider: imageForm.elements.provider.value, protocol: imageForm.elements.protocol.value,
      task_mode: imageForm.elements.task_mode.value,
    });
    const body = fields();
    const response = await fetch(API + "/app/imagen/config/models", {
      method: "POST", headers: {...auth(), "Content-Type":"application/json"}, body: JSON.stringify(body),
    });
    const result = await response.json().catch(() => ({}));
    if (JSON.stringify(fields()) !== JSON.stringify(body)) {
      status.textContent = "连接配置已变化，请重新获取模型。";
      return;
    }
    if (!response.ok) {
      const code = result.upstream_status != null ? `上游 HTTP ${result.upstream_status}` : `HTTP ${response.status}`;
      throw new Error(`${code} · ${result.error || result.detail || "获取模型失败"}`);
    }
    if (!Array.isArray(result.models) || !Array.isArray(result.items)) throw new Error("模型目录响应格式无效");
    imageModelRows = new Map(result.items.map(model => [model.id, model]));
    imageModels.replaceChildren(new Option("请选择模型", ""), ...result.models.map(model => new Option(model, model)));
    const modelId = imageForm.elements.model;
    if (!modelId.value.trim() && result.models.length) modelId.value = result.models[0];
    imageModels.value = result.models.includes(modelId.value) ? modelId.value : "";
    updateImageParameters();
    const capability = status.textContent;
    status.textContent = result.models.length
      ? `已获取 ${result.models.length} 个模型，可选择或手动填写模型 ID。${capability ? " " + capability : ""}`
      : "模型目录未返回可用模型，可手动填写模型 ID。";
  } catch (error) {
    status.textContent = `获取模型失败：${error.message}`;
  } finally {
    button.disabled = false;
    button.textContent = "获取模型";
  }
});
document.querySelector("#imagenUse").onclick = () => { if (imageProfiles.value) updateImageProfile("/" + encodeURIComponent(imageProfiles.value) + "/use", "POST"); };
document.querySelector("#imagenDisable").onclick = () => updateImageProfile("/disabled/use", "POST");
document.querySelector("#imagenDelete").onclick = () => { if (imageProfiles.value && confirm("删除这套生图配置？")) updateImageProfile("/" + encodeURIComponent(imageProfiles.value), "DELETE"); };
function currentImageProfile() {
  return {...Object.fromEntries(new FormData(imageForm)), id:imageProfiles.value, edit_enabled:imageForm.elements.edit_enabled.checked,
    image_capability: currentImageModelInfo().image_capability || {}};
}
imageForm.addEventListener("submit", event => {
  event.preventDefault();
  updateImageProfile("", "PUT", currentImageProfile());
});

const imageJobLabels = {
  queued:"等待提交", submitting:"正在提交", processing:"上游生成中", running:"生成中", delivering:"正在交付图片",
  succeeded:"图片已生成", failed:"生成失败", interrupted:"任务已中断", unknown:"提交结果未知",
  poll_failed:"任务查询失败", download_failed:"图片交付失败",
};
function imageJobText(job) {
  if (!job) return "图片生成中…";
  const parts = [imageJobLabels[job.status] || job.status];
  if (job.http_status != null && job.error) parts.push("HTTP " + job.http_status);
  if (job.error) parts.push(job.error);
  return parts.join(" · ");
}
const imageTestForm = document.querySelector("#imagenTestForm");
const imageTestStatus = document.querySelector("#imagenTestStatus");
const imageTestPreview = document.querySelector("#imagenTestPreview");
const imageTestButton = imageTestForm.querySelector("button[type=submit]");
const imageTestResume = document.querySelector("#imagenTestResume");
const activeImageJobs = new Set(["queued", "submitting", "processing", "running", "delivering"]);
let imageTestJob = null;
let imageTestTimer = 0;
let imageTestVersion = 0;
let imageTestSubmitting = false;
let imageTestChecking = false;
let imageTestResultUrls = "";
const imageTestReferenceInput = document.querySelector("#imagenTestReferenceInput");
const imageTestReferencePick = document.querySelector("#imagenTestReferencePick");
const imageTestReferenceList = document.querySelector("#imagenTestReferences");
const imageTestReferenceHint = document.querySelector("#imagenTestReferenceHint");
const imageTestReferenceStatus = document.querySelector("#imagenTestReferenceStatus");
let imageTestReferences = [];
let imageTestUploading = 0;

function formatImageTestSize(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value <= 0) return "大小未知";
  if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(2)} MB`;
  if (value >= 1024) return `${Math.round(value / 1024)} KB`;
  return `${value} B`;
}
function selectedImageTestRoute() {
  return {channel: imageChannel.value, mode: imageRouteSelect.value, native: imageRouteSelect.value === "native"};
}
function imageTestEditCapability() {
  const route = selectedImageTestRoute();
  if (route.native) return route.channel === "codex"
    ? {ok: true, limit: 16, reason: ""}
    : {ok: false, limit: 0, reason: "当前渠道尚未接入原生生图测试；不会改用外接服务。"};
  if (!imageForm.elements.edit_enabled.checked) {
    return {ok: false, limit: 0, reason: "当前配置未启用修图，请先在高级接口设置中开启「支持修图」。"};
  }
  const rawLimit = currentImageModelInfo().reference_limit;
  const limit = Number.isInteger(rawLimit) ? rawLimit : 1;
  if (limit <= 0) return {ok: false, limit: 0, reason: "当前模型不支持修图。"};
  return {ok: true, limit, reason: ""};
}
function updateImageTestControls() {
  const active = !!imageTestJob && activeImageJobs.has(imageTestJob.status);
  const busy = imageTestSubmitting || imageTestChecking;
  const uploading = imageTestUploading > 0;
  const capability = imageTestEditCapability();
  const unsupported = imageTestReferences.length > 0 && !capability.ok;
  const route = selectedImageTestRoute();
  const unavailable = route.native && route.channel !== "codex";
  imageTestButton.disabled = active || busy || uploading || unsupported || unavailable;
  document.querySelector("#imagenTestRouteHint").textContent = unavailable
    ? "当前渠道尚未接入原生生图测试，不会改用外接服务。"
    : route.native ? "本次使用 Codex 当前所选模型的原生生图，无需填写外接服务。测试可能产生费用，结果仅保存在测试区。"
    : route.mode === "external" ? "本次使用下方外接服务表单（含未保存的修改）。测试可能产生费用。"
    : "保持原有行为：沿用外接服务表单测试。要测试原生生图，请在上方明确选择。测试可能产生费用。";
  imageTestButton.textContent = active ? "任务进行中…" : uploading ? "参考图片上传中…" : imageTestReferences.length ? "测试修图" : "测试生成图片";
  imageTestResume.disabled = active || busy || uploading;
  imageTestReferencePick.disabled = active || busy || uploading || unavailable;
  imageTestReferenceHint.classList.toggle("is-warning", unsupported);
  imageTestReferenceHint.textContent = !imageTestReferences.length
    ? route.native ? "可添加参考图片交给原生工具修改；是否支持以当前模型为准。" : "不添加参考图片时调用生图接口。"
    : !capability.ok ? `修图不可用：${capability.reason}`
    : `已选择 ${imageTestReferences.length} / ${capability.limit} 张参考图片，测试将使用${route.native ? "原生工具修改图片" : "修图接口"}。`;
  for (const button of imageTestReferenceList.querySelectorAll("button[data-reference-remove]")) {
    button.disabled = active || busy || uploading;
  }
}
function renderImageTestReferences() {
  imageTestReferenceList.replaceChildren(...imageTestReferences.map((item, index) => {
    const row = document.createElement("div");
    row.className = "imagen-test-reference";
    const preview = document.createElement("button");
    preview.type = "button";
    preview.className = "imagen-test-reference-preview";
    preview.setAttribute("aria-label", `查看参考图片 ${item.name || index + 1}`);
    const image = document.createElement("img");
    image.src = item.previewUrl;
    image.alt = item.name || `参考图片 ${index + 1}`;
    preview.append(image);
    preview.onclick = () => openImageViewer(item.url || item.previewUrl, image.alt);
    const info = document.createElement("div");
    info.className = "imagen-test-reference-info";
    const name = document.createElement("span");
    name.className = "imagen-test-reference-name";
    name.textContent = item.name || `参考图片 ${index + 1}`;
    const meta = document.createElement("span");
    meta.className = "muted";
    meta.textContent = `${formatImageTestSize(item.size)}${item.uploading ? " · 正在上传…" : ""}`;
    info.append(name, meta);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "imagen-test-reference-remove";
    remove.dataset.referenceRemove = "1";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `移除 ${item.name || "参考图片"}`);
    remove.onclick = () => removeImageTestReference(item);
    row.append(preview, info, remove);
    return row;
  }));
  updateImageTestControls();
}
function updateImageTestReferenceState() {
  if (!imageTestReferences.length) imageTestReferenceStatus.textContent = "";
  updateImageTestControls();
}
function removeImageTestReference(item) {
  const index = imageTestReferences.indexOf(item);
  if (index < 0 || item.uploading) return;
  imageTestReferences.splice(index, 1);
  URL.revokeObjectURL(item.previewUrl);
  imageTestReferenceStatus.textContent = "";
  renderImageTestReferences();
}
async function addImageTestReferenceFiles(input) {
  const files = Array.from(input.files || []);
  input.value = "";
  if (!files.length) return;
  const capability = imageTestEditCapability();
  if (!capability.ok) {
    imageTestReferenceStatus.textContent = `无法添加参考图片：${capability.reason}`;
    updateImageTestControls();
    return;
  }
  const remaining = capability.limit - imageTestReferences.length;
  if (remaining <= 0) {
    imageTestReferenceStatus.textContent = `当前模型最多支持 ${capability.limit} 张参考图片。`;
    return;
  }
  imageTestReferenceStatus.textContent = files.length > remaining
    ? `当前模型最多支持 ${capability.limit} 张参考图片，已忽略多出的 ${files.length - remaining} 张。` : "";
  let accepted = 0;
  for (const file of files) {
    if (accepted >= remaining) break;
    const mime = imageType(file);
    if (!["image/png", "image/jpeg", "image/webp", "image/gif"].includes(mime)) {
      imageTestReferenceStatus.textContent = `已跳过 ${file.name}：仅支持 PNG、JPEG、WebP 或 GIF 图片。`;
      continue;
    }
    if (!file.size || file.size > 50 * 1024 * 1024) {
      imageTestReferenceStatus.textContent = `已跳过 ${file.name}：图片大小需在 50 MB 以内。`;
      continue;
    }
    accepted += 1;
    const entry = {
      name: file.name, size: file.size, mime, kind: "image", url: "",
      previewUrl: URL.createObjectURL(file), uploading: true,
    };
    imageTestReferences.push(entry);
    imageTestUploading += 1;
    renderImageTestReferences();
    void upload(file).then(result => {
      if (!imageTestReferences.includes(entry)) return;
      entry.url = result.url;
      entry.name = result.name || entry.name;
      entry.size = result.size || entry.size;
      entry.mime = result.mime || entry.mime;
      entry.uploading = false;
    }).catch(error => {
      const index = imageTestReferences.indexOf(entry);
      if (index >= 0) imageTestReferences.splice(index, 1);
      URL.revokeObjectURL(entry.previewUrl);
      imageTestReferenceStatus.textContent = `参考图片上传失败：${error.message}`;
    }).finally(() => {
      imageTestUploading -= 1;
      renderImageTestReferences();
    });
  }
  updateImageTestControls();
}

function renderImageTest(job) {
  imageTestJob = job;
  const active = !!job && activeImageJobs.has(job.status);
  imageTestResume.classList.toggle("hidden", !job?.can_resume);
  updateImageTestControls();
  if (job) {
    const elapsed = (job.elapsed_ms / 1000).toFixed(1);
    imageTestStatus.textContent = `${job.test_mode === "native" ? "Codex 原生" : "外接服务"}${job.model ? " · " + job.model : ""} · ${imageJobText(job)} · ${elapsed} 秒` + (job.upstream_status ? ` · 上游 ${job.upstream_status}` : "") + (job.upstream_id ? `
上游任务 ${job.upstream_id}` : "");
  } else imageTestStatus.textContent = "";
  const attachments = job?.result?.attachments || [];
  const urls = attachments.map(item => item.url);
  const resultKey = JSON.stringify(urls);
  if (resultKey !== imageTestResultUrls) {
    imageTestResultUrls = resultKey;
    imageTestPreview.replaceChildren(...attachments.map((item, index) => {
      const button = document.createElement("button");
      button.type = "button";
      const image = document.createElement("img");
      image.src = imageThumbnailUrl(item.url);
      image.alt = `测试结果 ${index + 1}`;
      image.onerror = () => { if (image.src.endsWith("/thumbnail")) image.src = item.url; };
      button.append(image);
      button.onclick = () => openImageViewer(item.url, image.alt, urls, index);
      return button;
    }));
  }
  if (active) scheduleImageTest();
}
function scheduleImageTest() {
  clearTimeout(imageTestTimer);
  imageTestTimer = setTimeout(() => {
    if (!document.querySelector("#settingsView").classList.contains("hidden") && !document.querySelector("#imagenSettings").classList.contains("hidden")) void loadImageTest();
  }, 2000);
}
async function loadImageTest() {
  if (imageTestSubmitting) return;
  clearTimeout(imageTestTimer);
  const version = ++imageTestVersion;
  imageTestChecking = true;
  updateImageTestControls();
  try {
    const response = await fetch(API + "/app/imagen/config/test/latest", {headers:auth()});
    if (!response.ok) throw new Error("任务状态读取失败");
    const job = await response.json();
    if (version === imageTestVersion) {
      imageTestChecking = false;
      renderImageTest(job);
    }
  } catch (error) {
    if (version !== imageTestVersion) return;
    imageTestStatus.textContent = error.message + "，正在重新查询原任务…";
    scheduleImageTest();
  }
}
async function submitImageTest(path, body) {
  if (imageTestSubmitting || imageTestChecking) return;
  imageTestSubmitting = true;
  ++imageTestVersion;
  clearTimeout(imageTestTimer);
  updateImageTestControls();
  imageTestStatus.textContent = path ? "正在恢复原任务…" : "正在提交测试…";
  try {
    const response = await fetch(API + "/app/imagen/config/test" + path, {
      method: "POST", headers: {...auth(), "Content-Type":"application/json"}, ...(body ? {body:JSON.stringify(body)} : {}),
    });
    const result = await response.json();
    if (!response.ok) {
      imageTestSubmitting = false;
      renderImageTest(imageTestJob);
      imageTestStatus.textContent = result.error || "测试请求失败";
      return;
    }
    imageTestSubmitting = false;
    renderImageTest(result);
  } catch (error) {
    imageTestSubmitting = false;
    imageTestChecking = true;
    imageTestStatus.textContent = "请求结果未知，正在查询原测试任务…";
    updateImageTestControls();
    scheduleImageTest();
  }
}
imageTestForm.addEventListener("submit", event => {
  event.preventDefault();
  if (imageTestButton.disabled) return;
  const route = selectedImageTestRoute();
  if (route.native && route.channel !== "codex") {
    imageTestStatus.textContent = "当前渠道尚未接入原生生图测试；不会改用外接服务。";
    return;
  }
  let profile;
  if (!route.native) {
    if (!imageForm.elements.base_url.reportValidity() || !imageForm.elements.model.reportValidity()) return;
    profile = currentImageProfile();
    profile.label ||= "测试配置";
  }
  const prompt = imageTestForm.elements.prompt.value.trim();
  if (!prompt) {
    imageTestStatus.textContent = "请输入测试提示词";
    return;
  }
  if (imageTestUploading || imageTestReferences.some(item => item.uploading)) {
    imageTestStatus.textContent = "参考图片仍在上传，请稍候";
    return;
  }
  const references = imageTestReferences.map(({url, name, size, mime}) => ({url, name, size, mime, kind: "image"}));
  if (references.some(item => !item.url)) {
    imageTestStatus.textContent = "参考图片未上传完成，请稍候";
    return;
  }
  if (references.length) {
    const capability = imageTestEditCapability();
    if (!capability.ok) {
      imageTestStatus.textContent = `修图不可用：${capability.reason}`;
      return;
    }
    if (references.length > capability.limit) {
      imageTestStatus.textContent = `当前模型最多支持 ${capability.limit} 张参考图片`;
      return;
    }
  }
  void submitImageTest("", {channel:route.channel, mode:route.mode, ...(profile ? {profile} : {}),
    prompt, references, request_id: crypto.randomUUID().replaceAll("-", "")});
});
imageTestResume.onclick = () => {
  if (imageTestJob?.can_resume && !imageTestResume.disabled) void submitImageTest("/" + encodeURIComponent(imageTestJob.id) + "/resume");
};
imageTestReferencePick.onclick = () => imageTestReferenceInput.click();
imageTestReferenceInput.addEventListener("change", () => { void addImageTestReferenceFiles(imageTestReferenceInput); });
imageForm.elements.edit_enabled.addEventListener("change", updateImageTestReferenceState);

let siwcPoll = null;
function renderSIWC() {
  const config = settingsData.find(item => item.provider_id === "siwc");
  const authorization = config?.authorization || {};
  const labels = {connected:"已连接", disconnected:"未授权", connecting:"等待浏览器授权", reauth_required:"授权已失效，请重新授权"};
  document.querySelector("#siwcStatus").textContent = `${labels[authorization.status] || "未授权"}${authorization.sharing ? " · ChatGPT plan usage 已开启" : " · 未开启订阅调用"}${authorization.error ? " · " + authorization.error : ""}`;
  document.querySelector("#siwcLogin").textContent = authorization.status === "connecting" ? "重新开始 ChatGPT 授权" : "Continue with ChatGPT";
  if (authorization.status === "connecting" && !siwcPoll) siwcPoll = setTimeout(pollSIWC, 2000);
  const selected = document.querySelector("#settingsProfile").value || config?.active_profile_id || "";
  const profileSelect = document.querySelector("#settingsProfile");
  profileSelect.replaceChildren(new Option("选择模型", ""), ...siwcModelOptions(config?.profiles || []));
  profileSelect.value = selected;
  const models = document.querySelector("#siwcModel");
  models.replaceChildren(new Option("选择目录中的模型", ""), ...siwcModelOptions(config?.profiles || []));
  models.value = selected;
  const profile = config?.profiles?.find(p => p.id === selected);
  const efforts = document.querySelector("#siwcReasoning");
  efforts.replaceChildren(new Option(profile?.default_reasoning_effort ? `服务端默认 · ${profile.default_reasoning_effort}` : "服务端默认", ""), ...(profile?.supported_reasoning_efforts || []).map(e => new Option(REASONING_LABELS[e] || e, e)));
  efforts.value = profile?.reasoning_effort || "";
  efforts.disabled = !profile || !authorization.sharing;
  document.querySelector("#siwcLogout").disabled = authorization.status === "disconnected";
  document.querySelector("#siwcModels").disabled = !authorization.sharing;
  document.querySelector("#useProvider").disabled = !profile || !authorization.sharing || modelSwitchPending;
}
async function siwcRequest(path, method = "POST", body) {
  const response = await fetch(`${API}/app/settings/siwc${path}`, {method, headers:{"Content-Type":"application/json"}, ...(body ? {body:JSON.stringify(body)} : {})});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "订阅授权操作失败");
  if (result.claude) settingsData = result.claude;
  return result;
}
async function pollSIWC() {
  clearTimeout(siwcPoll);siwcPoll = null;
  try {
    const result = await siwcRequest("", "GET");
    const config = settingsData.find(item => item.provider_id === "siwc");
    if (config) config.authorization = result;
    renderSIWC();
    if (result.status === "connecting") return;
    document.querySelector("#siwcAuthorize").classList.add("hidden");
    if (result.sharing) {await siwcRequest("/models"); renderSIWC(); renderModelConnectionOverview();}
  } catch(error) {settingsMessage.textContent = error.message;}
}
document.querySelector("#siwcLogin").addEventListener("click", async () => {
  const button = document.querySelector("#siwcLogin");button.disabled = true;
  clearTimeout(siwcPoll);siwcPoll = null;
  document.querySelector("#siwcAuthorize").classList.add("hidden");
  try {
    const result = await siwcRequest("/login");
    if (!result.authorization_url) throw new Error(result.error || "未能建立授权，请重试");
    const link = document.querySelector("#siwcAuthorize");
    link.href = result.authorization_url;link.classList.remove("hidden");
    settingsMessage.textContent = "请在同一个手机浏览器中打开此新链接并完成授权。完成后可关闭授权页，小家会自动检查状态；若会话失效，请重新开始授权。";
    clearTimeout(siwcPoll);siwcPoll = setTimeout(pollSIWC, 2000);
  } catch(error) {settingsMessage.textContent = error.message;} finally {button.disabled = false;}
});
document.querySelector("#siwcLogout").addEventListener("click", async () => {
  clearTimeout(siwcPoll);siwcPoll = null;
  try {await siwcRequest("/logout");} catch(error) {settingsMessage.textContent = error.message;}
  document.querySelector("#siwcAuthorize").classList.add("hidden");
  await pollSIWC();
});
document.querySelector("#siwcModels").addEventListener("click", async () => {
  try {await siwcRequest("/models");renderSIWC();renderModelConnectionOverview();} catch(error) {settingsMessage.textContent = error.message;}
});
document.querySelector("#siwcModel").addEventListener("change", event => {
  document.querySelector("#settingsProfile").value = event.target.value;renderSIWC();
});
document.querySelector("#siwcReasoning").addEventListener("change", async event => {
  try {await siwcRequest("/reasoning", "PUT", {model:document.querySelector("#siwcModel").value, effort:event.target.value});updateModelPill();} catch(error) {settingsMessage.textContent = error.message;}
  renderSIWC();
});
