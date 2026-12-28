import { captureVisualWorkThumbnail } from "./visual-work-thumbnail.js?v=1";
import { createSummaryUi } from "./summary-ui.js?v=7";
import { formatMemoryTime, memoryElement, memoryFacts, memoryTextBlock, memoryPill } from "./memory-ui.js?v=48";
import { renderMarkdown } from "./markdown.js?v=5";
import { renderChatMarkdown, chatMarkdownText, chatMessageSegments, visualSegments, suppressStreamingWorks, renderVisualWork, createVisualWorkFrame } from "./chat-markdown.js?v=1";
import { createReadingRoom } from "./reading.js?v=73";
import { messageVoicePlayer, existingReadPlayer, reconcileMessagePlayers, clearVoicePlayers } from "./voice-player.js?v=6";
import { createVoiceSettings } from "./voice-settings.js?v=11";
import { installSelectSheet } from "./select-sheet.js?v=2";

const voiceSettings = createVoiceSettings(document.querySelector("#voiceSettings"));

const API = "/relay";
const SENDER_ID = "sienna";
const SECRET_KEY = "sienna_relay_secret";
const CONVERSATION_KEY = "sienna_conversation_id";
const CHAT_BUBBLE_STYLE_KEY = "sienna_chat_bubble_style";
const SHOW_CHAT_TOKEN_KEY = "sienna_chat_show_token_usage";
let showChatTokenUsage = localStorage.getItem(SHOW_CHAT_TOKEN_KEY) === "1";
const CHAT_BUBBLE_STYLES = ["paragraph", "whole", "plain"];
const storedChatBubbleStyle = localStorage.getItem(CHAT_BUBBLE_STYLE_KEY);
let chatBubbleStyle = CHAT_BUBBLE_STYLES.includes(storedChatBubbleStyle) ? storedChatBubbleStyle : "paragraph";
const ROUTES = [
  ["codex", "Codex / 本地 CLI", "codex"],
  ["claude_code_cli", "Claude Code CLI", "claude"],
  ["anthropic_compatible", "Anthropic Compatible", "claude"],
  ["openai_compatible", "OpenAI Compatible", "claude"],
  ["siwc", "ChatGPT 订阅 · SIWC", "claude"],
];
let login;
const startup = document.querySelector("#startup");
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
let memoryToastTimer;
let settingsData = [];
let chatModelSettings = {};
let summarySettingsData = {};
let codexModels = [];
let codexModelCapabilities = [];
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
const views = {
  home: document.querySelector("#homeView"),
  chat: document.querySelector("#chatView"),
  settings: document.querySelector("#settingsView"),
  memory: document.querySelector("#memoryView"),
  reading: document.querySelector("#readingView"),
  collection: document.querySelector("#collectionView"),
  stats: document.querySelector("#statsView"),
};
const messageNodes = new Map();
const messageCache = new Map();
const SCROLL_THRESHOLD = 160;
const CHAT_TIME_GAP_KEY = 'sienna_chat_time_gap';
let chatTimeGap = Number(localStorage.getItem(CHAT_TIME_GAP_KEY) ?? 5);
if (![0,1,5,15,30,60].includes(chatTimeGap)) chatTimeGap=5;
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
let memoryTab = "injections";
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
const readingRoom = createReadingRoom({
  api: API, getRoute: () => ({ agentId, providerId }), onReaderChange: reportNotificationPresence, beforeExchange: reportSpaceTransition,
});

const summaryUi = createSummaryUi({
  api: API,
  entryButton: document.querySelector("#openConversationSummary"),
  chatEntry: document.querySelector("#chatSummaryButton"),
  ring: document.querySelector("#chatSummaryRing"),
  notify: (message, failed = false) => showMemoryToast(message, failed, 3000),
  dialog: document.querySelector("#summaryDialog"),
  getConversationId: () => conversationId,
  getReadingConversationId: () => readingRoom.activeConversationId(),
});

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
