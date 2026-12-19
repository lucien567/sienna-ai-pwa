const capabilityCenter = document.querySelector("#capabilityCenter");
let capabilityData = null;
let capabilityTab = "capabilities";
let capabilityLoadId = 0;
const capabilityKindLabels = {
  native: "原生工具", extension: "扩展能力", protocol: "输出协议", automatic: "自动机制", user: "用户功能",
  chat: "聊天工具", workroom: "工作间", reading_mcp: "共读 MCP",
};
const capabilityStatusLabels = {
  available: "可用", ready: "就绪", configured: "已配置", conditional: "依本轮条件",
  disabled: "已关闭", manual: "手动可用", paused: "后台暂停", unavailable: "不可用", unsupported: "当前通道不支持",
};
const capabilityChannelLabels = {
  codex: "Codex", openai_compatible: "OpenAI 兼容", anthropic_compatible: "Anthropic 兼容",
  claude_code_cli: "Claude CLI", application: "应用", workroom_codex: "工作间 Codex", reading_mcp: "共读 MCP",
};

function capabilityElement(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function capabilityBadge(text, kind = "") {
  const badge = capabilityElement("span", "capability-badge", text);
  badge.dataset.kind = kind;
  return badge;
}

function capabilityChannels(channels = []) {
  const row = capabilityElement("div", "capability-channels");
  for (const channel of channels) {
    const status = capabilityData?.channels?.[channel] || "unavailable";
    row.append(capabilityBadge(`${capabilityChannelLabels[channel] || channel} · ${capabilityStatusLabels[status] || status}`, status));
  }
  return row;
}

function capabilityAction(label, action) {
  const button = capabilityElement("button", "secondary-button capability-action", label);
  button.type = "button";
  button.addEventListener("click", action);
  return button;
}

function openCapabilitySettings(target) {
  if (target.startsWith("memory:")) openMemoryCenter(target.slice(7));
  else if (target.startsWith("settings:")) showSettingsCategory(target.slice(9));
  else if (target === "reading") {
    readingRoom.openFrom({ returnView: currentView() });
    go("reading");
  } else if (target === "summary") document.querySelector("#openConversationSummary").click();
}

function capabilityCard(title, kind, description, status = "") {
  const card = capabilityElement("details", "capability-card");
  const summary = capabilityElement("summary", "capability-card-head");
  const labels = capabilityElement("div", "capability-card-title");
  labels.append(capabilityElement("strong", "", title), capabilityElement("small", "", description));
  const badges = capabilityElement("div", "capability-card-badges");
  badges.append(capabilityBadge(capabilityKindLabels[kind] || kind, kind));
  if (status) badges.append(capabilityBadge(capabilityStatusLabels[status] || status, status));
  summary.append(labels, badges);
  const body = capabilityElement("div", "capability-card-body");
  card.append(summary, body);
  return { card, body };
}

function capabilityField(body, title, content) {
  if (!content) return;
  const field = capabilityElement("div", "capability-field");
  field.append(capabilityElement("small", "", title), capabilityElement("p", "", content));
  body.append(field);
}

function showCapabilityTab(tab, skill = "") {
  capabilityTab = tab;
  if (skill) document.querySelector("#capabilitySearch").value = "";
  capabilityCenter.querySelectorAll("[data-capability-tab]").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.capabilityTab === tab));
  });
  renderCapabilityCenter(skill);
}

function renderCapabilityCard(item) {
  const unsupported = ["native", "extension"].includes(item.kind) && !item.channels.includes(providerId);
  const { card, body } = capabilityCard(item.name, item.kind, item.description, unsupported ? "unsupported" : item.status);
  body.append(capabilityChannels(item.channels));
  capabilityField(body, "执行入口", item.entry);
  capabilityField(body, "结果反馈", item.feedback);
  capabilityField(body, "关联工具", item.tools?.join(" · "));
  const actions = capabilityElement("div", "capability-actions");
  actions.append(capabilityAction("查看技能说明", () => showCapabilityTab("skills", item.skill)));
  if (item.settings) actions.append(capabilityAction("相关配置", () => openCapabilitySettings(item.settings)));
  body.append(actions);
  return card;
}

function renderCapabilityTool(item) {
  const { card, body } = capabilityCard(item.name, item.scope, item.description);
  body.append(capabilityChannels(item.channels));
  const related = capabilityData.capabilities.filter(cap => cap.tools.includes(item.name)
    || (item.scope === "extension" && cap.id === "memory_lookup"));
  capabilityField(body, "关联能力", related.map(cap => cap.name).join(" · "));
  if (item.scope === "extension") capabilityField(body, "执行方式", "通过 home_execute_capability 调用");
  const schema = capabilityElement("pre", "capability-schema", JSON.stringify(item.inputSchema, null, 2));
  body.append(capabilityElement("small", "", "参数 Schema"), schema);
  for (const cap of related) {
    body.append(capabilityAction("查看 " + cap.name, () => showCapabilityTab("skills", cap.skill)));
  }
  return card;
}

