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
  model: "模型与连接",
  memory: "记忆系统",
  personalization: "个性化",
  notifications: "通知",
  voice: "语音设置",
  advanced: "诊断与高级设置",
};

function applySettingsPayload(result) {
  settingsData = result.claude || settingsData;
  chatModelSettings = result.chat_model || chatModelSettings;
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
  return config?.profiles?.find(item => item.id === config.active_profile_id) || config;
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
    display_name: profile?.model || (providerId === "claude_code_cli" ? "Claude Code 默认" : "模型默认"),
    provider_label: route?.[1] || providerId,
    reasoning_effort: "",
  };
}

function updateModelPill() {
  if (!modelPillLabel) return;
  const selected = activeChatModel();
  const effort = selected.reasoning_effort ? REASONING_LABELS[selected.reasoning_effort] || selected.reasoning_effort : "默认";
  modelPillLabel.textContent = `${selected.display_name} · ${effort}`;
  document.querySelector("#modelPill").title = `${selected.display_name} · ${effort}`;
}

function availableChatModels() {
  const items = codexModels.map(model => {
    const capability = codexCapability(model);
    return {
      provider_id: "codex",
      model,
      display_name: capability?.display_name || model,
      provider_label: "Codex",
    };
  });
  for (const config of settingsData.filter(item => item.ready)) {
    if (config.provider_id === "claude_code_cli") {
      items.push({
        provider_id: config.provider_id,
        model: config.model || "",
        display_name: config.model || "Claude Code 默认",
        provider_label: "Claude Code",
      });
      continue;
    }
    for (const profile of config.profiles || []) {
      if (!profile.model || !profile.api_key_configured) continue;
      items.push({
        provider_id: config.provider_id,
        profile_id: profile.id,
        model: profile.model,
        display_name: profile.model,
        provider_label: ROUTES.find(([id]) => id === config.provider_id)?.[1] || config.provider_id,
      });
    }
  }
  return items;
}

function isActiveChatModel(item, active) {
  if (item.provider_id !== active.provider_id) return false;
  if (item.provider_id === "codex") return item.model === active.model;
  return item.profile_id ? item.profile_id === active.profile_id : item.model === active.model;
}

function renderModelSheet(filter = "") {
  const active = activeChatModel();
  const items = availableChatModels();
  const query = filter.trim().toLocaleLowerCase("zh-CN");
  const visible = items.filter(item => `${item.display_name} ${item.provider_label}`.toLocaleLowerCase("zh-CN").includes(query));
  document.querySelector("#modelSearchWrap").classList.toggle("hidden", items.length <= 5);
  const list = document.querySelector("#modelChoiceList");
  list.replaceChildren(...visible.map(item => {
    const button = document.createElement("button");
    const selected = isActiveChatModel(item, active);
    button.type = "button";
    button.className = "model-choice";
    button.setAttribute("role", "option");
    button.setAttribute("aria-selected", String(selected));
    button.innerHTML = `<span><strong></strong><small></small></span><span class="model-check" aria-hidden="true">${selected ? "✓" : ""}</span>`;
    button.querySelector("strong").textContent = item.display_name;
    button.querySelector("small").textContent = item.provider_label;
    button.addEventListener("click", () => selectChatModel(item, button));
    return button;
  }));
  if (!visible.length) list.textContent = query ? "没有匹配的模型。" : "还没有已配置且可用的模型。";

  const reasoning = document.querySelector("#reasoningChoices");
  const hint = document.querySelector("#reasoningHint");
  const capability = active.provider_id === "codex" ? codexCapability(active.model) : null;
  const efforts = capability?.supported_reasoning_efforts || [];
  if (!efforts.length) {
    hint.textContent = active.provider_id === "codex"
      ? "暂时没有可靠的模型能力信息，将使用模型默认值。"
      : "这个 Provider 暂未接入可验证的思考强度，保持模型默认。";
    const button = document.createElement("button");
    button.type = "button";
    button.disabled = true;
    button.className = "reasoning-choice selected";
    button.textContent = "模型默认";
    reasoning.replaceChildren(button);
    return;
  }
  hint.textContent = `仅显示 ${active.display_name} 实际支持的档位。`;
  reasoning.replaceChildren(...efforts.map(effort => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `reasoning-choice${effort === active.reasoning_effort ? " selected" : ""}`;
    button.textContent = REASONING_LABELS[effort] || effort;
    button.addEventListener("click", () => saveReasoningEffort(effort, button));
    return button;
  }));
}

