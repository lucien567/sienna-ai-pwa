import { formatMemoryTime, memoryElement, memoryFacts, memoryTextBlock, memoryPill } from "./memory-ui.js?v=48";
import { renderMarkdown, splitMarkdownBubbles } from "./markdown.js?v=1";
import { createReadingRoom } from "./reading.js?v=65";
import { messageVoicePlayer, existingReadPlayer, reconcileMessagePlayers, clearVoicePlayers } from "./voice-player.js?v=6";
import { createVoiceSettings } from "./voice-settings.js?v=7";

const voiceSettings = createVoiceSettings(document.querySelector("#voiceSettings"));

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
const editNotice = document.querySelector("#editNotice");
const cancelEdit = document.querySelector("#cancelEdit");
const scrollToLatestButton = document.querySelector("#scrollToLatest");
const pushButton = document.querySelector("#pushButton");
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
let chatModelSettings = {};
let memoryWriterSettings = {};
let memoryWriterRetryableCount = 0;
let codexModels = [];
let codexModelCapabilities = [];
let memoryWriterModels = [];
let memoryWriterModelRequest = 0;
const conversationsButton = document.querySelector("#conversationsButton");
const conversationDialog = document.querySelector("#conversationDialog");
const conversationList = document.querySelector("#conversationList");
const settingsDrawer = document.querySelector("#settingsDrawer");
const settingsDrawerCategories = document.querySelector("#settingsDrawerCategories");
const chatSettingsButton = document.querySelector("#chatSettingsButton");
const modelSheet = document.querySelector("#modelSheet");
const modelPillLabel = document.querySelector("#modelPillLabel");
const memoryList = document.querySelector("#memoryList");
const memoryListStatus = document.querySelector("#memoryListStatus");
const memoryLoadMore = document.querySelector("#memoryLoadMore");
const memoryDetailDialog = document.querySelector("#memoryDetailDialog");
const memoryDetailBody = document.querySelector("#memoryDetailBody");
const personalityGrowthList = document.querySelector("#personalityGrowthList");
const personalityGrowthStatus = document.querySelector("#personalityGrowthStatus");
const personalityGrowthNotice = document.querySelector("#personalityGrowthNotice");
const views = {
  home: document.querySelector("#homeView"),
  chat: document.querySelector("#chatView"),
  settings: document.querySelector("#settingsView"),
  memory: document.querySelector("#memoryView"),
  reading: document.querySelector("#readingView"),
};
const messageNodes = new Map();
const messageCache = new Map();
const SCROLL_THRESHOLD = 160;
const TIME_GAP_MS = 15 * 60 * 1000;
let conversationId = localStorage.getItem(CONVERSATION_KEY) || "main";
let agentId = "codex";
let providerId = "codex";
let conversationBound = false;
let selectedFiles = [];
let uploadFeedback;
let stream;
let leavingDeleted = false;
let settingsReturnView = "home";
let activeSettingsCategory = "";
const settingsScrollPositions = new Map();
let memoryTab = "important";
let memoryFeed = null;
let memoryLoadToken = 0;
let memoryLoading = false;
let lastHumanMessage;
let followLatest = true;
let historyRendering = false;
let historyBefore = null;
let historyHasMore = false;
let historyLoading = false;
let editingMessage = null;
let typingIndicator = null;
let avatarProfiles = {
  sienna: { current_id: "", items: [] },
  lucien: { current_id: "", items: [] },
};
let avatarGeneration = { available: false, reason: "当前聊天通道仅支持图片输入，尚未接入图片生成服务。" };

// Same-origin fetch, EventSource and attachments share the HttpOnly session cookie.
const auth = () => ({});
const readingRoom = createReadingRoom({ api: API, getRoute: () => ({ agentId, providerId }) });

function updateStatusDot() {
  const text = status.textContent || "连接中";
  status.dataset.state = /失败|错误|超时|未配置|断开|离线/.test(text)
    ? "error"
    : /连接中|重新连接|重连/.test(text) ? "connecting" : "connected";
  status.setAttribute("aria-label", text);
  status.title = text;
}

new MutationObserver(updateStatusDot).observe(status, { childList: true, characterData: true, subtree: true });
updateStatusDot();

function showMemoryToast(message, failed = false, duration = 3000) {
  clearTimeout(memoryToastTimer);
  memoryToast.textContent = message;
  memoryToast.classList.toggle("memory-toast-failed", failed);
  memoryToast.classList.add("memory-toast-visible");
  memoryToastTimer = setTimeout(() => memoryToast.classList.remove("memory-toast-visible"), duration);
}

function distanceFromBottom() {
  return Math.max(0, messages.scrollHeight - messages.clientHeight - messages.scrollTop);
}

function updateScrollButton() {
  scrollToLatestButton.classList.toggle("hidden", distanceFromBottom() <= SCROLL_THRESHOLD);
}

let latestScrollFrame = 0;

function pinToLatest() {
  if (!followLatest) return;
  messages.scrollTop = messages.scrollHeight;
  scrollToLatestButton.classList.add("hidden");
}

function schedulePinToLatest() {
  if (!followLatest || latestScrollFrame) return;
  latestScrollFrame = requestAnimationFrame(() => {
    latestScrollFrame = 0;
    pinToLatest();
  });
}