async function loadCapabilitySkill(item, body) {
  body.replaceChildren(capabilityElement("p", "muted", "读取说明…"));
  const path = `${API}/app/capabilities/skills/${encodeURIComponent(item.id)}`;
  try {
    const response = await fetch(path, { headers: auth() });
    if (!response.ok) throw new Error("说明读取失败");
    const detail = await response.json();
    body.replaceChildren();
    capabilityField(body, "加载方式", detail.loading);
    capabilityField(body, "使用范围", detail.availability);
    capabilityField(body, "内置说明 · 只读", detail.guide);
    if (detail.configured_instructions) capabilityField(body, "当前自定义内容 · 在原设置中编辑", detail.configured_instructions);
    for (const operation of [...(detail.operations || []), ...(detail.tool_definitions || [])]) {
      const disclosure = capabilityElement("details", "capability-parameter");
      disclosure.append(capabilityElement("summary", "", operation.id || operation.name),
        capabilityElement("p", "", operation.description),
        capabilityElement("pre", "capability-schema", JSON.stringify(operation.parameters || operation.inputSchema, null, 2)));
      body.append(disclosure);
    }
    if (detail.editable_note) {
      const label = capabilityElement("label", "capability-note");
      label.append(capabilityElement("small", "", "我的补充说明 · 按需读取时生效"));
      const textarea = capabilityElement("textarea");
      textarea.rows = 3;
      textarea.maxLength = 4000;
      textarea.value = detail.user_note || "";
      label.append(textarea);
      const notice = capabilityElement("p", "muted capability-status");
      notice.setAttribute("role", "status");
      const save = capabilityAction("保存补充说明", async () => {
        save.disabled = true;
        try {
          const result = await fetch(path, {
            method: "PUT", headers: { ...auth(), "Content-Type": "application/json" },
            body: JSON.stringify({ note: textarea.value }),
          });
          if (!result.ok) throw new Error("保存失败");
          notice.textContent = "已保存";
        } catch (error) {
          notice.textContent = error.message;
        } finally {
          save.disabled = false;
        }
      });
      body.append(label, save, notice);
    }
    const related = capabilityData.capabilities.find(cap => cap.skill === item.id);
    if (related?.settings) body.append(capabilityAction("相关配置", () => openCapabilitySettings(related.settings)));
  } catch (error) {
    body.replaceChildren(capabilityElement("p", "muted", error.message),
      capabilityAction("重试", () => loadCapabilitySkill(item, body)));
  }
}

function renderCapabilitySkill(item, selected) {
  const label = item.editable_note ? "内置 · 可补充" : item.editable_existing ? "原设置可编辑" : "内置 · 只读";
  const { card, body } = capabilityCard(item.name, label, item.description);
  let loaded = false;
  const load = () => {
    if (!card.open || loaded) return;
    loaded = true;
    loadCapabilitySkill(item, body);
  };
  card.addEventListener("toggle", load);
  if (selected) {
    card.open = true;
    load();
  }
  return card;
}

function renderCapabilityCenter(selected = "") {
  if (!capabilityData) return;
  const query = document.querySelector("#capabilitySearch").value.trim().toLocaleLowerCase();
  const items = capabilityData[capabilityTab].filter(item =>
    [item.name, item.id, item.description].some(value => String(value || "").toLocaleLowerCase().includes(query)));
  const list = document.querySelector("#capabilityList");
  list.replaceChildren(...items.map(item => capabilityTab === "capabilities" ? renderCapabilityCard(item)
    : capabilityTab === "tools" ? renderCapabilityTool(item) : renderCapabilitySkill(item, item.id === selected)));
  if (!items.length) list.append(capabilityElement("p", "muted", "没有匹配的项目"));
  const channel = capabilityChannelLabels[providerId] || providerId;
  document.querySelector("#capabilityStatus").textContent = `${items.length} 项 · 当前聊天：${channel} · 实际执行以回执为准`;
  if (selected) list.querySelector("details[open]")?.scrollIntoView({ block: "nearest" });
}

async function loadCapabilityCenter() {
  const loadId = ++capabilityLoadId;
  const status = document.querySelector("#capabilityStatus");
  status.textContent = "读取能力状态…";
  try {
    const response = await fetch(`${API}/app/capabilities`, { headers: auth() });
    if (!response.ok) throw new Error("能力中心读取失败");
    const data = await response.json();
    if (loadId !== capabilityLoadId) return;
    capabilityData = data;
    renderCapabilityCenter();
  } catch (error) {
    if (loadId === capabilityLoadId) status.textContent = error.message;
  }
}

capabilityCenter.querySelectorAll("[data-capability-tab]").forEach(button => {
  button.addEventListener("click", () => showCapabilityTab(button.dataset.capabilityTab));
});
document.querySelector("#capabilitySearch").addEventListener("input", () => renderCapabilityCenter());
document.querySelector("#capabilityRefresh").addEventListener("click", loadCapabilityCenter);