async function switchChatProvider(item) {
  if (conversationBound && item.provider_id !== providerId) {
    const response = await fetch(`${API}/app/conversations/${encodeURIComponent(conversationId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider_id: item.provider_id }),
    });
    if (!response.ok) throw new Error(response.status === 409 ? "正在回复，请稍后再切换模型。" : "聊天通道切换失败。");
  }
  if (["anthropic_compatible", "openai_compatible"].includes(item.provider_id) && item.profile_id) {
    const response = await fetch(`${API}/app/settings/claude/${item.provider_id}/profiles/${item.profile_id}/use`, { method: "POST" });
    if (!response.ok) throw new Error("模型配置切换失败。");
    settingsData = (await response.json()).claude;
  }
  const nextAgent = ROUTES.find(([id]) => id === item.provider_id)?.[2] || "codex";
  setRoute(nextAgent, item.provider_id, conversationBound);
}

async function selectChatModel(item, button) {
  button.disabled = true;
  try {
    await switchChatProvider(item);
    if (item.provider_id === "codex") {
      const response = await fetch(`${API}/app/settings/chat-model`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: item.model, reasoning_effort: reasoningForModel(item.model) }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "模型切换失败");
      chatModelSettings = result.chat_model;
    }
    updateModelPill();
    renderModelSheet(document.querySelector("#modelSearch").value);
  } catch (error) {
    showMemoryToast(error.message, true, 2600);
    button.disabled = false;
  }
}

async function saveReasoningEffort(effort, button) {
  button.disabled = true;
  try {
    const response = await fetch(`${API}/app/settings/chat-model`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: chatModelSettings.model || "", reasoning_effort: effort }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "思考强度保存失败");
    chatModelSettings = result.chat_model;
    updateModelPill();
    renderModelSheet(document.querySelector("#modelSearch").value);
  } catch (error) {
    showMemoryToast(error.message, true, 2600);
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
  renderModelSheet();
  if (!modelSheet.open) modelSheet.showModal();
  try {
    await refreshModelPickerSettings();
    renderModelSheet();
  } catch (error) {
    document.querySelector("#modelChoiceList").textContent = `模型列表读取失败：${error.message}`;
  }
}

function showSettingsCategory(category = "") {
  if (category === "voice") voiceSettings.load();
  settingsScrollPositions.set(activeSettingsCategory, document.querySelector("#settingsView").scrollTop);
  activeSettingsCategory = category;
  document.querySelector("#settingsCategories").classList.toggle("hidden", Boolean(category));
  document.querySelectorAll("[data-settings-category]").forEach(section => {
    section.classList.toggle("hidden", section.dataset.settingsCategory !== category);
  });
  document.querySelector("#settingsTitle").textContent = SETTINGS_TITLES[category] || "设置";
  document.querySelector("#settingsHome").setAttribute("aria-label", category ? "返回设置" : settingsReturnView === "chat" ? "返回聊天" : "回家");
  requestAnimationFrame(() => {
    document.querySelector("#settingsView").scrollTop = settingsScrollPositions.get(category) || 0;
  });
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
    document.querySelector("#chatModelMessage").textContent = "模型列表来自本机 Codex 目录；选择默认可继续沿用原有行为。";
  } else {
    showChatModelInput(true, preferredModel);
    document.querySelector("#chatModelMessage").textContent = "本机模型列表暂不可用，可手动输入模型 ID，留空则沿用默认模型。";
  }
}

function showProviderFields() {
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
  document.querySelector("#visionEnabled").checked = profile?.vision_enabled === true;
  document.querySelector("#apiStreamEnabled").checked = profile?.stream_enabled === true;
}

async function ensureSelectedProviderVision(filesToSend) {
  const hasImage = filesToSend.some(file => file.type.startsWith("image/"));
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
  const upstream = mode === "xinchao_native";
  const modeSelect = document.querySelector("#memoryWriterMode");
  const providerSelect = document.querySelector("#memoryWriterProvider");
  modeSelect.value = mode;
  modeSelect.disabled = upstream;
  providerSelect.replaceChildren(...ROUTES.map(([id, label]) => {
    const option = document.createElement("option");
    option.value = id;
    option.textContent = label;
    return option;
  }));
  providerSelect.value = memoryWriterSettings.provider_id || "codex";
  document.querySelector("#memoryWriterDedicated").classList.toggle(
    "hidden", upstream || mode !== "dedicated",
  );
  document.querySelector("#memoryWriterConsent").classList.add("hidden");
  document.querySelector("#saveMemoryWriter").classList.toggle("hidden", upstream);
  if (!upstream) showMemoryWriterProviderFields(true);
  showMemoryWriterRetryCount();
  document.querySelector("#memoryWriterMessage").textContent = upstream
    ? "当前由心潮念 / Ombre Brain upstream grow 负责拆分、门卫、合并与去重；Home 不再运行第二套记忆整理模型。"
    : memoryWriterSettings.legacy_default
      ? "当前沿用原有 Codex Writer；保存后才会切换。"
      : mode === "follow" ? "每轮使用实际生成该回复的模型。" : "使用独立指定的模型整理记忆。";
}

function showMemoryWriterRetryCount() {
  const retry = document.querySelector("#retryMemoryWriter");
  retry.disabled = memoryWriterRetryableCount === 0;
  retry.textContent = memoryWriterRetryableCount
    ? `重试待处理任务（${memoryWriterRetryableCount}）`
    : "没有待重试任务";
}

function renderPersonalityGrowth(items) {
  updatePersonalityGrowthNotice(items);
  const visible = items.filter(item => ["awaiting_sienna", "postponed", "approved_pending_result"].includes(item.state));
  const pending = visible.filter(item => item.state === "awaiting_sienna");
  personalityGrowthStatus.textContent = visible.length
    ? `${pending.length} 条认识等待决定；暂缓和需要人工核对的记录也保留在这里。`
    : "目前没有需要你确认的正式人格晋升。";
  personalityGrowthList.replaceChildren(...visible.map(item => {
    const card = document.createElement("article");
    card.className = "personality-growth-card";
    const title = document.createElement("strong");
    title.textContent = item.statement;
    const detail = document.createElement("p");
    detail.className = "muted";
    const stateNote = item.state === "postponed"
      ? " · 已暂缓，可稍后重新决定"
      : item.state === "approved_pending_result" ? " · 晋升结果不确定，需要人工核对，系统不会自动重试" : "";
    detail.textContent = `${item.aspect} · dream 见证 ${item.dream_dates.length}/${item.promotion_threshold} · ${item.reason}${stateNote}`;
    const source = document.createElement("p");
    source.className = "muted";
    source.textContent = `来源消息：${item.source_message_ids.join("、")}${item.supersedes ? ` · 拟取代：${item.supersedes}` : ""}`;
    const actions = document.createElement("div");
    actions.className = "personality-growth-actions";
    const decisions = item.state === "approved_pending_result"
      ? []
      : [["approve", "同意晋升"], ["postpone", "暂缓"], ["reject", "拒绝"]];
    for (const [decision, label] of decisions) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = decision === "approve" ? "primary-button" : "secondary-button";
      button.textContent = label;
      button.addEventListener("click", async () => {
        if (decision === "approve" && !window.confirm(`确认把这条认识正式晋升为 Lucien 的人格？\n\n${item.statement}`)) return;
        button.disabled = true;
        personalityGrowthStatus.textContent = "正在保存你的决定…";
        try {
          const response = await fetch(`${API}/app/settings/personality-growth/${item.review_id}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              decision,
              confirmation: decision === "approve" ? `确认人格晋升 ${item.review_id}` : "",
            }),
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || "保存失败");
          renderPersonalityGrowth(result.candidates || []);
        } catch (error) {
          personalityGrowthStatus.textContent = `保存失败：${error.message}`;
          button.disabled = false;
        }
      });
      actions.append(button);
    }
    card.append(title, detail, source, actions);
    return card;
  }));
}

