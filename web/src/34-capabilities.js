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
  unverified: "未确认支持",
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

function capabilityChannels(channels = [], channelStates = capabilityData?.channels) {
  const row = capabilityElement("div", "capability-channels");
  for (const channel of channels) {
    const status = channelStates?.[channel] || "unavailable";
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
  if (kind) badges.append(capabilityBadge(capabilityKindLabels[kind] || kind, kind));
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
  document.querySelector("#capabilityInputEntry").hidden = tab !== "capabilities";
  if (skill) document.querySelector("#capabilitySearch").value = "";
  capabilityCenter.querySelectorAll("[data-capability-tab]").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.capabilityTab === tab));
  });
  renderCapabilityCenter(skill);
}

function renderCapabilityCard(item) {
  const unsupported = ["native", "extension"].includes(item.kind) && !item.channels.includes(providerId);
  const { card, body } = capabilityCard(item.name, "", item.description, unsupported ? "unsupported" : item.status === "conditional" ? "" : item.status);
  body.append(capabilityChannels(item.channels, item.channel_states));
  if (item.native_channel_states) {
    body.append(capabilityElement("small", "", "服务商原生搜索"));
    body.append(capabilityChannels(Object.keys(item.native_channel_states), item.native_channel_states));
  }
  if (item.id === "visual_works") {
    capabilityField(body, "文本输出协议", "SVG / HTML 作品 · 所有聊天渠道");
    capabilityField(body, "源码读取工具", "Codex、OpenAI 兼容、Anthropic 兼容；Claude CLI 不支持");
  }
  capabilityField(body, "状态", capabilityStatusLabels[item.status] || item.status);
  capabilityField(body, "执行入口", item.entry);
  capabilityField(body, "结果反馈", item.feedback);
  capabilityField(body, "关联工具", item.tools?.join(" · "));
  if (item.kind === "provider_native") capabilityField(body, "使用范围", item.guide);
  const actions = capabilityElement("div", "capability-actions");
  if (item.skill) actions.append(capabilityAction("查看技能说明", () => showCapabilityTab("skills", item.skill)));
  if (item.settings) actions.append(capabilityAction("相关配置", () => openCapabilitySettings(item.settings)));
  if (item.skill || item.settings) body.append(actions);
  return card;
}