function scrollToLatest(smooth = false) {
  followLatest = true;
  messages.scrollTo({ top: messages.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  scrollToLatestButton.classList.add("hidden");
}

function currentAvatar(owner) {
  const profile = avatarProfiles[owner] || { current_id: "", items: [] };
  return profile.items.find(item => item.id === profile.current_id) || null;
}

function syncAvatarElement(element) {
  const item = currentAvatar(element.dataset.avatarOwner);
  const image = element.querySelector("img");
  if (image && item?.url && image.getAttribute("src") !== item.url) image.src = item.url;
  if (image && !item?.url) image.removeAttribute("src");
  element.classList.toggle("has-image", Boolean(item?.url));
}

function refreshAvatarImages() {
  document.querySelectorAll("[data-avatar-owner]").forEach(syncAvatarElement);
}

function messageAvatar(owner) {
  const avatar = document.createElement("span");
  avatar.className = "message-avatar";
  avatar.dataset.avatarOwner = owner;
  avatar.setAttribute("aria-label", `${owner === "sienna" ? "Sienna" : "Lucien"} 的头像`);
  const fallback = document.createElement("span");
  fallback.textContent = owner === "sienna" ? "S" : "L";
  fallback.setAttribute("aria-hidden", "true");
  const image = document.createElement("img");
  image.alt = "";
  avatar.append(fallback, image);
  syncAvatarElement(avatar);
  return avatar;
}

function showTypingIndicator() {
  if (typingIndicator?.isConnected) return;
  typingIndicator = document.createElement("div");
  typingIndicator.className = "message-group ai-reply typing-indicator";
  typingIndicator.setAttribute("aria-label", "Lucien 正在输入");
  const content = document.createElement("div");
  content.className = "message-content";
  const bubble = document.createElement("div");
  bubble.className = "message ai typing-bubble";
  bubble.innerHTML = '<span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span>';
  content.append(bubble);
  typingIndicator.append(messageAvatar("lucien"), content);
  messages.append(typingIndicator);
  schedulePinToLatest();
}

function hideTypingIndicator() {
  typingIndicator?.remove();
  typingIndicator = null;
}

function currentView() {
  return location.hash.match(/^#\/(home|chat|settings|memory|reading)$/)?.[1] || "home";
}

function showView() {
  const active = currentView();
  for (const [name, view] of Object.entries(views)) view.classList.toggle("hidden", name !== active);
  if (active !== "settings") apiKey.value = "";
  if (active === "chat") {
    if (!messageNodes.size || followLatest) schedulePinToLatest();
    loadPersonalityGrowthNotice();
    if (!codexModels.length && !settingsData.length) refreshModelPickerSettings().catch(() => {});
  }
  if (active === "settings") loadSettings();
  if (active === "memory") loadMemoryList(true);
  if (active === "reading") readingRoom.enter();
  else readingRoom.leave();
}

function go(view) {
  location.hash = `#/${view}`;
}

function openSettings(returnView, category = "") {
  settingsReturnView = returnView;
  showSettingsCategory(category);
  go("settings");
}

function openMemoryCenter(tab = "important") {
  setMemoryTab(tab, false);
  go("memory");
}

const MEMORY_LABELS = {
  not_started: "尚未开始",
  not_requested: "未请求",
  empty: "无相关记忆",
  filtered: "候选被证据门过滤",
  timeout: "检索超时",
  succeeded: "成功",
  partial: "部分失败",
  failed: "失败",
  cancelled: "已取消",
  pending: "进行中",
  collecting: "准备中",
  prepared: "已准备",
  not_attempted: "未提交",
  attempted: "已尝试提交",
  selected: "已选入上下文",
  not_selected: "未选入上下文",
  provider_returned: "Provider 已成功返回",
  context_not_prepared: "上下文未准备完成",
  request_not_attempted: "请求未提交",
  submission_attempted_delivery_unconfirmed: "已尝试提交，送达无法确认",
  submission_attempted_provider_pending: "已尝试提交，等待 Provider",
  not_resent_provider_context_untraceable: "本轮未重新发送，Provider 内部上下文不可追溯",
  provider_resume_opaque: "Provider 恢复线程",
  explicit_blocks: "本轮显式上下文",
  written: "写入成功",
  skipped: "跳过",
  ob_failed: "OB 写入失败",
  write_failed: "写入失败",
  result_uncertain: "结果不确定",
  uncertain: "结果不确定",
  abandoned: "已放弃",
  needs_confirmation: "需要补充证据",
  awaiting_consent: "等待授权",
  completed: "已完成",
  planned: "已规划",
  running: "执行中",
  staged: "等待执行",
  writer_failed: "Writer 失败",
  suppressed: "已抑制",
  remember: "决定写入",
  need_more_history: "需要更多历史",
  write_timeout: "写入超时",
  mcp_error: "MCP 工具失败",
  invalid_receipt: "回执无效",
  partial_write: "可能部分写入",
};

const SOURCE_LABELS = {
  home_file: "Obsidian 小家文件",
  home_combined: "Obsidian 小家组合块",
  ob_breath: "Ombre Brain breath 组合块",
  ob_breath_reliable: "Ombre Brain 上下文检索",
  shared_file: "共享长期记忆",
  xinchao_v1_now: "心潮 /v1/now",
  xinchao_context_session: "心潮 /v1/context",
  xinchao_context_section: "心潮 context section",
  sqlite_context_capsule: "SQLite · Context capsule",
  sqlite_cross_space: "SQLite · 跨空间上下文",
};

function memoryLabel(value) {
  return MEMORY_LABELS[value] || value || "未记录";
}

function memoryClassification(value) {
  return {
    long_term_memory: "长期记忆",
    xinchao_context: "心潮上下文信封",
    xinchao_section: "心潮上下文 section",
    xinchao_now: "心潮此刻状态",
    context_capsule: "Context capsule",
    space_context: "跨空间上下文",
  }[value] || value || "未记录";
}

function setMemoryTab(tab, load = true) {
  memoryTab = ["all", "writes", "important"].includes(tab) ? tab : "important";
  for (const [name, id] of [
    ["all", "memoryAllTab"], ["writes", "memoryWritesTab"], ["important", "memoryInjectionsTab"],
  ]) {
    const button = document.getElementById(id);
    button.setAttribute("aria-selected", String(name === memoryTab));
  }
  if (load && currentView() === "memory") loadMemoryList(true);
}

function renderMemoryWriteCard(item) {
  const card = memoryElement("button", "memory-record");
  card.type = "button";
  const head = memoryElement("span", "memory-record-head");
  const title = item.title || (item.memory_count ? `${item.memory_count} 条长期记忆` : "记忆写入事件");
  const heading = memoryElement("span", "memory-record-title");
  heading.append(memoryElement("span", "memory-record-kind", "记忆写入"), memoryElement("strong", "", title));
  head.append(heading, memoryPill(memoryLabel(item.outcome || item.status)));
  const types = item.memory_types?.length ? item.memory_types.join(" · ") : "类型未记录";
  const result = item.memory_count ? `${item.memory_count} 条有效正文` : memoryLabel(item.outcome || item.status);
  card.append(
    head,
    memoryElement("span", "memory-record-time", formatMemoryTime(item.created_at)),
    memoryElement("span", "memory-record-meta", `${result} · ${types}`),
    memoryElement("span", "memory-record-meta", item.target_storage === "ombre_brain" ? "写入 Ombre Brain" : `目标：${item.target_storage || "未记录"}`),
  );
  card.addEventListener("click", () => openMemoryWriteDetail(item.id));
  return card;
}

function renderMemoryInjectionCard(item) {
  const card = memoryElement("button", "memory-record");
  card.type = "button";
  const head = memoryElement("span", "memory-record-head");
  const heading = memoryElement("span", "memory-record-title");
  heading.append(
    memoryElement("span", "memory-record-kind", "检索与注入"),
    memoryElement("strong", "", item.assistant_message_id ? "回复记忆记录" : "尚未关联回复"),
  );
  head.append(heading, memoryPill(memoryLabel(item.provider_status), item.provider_status === "failed" ? "danger" : ""));
  const injected = item.actual_injected_count === null
    ? "加入请求上下文的条数无法确认"
    : `加入请求上下文 ${item.actual_injected_count} 条`;
  const excluded = item.excluded_count === null ? "" : ` · 排除 ${item.excluded_count} 条`;
  card.append(
    head,
    memoryElement("span", "memory-record-time", formatMemoryTime(item.created_at)),
    memoryElement("span", "memory-record-meta", `检索：${memoryLabel(item.retrieval_status)} · ${injected}${excluded}`),
    memoryElement("span", "memory-record-meta", `请求：${memoryLabel(item.request_status)} · 返回：${memoryLabel(item.provider_status)}`),
  );
  card.addEventListener("click", () => openMemoryInjectionDetail(item.id));
  return card;
}

const MEMORY_PAGE_SIZE = 30;

function emptyMemoryFeed() {
  return {
    writes: { buffer: [], cursor: null, hasMore: true },
    injections: { buffer: [], cursor: null, hasMore: true },
  };
}

async function fetchMemoryPage(source, feed) {
  const state = feed[source];
  const params = new URLSearchParams({ limit: String(MEMORY_PAGE_SIZE) });
  if (source === "injections" && state.cursor) params.set("before_id", state.cursor);
  if (source === "writes" && state.cursor) {
    params.set("before_at", state.cursor.created_at);
    params.set("before_key", state.cursor.record_id);
  }
  const response = await fetch(`${API}/app/memory-center/${source}?${params}`, { headers: auth() });
  if (!response.ok) throw new Error("记忆中心暂时无法访问");
  const result = await response.json();
  if (!Array.isArray(result.items)) throw new Error("记忆记录格式无效");
  state.buffer.push(...result.items);
  state.cursor = result.next_cursor || null;
  state.hasMore = Boolean(state.cursor) && result.items.length > 0;
}

function memoryRecordTime(item) {
  const timestamp = Date.parse(String(item.created_at || ""));
  return Number.isFinite(timestamp) ? timestamp : 0;
}

function routineInjection(item) {
  return !item.error
    && item.provider_status !== "failed"
    && (item.retrieval_status === "not_requested" || item.actual_injected_count === 0);
}

async function loadMemoryList(reset = false) {
  if (reset) {
    memoryLoadToken += 1;
    memoryFeed = emptyMemoryFeed();
    memoryList.replaceChildren();
  } else if (memoryLoading) {
    return;
  }
  if (!memoryFeed) memoryFeed = emptyMemoryFeed();
  const token = memoryLoadToken;
  const feed = memoryFeed;
  const sources = memoryTab === "writes" ? ["writes"] : ["writes", "injections"];
  memoryLoading = true;
  memoryLoadMore.disabled = true;
  memoryListStatus.textContent = reset ? "正在读取真实记录…" : "正在继续加载…";
  try {
    const cards = [];
    // Keep the next item from each available source buffered before selecting
    // the newest item. This avoids time-order gaps when either API is paginated.
    while (cards.length < MEMORY_PAGE_SIZE) {
      const missing = sources.filter(source => !feed[source].buffer.length && feed[source].hasMore);
      if (missing.length) await Promise.all(missing.map(source => fetchMemoryPage(source, feed)));
      if (token !== memoryLoadToken) return;
      const available = sources.filter(source => feed[source].buffer.length);
      if (!available.length) break;
      const source = available.reduce((newest, candidate) =>
        memoryRecordTime(feed[candidate].buffer[0]) > memoryRecordTime(feed[newest].buffer[0])
          ? candidate : newest,
      );
      const item = feed[source].buffer.shift();
      if (memoryTab === "important" && source === "injections" && routineInjection(item)) continue;
      cards.push(source === "writes" ? renderMemoryWriteCard(item) : renderMemoryInjectionCard(item));
    }
    if (token !== memoryLoadToken) return;
    memoryList.append(...cards);
    const hasMore = sources.some(source => feed[source].buffer.length || feed[source].hasMore);
    memoryLoadMore.classList.toggle("hidden", !hasMore);
    memoryListStatus.textContent = memoryList.children.length
      ? `已显示 ${memoryList.children.length} 条真实记录`
      : "还没有可展示的记录。";
  } catch (error) {
    if (token === memoryLoadToken) {
      memoryListStatus.textContent = error.message;
      memoryLoadMore.classList.add("hidden");
    }
  } finally {
    if (token === memoryLoadToken) {
      memoryLoading = false;
      memoryLoadMore.disabled = false;
    }
  }
}

function memoryTechnicalSection(facts) {
  const details = memoryElement("details", "memory-technical");
  details.append(memoryElement("summary", "", "查看技术详情"), memoryFacts(facts));
  return details;
}

function beginMemoryDetail(title) {
  document.querySelector("#memoryDetailTitle").textContent = title;
  memoryDetailBody.replaceChildren(memoryElement("p", "muted", "正在读取真实记录…"));
  memoryDetailBody.scrollTop = 0;
  if (!memoryDetailDialog.open) memoryDetailDialog.showModal();
}

function renderMemoryInjectionDetail(record) {
  memoryDetailBody.replaceChildren();
  const items = Array.isArray(record.items) ? record.items : [];
  const conclusion = memoryElement("section", "memory-detail-section memory-conclusion");
  const count = record.actual_injected_count;
  const selectedItems = items.filter(item => item.selection_status === "selected");
  const deliveredItems = items.filter(item => item.injection_status === "provider_returned");
  const continuity = items.find(item =>
    item.classification === "xinchao_section" && item.source_id === "recent_continuity"
  );
  const conclusionText = record.retrieval_status === "not_requested"
    ? "Home 本轮没有单独发起长期记忆检索；心潮念是否带入 OB 近期连续性请看下方 context sections。"
    : count === null
      ? "本轮是否把记忆加入发送上下文，现有记录无法确认。"
      : count === 0
        ? "本轮有检索或筛选记录，但没有记忆加入发送上下文。"
        : `本轮记录到 ${count} 条记忆被加入发送上下文。`;
  conclusion.append(
    memoryElement("h3", "", "结论"),
    memoryElement("p", "memory-conclusion-text", conclusionText),
    memoryFacts([
      ["检索", memoryLabel(record.retrieval_status)],
      ["请求", memoryLabel(record.request_status)],
      ["Provider 返回", memoryLabel(record.provider_status)],
      ["选入上下文来源", selectedItems.length],
      ["随成功请求送达的来源", deliveredItems.length],
      ["心潮信封包含 OB 近期连续性", continuity ? "是" : "否"],
    ]),
    memoryElement("p", "memory-evidence-note", "“Provider 已成功返回”表示该来源已进入本轮发送上下文并完成一次成功请求；它不能证明模型内部实际采用或重视了这段内容。"),
  );
  if (record.delivery_note) conclusion.append(memoryElement("p", "memory-note", record.delivery_note));
  if (record.error) conclusion.append(memoryElement("p", "memory-error", record.error));
  memoryDetailBody.append(conclusion);

  const sources = memoryElement("section", "memory-detail-section");
  sources.append(memoryElement("h3", "", "来源摘要"));
  if (!items.length) sources.append(memoryElement("p", "muted", "无内容"));
  for (const item of items) {
    const row = memoryElement("div", "memory-source-summary");
    row.append(
      memoryElement("strong", "", item.title || "未命名记录"),
      memoryElement("span", "", `${SOURCE_LABELS[item.source_type] || item.source_type || "来源未记录"} · ${memoryLabel(item.injection_status)}`),
    );
    sources.append(row);
  }
  memoryDetailBody.append(sources);

  const settlement = record.xinchao_settlement;
  if (settlement && typeof settlement === "object") {
    const interaction = settlement.interaction && typeof settlement.interaction === "object"
      ? settlement.interaction : {};
    const classified = settlement.classified && typeof settlement.classified === "object"
      ? settlement.classified : {};
    const affected = Array.isArray(interaction.affectedDrives)
      ? interaction.affectedDrives.map(item =>
          typeof item === "string" ? item : JSON.stringify(item)
        ).join(" · ")
      : "";
    const post = memoryElement("section", "memory-detail-section");
    post.append(
      memoryElement("h3", "", "回复后 · 心潮结算"),
      memoryFacts([
        ["结算时间", formatMemoryTime(record.xinchao_settled_at)],
        ["互动类型", interaction.type || classified.type || "未形成类型"],
        ["是否应用", interaction.applied === true ? "是" : interaction.applied === false ? "否" : "未记录"],
        ["原因", interaction.reasonCode],
        ["影响驱力", affected],
        ["分类 tone", classified.tone],
        ["revision", settlement.revision],
        ["意识状态", settlement.consciousness],
        ["结算经过小时", settlement.settledHours],
        ["重复事件", settlement.duplicate === true ? "是" : settlement.duplicate === false ? "否" : "未记录"],
      ]),
      memoryElement("p", "memory-evidence-note", "这里展示的是心潮念上游对本轮真实事件的返回结果；Home 只保存并展示，不重新解释或改写它。"),
      memoryTechnicalSection([
        ["原始心潮回执", JSON.stringify(settlement, null, 2)],
      ]),
    );
    memoryDetailBody.append(post);
  }

  const technical = memoryTechnicalSection([
    ["回复时间", formatMemoryTime(record.created_at)],
    ["会话 ID", record.conversation_id],
    ["回复消息 ID", record.assistant_message_id],
    ["请求 ID", record.request_id],
    ["Provider", record.provider_id],
    ["Profile", record.profile_id],
    ["模型", record.model],
    ["已准备长期记忆", record.prepared_memory_count],
    ["加入请求上下文", count === null ? "无法确认" : count],
    ["排除条数", record.excluded_count],
    ["记忆交付方式", memoryLabel(record.memory_delivery_mode)],
    ["上下文状态", memoryLabel(record.context_status)],
    ["提交尝试时间", formatMemoryTime(record.submission_attempted_at)],
  ]);
  for (const item of items) {
    const details = memoryElement("details", "memory-item");
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(
      memoryElement("span", "", item.title),
      memoryPill(memoryLabel(item.injection_status)),
    );
    const original = item.original_text || "";
    const injected = item.injected_text || "";
    details.append(summaryRow, memoryFacts([
        ["分类", memoryClassification(item.classification)],
        ["来源", SOURCE_LABELS[item.source_type] || item.source_type],
        ["来源 ID", item.source_id || "来源未提供唯一 ID"],
        ["来源版本 / 指纹", item.source_version],
        ["检索状态", memoryLabel(item.retrieval_status)],
        ["选择状态", memoryLabel(item.selection_status)],
        ["注入状态", memoryLabel(item.injection_status)],
        ["注入尝试时间", formatMemoryTime(item.injection_attempted_at)],
        ["是否截断", item.was_truncated ? "是" : "否"],
      ]));
    if (original === injected) {
      details.append(memoryTextBlock("内容", original, "无内容"));
    } else {
      details.append(
        memoryTextBlock("原始内容", original, "无内容"),
        memoryTextBlock("实际加入请求上下文的内容", injected, "无内容"),
      );
    }
    details.append(memoryElement("p", "memory-evidence-note", "当前来源没有可可靠关联的逐条原始对话证据，不作反向推断。"));
    if (item.error) details.append(memoryElement("p", "memory-error", item.error));
    technical.append(details);
  }
  memoryDetailBody.append(technical);
  memoryDetailBody.scrollTop = 0;
}

function renderMemoryWriteDetail(record) {
  memoryDetailBody.replaceChildren();
  const summary = memoryElement("section", "memory-detail-section");
  summary.append(
    memoryElement("h3", "", record.title || "记忆写入事件"),
    memoryFacts([
      ["写入时间", formatMemoryTime(record.created_at)],
      ["模式", record.mode === "autonomous" ? "自主判断" : "显式请求"],
      ["状态", memoryLabel(record.status)],
      ["结果", memoryLabel(record.outcome)],
      ["Writer 决策", record.decision ? memoryLabel(record.decision) : "未形成 Writer 决策"],
      ["目标存储", record.target_storage === "ombre_brain" ? "Ombre Brain" : record.target_storage],
    ]),
  );
  if (record.reason) summary.append(memoryElement("p", "memory-note", `真实原因：${record.reason}`));
  summary.append(memoryTechnicalSection([
    ["最后更新", formatMemoryTime(record.updated_at)],
    ["会话 ID", record.conversation_id],
    ["用户消息 ID", record.user_message_id],
    ["回复消息 ID", record.assistant_message_id],
    ["记忆类型", record.memory_types?.join(" · ") || "未记录"],
    ["尝试次数", record.attempt_count],
    ["Writer Provider", record.writer_route?.provider_id],
    ["Writer 模型", record.writer_route?.model],
  ]));
  memoryDetailBody.append(summary);

  const confirmation = renderMemoryWriteAction(record);
  if (confirmation) memoryDetailBody.append(confirmation);

  const memoriesSection = memoryElement("section", "memory-detail-section");
  memoriesSection.append(memoryElement("h3", "", "Writer 记录的记忆正文"));
  if (!record.memories.length) memoriesSection.append(memoryElement("p", "muted", "这条记录没有可展示的记忆正文。"));
  record.memories.forEach((memory, index) => {
    const details = memoryElement("details", "memory-item");
    if (record.memories.length === 1) details.open = true;
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(memoryElement("span", "", memory.title || `记忆 ${index + 1}`));
    details.append(
      summaryRow,
      memoryFacts([
        ["类型", Array.isArray(memory.domain) ? memory.domain.join(" · ") : "未记录"],
        ["重要度", memory.importance],
        ["来源消息", memory.source_message_ids?.join(", ")],
      ]),
      memoryTextBlock("记忆正文", memory.content),
      memoryTextBlock("为什么记住", memory.why_remembered),
      memoryTextBlock("意义", memory.meaning),
    );
    if (memory.quotes?.length) {
      const quotes = memoryElement("div", "memory-quotes");
      quotes.append(memoryElement("h4", "", "原话摘录"));
      for (const quote of memory.quotes) quotes.append(memoryElement("blockquote", "", `${quote.speaker || ""}：${quote.text || ""}`));
      details.append(quotes);
    }
    memoriesSection.append(details);
  });
  memoryDetailBody.append(memoriesSection);

  const evidence = memoryElement("section", "memory-detail-section");
  evidence.append(memoryElement("h3", "", "原始对话证据"));
  if (!record.evidence.length) {
    evidence.append(memoryElement("p", "muted", record.evidence_status === "boundary_only" ? "只保留了任务边界，没有可展示的逐条证据。" : "原始证据不可用。"));
  }
  for (const message of record.evidence) {
    evidence.append(memoryTextBlock(
      `${message.role === "user" ? "Sienna" : "Lucien"} · #${message.id} · ${formatMemoryTime(message.created_at)}`,
      message.text,
    ));
  }
  memoryDetailBody.append(evidence);

  const execution = memoryElement("section", "memory-detail-section");
  execution.append(memoryElement("h3", "", "执行记录"));
  if (!record.attempts.length && !record.jobs.length) execution.append(memoryElement("p", "muted", "没有更细的执行记录。"));
  for (const attempt of record.attempts) {
    const details = memoryElement("details", "memory-item");
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(memoryElement("span", "", `Writer 尝试 ${attempt.attempt_number}`), memoryPill(memoryLabel(attempt.status)));
    details.append(summaryRow, memoryFacts([
      ["开始", formatMemoryTime(attempt.started_at)],
      ["完成", formatMemoryTime(attempt.completed_at)],
      ["决策", memoryLabel(attempt.decision)],
      ["OB 工具", attempt.ob_tool],
      ["原因", attempt.reason],
      ["失败原因", attempt.error],
    ]));
    if (attempt.receipt && Object.keys(attempt.receipt).length) details.append(memoryTextBlock("OB 回执", JSON.stringify(attempt.receipt, null, 2)));
    execution.append(details);
  }
  for (const job of record.jobs) {
    const details = memoryElement("details", "memory-item");
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(memoryElement("span", "", `OB 写入 · ${job.ob_tool || "工具未记录"}`), memoryPill(memoryLabel(job.status)));
    details.append(summaryRow, memoryFacts([
      ["创建", formatMemoryTime(job.created_at)],
      ["更新", formatMemoryTime(job.updated_at)],
      ["来源消息", job.source_message_ids?.join(", ")],
      ["失败原因", job.error],
    ]));
    if (job.receipt && Object.keys(job.receipt).length) details.append(memoryTextBlock("OB 回执", JSON.stringify(job.receipt, null, 2)));
    execution.append(details);
  }
  memoryDetailBody.append(execution);
  memoryDetailBody.scrollTop = 0;
}

async function submitMemoryWriteResolution(record, body, statusNode) {
  statusNode.textContent = body.action === "abandon" ? "正在放弃这次写入…" : "正在重新校验证据…";
  const response = await fetch(
    `${API}/app/memory-center/writes/${encodeURIComponent(record.id)}/resolution`,
    {
      method: "POST",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || "这次处理没有完成");
  renderMemoryWriteDetail(result.record);
  loadMemoryList(true).catch(() => {});
}

function memoryActionButton(label, className, handler) {
  const button = memoryElement("button", className, label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function renderMemoryWriteAction(record) {
  const confirmation = record.confirmation;
  if (!confirmation) return null;
  const section = memoryElement("section", "memory-detail-section memory-resolution");
  const statusNode = memoryElement("p", "muted", "");
  if (confirmation.kind === "external_authorization") {
    section.append(
      memoryElement("h3", "", "等待外部发送授权"),
      memoryElement("p", "memory-note", "这不是语义范围确认。当前 Writer 会把完整 evidence 发给第三方服务；请先到设置页确认发送范围，或放弃这次写入。"),
    );
    const actions = memoryElement("div", "memory-resolution-actions");
    actions.append(
      memoryActionButton("去设置授权", "primary-button", () => {
        memoryDetailDialog.close();
        openSettings("memory");
      }),
      memoryActionButton("放弃这次写入", "secondary-button", async () => {
        if (!window.confirm("确认放弃这次记忆写入？原聊天不会被删除。")) return;
        try {
          await submitMemoryWriteResolution(record, { action: "abandon" }, statusNode);
        } catch (error) {
          statusNode.textContent = error.message;
        }
      }),
    );
    section.append(actions, statusNode);
    return section;
  }
  if (confirmation.kind !== "needs_evidence") return null;
  section.append(
    memoryElement("h3", "", "补充原始证据范围"),
    memoryElement("p", "memory-note", confirmation.raw_messages_available
      ? "请选择真实聊天中的起点和终点。系统会重新读取 SQLite 原消息并再次交给 Writer 校验；点击提交不等于已经证明或写入。"
      : "原始边界消息已经不可用，无法核实，也不会写入。请回到聊天重新提供原始来源后，再发起新的记忆写入。"),
  );
  if (!confirmation.raw_messages_available) {
    if (confirmation.can_cancel) section.append(memoryActionButton(
      "放弃这次写入",
      "secondary-button",
      async () => {
        try {
          await submitMemoryWriteResolution(record, { action: "abandon" }, statusNode);
        } catch (error) {
          statusNode.textContent = error.message;
        }
      },
    ));
    section.append(statusNode);
    return section;
  }

  const bounds = confirmation.available_range || {};
  section.append(memoryElement(
    "p", "memory-evidence-note",
    `可核实的原始历史：#${bounds.first_id ?? "?"} 到 #${bounds.last_id ?? "?"}，共 ${bounds.count ?? 0} 条。当前 Writer 看到了 ${confirmation.current_evidence_message_ids?.length || 0} 条。`,
  ));
  const form = memoryElement("form", "memory-resolution-form");
  const start = memoryElement("input", "");
  start.type = "number";
  start.min = String(bounds.first_id || 1);
  start.max = String(bounds.last_id || record.assistant_message_id);
  start.value = String(confirmation.suggested_start_message_id || "");
  const end = memoryElement("input", "");
  end.type = "number";
  end.min = start.min;
  end.max = start.max;
  end.value = String(confirmation.suggested_end_message_id || record.assistant_message_id || "");
  const startLabel = memoryElement("label", "", "起点消息编号");
  startLabel.append(start);
  const endLabel = memoryElement("label", "", "终点消息编号");
  endLabel.append(end);
  const search = memoryElement("input", "");
  search.type = "search";
  search.maxLength = 100;
  search.placeholder = "搜索原对话里的词句";
  const searchResults = memoryElement("div", "memory-search-results");
  const searchButton = memoryActionButton("搜索原消息", "secondary-button", async () => {
    const query = search.value.trim();
    if (query.length < 2) {
      statusNode.textContent = "请至少输入两个字。";
      return;
    }
    searchButton.disabled = true;
    try {
      const response = await fetch(
        `${API}/app/memory-center/writes/${encodeURIComponent(record.id)}/evidence-search?q=${encodeURIComponent(query)}`,
        { headers: auth() },
      );
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "搜索失败");
      searchResults.replaceChildren();
      if (!result.items?.length) {
        searchResults.append(memoryElement("p", "muted", "没有找到原始消息。不能用回忆补造证据；请换一个原句搜索，或回到聊天重新提供来源。"));
      }
      for (const item of result.items || []) {
        const row = memoryElement("div", "memory-search-result");
        row.append(
          memoryElement("span", "", `#${item.id} · ${item.role === "user" ? "Sienna" : "Lucien"} · ${item.text}`),
          memoryActionButton("从这里开始", "secondary-button", () => {
            start.value = String(item.id);
            statusNode.textContent = `已选择 #${item.id} 为起点；提交后仍会重新校验证据。`;
          }),
        );
        searchResults.append(row);
      }
    } catch (error) {
      statusNode.textContent = error.message;
    } finally {
      searchButton.disabled = false;
    }
  });
  const searchRow = memoryElement("div", "memory-resolution-search");
  searchRow.append(search, searchButton);
  const actions = memoryElement("div", "memory-resolution-actions");
  const submit = memoryActionButton("重新校验并提交", "primary-button", () => form.requestSubmit());
  const abandon = memoryActionButton("放弃这次写入", "secondary-button", async () => {
    if (!window.confirm("确认放弃这次记忆写入？原聊天不会被删除。")) return;
    submit.disabled = true;
    abandon.disabled = true;
    try {
      await submitMemoryWriteResolution(record, { action: "abandon" }, statusNode);
    } catch (error) {
      statusNode.textContent = error.message;
      submit.disabled = false;
      abandon.disabled = false;
    }
  });
  actions.append(submit, abandon);
  form.append(startLabel, endLabel, searchRow, searchResults, actions, statusNode);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    submit.disabled = true;
    abandon.disabled = true;
    try {
      await submitMemoryWriteResolution(record, {
        action: "select_range",
        start_message_id: Number(start.value),
        end_message_id: Number(end.value),
      }, statusNode);
    } catch (error) {
      statusNode.textContent = error.message;
      submit.disabled = false;
      abandon.disabled = false;
    }
  });
  section.append(form);
  return section;
}

async function openMemoryInjectionDetail(eventId) {
  beginMemoryDetail("记忆注入详情");
  try {
    const response = await fetch(`${API}/app/memory-center/injections/${eventId}`, { headers: auth() });
    if (!response.ok) throw new Error("这条注入记录不可用");
    renderMemoryInjectionDetail(await response.json());
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

async function openMessageMemory(messageId) {
  beginMemoryDetail("这次回复带着哪些记忆");
  try {
    const response = await fetch(`${API}/app/messages/${messageId}/memory`, { headers: auth() });
    if (!response.ok) throw new Error("无法读取这条回复的记忆记录");
    const result = await response.json();
    if (result.availability === "recorded") {
      renderMemoryInjectionDetail(result.record);
      return;
    }
    const message = result.availability === "historical_untraceable"
      ? "历史记录不可追溯：这条回复产生时还没有真实注入日志，不能用当前记忆库反推。"
      : "无可用记录：没有足够的真实执行记录，不能据此判断这次回复是否使用了记忆。";
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-note", message));
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

async function openMemoryWriteDetail(recordId) {
  beginMemoryDetail("记忆写入详情");
  try {
    const response = await fetch(`${API}/app/memory-center/writes/${encodeURIComponent(recordId)}`, { headers: auth() });
    if (!response.ok) throw new Error("这条写入记录不可用");
    renderMemoryWriteDetail(await response.json());
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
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

const DRAWER_BACKDROP_OPACITY = .1;
let drawerSettleTimer;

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

function populateSettingsDrawer() {
  if (settingsDrawerCategories.childElementCount) return;
  const categories = document.querySelector("#settingsCategories");
  settingsDrawerCategories.replaceChildren(...[...categories.children].map(button => button.cloneNode(true)));
  settingsDrawerCategories.querySelectorAll("[data-settings-target]").forEach(button => {
    button.addEventListener("click", () => {
      closeDrawer(settingsDrawer, false);
      openSettings("chat", button.dataset.settingsTarget);
    });
  });
}

function showSettingsDrawer() {
  populateSettingsDrawer();
  showDrawer(settingsDrawer);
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
    image.addEventListener("load", () => {
      if (followLatest) schedulePinToLatest();
      else updateScrollButton();
    });
    link.append(image);
  }
  bubble.append(link);
}

function putMessageInComposer(message, sendNow) {
  input.value = message?.text || "";
  editingMessage = message || null;
  editNotice.classList.toggle("hidden", !editingMessage);
  selectedFiles = [];
  files.value = "";
  showSelectedFiles();
  resizeComposer();
  input.focus();
  if (sendNow) document.querySelector("#composer").requestSubmit();
}

function clearEditMode() {
  editingMessage = null;
  editNotice.classList.add("hidden");
}

function resizeComposer() {
  const caretAtEnd = input.selectionEnd === input.value.length;
  input.style.height = "auto";
  const height = Math.max(44, Math.min(input.scrollHeight, 132));
  input.style.height = `${height}px`;
  const overflowing = input.scrollHeight > 132;
  input.style.overflowY = overflowing ? "auto" : "hidden";
  if (!overflowing) input.scrollTop = 0;
  else if (caretAtEnd) input.scrollTop = input.scrollHeight;
}

function messageTool(label, icon, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "message-tool";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${icon}</svg>`;
  button.addEventListener("click", () => action(button));
  return button;
}

const EDIT_ICON = '<path d="m4 20 4.2-1 10.9-10.9a2.1 2.1 0 0 0-3-3L5.2 16 4 20Z"/><path d="m14.8 6.4 3 3"/>';
const RETRY_ICON = '<path d="M20 7v5h-5"/><path d="M19 12a7 7 0 1 0-1.9 4.8"/>';
const SPEAK_ICON = '<path d="M11 5 7 9H4v6h3l4 4V5Z"/><path d="M15 9a4 4 0 0 1 0 6"/><path d="M18 6a8 8 0 0 1 0 12"/>';
const COPY_ICON = '<rect x="8" y="8" width="11" height="11" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>';
const MEMORY_ICON = '<path d="M7 6.5A3.5 3.5 0 0 1 10.5 3c.9 0 1.8.4 2.5 1a3.7 3.7 0 0 1 6 3c0 .5-.1 1-.3 1.4A3.5 3.5 0 0 1 18 15h-1v1.5A3.5 3.5 0 0 1 13.5 20c-1 0-1.8-.4-2.5-1a3.7 3.7 0 0 1-6-3c0-.5.1-1 .3-1.4A3.5 3.5 0 0 1 6 8h1V6.5Z"/><path d="M9 8.5c1.5.2 2.5 1.1 3 2.5m3-4c-1.5.2-2.5 1.1-3 2.5m0 1.5v5"/>';

async function copyReply(text, button) {
  const originalLabel = button.title || "复制";
  try {
    if (navigator.clipboard?.writeText && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const fallback = document.createElement("textarea");
      fallback.value = text;
      fallback.setAttribute("readonly", "");
      fallback.style.position = "fixed";
      fallback.style.opacity = "0";
      document.body.append(fallback);
      try {
        fallback.select();
        if (!document.execCommand("copy")) throw new Error("copy unavailable");
      } finally {
        fallback.remove();
      }
    }
    button.setAttribute("aria-label", "已复制");
    button.title = "已复制";
    showMemoryToast("已复制", false, 1600);
    setTimeout(() => {
      button.setAttribute("aria-label", originalLabel);
      button.title = originalLabel;
    }, 1600);
  } catch {
    showMemoryToast("复制失败，请长按正文复制", true, 2200);
  }
}

async function retryReply(messageId, mode, button) {
  button.disabled = true;
  status.textContent = "正在处理";
  showTypingIndicator();
  try {
    const response = await fetch(`${API}/app/messages/${messageId}/retry`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    });
    const result = await response.json().catch(() => null);
    if (!response.ok) throw new Error(result?.error || String(response.status));
    render(result);
  } catch (error) {
    hideTypingIndicator();
    button.disabled = false;
    status.textContent = error.message === "conversation is busy" ? "正在处理" : "重试未开始";
    showMemoryToast("重试未开始，请稍后再试", true, 2200);
  }
}

function regenerateReply(message, sourceMessage, button) {
  const hasLaterMessage = [...messageCache.keys()].some(id => Number(id) > Number(message.id));
  if (!hasLaterMessage) return retryReply(message.id, "regenerate", button);
  button.disabled = true;
  return resendHistoricalMessage(sourceMessage).then(started => {
    if (!started) button.disabled = false;
  }).catch(error => {
    button.disabled = false;
    status.textContent = "重新生成未开始";
    showMemoryToast(error.message, true, 2600);
  });
}

async function resendHistoricalMessage(message, text = message?.text || "") {
  const previewResponse = await fetch(
    `${API}/app/messages/${message.id}/resend-preview?conversation_id=${encodeURIComponent(conversationId)}`,
    { headers: auth() },
  );
  const preview = await previewResponse.json().catch(() => null);
  if (!previewResponse.ok) throw new Error(preview?.error || "无法确认历史消息范围");
  const count = Number(preview.later_message_count || 0);
  const confirmed = window.confirm(
    `将删除这条消息之后的 ${count} 条消息，并替换当前消息后重新生成回复。\n\n` +
    "只截断当前会话；Ombre Brain、心潮等长期记忆不会自动删除。是否继续？",
  );
  if (!confirmed) return false;

  status.textContent = "正在处理";
  showTypingIndicator();
  const response = await fetch(`${API}/app/messages/${message.id}/resend`, {
    method: "POST",
    headers: { ...auth(), "Content-Type": "application/json" },
    body: JSON.stringify({
      conversation_id: conversationId,
      text,
      expected_later_count: count,
    }),
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    hideTypingIndicator();
    throw new Error(result?.error || "历史消息重发失败");
  }
  clearEditMode();
  input.value = "";
  resizeComposer();
  await loadConversation();
  const hasReply = [...messageCache.values()].some(({ message: item }) =>
    item.from === "ai" && item.meta?.reply_to_message_id === result.id,
  );
  if (!hasReply) showTypingIndicator();
  return true;
}

function rebuildMessageTimeline() {
  messages.querySelectorAll(".time-separator").forEach(node => node.remove());
  const groups = [...messages.querySelectorAll(".message-group[data-message-id]")];
  let previous = null;
  for (const group of groups) {
    group.classList.remove("same-speaker");
    const timestamp = Date.parse(group.dataset.timestamp || "");
    if (previous?.speaker === group.dataset.speaker) group.classList.add("same-speaker");
    if (Number.isFinite(timestamp) && (!previous?.timestamp || timestamp - previous.timestamp >= TIME_GAP_MS)) {
      const date = new Date(timestamp);
      const divider = document.createElement("time");
      divider.className = "time-separator";
      divider.dateTime = date.toISOString();
      divider.dataset.short = date.toLocaleString("zh-CN", {
        month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
      });
      divider.dataset.full = date.toLocaleString("zh-CN", {
        year: "numeric", month: "2-digit", day: "2-digit", weekday: "short",
        hour: "2-digit", minute: "2-digit", second: "2-digit",
      });
      divider.textContent = divider.dataset.short;
      divider.title = divider.dataset.full;
      divider.tabIndex = 0;
      divider.addEventListener("click", () => {
        divider.textContent = divider.textContent === divider.dataset.short ? divider.dataset.full : divider.dataset.short;
      });
      messages.insertBefore(divider, group);
    }
    previous = { speaker: group.dataset.speaker, timestamp };
  }
}

async function openChatSource(action) {
  go("chat");
  if (action.conversation_id && action.conversation_id !== conversationId) {
    await switchConversation(action.conversation_id);
  }
  const id = Number(action.source_id);
  for (let attempt = 0; Number.isInteger(id) && !messageNodes.has(id) && historyHasMore && attempt < 8; attempt += 1) {
    await loadOlderHistory();
  }
  const node = messageNodes.get(id);
  if (node) {
    node.scrollIntoView({ block: "center", behavior: "smooth" });
    node.classList.add("cross-space-source-focus");
    setTimeout(() => node.classList.remove("cross-space-source-focus"), 1800);
  }
}

function presentationCard(action) {
  if (action.type === "reading_invite") {
    const card = document.createElement("article");
    card.className = "cross-space-card reading-invite-card";
    const cover = action.cover_url ? document.createElement("img") : document.createElement("span");
    cover.className = "cross-space-book-cover";
    if (action.cover_url) { cover.src = action.cover_url; cover.alt = ""; }
    else { cover.textContent = "书"; cover.setAttribute("aria-hidden", "true"); }
    const copy = document.createElement("div");
    const label = document.createElement("small");
    label.textContent = "一起去书房";
    const title = document.createElement("strong");
    title.textContent = action.title;
    const detail = document.createElement("span");
    const percent = action.length ? Math.round(100 * action.position / action.length) : 0;
    detail.textContent = [action.author, percent ? `已读 ${percent}%` : ""].filter(Boolean).join(" · ");
    copy.append(label, title, detail);
    if (action.reason) {
      const reason = document.createElement("p");
      reason.textContent = action.reason;
      copy.append(reason);
    }
    const open = document.createElement("button");
    open.type = "button";
    open.textContent = "进入共读";
    open.addEventListener("click", () => {
      readingRoom.openFrom({ bookId: action.book_id, position: action.position, returnView: "chat" });
      go("reading");
    });
    card.append(cover, copy, open);
    return card;
  }
  if (action.type === "source_quote") {
    const card = document.createElement("details");
    card.className = "cross-space-card source-quote-card";
    const summary = document.createElement("summary");
    summary.textContent = action.space === "reading"
      ? `来自《${action.book_title || "共读"}》的真实记录`
      : "来自另一段真实聊天";
    const quote = document.createElement("blockquote");
    quote.textContent = action.text;
    const source = document.createElement("small");
    const timestamp = Date.parse(String(action.created_at || ""));
    const sourceTime = Number.isFinite(timestamp)
      ? new Date(timestamp).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" })
      : "";
    source.textContent = [action.speaker, sourceTime].filter(Boolean).join(" · ");
    const open = document.createElement("button");
    open.type = "button";
    open.textContent = action.space === "reading" ? "去书房原处" : "回到这段聊天";
    open.addEventListener("click", () => {
      if (action.space === "reading") {
        readingRoom.openFrom({
          bookId: action.book_id,
          position: Number.isInteger(action.position) ? action.position : null,
          annotationId: action.annotation_id || "",
          returnView: "chat",
        });
        go("reading");
      } else openChatSource(action).catch(() => showMemoryToast("原话暂时无法定位", true));
    });
    card.append(summary, quote, source, open);
    return card;
  }
  return null;
}

function render(message, { autoScroll = true, beforeNode = null, animate = true } = {}) {
  if (message.meta?.conversation_id !== conversationId) return;
  if (message.type === "reply_delta" || message.kind === "reply_delta" || message.id == null) return;
  const wasFollowing = followLatest;
  const previous = messageCache.get(message.id);
  const isHuman = message.from === "human";
  const isBridge = message.from === "bridge";
  const sourceMessage = isHuman || isBridge
    ? null
    : messageCache.get(message.meta?.reply_to_message_id || previous?.message?.meta?.reply_to_message_id)?.message
      || lastHumanMessage;
  if (message.from === "ai" && !message.meta?.reply_to_message_id && sourceMessage?.id) {
    message.meta = { ...message.meta, reply_to_message_id: sourceMessage.id };
  }
  messageCache.set(message.id, { message });
  empty.remove();
  // A single saved reply can display as several chat bubbles without splitting
  // its message ID, attachments, text or reply-level actions.
  const paragraphs = isHuman || isBridge
    ? [message.text || ""]
    : splitMarkdownBubbles(message.text);
  if (!paragraphs.length) paragraphs.push("");
  const bubbles = paragraphs.map(paragraph => {
    const bubble = document.createElement("div");
    bubble.className = `message ${isBridge ? "bridge" : (isHuman ? "human" : "ai")}`;
    renderMarkdown(bubble, paragraph);
    return bubble;
  });
  if (isHuman && (!lastHumanMessage || message.id > lastHumanMessage.id)) {
    lastHumanMessage = message;
  }
  for (const attachment of message.meta?.attachments || []) {
    appendAttachment(bubbles[bubbles.length - 1], attachment, attachment.url);
  }
  const group = document.createElement("div");
  group.className = `message-group ${isBridge ? "bridge-group" : (isHuman ? "human-group" : "ai-reply")}`;
  group.dataset.messageId = String(message.id);
  group.dataset.speaker = message.from;
  group.dataset.timestamp = message.ts || message.created_at || new Date().toISOString();
  const tools = document.createElement("div");
  tools.className = "message-tools";
  let speaker = null;
  if (isHuman) {
    tools.append(messageTool("复制", COPY_ICON, button => copyReply(message.text || "", button)));
    tools.append(messageTool("编辑", EDIT_ICON, () => putMessageInComposer(message, false)));
    tools.append(messageTool("重发", RETRY_ICON, button => {
      button.disabled = true;
      resendHistoricalMessage(message).then(started => {
        if (!started) button.disabled = false;
      }).catch(error => {
        button.disabled = false;
        status.textContent = "重发未开始";
        showMemoryToast(error.message, true, 2600);
      });
    }));
  } else if (isBridge) {
    tools.append(messageTool("复制", COPY_ICON, button => copyReply(message.text || "", button)));
  } else if (message.kind === "reply") {
    const replyStatus = message.meta?.reply_status || "succeeded";
    if (replyStatus !== "retrying") {
      tools.append(messageTool("记忆详情", MEMORY_ICON, () => openMessageMemory(message.id)));
      tools.append(messageTool("复制回复", COPY_ICON, button => copyReply(message.text, button)));
    }
    if (replyStatus === "succeeded") {
      speaker = messageTool("朗读这条回复", SPEAK_ICON, button => {
        const player = messageVoicePlayer(message.id, "read", message.text);
        player.bind(button, bubbles);
        bubbles[bubbles.length - 1].append(player.root);
        player.toggle();
      });
      tools.append(speaker);
      if (sourceMessage && sourceMessage.from !== "bridge") {
        tools.append(messageTool("重新生成", RETRY_ICON, button => regenerateReply(message, sourceMessage, button)));
      }
    } else if (replyStatus === "failed") {
      tools.append(messageTool("重试", RETRY_ICON, button => retryReply(message.id, "failure_retry", button)));
    }
  }
  let pressTimer = null;
  let touchStart = null;
  const clearPress = () => { clearTimeout(pressTimer); pressTimer = null; };
  for (const bubble of bubbles) {
    bubble.addEventListener("touchstart", event => {
      if (event.touches.length !== 1) return;
      touchStart = { x: event.touches[0].clientX, y: event.touches[0].clientY };
      clearPress();
      pressTimer = setTimeout(() => {
        messages.querySelectorAll(".actions-open").forEach(node => node.classList.remove("actions-open"));
        group.classList.add("actions-open");
        group.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }, 480);
    }, { passive: true });
    bubble.addEventListener("touchmove", event => {
      if (!touchStart || !event.touches.length) return;
      if (Math.hypot(event.touches[0].clientX - touchStart.x, event.touches[0].clientY - touchStart.y) > 12) clearPress();
    }, { passive: true });
    bubble.addEventListener("touchend", clearPress);
    bubble.addEventListener("touchcancel", clearPress);
  }
  tools.addEventListener("click", event => {
    if (!speaker?.contains(event.target)) group.classList.remove("actions-open");
  });
  const content = document.createElement("div");
  content.className = "message-content";
  const presentation = (message.meta?.presentation?.actions || [])
    .map(presentationCard).filter(Boolean);
  const extraText = message.meta?.presentation?.voice?.text;
  reconcileMessagePlayers(message.id, message.text, extraText);
  const extraBubble = extraText ? document.createElement("div") : null;
  if (extraBubble) {
    extraBubble.className = "message ai voice-bubble";
    const player = messageVoicePlayer(message.id, "extra", extraText);
    const button = messageTool("播放这条语音", SPEAK_ICON, () => player.toggle());
    player.bind(button);
    extraBubble.append(button, player.root);
  }
  const previousPlayer = existingReadPlayer(message.id, message.text);
  if (previousPlayer && speaker) {
    previousPlayer.bind(speaker, bubbles);
    bubbles[bubbles.length - 1].append(previousPlayer.root);
  }
  content.append(...bubbles, ...presentation, ...(extraBubble ? [extraBubble] : []), tools);
  if (isBridge) group.append(content);
  else group.append(messageAvatar(isHuman ? "sienna" : "lucien"), content);
  if (message.from === "ai") hideTypingIndicator();
  const existing = messageNodes.get(message.id);
  if (animate && !historyRendering && !existing && !beforeNode) group.classList.add("message-enter");
  if (existing) existing.replaceWith(group);
  else if (beforeNode) messages.insertBefore(group, beforeNode);
  else messages.append(group);
  messageNodes.set(message.id, group);
  if (!historyRendering && !existing) rebuildMessageTimeline();
  if (autoScroll && wasFollowing) {
    schedulePinToLatest();
  } else {
    requestAnimationFrame(updateScrollButton);
  }
  if (message.from !== "human") {
    status.textContent = message.meta?.reply_status === "retrying"
      ? "正在处理"
      : message.meta?.reply_status === "failed" ? "模型回复失败" : "模型响应正常";
  }
}

async function history(scrollAfterLoad = false, resetPage = false) {
  const requestedId = conversationId;
  const params = new URLSearchParams({ conversation_id: conversationId });
  if (!resetPage && messageNodes.size) {
    params.set("since", String(Math.max(...messageNodes.keys())));
  }
  const response = await fetch(`${API}/app/history?${params}`, { headers: auth() });
  if (!response.ok) throw new Error(String(response.status));
  const result = await response.json();
  if (requestedId !== conversationId) return;
  if (resetPage) {
    historyHasMore = Boolean(result.pagination?.has_more);
    historyBefore = result.pagination?.before || null;
  }
  historyRendering = true;
  for (const message of result.messages) render(message, { autoScroll: false });
  historyRendering = false;
  rebuildMessageTimeline();
  if (scrollAfterLoad) scrollToLatest(false);
  else updateScrollButton();
  return result.conversation;
}

async function loadOlderHistory() {
  if (historyLoading || !historyHasMore || !historyBefore) return;
  historyLoading = true;
  const requestedId = conversationId;
  const params = new URLSearchParams({
    conversation_id: conversationId,
    before: String(historyBefore),
  });
  const previousHeight = messages.scrollHeight;
  const anchor = messages.firstElementChild;
  try {
    const response = await fetch(`${API}/app/history?${params}`, { headers: auth() });
    if (!response.ok) throw new Error(String(response.status));
    const result = await response.json();
    if (requestedId !== conversationId) return;
    historyRendering = true;
    for (const message of result.messages) {
      render(message, { autoScroll: false, beforeNode: anchor });
    }
    historyRendering = false;
    rebuildMessageTimeline();
    historyHasMore = Boolean(result.pagination?.has_more);
    historyBefore = result.pagination?.before || null;
    requestAnimationFrame(() => {
      messages.scrollTop += messages.scrollHeight - previousHeight;
      updateScrollButton();
    });
  } finally {
    historyRendering = false;
    historyLoading = false;
  }
}

function connectStream() {
  stream?.close();
  const params = new URLSearchParams({ conversation_id: conversationId });
  stream = new EventSource(`${API}/app/stream?${params}`);
  stream.onopen = () => {
    status.textContent = "通道已连接";
    history().catch(() => { status.textContent = "历史同步失败，稍后重试"; });
  };
  stream.onmessage = event => {
    const message = JSON.parse(event.data);
    let hadStreamingPreview = false;
    if (message.from === "ai") {
      const preview = document.querySelector("#liveReplyPreview");
      hadStreamingPreview = Boolean(preview);
      preview?.remove();
    }
    render(message, { animate: !hadStreamingPreview });
  };
  stream.addEventListener("reply_delta", event => {
    const update = JSON.parse(event.data);
    if (!Number.isInteger(update.message_id) || typeof update.delta !== "string") return;
    let preview = document.querySelector("#liveReplyPreview");
    if (!preview || preview.dataset.messageId !== String(update.message_id)) {
      preview?.remove();
      preview = document.createElement("div");
      preview.id = "liveReplyPreview";
      preview.dataset.messageId = String(update.message_id);
      preview.className = "message-group ai-reply message-enter";
      const content = document.createElement("div");
      content.className = "message-content";
      preview.append(messageAvatar("lucien"), content);
      messages.append(preview);
    }
    const expected = Number(preview.dataset.sequence || 0) + 1;
    if (update.sequence !== expected) {
      preview.remove();
      status.textContent = "流式连接已重建，等待完整回复…";
      return;
    }
    hideTypingIndicator();
    preview.dataset.sequence = String(update.sequence);
    preview.dataset.text = (preview.dataset.text || "") + update.delta;
    const parts = splitMarkdownBubbles(preview.dataset.text);
    if (!parts.length) parts.push("");
    const content = preview.querySelector(".message-content");
    while (content.children.length < parts.length) {
      const bubble = document.createElement("div");
      bubble.className = "message ai";
      content.append(bubble);
    }
    while (content.children.length > parts.length) content.lastElementChild.remove();
    parts.forEach((part, index) => {
      if (content.children[index].textContent !== part) content.children[index].textContent = part;
    });
    schedulePinToLatest();
  });
  stream.onerror = () => {
    hideTypingIndicator();
    status.textContent = "正在重新连接…";
  };
  stream.addEventListener("memory_status", event => {
    const memory = JSON.parse(event.data);
    if (!["written", "failed", "write_failed", "result_uncertain", "needs_confirmation"].includes(memory.status)) return;
    const key = `${memory.message_id}:${memory.status}`;
    if (shownMemoryStatuses.has(key)) return;
    shownMemoryStatuses.add(key);
    const labels = {
      written: "记忆保存成功",
      failed: "记忆整理失败，可在设置里安全重试",
      write_failed: "记忆写入失败",
      result_uncertain: "写入结果暂时无法确认；已阻止自动重试",
      needs_confirmation: "需要补充证据，请到记忆中心处理",
    };
    showMemoryToast(labels[memory.status], ["failed", "write_failed"].includes(memory.status));
  });
  stream.addEventListener("conversation_deleted", () => leaveDeletedConversation().catch(() => status.textContent = "这个对话已经不在了"));
}

async function enter(forceHome = false) {
  await loadConversation();
  login.classList.add("hidden");
  app.classList.remove("hidden");
  loadAvatars().catch(() => {});
  if (forceHome || !/^#\/(home|chat|settings|memory|reading)$/.test(location.hash)) window.history.replaceState(null, "", "#/home");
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
  clearVoicePlayers();
  messageNodes.clear();
  messageCache.clear();
  hideTypingIndicator();
  lastHumanMessage = undefined;
  followLatest = true;
  historyBefore = null;
  historyHasMore = false;
  historyLoading = false;
  messages.classList.add("messages-loading");
  messages.replaceChildren(empty);
  status.textContent = "连接中";
  try {
    const conversation = await history(true, true);
    if (requestedId !== conversationId) return;
    if (conversation) setRoute(conversation.agent_id, conversation.provider_id, true);
    connectStream();
  } finally {
    if (requestedId === conversationId) {
      send.disabled = false;
      requestAnimationFrame(() => messages.classList.remove("messages-loading"));
    }
  }
}

async function switchConversation(id) {
  selectedFiles = [];
  files.value = "";
  showSelectedFiles();
  clearEditMode();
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
  const group = document.createElement("div");
  const content = document.createElement("div");
  const state = document.createElement("span");
  const objectUrls = [];
  group.className = "message-group human-group pending-upload";
  content.className = "message-content";
  bubble.className = "message human";
  bubble.textContent = text || "请查看我发送的附件。";
  for (const file of filesToSend) {
    const url = URL.createObjectURL(file);
    objectUrls.push(url);
    appendAttachment(bubble, { name: file.name, kind: file.type.startsWith("image/") ? "image" : "file" }, url);
  }
  state.className = "upload-state";
  state.textContent = "正在上传…";
  bubble.append(state);
  content.append(bubble);
  group.append(messageAvatar("sienna"), content);
  messages.append(group);
  schedulePinToLatest();
  return {
    fail(message = "上传失败，请重试") {
      state.classList.add("upload-failed");
      state.textContent = message;
    },
    remove() {
      objectUrls.forEach(URL.revokeObjectURL);
      group.remove();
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
  const keepComposerFocus = !window.matchMedia("(max-width: 760px)").matches;
  if (!keepComposerFocus) input.blur();
  if (editingMessage) {
    if (selectedFiles.length) {
      showMemoryToast("编辑历史消息时不能新增附件", true, 2200);
      return;
    }
    send.disabled = true;
    input.readOnly = true;
    try {
      await resendHistoricalMessage(editingMessage, text);
    } catch (error) {
      status.textContent = "编辑重发未开始";
      showMemoryToast(error.message, true, 2600);
    } finally {
      send.disabled = false;
      input.readOnly = false;
      if (keepComposerFocus) input.focus();
    }
    return;
  }
  const filesToSend = [...selectedFiles];
  send.disabled = true;
  input.readOnly = true;
  conversationsButton.disabled = true;
  files.disabled = true;
  clearFiles.disabled = true;
  send.setAttribute("aria-busy", "true");
  let phase = filesToSend.length ? "upload" : "send";
  try {
    await ensureSelectedProviderVision(filesToSend);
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
    showTypingIndicator();
    input.value = "";
    resizeComposer();
    selectedFiles = [];
    files.value = "";
    showSelectedFiles();
    conversationBound = true;
    status.textContent = "等待模型响应";
  } catch (error) {
    hideTypingIndicator();
    if (phase === "upload") {
      uploadFeedback?.fail(error.message);
      status.textContent = error.message;
    } else {
      uploadFeedback?.remove();
      uploadFeedback = null;
      status.textContent = error.message === "provider_id is not configured"
        ? "这条线路尚未配置"
        : error.message.includes("图片输入") ? error.message : "发送失败 · 重试";
    }
  } finally {
    send.disabled = false;
    input.readOnly = false;
    conversationsButton.disabled = false;
    files.disabled = false;
    clearFiles.disabled = false;
    send.removeAttribute("aria-busy");
    if (keepComposerFocus) input.focus();
  }
});

function startConversation() {
  setRoute(agentId, providerId, false);
  closeConversationDrawer(false);
  go("chat");
  return switchConversation(`chat-${crypto.randomUUID()}`);
}
document.querySelector("#listNewChat").addEventListener("click", () => startConversation());
conversationsButton.addEventListener("click", () => {
  if (conversationDialog.open) closeConversationDrawer();
  else openConversations();
});
document.querySelector("#closeConversations").addEventListener("click", () => closeConversationDrawer());
document.querySelector("#chatSettingsButton").addEventListener("click", () => {
  if (settingsDrawer.open) closeDrawer(settingsDrawer);
  else showSettingsDrawer();
});
document.querySelector("#closeSettingsDrawer").addEventListener("click", () => closeDrawer(settingsDrawer));
document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => document.getElementById(button.dataset.close).close()));
modelSheet.addEventListener("click", event => {
  if (event.target === modelSheet) modelSheet.close();
});

let drawerGesture = null;
let suppressDrawerClick = false;
const DRAWER_TRIGGER_RATIO = .28;
const DRAWER_INTENT_DISTANCE = 7;

function startDrawerGesture(event, dialog, opening) {
  if (!event.isPrimary || (event.pointerType === "mouse" && event.button !== 0)) return;
  if (event.target.closest("textarea,input,[contenteditable='true']") || window.getSelection()?.toString()) return;
  if (opening && event.target.closest("button,a,label,summary")) return;
  drawerGesture = {
    dialog,
    opening,
    active: false,
    captureTarget: event.currentTarget,
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    lastX: event.clientX,
    lastTime: event.timeStamp,
    velocity: 0,
    progress: opening ? 0 : 1,
  };
}

function moveDrawerGesture(event) {
  const gesture = drawerGesture;
  if (!gesture || event.pointerId !== gesture.pointerId) return;
  const dialog = gesture.dialog;
  const dx = event.clientX - gesture.startX;
  const dy = event.clientY - gesture.startY;
  const direction = dialog.dataset.drawerSide === "left" ? 1 : -1;
  const travel = dx * direction;
  if (!gesture.active) {
    if (Math.max(Math.abs(dx), Math.abs(dy)) < DRAWER_INTENT_DISTANCE) return;
    const wrongDirection = gesture.opening ? travel <= 0 : travel >= 0;
    if (Math.abs(dx) <= Math.abs(dy) * 1.15 || wrongDirection) {
      finishDrawerGesture(event, true);
      return;
    }
    gesture.active = true;
    clearTimeout(drawerSettleTimer);
    gesture.captureTarget.setPointerCapture(event.pointerId);
    if (gesture.opening) {
      if (dialog === conversationDialog) openConversations();
      else showSettingsDrawer();
    }
    dialog.classList.remove("drawer-settling");
    dialog.classList.add("drawer-dragging");
    dialog.style.setProperty("--drawer-x", gesture.opening ? `${drawerClosedX(dialog)}px` : "0px");
    dialog.style.setProperty("--drawer-backdrop", gesture.opening ? "0" : String(DRAWER_BACKDROP_OPACITY));
  }
  event.preventDefault();
  const width = Math.max(1, dialog.offsetWidth);
  gesture.progress = gesture.opening
    ? Math.max(0, Math.min(1, travel / width))
    : Math.max(0, Math.min(1, 1 + travel / width));
  dialog.style.setProperty("--drawer-x", `${(1 - gesture.progress) * drawerClosedX(dialog)}px`);
  dialog.style.setProperty("--drawer-backdrop", String(gesture.progress * DRAWER_BACKDROP_OPACITY));
  const elapsed = event.timeStamp - gesture.lastTime;
  if (elapsed > 0) gesture.velocity = ((event.clientX - gesture.lastX) * direction) / elapsed;
  gesture.lastX = event.clientX;
  gesture.lastTime = event.timeStamp;
}

function finishDrawerGesture(event, cancelled = false) {
  const gesture = drawerGesture;
  if (!gesture || event.pointerId !== gesture.pointerId) return;
  if (gesture.captureTarget.hasPointerCapture(event.pointerId)) gesture.captureTarget.releasePointerCapture(event.pointerId);
  drawerGesture = null;
  if (!gesture.active) return;
  suppressDrawerClick = true;
  const keepOpen = cancelled
    ? !gesture.opening
    : gesture.velocity > .45 || (gesture.velocity >= -.45 && gesture.progress >= (gesture.opening ? .35 : .65));
  settleDrawer(gesture.dialog, keepOpen);
  setTimeout(() => { suppressDrawerClick = false; }, 0);
}

// A broad inner trigger zone avoids Android's reserved edge; direction is
// claimed only after the movement is clearly more horizontal than vertical.
views.chat.addEventListener("pointerdown", event => {
  if (conversationDialog.open || settingsDrawer.open || currentView() !== "chat") return;
  const bounds = views.chat.getBoundingClientRect();
  if (event.clientX <= bounds.left + bounds.width * DRAWER_TRIGGER_RATIO) {
    startDrawerGesture(event, conversationDialog, true);
  } else if (event.clientX >= bounds.right - bounds.width * DRAWER_TRIGGER_RATIO) {
    startDrawerGesture(event, settingsDrawer, true);
  }
});
views.chat.addEventListener("pointermove", moveDrawerGesture);
views.chat.addEventListener("pointerup", event => finishDrawerGesture(event));
views.chat.addEventListener("pointercancel", event => finishDrawerGesture(event, true));

for (const dialog of [conversationDialog, settingsDrawer]) {
  dialog.addEventListener("pointerdown", event => {
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX >= bounds.left && event.clientX <= bounds.right
      && event.clientY >= bounds.top && event.clientY <= bounds.bottom) {
      startDrawerGesture(event, dialog, false);
    }
  });
  dialog.addEventListener("pointermove", moveDrawerGesture);
  dialog.addEventListener("pointerup", event => finishDrawerGesture(event));
  dialog.addEventListener("pointercancel", event => finishDrawerGesture(event, true));
  dialog.addEventListener("click", event => {
    const bounds = dialog.getBoundingClientRect();
    const outside = event.clientX < bounds.left || event.clientX > bounds.right
      || event.clientY < bounds.top || event.clientY > bounds.bottom;
    if (suppressDrawerClick) {
      event.preventDefault();
      event.stopImmediatePropagation();
      suppressDrawerClick = false;
    } else if (event.target === dialog && outside) {
      closeDrawer(dialog);
    }
  }, true);
  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    closeDrawer(dialog);
  });
  dialog.addEventListener("close", () => {
    syncDrawerButton(dialog, false);
    resetDrawerPosition(dialog);
  });
}
pushButton.addEventListener("click", togglePush);
document.querySelector("#enterChat").addEventListener("click", () => go("chat"));
document.querySelector("#backHome").addEventListener("click", () => go("home"));
document.querySelector("#homeSettings").addEventListener("click", () => openSettings("home"));
document.querySelector("#homeMemory").addEventListener("click", () => openMemoryCenter());
document.querySelector("#homeReading").addEventListener("click", () => go("reading"));
document.querySelector("#settingsHome").addEventListener("click", () => {
  if (activeSettingsCategory) showSettingsCategory();
  else go(settingsReturnView);
});
document.querySelector("#openMemoryCenter").addEventListener("click", () => openMemoryCenter());
document.querySelector("#memoryBack").addEventListener("click", () => go("settings"));
document.querySelector("#memoryAllTab").addEventListener("click", () => setMemoryTab("all"));
document.querySelector("#memoryWritesTab").addEventListener("click", () => setMemoryTab("writes"));
document.querySelector("#memoryInjectionsTab").addEventListener("click", () => setMemoryTab("important"));
memoryLoadMore.addEventListener("click", () => loadMemoryList(false));
{
  const handle = document.querySelector("#modelSheetHandle");
  let dragStart = 0;
  let dragging = false;
  handle.addEventListener("pointerdown", event => {
    dragStart = event.clientY;
    dragging = true;
    handle.setPointerCapture(event.pointerId);
  });
  handle.addEventListener("pointermove", event => {
    if (!dragging) return;
    modelSheet.style.setProperty("--sheet-drag", `${Math.max(0, event.clientY - dragStart)}px`);
  });
  const finishDrag = event => {
    if (!dragging) return;
    dragging = false;
    const distance = Math.max(0, event.clientY - dragStart);
    modelSheet.style.removeProperty("--sheet-drag");
    if (distance > 90) modelSheet.close();
  };
  handle.addEventListener("pointerup", finishDrag);
  handle.addEventListener("pointercancel", finishDrag);
}
window.addEventListener("hashchange", showView);
messages.addEventListener("scroll", () => {
  if (historyRendering) return;
  followLatest = distanceFromBottom() <= SCROLL_THRESHOLD;
  updateScrollButton();
  if (messages.scrollTop <= 80) {
    loadOlderHistory().catch(() => status.textContent = "更早的消息暂时没加载出来");
  }
}, { passive: true });
scrollToLatestButton.addEventListener("click", () => scrollToLatest(true));
cancelEdit.addEventListener("click", () => {
  clearEditMode();
  input.value = "";
  resizeComposer();
  input.focus();
});

document.addEventListener("pointerdown", event => {
  if (event.target.closest(".message-group")) return;
  messages.querySelectorAll(".actions-open").forEach(node => node.classList.remove("actions-open"));
});

if (window.visualViewport) {
  let lastViewportHeight = window.visualViewport.height;
  const syncKeyboardViewport = () => {
    const viewport = window.visualViewport;
    document.documentElement.style.setProperty("--visual-viewport-height", `${viewport.height}px`);
    document.documentElement.style.setProperty("--visual-viewport-offset", `${viewport.offsetTop}px`);
    const resized = Math.abs(lastViewportHeight - viewport.height) > 8;
    lastViewportHeight = viewport.height;
    if (resized && followLatest && currentView() === "chat") schedulePinToLatest();
  };
  window.visualViewport.addEventListener("resize", syncKeyboardViewport);
  window.visualViewport.addEventListener("scroll", syncKeyboardViewport);
  syncKeyboardViewport();
}

files.addEventListener("change", () => {
  selectedFiles = Array.from(files.files).slice(0, 4);
  showSelectedFiles();
});
clearFiles.addEventListener("click", () => {
  selectedFiles = [];
  files.value = "";
  showSelectedFiles();
});

input.addEventListener("input", () => {
  resizeComposer();
  schedulePinToLatest();
});

input.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    document.querySelector("#composer").requestSubmit();
  }
});

document.addEventListener("visibilitychange", () => {
  if (app.classList.contains("hidden")) return;
  if (document.hidden) stream?.close();
  else history().then(connectStream).catch(() => status.textContent = "暂时离线");
});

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