function updatePersonalityGrowthNotice(items) {
  const uncertain = items.some(item => item.state === "approved_pending_result");
  const ready = items.some(item => item.state === "awaiting_sienna");
  personalityGrowthNotice.textContent = uncertain
    ? "有一条人格晋升需要人工核对"
    : ready ? "有一条成长认识，等你决定" : "";
  personalityGrowthNotice.classList.toggle("hidden", !uncertain && !ready);
}

async function loadPersonalityGrowthNotice() {
  try {
    const response = await fetch(`${API}/app/settings/personality-growth`);
    if (!response.ok) return;
    updatePersonalityGrowthNotice((await response.json()).candidates || []);
  } catch (_error) {
    // A reminder must never interrupt ordinary chat.
  }
}

async function loadPersonalityGrowth() {
  personalityGrowthStatus.textContent = "正在查看成长候选…";
  try {
    const response = await fetch(`${API}/app/settings/personality-growth`);
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "读取失败");
    renderPersonalityGrowth(result.candidates || []);
  } catch (error) {
    personalityGrowthStatus.textContent = `成长候选暂时不可用：${error.message}`;
    personalityGrowthList.replaceChildren();
  }
}

personalityGrowthNotice.addEventListener("click", () => openSettings("chat", "memory"));

async function loadSettings() {
  document.querySelector("#useProvider").disabled = true;
  document.querySelector("#saveSettings").disabled = true;
  document.querySelector("#saveChatModel").disabled = true;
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
    chatModelSettings = result.chat_model || {};
    const codexStreamToggle = document.querySelector("#codexStreamEnabled");
    if (codexStreamToggle) codexStreamToggle.checked = chatModelSettings.stream_enabled === true;
    document.querySelector("#claudeStreamEnabled").checked = chatModelSettings.claude_stream_enabled === true;
    memoryWriterSettings = result.memory_writer || {};
    memoryWriterRetryableCount = result.memory_writer_retryable_count || 0;
    codexModels = result.codex_models || [];
    codexModelCapabilities = result.codex_model_capabilities || [];
    updateModelPill();
    document.querySelector("#personalizationText").value = result.personalization?.instructions || "";
    document.querySelector("#personalizationMessage").textContent = "";
    showSettingsProviders();
    showMemoryWriterSettings();
    loadPersonalityGrowth();
    document.querySelector("#useProvider").disabled = false;
    document.querySelector("#saveSettings").disabled = false;
    document.querySelector("#saveChatModel").disabled = false;
    settingsProvider.disabled = false;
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

function renderAvatarSettings() {
  for (const owner of ["lucien", "sienna"]) {
    const gallery = document.querySelector(`[data-avatar-gallery="${owner}"]`);
    if (!gallery) continue;
    const profile = avatarProfiles[owner];
    gallery.replaceChildren(...profile.items.map(item => {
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
  if (close && avatarEditor.open) avatarEditor.close();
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
    avatarEditor.showModal();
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
avatarEditor.addEventListener("close", () => discardAvatarCrop(false));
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
document.querySelectorAll("[data-settings-target]").forEach(button => {
  button.addEventListener("click", () => showSettingsCategory(button.dataset.settingsTarget));
});
document.querySelector("#modelPill").addEventListener("click", openModelSheet);
document.querySelector("#modelSearch").addEventListener("input", event => renderModelSheet(event.target.value));
document.querySelector("#manageModels").addEventListener("click", () => {
  modelSheet.close();
  openSettings("chat", "model");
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
document.querySelector("#codexStreamEnabled").addEventListener("change", async event => {
  const checkbox = event.target;
  checkbox.disabled = true;
  try {
    const response = await fetch(`${API}/app/settings/chat-model`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: chatModelSettings.model || "",
        stream_enabled: checkbox.checked,
        claude_stream_enabled: chatModelSettings.claude_stream_enabled === true,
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
        model: chatModelSettings.model || "",
        stream_enabled: chatModelSettings.stream_enabled === true,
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
document.querySelector("#refreshReplyDiagnostics").addEventListener("click", async () => {
  const target = document.querySelector("#replyDiagnostics");
  target.textContent = "正在读取…";
  try {
    const response = await fetch(`${API}/app/reply-diagnostics`);
    if (!response.ok) throw new Error("诊断数据不可用");
    const { items = [] } = await response.json();
    target.replaceChildren();
    if (!items.length) {
      target.textContent = "还没有本次服务启动后的回复记录。";
      return;
    }
    const seconds = value => value == null ? "未记录" : `${(value / 1000).toFixed(1)} 秒`;
    for (const item of items) {
      const line = document.createElement("p");
      const cache = item.cache_hit_percent == null ? "缓存：未提供" : `缓存：${item.cache_hit_percent}%`;
      const providerTotal = item.provider_total_ms ?? item.model_ms;
      const elapsed = item.elapsed_ms ?? ((item.queue_ms ?? 0) + (item.total_ms ?? 0));
      const firstPublished = item.first_published_delta_ms ?? item.first_delta_ms;
      const input = item.input_chars == null ? "输入规模：未记录" : `输入 ${item.input_chars} 字符 / 估算 ${item.estimated_input_tokens ?? "?"} tokens`;
      line.textContent = `${item.provider} · ${item.status} · 完整等待 ${seconds(elapsed)} · 执行 ${seconds(item.total_ms)} · 排队 ${seconds(item.queue_ms)} · 记忆 ${seconds(item.memory_ms)} · 上下文 ${seconds(item.context_ms)} · App Server 启动 ${seconds(item.app_server_start_ms)} · 请求提交 ${seconds(item.request_submit_ms)} · 原始首字 ${seconds(item.first_raw_text_ms)} · 发布首字 ${seconds(firstPublished)} · 通道总计 ${seconds(providerTotal)} · 重连 ${item.reconnect_count ?? 0} 次 / ${seconds(item.reconnect_ms)} · 投影 ${item.projection_mode ?? "未记录"} · ${input} · ${cache}`;
      target.append(line);
    }
  } catch (error) {
    target.textContent = error.message;
  }
});
document.querySelector("#settingsForm").addEventListener("submit", async event => {
  event.preventDefault();
  const save = document.querySelector("#saveSettings");
  const saveChatModel = document.querySelector("#saveChatModel");
  save.disabled = true;
  saveChatModel.disabled = true;
  settingsProvider.disabled = true;
  document.querySelector("#useProvider").disabled = true;
  try {
    if (settingsProvider.value === "codex") {
      const response = await fetch(`${API}/app/settings/chat-model`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model: currentChatModel(),
          reasoning_effort: reasoningForModel(currentChatModel() || chatModelSettings.default_model),
          stream_enabled: document.querySelector("#codexStreamEnabled")?.checked === true,
          claude_stream_enabled: document.querySelector("#claudeStreamEnabled")?.checked === true,
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(response.status === 409 ? "请等回复结束后再修改配置。" : result.error);
      chatModelSettings = result.chat_model;
      showChatModelSettings();
      updateModelPill();
      settingsMessage.textContent = "聊天模型设置已保存；下一条 Codex 回复会使用这个模型。";
      return;
    }
    const request = fetch(`${API}/app/settings/claude/${settingsProvider.value}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: document.querySelector("#settingsProfile").value, base_url: document.querySelector("#baseUrl").value, api_key: apiKey.value, model: document.querySelector("#apiModel").value, vision_enabled: document.querySelector("#visionEnabled").checked, stream_enabled: document.querySelector("#apiStreamEnabled").checked }),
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
    saveChatModel.disabled = false;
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
  if (mode === "xinchao_native") {
    message.textContent = "记忆写入后端由心潮念管理，无需选择整理模型。";
    return;
  }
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
    const settingsResponse = await fetch(`${API}/app/settings`);
    if (settingsResponse.ok) {
      memoryWriterRetryableCount = (await settingsResponse.json()).memory_writer_retryable_count || 0;
    } else {
      memoryWriterRetryableCount = Math.max(0, memoryWriterRetryableCount - result.accepted);
    }
    showMemoryWriterRetryCount();
  } catch (error) {
    message.textContent = `重试启动失败：${error.message}`;
    button.disabled = false;
  }
});