function renderCapabilityTool(item) {
  const { card, body } = capabilityCard(item.name, "", capabilityToolSummary[item.name] || item.description);
  body.append(capabilityChannels(item.channels));
  capabilityField(body, "完整说明", item.description);
  capabilityField(body, "使用范围", capabilityKindLabels[item.scope]);
  if (item.capabilities?.some(id => ["image_generation", "image_read", "visual_works"].includes(id))) {
    capabilityField(body, "渠道限制", item.name === "image.read" ? "需要当轮视觉支持；Claude CLI 不支持" : "Claude CLI 不支持扩展工具调用");
  }
  const related = capabilityData.capabilities.filter(cap => cap.tools.includes(item.name)
    || item.capabilities?.includes(cap.id));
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
    const channel = typeof providerId === "string" ? providerId : "codex";
    const response = await fetch(path + "?channel=" + encodeURIComponent(channel), { headers: auth() });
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
  const { card, body } = capabilityCard(item.name, "", item.description);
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
  const render = item => capabilityTab === "capabilities" ? renderCapabilityCard(item)
    : capabilityTab === "tools" ? renderCapabilityTool(item) : renderCapabilitySkill(item, item.id === selected);
  list.replaceChildren();
  if (query) list.append(...items.map(render));
  else {
    const groups = capabilityTab === "tools" ? capabilityToolGroups : capabilityTab === "skills" ? capabilitySkillGroups
      : ["native", "extension", "protocol", "automatic", "user"].map(id => [id, capabilityKindLabels[id], ""]);
    for (const [id, name, description] of groups) {
      const members = items.filter(item => {
        const group = capabilityTab === "tools" ? item.scope : capabilityTab === "skills" ? capabilitySkillGroup(item.id)
          : item.kind === "provider_native" ? "native" : item.kind;
        return group === id;
      });
      if (!members.length) continue;
      const { card, body } = capabilityCard(name, "", description);
      card.classList.add("capability-group");
      card.querySelector(".capability-card-badges").append(capabilityBadge(String(members.length)));
      body.append(...members.map(render));
      if (members.some(item => item.id === selected)) card.open = true;
      list.append(card);
    }
  }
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

const capabilityToolSummary = {
  home_list_core_memories: "查看核心记忆及当前版本", home_read_core_memory_history: "追溯核心记忆修订历史",
  home_write_core_memory: "新增或修订核心记忆", home_read_skill: "按需查阅技能说明", home_execute_capability: "执行已登记的扩展操作",
  "image.describe": "保存已有图片描述", "visual.list": "查看图片及作品引用", "image.generate": "提交文生图任务", "image.edit": "提交参考图修图任务", "image.status": "查询生图状态", "image.read": "按需看历史图", "work.read": "读取作品源码",
  "memory.search": "按关键词检索普通记忆", "memory.read": "按编号阅读普通记忆",
  workroom_file: "读取或写入项目文件", workroom_command: "经审批执行项目命令",
};
const capabilityToolGroups = [["chat", "聊天工具", "核心记忆与两个精简入口"], ["extension", "扩展能力", "通过扩展执行入口调用"], ["workroom", "开发工作间", "项目文件与受审批的命令"], ["reading_mcp", "共读 MCP", "本地授权客户端的书房工具"]];
const capabilitySkillGroups = [["memory", "记忆与认知", ""], ["expression", "交流与表达", ""], ["mind", "情绪与自主性", ""], ["reading", "共读", ""], ["other", "其他能力", ""]];
function capabilitySkillGroup(id) {
  if (["core_memory", "memory_lookup", "memory_tags", "breath", "summary", "organizer", "dreams", "memory_transfer"].includes(id)) return "memory";
  if (["chat_format", "voice", "conversation", "personalization", "visual_works", "image_generation", "image_read"].includes(id)) return "expression";
  if (["thoughts", "drives", "inside", "actions", "action_hooks"].includes(id)) return "mind";
  return id.startsWith("reading") ? "reading" : "other";
}
// UI explanation only: never read by model request construction.
function openCapabilityInput() {
  showSettingsCategory("capability-input");
}
function renderCapabilityInput() {
  const page = document.querySelector("#capabilityInputPage");
  page.replaceChildren();
  const profile = typeof activeExternalProfile === "function" ? activeExternalProfile(providerId) : null;
  const protocol = profile?.protocol || providerId;
  const cli = providerId === "claude_code_cli", codex = providerId === "codex", anthropic = protocol === "anthropic_compatible";
  page.append(capabilityElement("p", "muted", `当前聊天：${capabilityChannelLabels[providerId] || providerId}。普通聊天适配顺序；无内容的区块会省略。工具定义为独立字段，不是消息正文。`));
  const block = (title, mode, text, stable = false) => {
    const { card, body } = capabilityCard(title, "", "", mode);
    card.classList.add("capability-input-block");
    card.dataset.region = stable ? "stable" : "dynamic";
    capabilityField(body, stable ? "稳定前缀区域 · 内容变更会更新前缀" : "动态输入区域", text);
    page.append(card);
  };
  block("固定工具定义", cli ? "独立使用" : "常驻", cli ? "未接入小家原生工具与精简入口；CLI 内置工具受禁用设置约束。" : codex ? "通过 App Server dynamicTools 注册，定义与顺序保持稳定。" : "请求 tools 字段：三个核心记忆工具与两个精简入口。", !cli);
  block("System、人格与常驻能力目录", "常驻", cli ? "CLI 自身 System 加 append-system-prompt；只提供已有文本输出能力目录。" : codex ? "Codex developer_instructions 包含人格与精简能力目录；应用规则和状态在序列化输入的应用背景中加载。" : "System 包含人格、应用规则与精简能力目录。", true);
  block("核心记忆", "动态", "加载选中的核心记忆快照，置于摘要之前。", true);
  block("会话摘要", "动态", "有摘要时加载；摘要更新会改变此处前缀。", true);
  if (cli || codex) block("当轮引用背景", "动态", "引用资料、共读背景与 Breath 召回在历史之前；Codex 应用背景随后加载。CLI 应用规则位于追加 System。");
  block("历史对话原文", "动态", cli || codex ? "序列化历史文本；CLI 可恢复已有线程，内部上下文由 CLI 管理。" : "保留角色的消息列表，位于摘要之后。", !cli && !codex);
  if (anthropic) block("显式缓存断点", "独立使用", `当前配置：${profile?.prefix_cache_enabled === false ? "关闭" : "开启"}。前缀缓存开启时：摘要末尾与历史末尾各设 ephemeral 断点；两者均不存在时回退至核心记忆末尾。关闭时不设断点。动态背景和当前消息在断点之后。`);
  else page.append(capabilityElement("p", "muted capability-status", "小家未为此渠道设置显式缓存断点；不推断供应商或 CLI 内部缓存。"));
  if (!cli && !codex) block("当轮动态背景", "动态", "当轮状态、引用、共读背景与 Breath 召回，在历史之后、当前消息之前。");
  block("用户当前消息", "动态", "当前正文及渠道支持的图片附件；CLI / Codex 使用各自序列化与附件适配。");
  block("按需技能说明及工具执行结果", cli ? "独立使用" : "按需", cli ? "尚未接入 home_read_skill 与 home_execute_capability，不注入这些工具结果。" : "调用后技能说明与真实执行结果进入当前工具续轮上下文。");
  block("后台任务与用户功能", "独立使用", "摘要、记忆整理、梦境与后台判断等使用独立任务，不在每次聊天加载详细说明。");
}
document.querySelector("#capabilityInputEntry").addEventListener("click", openCapabilityInput);
