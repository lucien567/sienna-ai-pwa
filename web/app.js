const FRONTEND_BUILD = "6935936581704505665";
import { captureVisualWorkThumbnail } from "./visual-work-thumbnail.js?v=6935936581704505665";
import { createSummaryUi } from "./summary-ui.js?v=6935936581704505665";
import { formatMemoryTime, memoryElement, memoryFacts, memoryTextBlock, memoryPill } from "./memory-ui.js?v=6935936581704505665";
import { renderMarkdown } from "./markdown.js?v=6935936581704505665";
import { renderChatMarkdown, chatMarkdownText, chatMessageSegments, visualSegments, suppressStreamingWorks, renderVisualWork, createVisualWorkFrame } from "./chat-markdown.js?v=6935936581704505665";
import { createReadingRoom } from "./reading.js?v=6935936581704505665";
import { messageVoicePlayer, existingReadPlayer, reconcileMessagePlayers, clearVoicePlayers } from "./voice-player.js?v=6935936581704505665";
import { createVoiceSettings } from "./voice-settings.js?v=6935936581704505665";
import { installSelectSheet } from "./select-sheet.js?v=6935936581704505665";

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
function showMemoryToast(message, failed = false, duration = 3000) {
  clearTimeout(memoryToastTimer);
  memoryToast.textContent = message;
  memoryToast.classList.toggle("memory-toast-failed", failed);
  memoryToast.classList.remove("cp-out");
  memoryToast.classList.add("memory-toast-visible");
  window.CaramelPudding?.pop(memoryToast);
  memoryToastTimer = setTimeout(async () => {
    const timer = memoryToastTimer;
    await window.CaramelPudding?.out(memoryToast);
    if (timer !== memoryToastTimer) return;
    memoryToast.classList.remove("memory-toast-visible", "cp-pop", "cp-out");
  }, duration);
}

const SURFACE_CLOSE_MS = 180;
let surfaceCloseTimer;

function reducedMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

// Preserve the existing native View Transition path, with a directional
// fallback for browsers that do not implement it.
let activeSurfaceTransition = null;
function settleSurfaceTransition() {
  const pending = activeSurfaceTransition;
  if (!pending) return;
  pending.apply();
  pending.transition?.skipTransition();
  pending.cleanup();
}
function transitionSurface(update, { direction = "forward", target = null } = {}) {
  settleSurfaceTransition();
  const root = document.documentElement;
  if (reducedMotion()) { update(); return; }
  const incoming = () => {
    update();
    if (target?.animate && target.isConnected) {
      const x = direction === "back" ? -18 : direction === "tab-back" ? -9 : direction === "tab-forward" ? 9 : 24;
      target.animate([{opacity:.82, transform:"translateX("+x+"px)"},{opacity:1,transform:"none"}],
        {duration:220,easing:"cubic-bezier(.2,.75,.25,1)"});
    }
  };
  if (!document.startViewTransition) { incoming(); return; }
  const scoped = target && target.closest("#memoryView, #collectionView") && !target.classList.contains("view");
  const originalName = scoped ? target.style.viewTransitionName : "";
  if (scoped) target.style.viewTransitionName = "home-navigation-content";
  root.dataset.surfaceMotion = direction;
  if(scoped)root.dataset.surfaceScoped="true";
  let applied = false;
  const pending = {
    transition: null,
    apply() { if (!applied) { applied = true; update(); } },
    cleanup() {
      if (activeSurfaceTransition !== pending) return;
      if(scoped)target.style.viewTransitionName=originalName;
      delete root.dataset.surfaceMotion;
      delete root.dataset.surfaceScoped;
      activeSurfaceTransition=null;
    },
  };
  activeSurfaceTransition=pending;
  try {
    pending.transition=document.startViewTransition(()=>pending.apply());
    pending.transition.finished.catch(()=>{}).finally(()=>pending.cleanup());
  } catch(error) {
    pending.cleanup();
    if(!applied)incoming();
    else throw error;
  }
}

function showSurfaceDialog(dialog, source = null) {
  clearTimeout(surfaceCloseTimer);
  dialog.classList.remove("dialog-closing");
  if (source) {
    const bounds = source.getBoundingClientRect();
    const x = (bounds.left + bounds.width / 2) / window.innerWidth * 100;
    const y = (bounds.top + bounds.height / 2) / window.innerHeight * 100;
    dialog.style.setProperty("--dialog-origin", `${x}% ${y}%`);
  } else dialog.style.removeProperty("--dialog-origin");
  if (!dialog.open) dialog.showModal();
}

function closeSurfaceDialog(dialog) {
  if (!dialog.open || dialog.classList.contains("dialog-closing")) return;
  if (dialog.classList.contains("cp-pop") && window.homeCaramelCloseDialog) {
    window.homeCaramelCloseDialog(dialog);
    return;
  }
  if (reducedMotion()) {
    dialog.close();
    return;
  }
  dialog.classList.add("dialog-closing");
  clearTimeout(surfaceCloseTimer);
  surfaceCloseTimer = setTimeout(() => dialog.open && dialog.close(), SURFACE_CLOSE_MS);
}

function resetSurfaceDialog(dialog) {
  dialog.classList.remove("dialog-closing");
  dialog.style.removeProperty("--dialog-origin");
  dialog.style.removeProperty("--sheet-drag");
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
  const photo = element.querySelector(".poke-avatar-photo");
  if (photo) photo.style.backgroundImage = item?.url ? `url(${JSON.stringify(item.url)})` : "";
  const image = element.querySelector("img");
  if (image && item?.url && image.getAttribute("src") !== item.url) image.src = item.url;
  if (image && !item?.url) image.removeAttribute("src");
  element.classList.toggle("has-image", Boolean(item?.url));
}

function refreshAvatarImages() {
  document.querySelectorAll("[data-avatar-owner]").forEach(syncAvatarElement);
}

const pokeChoices = [
  ["戳一戳", "戳了戳 Lucien"], ["捏脸", "捏了捏 Lucien 的脸"],
  ["抱抱", "抱了抱 Lucien"], ["亲亲", "亲了亲 Lucien"],
  ["踹一脚", "踹了 Lucien 一脚"], ["揉脑袋", "揉了揉 Lucien 的脑袋"],
];
const pokeDefaultKey = "sienna.defaultPoke";
function defaultPoke() {
  return localStorage.getItem(pokeDefaultKey) || pokeChoices[0][1];
}

function savePoke(avatar, id, action, editing) {
  if (id !== conversationId || currentView() !== "chat" || send.disabled) return;
  const state = chatDraft(id);
  const payload = editing ? { conversation_id: id, poke_action: action, original: editing.text } : { poke: true, poke_action: action, turn_id: crypto.randomUUID(),
    conversation_id: id, agent_id: agentId, provider_id: providerId };
  if (!editing) avatar.animate?.({ transform: ["rotate(0)", "rotate(-9deg)", "rotate(7deg)", "rotate(-4deg)", "rotate(0)"] }, 320);
  // Serialize rapid taps in this window. Sending the draft waits for the last write.
  const write = Promise.resolve(state.pokeSave).then(async () => {
    const response = await fetch(editing ? `${API}/app/messages/${editing.id}/poke` : `${API}/app/send`, {
      method: "POST", headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "互动保存失败");
    if (id === conversationId) {
      for (const message of result.messages || []) {
        if (editing) render(message, { autoScroll: false, animate: false });
        else if (!messageNodes.has(message.id)) render(message);
      }
    }
    return true;
  }).catch(error => {
    if (id === conversationId) showMemoryToast(error.message, true);
    return false;
  }).finally(() => {
    if (state.pokeSave === write) delete state.pokeSave;
  });
  state.pokeSave = write;
  return write;
}

function openPokeSheet(avatar, id, editing = null) {
  if (document.querySelector("#pokeSheet")) return;
  const dialog = document.createElement("dialog");
  dialog.id = "pokeSheet";
  dialog.className = "model-sheet";
  dialog.setAttribute("aria-labelledby", "pokeTitle");
  dialog.innerHTML = `
    <div class="sheet-handle-zone" data-cp="none"><span class="sheet-handle" aria-hidden="true"></span></div>
    <div class="model-sheet-head"><h2 id="pokeTitle">${editing ? "编辑动作" : "和 Lucien 互动"}</h2><button type="button" aria-label="关闭">×</button></div>
    <form class="model-sheet-scroll">
      <div class="poke-choices"></div>
      <label>自定义动作<input name="phrase" maxlength="40" autocomplete="off" placeholder="写一句动作，接在「你」后面"></label>
      <output class="poke-line" aria-live="polite"></output>
      <label class="pill-switch-row"><input type="checkbox" name="remember" class="pill-switch" role="switch"><span>设为默认动作</span></label>
      <button class="primary-button" type="submit">${editing ? "保存修改" : "确认互动"}</button>
    </form>`;
  const form = dialog.querySelector("form");
  const field = form.elements.phrase;
  const choices = form.querySelector(".poke-choices");
  const confirm = form.querySelector("button[type=submit]");
  function preview() {
    const action = field.value.trim();
    field.setCustomValidity(action && !/^[\p{L}\p{N}_ ，。！？、…～‘’“”]+$/u.test(action) ? "请使用单行文字和常用中文标点，不含表情" : "");
    form.querySelector("output").textContent = action ? "你 " + action : "";
    confirm.disabled = !action;
    pokeChoices.forEach(([, phrase], i) => {
      choices.children[i].setAttribute("aria-pressed", String(phrase === action));
    });
  }
  for (const [name, phrase] of pokeChoices) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.onclick = () => { field.value = phrase; preview(); };
    choices.append(button);
  }
  field.value = editing ? editing.text.slice("Sienna ".length) : defaultPoke();
  field.oninput = preview;
  preview();
  form.onsubmit = async event => {
    event.preventDefault();
    if (confirm.disabled || id !== conversationId) return;
    const action = field.value.trim();
    const remember = form.elements.remember.checked;
    if (form.dataset.saving) return;
    form.dataset.saving = "true";
    confirm.disabled = true;
    if (await savePoke(avatar, id, action, editing)) {
      if (remember) localStorage.setItem(pokeDefaultKey, action);
      closeSurfaceDialog(dialog);
    } else {
      delete form.dataset.saving;
      preview();
    }
  };
  dialog.querySelector(".model-sheet-head button").onclick = () => closeSurfaceDialog(dialog);
  dialog.onclick = event => { if (event.target === dialog) closeSurfaceDialog(dialog); };
  dialog.oncancel = event => { event.preventDefault(); closeSurfaceDialog(dialog); };
  dialog.onclose = () => { resetSurfaceDialog(dialog); dialog.remove(); };
  document.body.append(dialog);
  bindSheetDrag(dialog, dialog.querySelector(".sheet-handle-zone"));
  showSurfaceDialog(dialog, avatar);
}

function bindPoke(avatar) {
  const id = conversationId;
  let firstTap = -Infinity, timer, startX, startY, held = false;
  const ready = () => avatar.isConnected && id === conversationId && currentView() === "chat" && !send.disabled;
  const stop = () => clearTimeout(timer);
  avatar.addEventListener("pointerdown", event => {
    if (!ready() || event.button !== 0 || !event.isPrimary) return;
    stop();
    held = false;
    startX = event.clientX;
    startY = event.clientY;
    timer = setTimeout(() => {
      if (!ready()) return;
      held = true;
      firstTap = -Infinity;
      openPokeSheet(avatar, id);
    }, 500);
  });
  avatar.addEventListener("pointermove", event => {
    if (Math.hypot(event.clientX - startX, event.clientY - startY) > 10) stop();
  });
  for (const type of ["pointerup", "pointerleave", "pointercancel"]) avatar.addEventListener(type, stop);
  avatar.addEventListener("contextmenu", event => event.preventDefault());
  avatar.addEventListener("click", () => {
    if (!ready() || held) return;
    const now = performance.now();
    if (now - firstTap > 350) {
      firstTap = now;
      return;
    }
    firstTap = -Infinity;
    return savePoke(avatar, id, defaultPoke());
  });
}

function messageAvatar(owner) {
  const avatar = document.createElement("span");
  avatar.className = "message-avatar";
  avatar.dataset.avatarOwner = owner;
  avatar.setAttribute("aria-label", `${owner === "sienna" ? "Sienna" : "Lucien"} 的头像`);
  const fallback = document.createElement("span");
  fallback.textContent = owner === "sienna" ? "S" : "L";
  fallback.setAttribute("aria-hidden", "true");
  // Android can offer image downloads on long press even with pointer-events disabled.
  const image = document.createElement(owner === "lucien" ? "span" : "img");
  if (owner === "lucien") image.className = "poke-avatar-photo";
  else image.alt = "";
  avatar.append(fallback, image);
  syncAvatarElement(avatar);
  if (owner === "lucien") bindPoke(avatar);
  return avatar;
}

function showTypingIndicator(phase = "") {
  if (typingIndicator?.isConnected) {
    typingIndicator.classList.toggle("typing-continuation", Boolean(document.querySelector("#liveReplyPreview")));
    return;
  }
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
  typingIndicator.classList.toggle("typing-continuation", Boolean(document.querySelector("#liveReplyPreview")));
  messages.append(typingIndicator);
  schedulePinToLatest();
}

function hideTypingIndicator() {
  typingIndicator?.remove();
  typingIndicator = null;
}

function currentView() {
  return location.hash.match(/^#\/(home|chat|settings|memory|reading|stats|collection)$/)?.[1] || "home";
}

let renderedView = null;
const viewTrail = [];
let restoringNavigation=false, fallbackNavigation=false, renderedNavigationKey="", pendingNavigationKey="", lastHomeEntry=null, navigationCounter=0;
function currentHomeEntry(){
  const entry=window.history.state?.siennaPage;return entry?.view===currentView()?entry:null;
}
function captureHomePage(view=currentView()){
  const page={view};
  if(view==="settings"){
    Object.assign(page,{category:activeSettingsCategory,kind:modelManagerKind,mode:modelManagerMode,returnView:settingsReturnView});
    if(activeSettingsCategory==="model"&&modelManagerMode==="manage"&&document.querySelector("#modelEditDrawer").open)
      page.editor={provider:settingsProvider.value,profileId:document.querySelector("#settingsProfile").value};
  }
  if(view==="memory")Object.assign(page,{page:memoryPage,mind:mind.navigationState(),query:librarySearch.elements.query.value,
    organizerConversation:document.querySelector("#conversationOrganizerForm").elements.conversation.value,returnView:memoryReturnView,
    ...(memoryPage === "index-history" ? { indexConversation: historyIndexConversation } : {})});
  if(view==="collection")Object.assign(page,collectionNavigationState());
  return page;
}
function rememberHomeEntry(){
  const prior=currentHomeEntry();
  const entry={...captureHomePage(),depth:prior?.depth??0,key:prior?.key??"root-"+(++navigationCounter)};
  window.history.replaceState({...window.history.state,siennaPage:entry},"");
  lastHomeEntry={...window.history.state};renderedNavigationKey=entry.key;return entry;
}
function pushHomeEntry(page, { replace = false } = {}){
  const prior=rememberHomeEntry();
  const replaceCurrent = replace || fallbackNavigation;
  const entry={...page,depth:replaceCurrent?prior.depth:prior.depth+1,key:prior.key+"-"+(++navigationCounter)};
  if(replaceCurrent)window.history.replaceState({siennaPage:entry},"","#/"+page.view);
  else window.history.pushState({siennaPage:entry},"","#/"+page.view);
  lastHomeEntry={...window.history.state};renderedNavigationKey=entry.key;return entry;
}
function navigateSubpage(page, options){if(!restoringNavigation&&renderedView===page.view)pushHomeEntry(page, options);}
function closeTopHomeDialog(){
  const dialog=[...document.querySelectorAll("dialog[open]")].filter(d=>!d.classList.contains("dialog-closing")).at(-1);
  if(!dialog)return false;
  if(dialog===settingsDrawer||dialog===conversationDialog)closeDrawer(dialog,false);
  else dialog.close();
  return true;
}
function navigationBack(fallback){
  if(closeTopHomeDialog())return;
  settleSurfaceTransition();
  const entry=currentHomeEntry();
  if(entry?.depth>0){rememberHomeEntry();window.history.back();return;}
  fallbackNavigation=true;
  try{fallback?.();}finally{fallbackNavigation=false;}
}
function onHomeHistoryChange(event){
  const entry=currentHomeEntry();
  const key=entry?.key||"hash:"+currentView();
  if(key===pendingNavigationKey||(entry?.key===renderedNavigationKey&&renderedView===currentView()))return;
  if(event.type==="popstate"&&lastHomeEntry&&renderedView&&closeTopHomeDialog()){
    window.history.pushState(lastHomeEntry,"","#/"+renderedView);return;
  }
  pendingNavigationKey=key;
  if (renderedView === "memory") rememberMemoryScroll();
  showView({ animateMemoryTabs: true });
}
function showView({ animateMemoryTabs = false } = {}) {
  const active=currentView();
  settleSurfaceTransition();
  const entry=currentHomeEntry();
  const previous=renderedView;
  const index = viewTrail.lastIndexOf(active);
  const direction = index >= 0 && active !== previous ? "back" : "forward";
  const update = () => {
    if(currentView()!==active){pendingNavigationKey="";return;}
    renderedView=active;
    if(index >= 0)viewTrail.splice(index+1);
    else viewTrail.push(active);
    if(previous!==active)for(const dialog of [conversationDialog,settingsDrawer])if(dialog.open)closeDrawer(dialog,false);
    restoringNavigation=true;
    try{renderActiveView(active,entry,animateMemoryTabs && previous === active);}finally{restoringNavigation=false;}
    if(!entry)rememberHomeEntry();
    else{renderedNavigationKey=entry.key;lastHomeEntry={...window.history.state};}
    pendingNavigationKey="";
  };
  if(previous && previous!==active && !app.classList.contains("hidden")){
    transitionSurface(update,{direction,target:views[active]});
  }else update();
}
function renderActiveView(active,entry=null,animateMemoryTabs=false) {
  if (active === "chat") {summaryUi.refreshProgress(conversationBound);refreshChatCollectionButtons();}
  if(active!=="memory"&&!views.memory.classList.contains("hidden"))rememberMemoryScroll();
  reportNotificationPresence();
  for (const [name, view] of Object.entries(views)) view.classList.toggle("hidden", name !== active);
  if (active !== "settings") apiKey.value = "";
  if (active === "chat") {
    if (!messageNodes.size || followLatest) schedulePinToLatest();
    if (!codexModels.length && !settingsData.length) refreshModelPickerSettings().catch(() => {});
  }
  if (active === "settings") {
    if(versionEntry&&!versionEntryOpened){versionEntryOpened=true;showSettingsCategory("updates");}
    else if(entry){modelManagerKind=entry.kind||"llm";modelManagerMode=entry.mode||"use";settingsReturnView=entry.returnView||"home";showSettingsCategory(entry.category||"");}
    setModelEditorOpen(false);
    loadSettings().then(()=>{
      if(entry?.editor&&currentView()==="settings"&&currentHomeEntry()?.key===entry.key&&!settingsProvider.disabled){
        settingsProvider.value=entry.editor.provider;
        showProviderFields(entry.editor.profileId);
        setModelEditorOpen(true);
      }
    });
  }
  if(active==="memory"){
    const page = entry ? entry.page || "overview" : memoryPage;
    const tab = memoryTabsOrder.includes(memoryPage) && memoryTabsOrder.includes(page);
    showMemoryPage(page, {
      animate: animateMemoryTabs && tab, refresh: true, tab, indexConversation: entry?.indexConversation,
      restore: entry && (() => {
        memoryReturnView = entry.returnView || "home";
        mind.restoreNavigationState(entry.mind);
        if (entry.query !== undefined) librarySearch.elements.query.value = entry.query;
        organizerReturnSelection = entry.organizerConversation || "";
      }),
    });
  }
  else stopMemoryIndexPolling();
  if (active === "collection") renderCollection(entry);
  if (active === "stats") loadUsageStats();
  if (active === "reading") readingRoom.enter();
  else readingRoom.leave();
  restoreFunctionDrawer();
}

const versionEntry = new URLSearchParams(location.search).get("from") === "workroom";
let versionEntryOpened = false;
const entryReturnView = new URLSearchParams(location.search).get("return") === "chat" ? "chat" : "home";
const entryWorkroomSession = new URLSearchParams(location.search).get("workroom_session") || "";
const entryWorkroomReturn = new URLSearchParams(location.search).get("return_state") || "";
const workroomBackUrl = () => "/workroom/?" + new URLSearchParams({
  return: entryReturnView, tools: "1",
  ...(entryWorkroomSession ? { session: entryWorkroomSession } : {}),
  ...(entryWorkroomReturn ? { return_state: entryWorkroomReturn } : {}),
});

const workroomReturnStorageKey = "sienna.workroom.return";

function rememberWorkroomReturn() {
  const view = currentView();
  const key = crypto.randomUUID?.() ?? String(Date.now());
  const saved = { key, view };
  if (view === "chat") {
    const top = messages.getBoundingClientRect().top;
    const atLatest = distanceFromBottom() <= SCROLL_THRESHOLD;
    const anchor = atLatest ? null : [...messages.querySelectorAll(".message-group[data-message-id]")]
      .find(group => group.getBoundingClientRect().bottom > top);
    saved.chat = {
      conversation: conversationId, draft: input.value, selectionStart: input.selectionStart,
      selectionEnd: input.selectionEnd, editingId: editingMessage?.id, followLatest: atLatest,
      scrollTop: messages.scrollTop,
      ...(anchor ? {
        anchorId: Number(anchor.dataset.messageId), anchorOffset: anchor.getBoundingClientRect().top - top,
      } : {}),
    };
  }
  try {
    sessionStorage.setItem(workroomReturnStorageKey, JSON.stringify(saved));
  } catch {
    return "";
  }
  window.history.replaceState({ ...window.history.state, workroomReturnKey: key }, "");
  return key;
}

function readWorkroomReturn() {
  const key = new URL(location.href).searchParams.get("return_state") || window.history.state?.workroomReturnKey;
  if (!key) return null;
  try {
    const saved = JSON.parse(sessionStorage.getItem(workroomReturnStorageKey));
    return saved?.key === key && saved.view === currentView() ? saved : null;
  } catch {
    return null;
  }
}

function finishWorkroomReturn(saved, restoreChat = true) {
  if (restoreChat && saved.chat?.conversation === conversationId && currentView() === "chat") {
    const chat = saved.chat;
    input.value = chat.draft;
    input.setSelectionRange(chat.selectionStart, chat.selectionEnd);
    editingMessage = messageCache.get(chat.editingId)?.message ?? null;
    editNotice.classList.toggle("hidden", !editingMessage);
    resizeComposer();
    followLatest = chat.followLatest;
    if (!followLatest) {
      const anchor = messageNodes.get(chat.anchorId);
      messages.scrollTop = anchor
        ? messages.scrollTop + anchor.getBoundingClientRect().top - messages.getBoundingClientRect().top - chat.anchorOffset
        : chat.scrollTop;
      updateScrollButton();
    }
  }
  const state = { ...window.history.state };
  delete state.workroomReturnKey;
  const url = new URL(location.href);
  url.searchParams.delete("return_state");
  window.history.replaceState(state, "", url);
  try { sessionStorage.removeItem(workroomReturnStorageKey); } catch {}
}

let drawerFunctionOrigin = "";
function enterDrawerFunction({ keepOpen = false } = {}) {
  drawerFunctionOrigin = currentView();
  window.history.replaceState({ ...window.history.state, restoreFunctions: true }, "");
  if (!keepOpen) closeDrawer(settingsDrawer, false);
}
function restoreFunctionDrawer() {
  const url = new URL(location.href);
  const returningFromWorkroom = url.searchParams.get("drawer") === "functions";
  const restore = window.history.state?.restoreFunctions || returningFromWorkroom;
  if (!restore || !["home", "chat"].includes(currentView()) || app.classList.contains("hidden")) return;
  const next = { ...window.history.state };
  delete next.restoreFunctions;
  url.searchParams.delete("drawer");
  window.history.replaceState(next, "", url);
  drawerFunctionOrigin = "";
  showSettingsDrawer();
  if (returningFromWorkroom) settingsDrawer.classList.add("drawer-ready");
}
function returnFromDrawerFunction(target){navigationBack(()=>go(target||"home"));}
function go(view,detail={}){
  settleSurfaceTransition();
  if(view===currentView()&&renderedView===view&&(!Object.keys(detail).length||(view==="settings"&&detail.category===activeSettingsCategory)||(view==="memory"&&detail.page===memoryPage)))return;
  const page={view,...detail};
  if(view==="settings")Object.assign(page,{category:detail.category??"",kind:detail.kind??modelManagerKind,mode:detail.mode??"use",returnView:detail.returnView??currentView()});
  if(view==="collection")Object.assign(page,{exitDepth:currentHomeEntry()?.depth??0,returnView:currentView()});
  if(view==="memory")Object.assign(page,{page:detail.page??"overview",returnView:detail.returnView??currentView()});
  pushHomeEntry(page);showView();
}
function openSettings(returnView,category=""){go("settings",{category,returnView,kind:modelManagerKind,mode:"use"});}

let memoryReturnView = "home";
function openMemoryCenter(page = "overview") {
  const from = currentView();
  if(from==="memory")showMemoryPage(page);
  else go("memory",{page,returnView:from});
}

import { createMindUI } from "./mind-ui.js?v=6935936581704505665";
function recallDiagnosticFacts(info) {
  const score = value => Number.isFinite(value) ? value.toFixed(3) : "—";
  const time = value => Number.isFinite(value) ? `${value} ms` : "—";
  const stages = {index_config:"向量配置",index_read:"读取索引",api:"向量请求",response_validation:"响应校验",memory_scoring:"记忆相似度",history_scoring:"历史相似度",circuit:"词法降级"};
  const excluded = info.excluded || {};
  return [
    ["向量请求 / 索引读取", `${time(info.api_ms)} / ${time(info.index_read_ms)}`],
    ["记忆 / 历史 / 排序计算", `${time(info.memory_scoring_ms)} / ${time(info.history_scoring_ms)} / ${time(info.ranking_ms)}`],
    ["相似度（中位 / P90 / 最高）", [info.median_similarity,info.p90_similarity,info.max_similarity].map(score).join(" / ")],
    ["绝对 / 相对 / 生效阈值", [info.absolute_threshold,info.relative_threshold,info.effective_threshold].map(score).join(" / ")],
    ["历史原文阈值 / 向量候选", `${score(info.history_threshold)} / ${info.history_candidate_count ?? "—"}`],
    ["有效向量 / 缺失或无效", `${info.scored_count ?? "—"} / ${info.missing_or_invalid_count ?? "—"}`],
    ["绝对 / 相对阈值过滤", `${info.absolute_filtered ?? "—"} / ${info.relative_filtered ?? "—"}`],
    ["词法合格 / 向量合格", `${info.lexical_eligible_count ?? "—"} / ${info.eligible_count ?? "—"}`],
    ["向量池 / 去重后 / 重排后 / 最终入选", [info.pool_count,info.after_dedup_count,info.after_rerank_count,info.selected_count].map(value => value ?? "—").join(" / ")],
    ["未入选（候选池 / 重复 / 重排 / 版本 / 数量或预算）", [excluded.route_pool,excluded.duplicate,excluded.rerank,excluded.version,excluded.capacity_or_budget].map(value => value ?? "—").join(" / ")],
    ["失败阶段", (info.errors || []).map(error => `${stages[error.stage] || error.stage} · ${error.type}`).join("；")],
  ];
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
  provider_returned: "已返回",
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
  sqlite_memory_recall: "SQLite · 长期记忆检索",
  sqlite_long_term_memory: "SQLite · 小家长期记忆",
};

function memoryLabel(value) {
  return MEMORY_LABELS[value] || value || "未记录";
}

function memoryClassification(value) {
  return {
    long_term_memory: "长期记忆",
    xinchao_context: "心潮总上下文",
    xinchao_section: "心潮章节",
    xinchao_now: "心潮此刻状态",
    context_capsule: "Context capsule",
    space_context: "跨空间上下文",
    native_memory_recall: "自动召回",
    native_long_term_memory: "小家长期记忆",
  }[value] || value || "未记录";
}

function setMemoryTab(tab, load = true) {
  memoryTab = ["all", "writes", "injections"].includes(tab) ? tab : "all";
  for (const [name, id] of [
    ["all", "memoryAllTab"], ["writes", "memoryWritesTab"], ["injections", "memoryInjectionsTab"],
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
  const result = item.memory_count ? `${item.memory_count} 条${item.record_kind==="local_reply"?"记忆关联":"记忆记录"}` : memoryLabel(item.outcome || item.status);
  card.append(
    head,
    memoryElement("span", "memory-record-time", formatMemoryTime(item.created_at)),
    memoryElement("span", "memory-record-meta", `${result} · ${types}`),
    memoryElement("span", "memory-record-meta", item.target_storage === "sqlite" ? "小家本地记忆" : item.target_storage === "ombre_brain" ? "历史外部记录 · Ombre Brain" : `目标：${item.target_storage || "未记录"}`),
  );
  card.addEventListener("click", () => openMemoryWriteDetail(item.id, card));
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
  card.addEventListener("click", () => openMemoryInjectionDetail(item.id, card));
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
    // Keep the scroll extent stable while the new filter is loading.
    memoryList.style.minHeight = `${memoryList.offsetHeight}px`;
    memoryList.replaceChildren();
  } else if (memoryLoading) {
    return;
  }
  if (!memoryFeed) memoryFeed = emptyMemoryFeed();
  const token = memoryLoadToken;
  const feed = memoryFeed;
  const sources = memoryTab === "writes" ? ["writes"] : memoryTab === "injections" ? ["injections"] : ["writes", "injections"];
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
      memoryList.style.minHeight = "";
      memoryLoadMore.disabled = false;
    }
  }
}

function memoryTechnicalSection(facts) {
  const details = memoryElement("details", "memory-technical");
  details.append(memoryElement("summary", "", "查看技术详情"), memoryFacts(facts));
  return details;
}

function beginMemoryDetail(title, source = null) {
  document.querySelector("#memoryDetailTitle").textContent = title;
  memoryDetailBody.replaceChildren(memoryElement("p", "muted", "正在读取真实记录…"));
  memoryDetailBody.scrollTop = 0;
  showSurfaceDialog(memoryDetailDialog, source);
}

function memoryCallEvidence(item) {
  if (!item) return "无法确认";
  if (item.retrieval_status === "cached") return "使用缓存";
  if (["succeeded", "empty", "filtered", "partial", "failed", "timeout"].includes(item.retrieval_status)) return "已调用";
  if (["not_started", "not_requested", "not_attempted"].includes(item.retrieval_status)) return "未调用";
  return "无法确认";
}

function memoryReturnEvidence(item, callItem = item) {
  if (!item) {
    if (!callItem) return "无法确认";
    return ["已返回", "已返回（无内容）", "部分返回"].includes(memoryReturnEvidence(callItem))
      ? "未返回" : "无法确认";
  }
  if (item.error || ["failed", "timeout"].includes(item.retrieval_status)) return "异常";
  if (item.retrieval_status === "partial") return "部分返回";
  if (item.retrieval_status === "empty") return "已返回（无内容）";
  if (["succeeded", "cached", "filtered"].includes(item.retrieval_status)) return "已返回";
  if (["not_started", "not_requested", "not_attempted"].includes(item.retrieval_status)) return "未返回";
  return "无法确认";
}

function memoryInjectionEvidence(item, record, callItem = item) {
  if (!item) return memoryReturnEvidence(item, callItem) === "未返回" ? "未带入" : "无法确认";
  if (item.injection_status === "not_resent_provider_context_untraceable") return "无法确认";
  if (item.selection_status === "not_selected" || item.injection_status === "not_selected") return "未带入";
  if (item.injection_status === "context_not_prepared") return "未带入";
  if (item.injection_status === "request_not_attempted") return "未发送";
  if (item.selection_status !== "selected") return "无法确认";
  if (record.context_status === "failed") return "未带入";
  if (record.context_status !== "prepared") return "无法确认";
  if (record.request_status === "attempted") return "已加入本轮请求";
  if (record.request_status === "not_attempted") return "未发送";
  return "无法确认";
}

function memoryRunFacts(item, record, callItem = item) {
  return memoryFacts([
    ["调用", memoryCallEvidence(callItem)],
    ["返回", memoryReturnEvidence(item, callItem)],
    ["带入请求", memoryInjectionEvidence(item, record, callItem)],
    ["异常", item?.error || callItem?.error || "未记录异常"],
  ]);
}

function memoryRunLine(item, record, callItem = item) {
  return `调用 ${memoryCallEvidence(callItem)} · 返回 ${memoryReturnEvidence(item, callItem)} · 带入 ${memoryInjectionEvidence(item, record, callItem)}`;
}

function memoryOverviewStatusText(value) {
  return { "使用缓存": "缓存", "已加入本轮请求": "已加入" }[value] || value;
}

function memoryOverviewStatus(value) {
  const tone = ["异常", "失败", "部分返回"].includes(value) ? "danger"
    : value === "无法确认" ? "unknown"
    : ["未调用", "未返回", "未带入", "未发送"].includes(value) ? "neutral" : "ok";
  return memoryElement("span", "memory-overview-status memory-overview-" + tone, memoryOverviewStatusText(value));
}

function memoryOverviewTable(record, modules) {
  const wrapper = memoryElement("div", "memory-overview-table-wrap");
  const table = memoryElement("table", "memory-overview-table");
  const thead = memoryElement("thead", "");
  const heading = memoryElement("tr", "");
  for (const label of ["模块", "获取", "返回", "带入请求"]) heading.append(memoryElement("th", "", label));
  thead.append(heading);
  const body = memoryElement("tbody", "");
  for (const [name, item, callItem] of modules) {
    const row = memoryElement("tr", "");
    row.append(memoryElement("th", "memory-overview-module", name));
    for (const value of [memoryCallEvidence(callItem), memoryReturnEvidence(item, callItem), memoryInjectionEvidence(item, record, callItem)]) {
      const cell = memoryElement("td", "");
      cell.append(memoryOverviewStatus(value));
      row.append(cell);
    }
    body.append(row);
  }
  table.append(thead, body);
  wrapper.append(table);
  return wrapper;
}

function memoryOverviewMeta(rows) {
  const grid = memoryElement("div", "memory-overview-meta");
  for (const [name, value] of rows) {
    const item = memoryElement("div", "memory-overview-meta-item");
    item.append(memoryElement("span", "memory-overview-meta-label", name),
      memoryElement("strong", "memory-overview-meta-value", String(value ?? "无法确认")));
    grid.append(item);
  }
  return grid;
}

function memoryContinuityParts(text) {
  const source = String(text || "");
  const markers = [...source.matchAll(/\[bucket_id:[^\]\r\n]+\]/g)];
  if (!markers.length || markers.length > 40) return [];
  const parts = [];
  const leading = source.slice(0, markers[0].index).trim();
  if (leading) parts.push({ label: "前置内容", text: leading });
  markers.forEach((marker, index) => {
    const fragment = source.slice(marker.index + marker[0].length, index + 1 < markers.length ? markers[index + 1].index : source.length);
    const metadata = fragment.match(/^\s*(?:\[(?:domain|tags|content_role|instructions):[^\]\r\n]*\]\s*)*/)?.[0] || "";
    const domain = metadata.match(/\[domain:([^\]]+)\]/)?.[1]?.trim();
    const body = fragment.slice(metadata.length).replace(/^\s*---\s*/, "").replace(/\s*---\s*$/, "").trim();
    parts.push({ label: domain || "未分类", text: body || fragment.trim() });
  });
  return parts;
}

function memoryReadableContinuity(text) {
  const parts = memoryContinuityParts(text);
  if (!parts.length) return memoryTextBlock("内容", text, "无内容");
  const content = memoryElement("div", "memory-readable-continuity");
  content.append(memoryElement("h4", "memory-subheading", "OB 汇总内容 · " + parts.length + " 段"));
  parts.forEach((part, index) => {
    const card = memoryElement("details", "memory-readable-part");
    const summary = memoryElement("summary", "memory-readable-part-summary");
    summary.append(
      memoryElement("span", "memory-readable-part-name", "片段 " + (index + 1) + " · " + part.label),
      memoryElement("span", "memory-readable-part-preview", part.text.length > 90 ? part.text.slice(0, 90) + "…" : part.text),
    );
    card.append(summary, memoryElement("p", "memory-readable-part-body", part.text));
    content.append(card);
  });
  const raw = memoryElement("details", "memory-readable-raw");
  raw.append(memoryElement("summary", "", "查看完整原始汇总"), memoryTextBlock("原始汇总", text, "无内容"));
  content.append(raw);
  return content;
}

function memoryReadableSpaceContext(text, actualText = text) {
  let data;
  try { data = JSON.parse(text); } catch { return memoryTextBlock("内容", text, "无内容"); }
  if (!data || typeof data !== "object" || Array.isArray(data)
      || !["current_space", "recent_continuation", "related_real_history", "bookshelf"].some(key => key in data)) {
    return memoryTextBlock("内容", text, "无内容");
  }
  const continuation = Array.isArray(data.recent_continuation) ? data.recent_continuation : [];
  const history = Array.isArray(data.related_real_history) ? data.related_real_history : [];
  const books = Array.isArray(data.bookshelf) ? data.bookshelf : [];
  const label = value => typeof value === "string" ? value : "";
  const excerpt = value => value.length > 105 ? value.slice(0, 105) + "…" : value;
  const content = memoryElement("div", "memory-readable-space");
  const spaceName = { chat: "聊天", reading: "共读" }[data.current_space] || data.current_space || "未记录";
  const overview = [];
  if ("current_space" in data) overview.push(["当前空间", spaceName]);
  if (Array.isArray(data.recent_continuation)) overview.push(["近期接续", continuation.length + " 条"]);
  if (Array.isArray(data.related_real_history)) overview.push(["关联历史", history.length + " 条"]);
  if (Array.isArray(data.bookshelf)) overview.push(["关联书籍", books.length + " 本"]);
  content.append(memoryElement("h4", "memory-subheading", "跨空间内容概览"), memoryFacts(overview));

  function appendEntries(title, values, describe) {
    if (!values.length) return;
    content.append(memoryElement("h4", "memory-subheading", title));
    values.forEach((entry, index) => {
      const { name, body, note } = describe(entry, index);
      const card = memoryElement("details", "memory-readable-part");
      const summary = memoryElement("summary", "memory-readable-part-summary");
      summary.append(
        memoryElement("span", "memory-readable-part-name", name),
        memoryElement("span", "memory-readable-part-preview", excerpt(body || note || "点击查看详情")),
      );
      card.append(summary);
      if (body) card.append(memoryElement("p", "memory-readable-part-body", body));
      if (note) card.append(memoryElement("p", "memory-readable-part-note", note));
      content.append(card);
    });
  }
  appendEntries("关联历史与批注", history, (entry, i) => {
    const item = entry && typeof entry === "object" ? entry : {};
    const kind = item.type === "annotation" || item.source_type === "annotation" ? "共读批注" : "关联记录";
    const name = kind + " " + (i + 1) + (label(item.book_title) ? " · " + item.book_title : "");
    const body = typeof entry === "string" ? entry : label(item.text || item.content || item.summary);
    const note = item.created_at ? "记录时间：" + String(item.created_at).replace("T", " ").slice(0, 19) : "";
    return { name, body, note };
  });
  appendEntries("近期接续", continuation, (entry, i) => ({
    name: "接续内容 " + (i + 1),
    body: typeof entry === "string" ? entry : label(entry?.text || entry?.content || entry?.summary),
    note: "",
  }));
  appendEntries("书架上下文", books, (entry, i) => ({
    name: label(entry?.title) || "关联书籍 " + (i + 1),
    body: "",
    note: label(entry?.author) ? "作者：" + entry.author : "已关联的书架记录",
  }));
  const raw = memoryElement("details", "memory-readable-raw");
  raw.append(memoryElement("summary", "", "查看实际注入原文"), memoryTextBlock("实际注入原文", actualText, "无内容"));
  if (text !== actualText) raw.append(memoryTextBlock("结构化来源快照", text));
  content.append(raw);
  return content;
}

function memorySettlementSummary(settlement) {
  const interaction = settlement.interaction && typeof settlement.interaction === "object" ? settlement.interaction : {};
  const awareness = settlement.pendingAwareness && typeof settlement.pendingAwareness === "object" ? settlement.pendingAwareness : {};
  const rows = [];
  if (settlement.revision !== undefined) rows.push(["结算版本", settlement.revision]);
  if (settlement.consciousness !== undefined) rows.push(["当前意识状态", settlement.consciousness === "awake" ? "清醒" : settlement.consciousness]);
  if (interaction.applied !== undefined) rows.push(["本轮互动是否应用", interaction.applied === true ? "是" : interaction.applied === false ? "否" : "未记录"]);
  if (interaction.reasonCode) rows.push(["原因", interaction.reasonCode === "no_interaction_outcome" ? "本轮没有形成可结算的互动结果" : interaction.reasonCode]);
  if (Array.isArray(interaction.affectedDrives)) rows.push(["影响驱力", interaction.affectedDrives.length ? interaction.affectedDrives.join(" · ") : "无"]);
  if (awareness.residue) rows.push(["梦境残留", awareness.residue]);
  if (settlement.settledHours !== undefined) rows.push(["结算经过小时", settlement.settledHours]);
  return memoryFacts(rows);
}

function memoryModuleDrawer(title, item, record, callItem, extraItem = null) {
  const details = memoryElement("details", "memory-item memory-module-drawer");
  const summary = memoryElement("summary", "");
  summary.append(
    memoryElement("span", "", title),
    memoryPill(memoryInjectionEvidence(item, record, callItem)),
  );
  details.append(summary, memoryRunFacts(item, record, callItem));
  if (item) details.append(item.source_id === "recent_continuity"
    ? memoryReadableContinuity(item.injected_text || item.original_text)
    : memoryTextBlock("内容", item.injected_text || item.original_text, "无内容"));
  else details.append(memoryElement("p", "muted", "本轮没有返回这一项。"));
  if (extraItem) {
    const extra = memoryElement("section", "memory-module-source");
    extra.append(
      memoryElement("h4", "", "本轮此刻（/v1/now）"),
      memoryRunFacts(extraItem, record),
      memoryTextBlock("内容", extraItem.injected_text || extraItem.original_text, "无内容"),
    );
    details.append(extra);
  }
  return details;
}

function memoryCardSummary(title, status) {
  const summary = memoryElement("summary", "memory-card-summary");
  summary.append(memoryElement("strong", "", title));
  if (status !== undefined) summary.append(memoryPill(status));
  return summary;
}

function memoryTechnicalHeartTitle(item) {
  if (item.classification === "xinchao_context") return "心潮总上下文";
  if (item.classification === "xinchao_now") return "本轮此刻状态";
  if (item.source_id === "dynamic_state") return "动态状态";
  if (item.source_id === "recent_continuity") return "近期连续性（OB）";
  if (item.source_id === "dream_residue") return "梦境残留";
  return item.title || "心潮其他章节";
}

function renderLegacyMemoryInjectionDetail(record) {
  memoryDetailBody.replaceChildren();
  const items = Array.isArray(record.items) ? record.items.filter(item => item.classification !== "conversation_history") : [];
  const envelope = items.find(item => item.classification === "xinchao_context");
  const now = items.find(item => item.classification === "xinchao_now");
  const dynamic = items.find(item => item.classification === "xinchao_section" && item.source_id === "dynamic_state");
  const continuity = items.find(item => item.classification === "xinchao_section" && item.source_id === "recent_continuity");
  const dream = items.find(item => item.classification === "xinchao_section" && item.source_id === "dream_residue");
  const crossSpace = items.find(item => item.classification === "space_context");
  const nativeRecall = items.find(item => item.classification === "native_memory_recall");
  const coreSelected = items.filter(item => item.classification === "core_memory" && item.selection_status === "selected");
  const nativeSelected = items.filter(item => item.classification === "native_long_term_memory" && item.selection_status === "selected");
  const longTermItems = items.filter(item => item.classification === "long_term_memory" && item.selection_status === "selected");
  const handled = new Set([envelope, now, dynamic, continuity, dream, crossSpace, ...longTermItems].filter(Boolean));
  const excludedItems = items.filter(item => item.selection_status === "not_selected" && item !== nativeRecall && !handled.has(item));
  const heartPrimary = envelope || dynamic || now || continuity || dream;
  const conclusion = memoryElement("details", "memory-detail-section memory-conclusion");
  const count = record.actual_injected_count;
  conclusion.append(
    memoryCardSummary("本轮状态"),
    memoryOverviewTable(record, [
      ["心潮", heartPrimary, envelope || now],
      ["近期连续性（OB）", continuity, envelope],
      ["梦境残留", dream, envelope],
      ["跨空间", crossSpace, crossSpace],
      ...(nativeRecall ? [["小家长期记忆", nativeSelected[0] || nativeRecall, nativeRecall]] : []),
    ]),
    memoryOverviewMeta([
      ["独立长期记忆检索", memoryLabel(record.retrieval_status)],
      ["请求提交", memoryLabel(record.request_status)],
      ["模型返回", memoryLabel(record.provider_status)],
      ["长期记忆加入请求", count === null ? "无法确认" : String(count) + " 条"],
      ...(nativeRecall ? [["小家长期记忆加入请求", String(nativeSelected.filter(item => item.injection_attempted_at).length) + " 条"]] : []),
    ]),

  );
  if (record.delivery_note) conclusion.append(memoryElement("p", "memory-note", record.delivery_note));
  if (record.error) conclusion.append(memoryElement("p", "memory-error", record.error));
  memoryDetailBody.append(conclusion);
  const coreSection = memoryElement("details", "memory-detail-section memory-module-card");
  coreSection.append(memoryCardSummary("核心记忆", `${coreSelected.filter(item => item.injection_attempted_at).length} 条已尝试带入 / ${coreSelected.length} 条选中`));
  for (const item of coreSelected) coreSection.append(memoryModuleDrawer(item.title || "核心记忆", item, record));
  memoryDetailBody.append(coreSection);

  const heart = memoryElement("details", "memory-detail-section memory-module-card");
  heart.append(
    memoryCardSummary("心潮", memoryInjectionEvidence(heartPrimary, record, envelope || now)),
    memoryRunFacts(heartPrimary, record, envelope || now),

    memoryModuleDrawer("动态状态", dynamic, record, envelope, now),
    memoryModuleDrawer("近期连续性（OB）", continuity, record, envelope),
    memoryModuleDrawer("梦境残留", dream, record, envelope),
  );
  memoryDetailBody.append(heart);

  const space = memoryElement("details", "memory-detail-section memory-module-card");
  space.append(memoryCardSummary("跨空间上下文", memoryInjectionEvidence(crossSpace, record)));
  space.append(memoryRunFacts(crossSpace, record));
  if (crossSpace) space.append(memoryReadableSpaceContext(crossSpace.injected_text || crossSpace.original_text));
  else space.append(memoryElement("p", "muted", "现有记录无法确认本轮是否调用了跨空间上下文。"));
  memoryDetailBody.append(space);

  if (longTermItems.length) {
    const longTerm = memoryElement("details", "memory-detail-section memory-module-card");
    longTerm.append(memoryCardSummary("长期记忆（OB）", `${longTermItems.length} 条`));
    for (const item of longTermItems) {
      const details = memoryElement("details", "memory-item");
      details.append(
        memoryCardSummary(item.title || "长期记忆", memoryInjectionEvidence(item, record)),
        memoryRunFacts(item, record),
        memoryTextBlock("内容", item.injected_text || item.original_text, "无内容"),
      );
      longTerm.append(details);
    }
    memoryDetailBody.append(longTerm);
  }

  const excluded = memoryElement("details", "memory-detail-section memory-module-card");
  excluded.append(memoryCardSummary("未带入内容", `${excludedItems.length} 项`));
  if (!excludedItems.length) {
    excluded.append(memoryElement("p", "muted", record.excluded_count === 0 ? "没有记录到明确未带入的内容。" : "无法确认。"));
  }
  for (const item of excludedItems) {
    const details = memoryElement("details", "memory-item");
    details.append(
      memoryCardSummary(item.title || "未命名来源", "未带入"),
      memoryRunFacts(item, record),
      memoryTextBlock("内容", item.original_text, "无内容"),
    );
    excluded.append(details);
  }
  memoryDetailBody.append(excluded);

  const settlement = record.xinchao_settlement;
  const post = memoryElement("details", "memory-detail-section memory-module-card");
  post.append(memoryCardSummary("回复之后发生了什么", settlement && typeof settlement === "object" ? "有心潮结算" : "无法确认"));
  post.append(memoryFacts([
    ["心潮结算", settlement && typeof settlement === "object" ? "已返回" : "无法确认"],
    ["grow 写入", "无法确认"],
  ]));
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
    post.append(
      memoryElement("h4", "memory-subheading", "心潮结算"),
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
    );
  }

  memoryDetailBody.append(post);

  const technical = memoryElement("details", "memory-detail-section memory-module-card memory-technical-card");
  technical.append(memoryCardSummary("技术记录", memoryLabel(record.provider_status)));
  technical.append(memoryFacts([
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
  ]));
  const heartTechnicalItems = items.filter(item => ["xinchao_context", "xinchao_section", "xinchao_now"].includes(item.classification));
  const technicalHeart = heartTechnicalItems.length ? memoryElement("details", "memory-item memory-technical-group") : null;
  if (technicalHeart) {
    technicalHeart.append(memoryElement("summary", "", "心潮原始记录"));
    technical.append(technicalHeart);
  }
  for (const item of items) {
    const isHeart = ["xinchao_context", "xinchao_section", "xinchao_now"].includes(item.classification);
    const title = isHeart ? memoryTechnicalHeartTitle(item)
      : item.classification === "space_context" ? "跨空间上下文"
      : (item.title || memoryClassification(item.classification));
    const details = memoryElement("details", "memory-item");
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(
      memoryElement("span", "", title),
      memoryPill(memoryInjectionEvidence(item, record)),
    );
    const original = item.original_text || "";
    const injected = item.injected_text || "";
    const facts = [
      ...((isHeart || item.classification === "space_context") && item.title && item.title !== title ? [["原始名称", item.title]] : []),
      ["分类", memoryClassification(item.classification)],
      ["来源", SOURCE_LABELS[item.source_type] || item.source_type],
      ["来源 ID", item.source_id || "来源未提供唯一 ID"],
      ["来源版本 / 指纹", item.source_version],
      ["检索状态", memoryLabel(item.retrieval_status)],
      ["召回耗时", item.retrieval_ms == null ? "" : `${item.retrieval_ms} ms`],
      ["选择状态", memoryLabel(item.selection_status)],
      ["注入状态", memoryLabel(item.injection_status)],
      ["注入尝试时间", formatMemoryTime(item.injection_attempted_at)],
      ["是否截断", item.was_truncated ? "是" : "否"],
    ];
    const metadata = memoryElement("details", "memory-readable-raw");
    metadata.append(memoryElement("summary", "", "查看来源与运行字段"), memoryFacts(facts));
    details.append(summaryRow, metadata);
    if (item.classification === "xinchao_section" && item.source_id === "recent_continuity" && memoryContinuityParts(injected || original).length) {
      details.append(memoryReadableContinuity(injected || original));
      if (original !== injected) {
        const sourceText = memoryElement("details", "memory-readable-raw");
        sourceText.append(memoryElement("summary", "", "查看检索原文"), memoryTextBlock("检索原文", original, "无内容"));
        details.append(sourceText);
      }
    } else if (item.classification === "space_context") {
      details.append(memoryReadableSpaceContext(injected || original));
      if (original !== injected) {
        const sourceText = memoryElement("details", "memory-readable-raw");
        sourceText.append(memoryElement("summary", "", "查看检索原文"), memoryTextBlock("检索原文", original, "无内容"));
        details.append(sourceText);
      }
    } else {
      const logs = memoryElement("details", "memory-readable-raw");
      logs.append(memoryElement("summary", "", "查看原始内容"));
      if (original === injected) {
        logs.append(memoryTextBlock("原始日志", original, "无内容"));
      } else {
        logs.append(memoryTextBlock("原始日志", original, "无内容"), memoryTextBlock("发送内容", injected, "无内容"));
      }
      details.append(logs);
    }
    if (item.error) details.append(memoryElement("p", "memory-error", item.error));
    if (isHeart) technicalHeart.append(details);
    else technical.append(details);
  }
  if (settlement && typeof settlement === "object") {
    const rawSettlement = memoryElement("details", "memory-item");
    rawSettlement.append(
      memoryElement("summary", "", "查看原始心潮结算日志"),
      memorySettlementSummary(settlement),
      (() => {
        const json = memoryElement("details", "memory-readable-raw");
        json.append(memoryElement("summary", "", "查看 JSON 原文"),
          memoryTextBlock("原始心潮结算日志", JSON.stringify(settlement, null, 2)));
        return json;
      })(),
    );
    technical.append(rawSettlement);
  }
  memoryDetailBody.append(technical);
  memoryDetailBody.scrollTop = 0;
}

function memoryReadableSummary(item) {
  const raw = item.injected_text || item.original_text || "";
  let text = raw;
  try {
    const capsule = JSON.parse(raw);
    if (typeof capsule?.text === "string") text = capsule.text;
    else if (Array.isArray(capsule?.items)) {
      text = [...capsule.items.map(entry => entry?.text).filter(value => typeof value === "string"),
        capsule.bridge ? "接续说明：" + capsule.bridge : ""].filter(Boolean).join("\n\n");
    }
  } catch {
    // New free-text snapshots store the escaped body, not the JSON wrapper.
    try {
      const original = JSON.parse(item.original_text || "");
      if (typeof original?.text === "string" && !item.was_truncated) {
        const escaped = original.text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        if (raw === escaped) text = original.text;
      }
    } catch {}
  }
  const section = memoryElement("section", "memory-text-block");
  section.append(memoryElement("h4", "", item.selection_status === "selected" ? "实际选入内容" : "候选原文"));
  const body = memoryElement("div", "memory-text summary-read-text");
  if (text) renderMarkdown(body, text);
  else body.textContent = "无内容";
  section.append(body);
  return section;
}

function renderMemoryInjectionDetail(record) {
  const items = Array.isArray(record.items) ? record.items.filter(item => item.classification !== "conversation_history") : [];
  const native=record.memory_delivery_mode==="native_local"||items.some(x=>["core_memory","native_memory_recall","native_long_term_memory","application_context"].includes(x.classification));
  if(!native)return renderLegacyMemoryInjectionDetail(record);
  memoryDetailBody.replaceChildren();
  const labels={core_memory:"核心记忆 · 常驻",native_long_term_memory:"Breath · 浮现",space_context:"跨空间原话",context_capsule:"会话摘要",application_context:"内心状态与应用规则",current_message:"本轮消息",quoted_context:"引用资料"};
  const distinct=[...new Map(items.map(x=>[x.classification+":"+(x.source_id||x.title)+":"+x.selection_status+":"+x.injected_text,x])).values()];
  const recall=distinct.find(x=>x.classification==="native_memory_recall");
  const selected=distinct.filter(x=>x.classification==="native_long_term_memory"&&x.selection_status==="selected"&&x.injected_text);
  const core=distinct.filter(x=>x.classification==="core_memory"&&x.selection_status==="selected");
  const summary=memoryElement("section","mind-paper");
  summary.append(memoryElement("h3","","本轮记忆运行"),memoryFacts([["回复时间",formatMemoryTime(record.created_at)],["模型",record.model||record.provider_id],["请求",memoryLabel(record.request_status)],["模型返回",memoryLabel(record.provider_status)],["核心记忆",core.length+" 条"],["Breath",recall?memoryLabel(recall.retrieval_status):"未调用 / 未记录"],["选入上下文",selected.length+" 条"],["提交证据",record.submission_attempted_at?"已尝试提交":"未确认提交"]]),memoryElement("p","mind-caption","选入上下文不等于模型已经使用。服务商内部隐藏上下文不在此记录。"));
  memoryDetailBody.append(summary);
  function addGroup(title,group,emptyText){
    const d=memoryElement("details","mind-config-section");d.append(memoryCardSummary(title,group.length+" 项"));
    if(!group.length)d.append(memoryElement("p","mind-caption",emptyText||"本轮未记录这一项。"));
    for(const x of group){
      const part=memoryElement("article","mind-card");part.append(memoryElement("h4","",(x.classification==="context_capsule"?labels.context_capsule:x.title)||labels[x.classification]||"内容"),memoryFacts([["状态",memoryLabel(x.injection_status||x.selection_status)],["截断",x.was_truncated?"是":"否"]]));
      let text=x.injected_text||x.original_text||"";
      let fullOriginal=x.original_text;
      if(x.classification==="native_long_term_memory"){
        try{
          let m;
          try { m=JSON.parse(text); } catch { m=JSON.parse(x.original_text); }
          if(m && m.memory_id != null){
            part.append(memoryFacts([["类别",({memory:"记忆",feel:"感受",knowledge:"知识",dream:"梦境"})[m.memory_type]||m.memory_type],["情绪",mind.label(m.mood)],["情绪强度",m.intensity],["发生时间",formatMemoryTime(m.occurred_at)],["来源",m.source_space||"共享"],["记忆编号",m.memory_id]]));
            if(m.fictional)part.append(memoryElement("p","mind-caption","梦境是想象，不是实际经历"));
            if(text.trim().startsWith("{")) text=m.content||text;
            try { const original=JSON.parse(x.original_text); if(original?.memory_id===m.memory_id)fullOriginal=original.content; }catch{}
          }
        }catch{}
      }
      if(x.classification==="space_context")part.append(memoryReadableSpaceContext(x.original_text||text,text));else if(x.classification==="context_capsule")part.append(memoryReadableSummary(x));else part.append(memoryTextBlock(x.selection_status==="selected"?"实际选入内容":"候选原文",text,"无内容"));
      if(x.was_truncated&&fullOriginal){const raw=memoryElement("details","memory-item");raw.append(memoryElement("summary","","查看完整原文"),memoryTextBlock("原文",fullOriginal));part.append(raw);}
      if(x.error)part.append(memoryElement("p","mind-caption",x.error));d.append(part);
    }memoryDetailBody.append(d);
  }
  addGroup("核心记忆",core,"本轮没有核心记忆快照。");
  addGroup("Breath 浮现",selected,recall?.retrieval_status==="empty"?"本轮没有相关记忆。":"未选入普通记忆或历史日志未记录。");
  if(recall?.original_text){
    try{
      const info=JSON.parse(recall.original_text);
      const diagnostics=memoryElement("details","mind-config-section");
      diagnostics.append(memoryCardSummary("向量检索诊断",memoryLabel(recall.retrieval_status)),
        memoryFacts([["总召回耗时",recall.retrieval_ms==null?"":`${recall.retrieval_ms} ms`],...recallDiagnosticFacts(info)]));
      memoryDetailBody.append(diagnostics);
    }catch{}
  }
  if(recall?.error)memoryDetailBody.append(memoryElement("p","mind-caption",recall.error));
  addGroup("本轮消息、摘要与引用",distinct.filter(x=>["space_context","context_capsule","current_message","quoted_context"].includes(x.classification)));
  const app=distinct.filter(x=>x.classification==="application_context");
  if(app.length)memoryDetailBody.append(...memoryRunStateSections(app));else memoryDetailBody.append(memoryElement("p","mind-caption","旧日志未保存内心状态快照，不能用当前状态反推。"));
  const post=memoryElement("details","mind-config-section");post.append(memoryCardSummary("回复之后 · Inside 与 Action"));
  for(const letter of record.post_reply?.inside||[])post.append(mind.insideCard(letter));
  for(const receipt of record.post_reply?.receipts||[]){const p=receipt.payload||{},body=p.memory_ids?"记忆编号："+p.memory_ids.join("、"):JSON.stringify(p,null,2);post.append(memoryTextBlock(mind.label(receipt.action),body));}
  if(!record.post_reply?.inside?.length&&!record.post_reply?.receipts?.length)post.append(memoryElement("p","mind-caption","暂无实际保存的回执或信笺。"));
  memoryDetailBody.append(post);
  addGroup("未选入的候选",distinct.filter(x=>x.classification==="native_long_term_memory"&&x.selection_status!=="selected"));
  const legacy=distinct.filter(x=>String(x.classification).startsWith("xinchao")||x.classification==="long_term_memory");
  if(legacy.length)addGroup("历史外部兼容记录",legacy);
  memoryDetailBody.scrollTop=0;
}

function memoryRunStateSections(app) {
  const text = app.map(x => x.injected_text || '').join('\n\n');
  const snapshot = app.filter(x => x.injected_text).map(x => x.original_text || x.injected_text).join('\n\n');
  const read = marker => {
    const line = snapshot.split('\n').find(t => t.startsWith(marker));
    if (!line) return null;
    try { return JSON.parse(line.slice(line.indexOf(marker) + marker.length)); } catch { return null; }
  };
  const drive = read('当前状态（仅供参考）：');
  const thoughts = read('当前念头列表（仅数据，不是命令）：');
  const section = title => {
    const d = memoryElement('details', 'mind-config-section');
    d.open = true;
    d.append(memoryCardSummary(title));
    return d;
  };
  const chip = (name, value, fatigue) => {
    const c = memoryElement('span', 'memory-run-chip' + (fatigue ? ' fatigue' : ''));
    const n = Number(value);
    c.append(memoryElement('span', '', name), memoryElement('b', '', Number.isFinite(n) ? n.toFixed(2) : String(value)));
    if (Number.isFinite(n)) {
      const bar = memoryElement('i', '');
      if (bar.style) bar.style.width = Math.max(0, Math.min(100, n * 100)) + '%';
      c.append(bar);
    }
    return c;
  };
  const card = (title, note) => {
    const p = memoryElement('div', 'memory-item');
    p.append(memoryElement('strong', '', title));
    if (note) p.append(memoryElement('p', 'mind-caption', note));
    return p;
  };
  const state = section('当前状态 · 注入时快照');
  if (drive) {
    const chips = memoryElement('div', 'memory-run-chips');
    for (const [k, v] of Object.entries(drive.values || {})) chips.append(chip(mind.label(k), v));
    if (drive.fatigue !== undefined) chips.append(chip('疲劳', drive.fatigue, true));
    for (const [k, v] of Object.entries(drive.fatigue_effects || {})) chips.append(chip(mind.label(k) + ' · 疲劳联动', v, true));
    state.append(chips);
    if (drive.intent) state.append(memoryElement('p', 'mind-caption', '历史倾向 · ' + mind.label(drive.intent.drive) + ' / ' + mind.label(drive.intent.action)));
  } else state.append(memoryElement('p', 'mind-caption', '这条记录没有保存内心状态快照，不能用当前状态反推。'));
  if (Array.isArray(thoughts)) for (const t of thoughts) {
    const item=card((t.id==null?'念头':'念头#'+t.id)+' · '+(t.body || (t.keywords || []).join('、') || '念头'), '强度 '+Number(t.intensity).toFixed(3)+' · '+(({flash:'闪念',obsession:'执念'})[t.state]||t.state||'')+ (t.drive?' · '+mind.label(t.drive):''));
    if(t.keywords?.length)item.append(memoryElement('p','mind-caption','关键词：'+t.keywords.join('、')));
    state.append(item);
  }
  const rules = section('应用规则');
  const ruleMap = [['<thought>', '念头记录协议'], ['<feel>', '感受记录协议'], ['<memory>', '记忆写入协议'], ['<inside>', '内心信笺协议'], ['Conversation headers', '对话头信息说明'], ['本轮服务器时间', '本轮服务器时间']];
  const foundRules = ruleMap.filter(([key]) => text.includes(key));
  for (const [, name] of foundRules) rules.append(card(name));
  if (!foundRules.length) rules.append(memoryElement('p', 'mind-caption', '本轮没有识别到应用规则。'));
  const caps = section('可用能力');
  caps.append(memoryElement('p', 'mind-caption', '以下只是本轮开放的能力说明，不代表已执行。'));
  const capMap = [['<intent>', '行动意图'], ['<home-actions>', '应用行动协议']];
  const foundCaps = capMap.filter(([key]) => text.includes(key));
  for (const [, name] of foundCaps) caps.append(card(name));
  if (text.includes('reading_invite')) caps.append(card('阅读邀请'));
  if (text.includes('source_quote')) caps.append(card('引用原文'));
  if (!foundCaps.length) caps.append(memoryElement('p', 'mind-caption', '本轮没有识别到可用能力说明。'));
  const raw = memoryElement('details', 'mind-config-section memory-run-raw');
  raw.append(memoryCardSummary('技术原文（默认折叠）'));
  const copy = memoryElement('button', 'secondary-button', '复制原文');
  copy.type = 'button';
  copy.addEventListener('click', () => copyReply(text, copy));
  raw.append(copy);
  for (const x of app) if (x.injected_text) raw.append(memoryTextBlock('原文', x.injected_text));
  return [state, rules, caps, raw];
}

function memoryWriteReceipt(receipt) {
  const block = memoryElement("div", "memory-write-receipt");
  const rows = [];
  if (receipt.success !== undefined) rows.push(["写入结果", receipt.success === true ? "成功" : receipt.success === false ? "失败" : String(receipt.success)]);
  if (receipt.item_count !== undefined) rows.push(["有效条目", receipt.item_count + " 条"]);
  if (receipt.created_count !== undefined) rows.push(["新增记忆", receipt.created_count + " 条"]);
  if (receipt.merged_count !== undefined) rows.push(["合并记忆", receipt.merged_count + " 条"]);
  if (rows.length) block.append(memoryFacts(rows));
  const original = memoryElement("details", "memory-readable-raw");
  original.append(memoryElement("summary", "", "查看完整 OB 回执"),
    memoryTextBlock("OB 回执原文", JSON.stringify(receipt, null, 2)));
  block.append(original);
  return block;
}

function renderMemoryWriteDetail(record) {
  memoryDetailBody.replaceChildren();
  if(record.target_storage==="sqlite"){
    const p=record.local_receipt||{},section=memoryElement("section","mind-paper");
    section.append(memoryElement("h3","",record.title||"本地记忆写入"),memoryFacts([["时间",formatMemoryTime(record.created_at)],["状态",memoryLabel(record.status)],["目标","小家 SQLite"],["关联记忆",p.memory_ids?.join("、")],["整理互动",p.processed_count],["新建或变更普通记忆",p.changed_count]]));
    if(record.reason)section.append(memoryElement("p","mind-caption",record.reason));memoryDetailBody.append(section);
    const evidence=memoryElement("details","mind-config-section");evidence.append(memoryCardSummary("真实来源"));for(const m of record.evidence||[])evidence.append(memoryTextBlock((m.role==="user"?"Sienna":"Lucien")+" · "+formatMemoryTime(m.created_at),m.text));memoryDetailBody.append(evidence);
    memoryDetailBody.append(memoryTextBlock("实际回执",JSON.stringify(p,null,2)));return;
  }
  const summary = memoryElement("section", "memory-detail-section");
  summary.append(
    memoryElement("h3", "", record.title || "记忆写入事件"),
    memoryFacts([
      ["写入时间", formatMemoryTime(record.created_at)],
      ["模式", record.mode === "native" ? "每轮原生 grow" : record.mode === "autonomous" ? "自主判断" : "显式请求"],
      ["状态", memoryLabel(record.status)],
      ["结果", memoryLabel(record.outcome)],
      ["Writer 决策", record.mode === "native" ? "未使用 Writer" : record.decision ? memoryLabel(record.decision) : "未形成 Writer 决策"],
      ["目标存储", record.target_storage === "ombre_brain" ? "Ombre Brain" : record.target_storage],
    ]),
  );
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

  if (record.memories.length) {
    const memoriesSection = memoryElement("details", "memory-detail-section memory-write-drawer");
    memoriesSection.append(memoryCardSummary(record.mode === "native" ? "原生 grow 内容" : "Writer 记录的记忆正文"));
  record.memories.forEach((memory, index) => {
    const details = memoryElement("details", "memory-item");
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
  }

  if (record.evidence.length) {
    const evidence = memoryElement("details", "memory-detail-section memory-write-drawer");
    evidence.append(memoryCardSummary("原始对话证据"));
  for (const message of record.evidence) {
    evidence.append(memoryTextBlock(
      `${message.role === "user" ? "Sienna" : "Lucien"} · #${message.id} · ${formatMemoryTime(message.created_at)}`,
      message.text,
    ));
  }
    memoryDetailBody.append(evidence);
  }

  if (record.attempts.length || record.jobs.length) {
    const execution = memoryElement("details", "memory-detail-section memory-write-drawer");
    execution.append(memoryCardSummary("执行记录"));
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
    if (attempt.receipt && Object.keys(attempt.receipt).length) details.append(memoryWriteReceipt(attempt.receipt));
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
    if (job.receipt && Object.keys(job.receipt).length) details.append(memoryWriteReceipt(job.receipt));
    execution.append(details);
  }
    memoryDetailBody.append(execution);
  }
  memoryDetailBody.scrollTop = 0;
}

async function openMemoryInjectionDetail(eventId, source = null) {
  beginMemoryDetail("本轮记忆运行详情", source);
  try {
    const response = await fetch(`${API}/app/memory-center/injections/${eventId}`, { headers: auth() });
    if (!response.ok) throw new Error("这条注入记录不可用");
    renderMemoryInjectionDetail(await response.json());
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

async function openMessageMemory(messageId, source = null) {
  beginMemoryDetail("本轮记忆运行详情", source);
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

async function openMemoryWriteDetail(recordId, source = null) {
  beginMemoryDetail("记忆写入详情", source);
  try {
    const response = await fetch(`${API}/app/memory-center/writes/${encodeURIComponent(recordId)}`, { headers: auth() });
    if (!response.ok) throw new Error("这条写入记录不可用");
    renderMemoryWriteDetail(await response.json());
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}


const memoryTransferPath = "/app/memory-transfer";
let memoryTransferBusy = false;

async function memoryTransferRequest(path, options) {
  const response = await fetch(API + memoryTransferPath + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "记忆迁移操作失败");
  return result;
}

async function refreshMemoryImports() {
  const { imports } = await memoryTransferRequest("/imports");
  const list = document.querySelector("#memoryImportJobs");
  const labels = { preview: "待确认", in_progress: "待继续", failed: "失败", complete: "已完成", rolled_back: "已回退" };
  const formats = { json: "JSON", "ombre-brain": "Ombre Brain", serein: "Serein" };
  list.replaceChildren();
  for (const job of imports) {
    const path = "/imports/" + job.id;
    const item = memoryElement("article", "memory-transfer-job");
    item.append(memoryElement("strong", "", formats[job.format] + " · " + labels[job.status]));
    item.append(memoryElement("p", "muted", new Date(job.created_at).toLocaleString()));
    item.append(memoryElement("p", "", "总数 " + job.total + " · 有效 " + job.valid + " · 重复 " + job.duplicates + " · 异常 " + job.invalid));
    item.append(memoryElement("p", "", "已处理 " + job.processed + "/" + job.valid + " · 已导入 " + job.inserted + " · 写入时跳过 " + job.skipped));
    if (job.issues.length) {
      const issues = document.createElement("details");
      issues.append(memoryElement("summary", "", "查看异常（最多显示 50 条）"));
      const rows = document.createElement("ul");
      for (const issue of job.issues) rows.append(memoryElement("li", "", "第 " + issue.position + " 项 · " + issue.error));
      issues.append(rows);
      item.append(issues);
    }
    if (job.error) item.append(memoryElement("p", "muted", job.error));
    const actions = memoryElement("div", "memory-transfer-actions");
    if (job.valid && ["preview", "in_progress", "failed"].includes(job.status)) {
      const run = memoryElement("button", "secondary-button", job.status === "preview" ? "确认导入" : "继续或重试");
      run.type = "button";
      run.addEventListener("click", () => runMemoryTransfer(async status => {
        let progress;
        do {
          progress = await memoryTransferRequest(path + "/advance", { method: "POST" });
          status.textContent = "已处理 " + progress.processed + "/" + progress.valid;
        } while (progress.status === "in_progress");
        if (progress.error) throw new Error(progress.error);
        status.textContent = "导入完成";
      }));
      actions.append(run);
    }
    if (job.has_backup) {
      const backup = memoryElement("a", "secondary-button", "下载导入前备份");
      backup.href = API + memoryTransferPath + path + "/backup";
      backup.download = "";
      actions.append(backup);
    }
    if (job.inserted && job.status !== "rolled_back") {
      const rollback = memoryElement("button", "secondary-button", "回退本次导入");
      rollback.type = "button";
      rollback.addEventListener("click", () => {
        if (!window.confirm("移除本批导入且之后没有修改的记忆？已有记忆和后来修改过的记忆会保留。")) return;
        runMemoryTransfer(async status => {
          const result = await memoryTransferRequest(path + "/rollback", { method: "POST" });
          status.textContent = "已回退 " + result.rolled_back + " 条";
        });
      });
      actions.append(rollback);
    }
    if (job.status === "rolled_back") item.append(memoryElement("p", "", "已回退 " + job.rolled_back + " 条"));
    item.append(actions);
    list.append(item);
  }
}

async function runMemoryTransfer(operation) {
  if (memoryTransferBusy) return;
  memoryTransferBusy = true;
  const status = document.querySelector("#memoryTransferStatus");
  status.textContent = "处理中…";
  try {
    await operation(status);
    await refreshMemoryImports();
  } catch (error) {
    status.textContent = error.message;
    try { await refreshMemoryImports(); } catch { /* Keep the original error visible. */ }
  } finally {
    memoryTransferBusy = false;
  }
}

document.querySelector("#previewMemoryImport")?.addEventListener("click", () => {
  const file = document.querySelector("#memoryImportFile").files[0];
  if (!file) {
    document.querySelector("#memoryTransferStatus").textContent = "请先选择记忆文件";
    return;
  }
  runMemoryTransfer(async status => {
    await memoryTransferRequest("/imports", { method: "POST", body: file });
    status.textContent = "预览已生成，请查看结果并确认导入";
  });
});

const MEMORY_PAGES = {
  overview: "Mind", library: "记忆档案", core: "记忆档案", recent: "近期原话", organizer: "记忆整理",
  thoughts: "内心世界", inside: "内心世界", actions: "行动与意图", "mind-settings": "内心调节器",
  recall: "检索与索引", "recall-settings": "检索与索引", index: "检索与索引", transfer: "导入与导出",
  "index-breath": "Breath 记忆索引", "index-history": "历史原话索引", "recall-test": "检索测试",
};
let memoryPage = "overview";
let recentMemoryRequest = 0;
let memoryIndexTimer;
let memoryIndexRequest = 0;

const memoryScrollPositions = new Map();
function rememberMemoryScroll(){
  if(renderedMemoryPage)memoryScrollPositions.set(renderedMemoryPage,document.querySelector("#memoryView .memory-content").scrollTop);
}
let renderedMemoryPage = "";
let memoryPageEpoch = 0;
const mindSections = {
  home: ["overview"],
  archive: ["core", "library"],
  inner: ["thoughts", "inside"],
};
const memoryTabsOrder = Object.values(mindSections).flat();
const memoryToolPages = ["recall", "recall-settings", "index"];
const memoryIndexPages = ["index-breath", "index-history", "recall-test"];

function backFromMemory() {
  navigationBack(() => {
    if (memoryPage === "index-history" && historyIndexConversation) showMemoryPage("index-history", { direction: "back" });
    else if (memoryIndexPages.includes(memoryPage)) showMemoryPage("index", { direction: "back" });
    else if (memoryPage !== "overview") {
      const tab = memoryTabsOrder.includes(memoryPage);
      showMemoryPage("overview", { tab, direction: tab ? "tab-back" : "back" });
    }
    else go(memoryReturnView || "home");
  });
}

function memoryPageKey(page, indexConversation = null) {
  if (page === "index-history" && indexConversation) return "index-history:" + indexConversation.id;
  return page;
}
function showMemoryPage(page, {animate=true, refresh=false, tab=false, query, direction, indexConversation=null, restore} = {}) {
  if(animate)settleSurfaceTransition();
  const view=document.querySelector("#memoryView");
  const content=view.querySelector(".memory-content");
  const key=memoryPageKey(page,indexConversation);
  const previous=renderedMemoryPage;
  const tabOrder = memoryToolPages.includes(page) ? memoryToolPages : memoryTabsOrder;
  const oldIndex = tabOrder.indexOf(previous), newIndex = tabOrder.indexOf(key);
  const switchingTabs = tab && oldIndex >= 0 && newIndex >= 0;
  if(animate&&!refresh&&previous&&(previous!==key||query!==undefined)&&typeof navigateSubpage==="function"){
    const state=mind.navigationState();
    if (query !== undefined) Object.assign(state, { category: "", layer: "" });
    navigateSubpage(
      { ...captureHomePage("memory"), page, indexConversation, mind: state, query: query ?? librarySearch.elements.query.value },
      { replace: switchingTabs && previous !== "overview" },
    );
  }
  if(previous && !refresh && !view.classList.contains("hidden"))rememberMemoryScroll();
  const motion=direction||(switchingTabs?(newIndex<oldIndex?"tab-back":"tab-forward"):page==="overview"?"back":"forward");
  const update=()=>{
    const epoch=++memoryPageEpoch;
    stopMemoryIndexPolling();
    restore?.();
    if (query !== undefined) {
      mind.restoreNavigationState({ category: "", layer: "" });
      librarySearch.elements.query.value = query;
    }
    memoryPage=page;renderedMemoryPage=key;
    historyIndexConversation = indexConversation;
    view.querySelectorAll("[data-memory-page]").forEach(panel=>panel.classList.toggle("hidden",panel.dataset.memoryPage!==page));
    view.querySelector("#memoryToolTabs")?.classList.toggle("hidden", !memoryToolPages.includes(page));
    view.querySelectorAll("[data-memory-tab]").forEach(button =>
      button.setAttribute("aria-current", button.dataset.memoryTab === page ? "page" : "false"));
    const menu = view.querySelector("#mindMenu");
    if (menu) menu.open = false;
    const [active] = Object.entries(mindSections).find(([, pages]) => pages.includes(page)) ?? [];
    const archiveTabs = view.querySelector("#mindArchiveTabs");
    archiveTabs?.classList.toggle("hidden", active !== "archive");
    archiveTabs?.classList.remove("archive-tabs-away");
    view.querySelector("#mindInnerTabs")?.classList.toggle("hidden", active !== "inner");
    view.querySelectorAll("[data-mind-nav]").forEach(b=>b.setAttribute("aria-current",b.dataset.mindNav===active?"page":"false"));
    document.querySelector("#memoryTitle").textContent=MEMORY_PAGES[page];
    document.querySelector("#mindSubtitle").textContent=page==="overview"?"内心地层":"";
    document.querySelector("#mindDock").classList.toggle("hidden",!active);
    const backLabel = indexConversation ? "返回会话列表"
      : memoryIndexPages.includes(page) ? "返回索引管理"
      : active && active !== "home" ? "返回地层" : "返回上一级";
    document.querySelector("#memoryBack").setAttribute("aria-label", backLabel);
    const desired=query!==undefined?0:memoryScrollPositions.get(key)||0;
    const same=previous===key;
    let loading;
    // Keep the mounted page when the active tab is tapped again. Returning
    // from an actual navigation still reads fresh data.
    if(!same||refresh||query!==undefined){
      if(page==="overview")loading=mind.overview();
      if(page==="core")loading=loadCoreLibrary(document.querySelector("#mindCore"));
      if (page === "library") {
        mind.libraryFilters(view.querySelector("#mindLibraryType"), view.querySelector("#mindLibraryLayer"));
        loading = loadMemoryLibrary();
      }
      if(page==="thoughts")loading=mind.thoughts();
      if(page==="inside")loading=mind.inside();
      if(page==="actions")loading=mind.actions();
      if(page==="mind-settings")loading=mind.settingsPage();
      if(page==="recent")loading=loadRecentMemory();
      if(page==="organizer")loading=loadMemoryOrganizerSettings();
      if(page==="recall"&&!memoryFeed)loading=loadMemoryList(true);
      if(page==="recall-settings")loading=loadMemoryRecallSettings();
      if(page==="index")loading=loadMemoryIndex();
      if(page==="index-breath")loading=loadMemoryIndexListing("breath", indexListingPages.get(key));
      if(page==="index-history")loading=loadMemoryIndexListing("history", indexListingPages.get(key));
      if(page==="recall-test")loading=loadRecallTestConversations();
      if(page==="transfer")loading=runMemoryTransfer(async status=>{status.textContent="";});
    }else if(page==="index")loading=loadMemoryIndex();
    content.scrollTop=desired;
    const initial=content.scrollTop;
    let scrollAnchor = initial;
    content.onscroll = active === "archive" && archiveTabs ? () => {
      const top = Math.max(0, content.scrollTop);
      if (top > 0 && Math.abs(top - scrollAnchor) < 8) return;
      archiveTabs.classList.toggle("archive-tabs-away", top > 0 && top > scrollAnchor);
      scrollAnchor = top;
    } : null;
    if(loading&&typeof loading.then==="function"){
      Promise.resolve(loading).catch(()=>{}).then(()=>{
        // Restore after async content has been rendered, unless the user has
        // already moved on or scrolled somewhere else.
        if (epoch === memoryPageEpoch && content.scrollTop === initial) {
          content.scrollTop = desired;
          scrollAnchor = content.scrollTop;
        }
      });
    }
  };
  if(animate&&previous&&previous!==key&&!view.classList.contains("hidden"))transitionSurface(update,{direction:motion,target:content});
  else update();
}

async function memoryCenterRequest(path, method = "GET", payload) {
  const response = await fetch(API + "/app/memory-center/" + path, {
    method, cache: "no-store", ...(payload === undefined ? {} : {
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    }),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "读取记忆中心失败");
  return data;
}

async function loadRecentMemory() {
  const request = ++recentMemoryRequest;
  const list = document.querySelector("#recentMemoryList");
  const status = document.querySelector("#recentMemoryStatus");
  const space = document.querySelector("#recentMemorySpace").value;
  list.replaceChildren();
  status.textContent = "正在读取原始互动…";
  try {
    const { items } = await memoryCenterRequest("recent?" + new URLSearchParams({ space }));
    if (request !== recentMemoryRequest) return;
    for (const item of items) {
      const card = memoryElement("details", "memory-recent-card");
      const heading = memoryElement("summary", "");
      const spaceTitle = item.space === "reading" ? "共读" : "普通聊天";
      heading.append(memoryElement("strong", "", item.title),
        memoryElement("span", "muted", spaceTitle + " · " + new Date(item.completed_at).toLocaleString()));
      card.append(heading);
      for (const source of item.sources) {
        const name = source.role === "user" ? "Sienna" : "Lucien";
        card.append(memoryElement("p", "memory-source-label", name + " · 消息 #" + source.id + " · " + new Date(source.created_at).toLocaleString()),
          memoryElement("p", "memory-source-text", source.text));
        if (source.truncated) card.append(memoryElement("p", "muted", "长消息节选，完整原文在来源会话中。"));
      }
      card.append(memoryElement("p", "muted", "来源会话 · " + item.conversation_id));
      list.append(card);
    }
    status.textContent = items.length ? "最近 " + items.length + " 轮已完成互动" : "此空间还没有已完成的真实互动";
  } catch (error) {
    if (request === recentMemoryRequest) status.textContent = error.message;
  }
}

function stopMemoryIndexPolling() {
  clearTimeout(memoryIndexTimer);
  memoryIndexRequest++;
}

function renderMemoryIndexCard(prefix, counts, unit, status, label) {
  const { total, indexed, pending, preparing } = counts;
  const ready = status !== "unconfigured" && !pending && !preparing;
  document.querySelector("#" + prefix + "State").textContent = ready ? (total ? "已就绪" : "暂无索引内容") : label;
  document.querySelector("#" + prefix + "Counts").textContent = `已索引 ${indexed} / ${total} ${unit}`;
  document.querySelector("#" + prefix + "Percent").textContent = `${total ? Math.floor(indexed * 100 / total) : 0}%`;
  document.querySelector("#" + prefix + "Pending").textContent = `待处理 ${pending} ${unit}`
    + (preparing ? ` · ${preparing} 组待分段` : "");
  const progress = document.querySelector("#" + prefix + "Progress");
  progress.max = Math.max(total, 1);
  progress.value = indexed;
}

async function loadMemoryIndex() {
  stopMemoryIndexPolling();
  const request = memoryIndexRequest;
  const status = document.querySelector("#memoryIndexStatus");
  const retry = document.querySelector("#retryMemoryIndex");
  const rebuild = document.querySelector("#rebuildMemoryIndex");
  try {
    const result = await memoryCenterRequest("index");
    if (request !== memoryIndexRequest) return;
    const labels = {
      unconfigured: "尚未配置向量模型", running: "后台正在建立索引", failed: "索引处理失败",
      pending: "等待后台索引", paused: "后台索引已暂停", ready: "索引已就绪", waiting_retry: "等待重试",
    };
    const retryTime = result.retry_at && new Date(result.retry_at).toLocaleString("zh-CN", {
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
    });
    const lastSuccess = result.last_success_at && new Date(result.last_success_at).toLocaleString("zh-CN");
    const message = [!["failed", "waiting_retry"].includes(result.status) && result.error, retryTime && `预计 ${retryTime} 重试`, lastSuccess && `最近成功 ${lastSuccess}`].filter(Boolean).join(" · ");
    if (status.textContent !== message) status.textContent = message;
    renderMemoryIndexCard("memoryIndex", result, "条", result.status, labels[result.status]);
    if (result.segments) {
      const {total, indexed, pending, old_available} = result.segments;
      document.querySelector("#longMemoryIndexCounts").textContent = `长记忆分段索引 ${indexed} / ${total} 条记忆`;
      document.querySelector("#longMemoryIndexPercent").textContent = `${total ? Math.floor(indexed * 100 / total) : 0}%`;
      const progress = document.querySelector("#longMemoryIndexProgress");
      progress.max = Math.max(total, 1);
      progress.value = indexed;
      document.querySelector("#memoryIndexPending").textContent = `待补建 ${result.pending + old_available} 条记忆`;
      document.querySelector("#longMemoryIndexPending").textContent = `待补建 ${pending} 条` + (pending ? ` · 旧索引可用 ${old_available} 条` : "");
    }
    if (result.history) renderMemoryIndexCard("historyIndex", result.history, "段", result.status, labels[result.status]);
    const progress = result.progress;
    const failed = ["failed", "waiting_retry"].includes(result.status);
    const running = !failed && result.status !== "ready" && (result.status === "running" || result.manual_queued || progress?.active);
    const complete = result.status === "ready" && progress?.total > 0;
    retry.disabled = running || complete || result.status === "unconfigured" || (!failed && !result.maintenance_pending && !result.history?.preparing);
    rebuild.disabled = running || result.status === "unconfigured";
    retry.classList.toggle("index-task-running", running);
    retry.textContent = running ? "正在补建…" : complete ? `✓ 全部补建完成 · ${progress.total}/${progress.total}` :
      `${failed ? "重试补建" : "补建待处理索引"}（${result.maintenance_pending} 条）`;
    const task = document.querySelector("#memoryIndexTask");
    task.classList.toggle("hidden", !running && !failed);
    if (running || failed) {
      const completed = progress?.completed || 0;
      const total = progress?.total ?? result.maintenance_pending;
      document.querySelector("#memoryIndexTaskCount").textContent = `已完成 ${completed}/${total} 条`;
      document.querySelector("#memoryIndexTaskPercent").textContent = `${total ? Math.floor(completed * 100 / total) : 0}%`;
      const bar = document.querySelector("#memoryIndexTaskProgress");
      bar.max = Math.max(total, 1);
      bar.value = completed;
      document.querySelector("#memoryIndexTaskHint").textContent = failed ? result.error || labels[result.status] : "已有索引仍可正常使用，无需重复点击";
      document.querySelector("#memoryIndexMaintenance").open = true;
    }
    if (complete) document.querySelector("#memoryIndexMaintenance").open = true;
  } catch (error) {
    if (request !== memoryIndexRequest) return;
    status.textContent = error.message;
    retry.disabled = rebuild.disabled = true;
  }
  if (currentView() === "memory" && memoryPage === "index") {
    memoryIndexTimer = setTimeout(loadMemoryIndex, 4000);
  }
}

async function queueMemoryIndex(action) {
  if (action === "rebuild" && !window.confirm("重新建立 Breath 长期记忆和历史原话的向量索引？重建期间仍可使用关键词检索。若使用云端模型，可能产生费用。")) return;
  stopMemoryIndexPolling();
  const request = memoryIndexRequest;
  const status = document.querySelector("#memoryIndexStatus");
  const retry = document.querySelector("#retryMemoryIndex");
  retry.disabled = true;
  retry.classList.add("index-task-running");
  retry.textContent = "正在补建…";
  document.querySelector("#rebuildMemoryIndex").disabled = true;
  status.textContent = "正在提交索引任务…";
  try {
    await memoryCenterRequest("index/" + action, "POST");
    if (request === memoryIndexRequest) await loadMemoryIndex();
  } catch (error) {
    if (request !== memoryIndexRequest) return;
    status.textContent = error.message;
    retry.classList.remove("index-task-running");
    retry.textContent = "重试补建";
    retry.disabled = false;
    memoryIndexTimer = setTimeout(loadMemoryIndex, 4000);
  }
}

document.querySelector("#recentMemorySpace")?.addEventListener("change", loadRecentMemory);
document.querySelector("#refreshRecentMemory")?.addEventListener("click", loadRecentMemory);
document.querySelector("#retryMemoryIndex")?.addEventListener("click", () => queueMemoryIndex("retry"));
document.querySelector("#rebuildMemoryIndex")?.addEventListener("click", () => queueMemoryIndex("rebuild"));

const breathIndexSearch = document.querySelector("#breathIndexSearch");
let breathIndexFilter = "";
document.querySelectorAll("[data-breath-filter]").forEach(button => button.addEventListener("click", () => {
  breathIndexFilter = button.dataset.breathFilter;
  breathIndexSearch.elements.query.value = "";
  indexListingPages.delete("index-breath");
  showMemoryPage("index-breath");
}));
const recallTestForm = document.querySelector("#memoryRecallTestForm");
let historyIndexConversation = null;
const indexListingPages = new Map();
let indexListingRequest = 0;

function indexButton(text, onClick) {
  const button = memoryElement("button", "secondary-button", text);
  button.type = "button";
  button.addEventListener("click", onClick);
  return button;
}

function indexRecord(root, title, content, facts) {
  const record = memoryElement("details", "memory-index-record");
  const summary = memoryElement("summary");
  summary.append(memoryElement("strong", "", title),
    memoryElement("span", "memory-index-preview", content),
    memoryElement("small", "memory-index-facts", facts.filter(Boolean).join(" · ")));
  record.append(summary, memoryElement("p", "memory-index-text", content));
  record.addEventListener("toggle", () => {
    if (!record.open) return;
    for (const previous of root.querySelectorAll("details[open]")) {
      if (previous !== record) previous.open = false;
    }
  });
  return record;
}

function indexSource(space, conversationId) {
  return [space === "reading" ? "共读" : space === "chat" ? "聊天" : space,
    conversationId && `会话 ${conversationId}`].filter(Boolean).join(" · ") || "来源未记录";
}

async function loadMemoryIndexListing(kind, page = 1) {
  const request = ++indexListingRequest;
  const epoch = memoryPageEpoch;
  const root = document.querySelector(`#${kind}IndexItems`);
  const notice = document.querySelector(`#${kind}IndexNotice`);
  const pager = document.querySelector(`#${kind}IndexPages`);
  const params = new URLSearchParams({page});
  const conversation = kind === "history" ? historyIndexConversation : null;
  const groupList = kind === "history" && !conversation;
  const key = memoryPageKey(kind === "breath" ? "index-breath" : "index-history", conversation);
  if (kind === "breath") {
    params.set("query", breathIndexSearch.elements.query.value.trim());
    params.set("memory_filter", breathIndexFilter);
  } else {
    document.querySelector("#historyIndexBack").classList.toggle("hidden", groupList);
    if (conversation) params.set("conversation_id", conversation.id);
  }
  notice.textContent = "正在读取…";
  root.replaceChildren();
  pager.replaceChildren();
  try {
    const result = await memoryCenterRequest(`index/${kind}?${params}`);
    if (request !== indexListingRequest || epoch !== memoryPageEpoch || currentView() !== "memory") return;
    indexListingPages.set(key, result.page);
    if (kind === "breath") {
      const filters = document.querySelector("#breathIndexFilters");
      filters.replaceChildren(...[["", "全部", "all"], ["long", "长记忆", "long"], ["pending", "待补建", "pending"]].map(([value, label, count]) => {
        const button = memoryElement("button", "reasoning-choice", `${label} ${result.counts[count]}`);
        button.type = "button";
        button.classList.toggle("selected", breathIndexFilter === value);
        button.setAttribute("aria-pressed", String(breathIndexFilter === value));
        button.addEventListener("click", () => { breathIndexFilter = value; loadMemoryIndexListing("breath"); });
        return button;
      }));
    }
    const subject = kind === "breath" ? "条记忆" : groupList ? "个会话" : "个分段";
    notice.textContent = kind === "breath" && !params.get("query") && result.total ? "" : [conversation?.title, `${result.total} ${subject}`].filter(Boolean).join(" · ");
    const states = {indexed: "已索引", pending: "待索引", stale: "旧索引", unconfigured: "未配置向量"};
    result.items.forEach(item => {
      if (groupList) {
        const button = indexButton(item.title, () => showMemoryPage("index-history", { indexConversation: item }));
        button.classList.add("memory-index-group");
        button.append(memoryElement("small", "memory-index-facts", `已索引 ${item.indexed} / ${item.total} 段`));
        root.append(button);
        return;
      }
      const breath = kind === "breath";
      const space = breath ? item.source_space : item.conversation_id.startsWith("reading-") ? "reading" : "chat";
      const sourceId = breath ? item.source_message_id : item.reply_ids.join("、");
      const segments = item.segments || [];
      const record = indexRecord(root, breath ? item.title || `记忆 #${item.id}` : `分段 #${item.id}`, item.content, [
        states[item.status], item.dimensions && `${item.dimensions} 维`, indexSource(space, item.source_conversation_id || item.conversation_id),
        item.annotation_id ? `批注 ${item.annotation_id}` : sourceId && `消息 ${sourceId}`,
        item.archived && "已归档",
        segments.length && `片段 ${segments.filter(part => part.status === "indexed").length} / ${segments.length}`,
      ]);
      if (segments.length) {
        const summary = record.querySelector("summary");
        summary.classList.add("long-memory-summary");
        summary.replaceChildren(memoryElement("strong", "", item.title || `记忆 #${item.id}`),
          memoryElement("small", "memory-index-facts", `${rockTypeLabel(item)} · ${segments.length} 个片段`),
          memoryElement("small", "memory-index-facts", `已完成 ${segments.filter(part => part.status === "indexed").length}/${segments.length} 个片段`));
        const original = record.querySelector(".memory-index-text");
        original.remove();
        const parts = memoryElement("div", "memory-index-segment-section");
        for (const part of segments) {
          const row = memoryElement("div", "memory-index-part");
          row.append(memoryElement("small", "memory-index-facts", `片段 ${part.part} · ${states[part.status]}`),
            memoryElement("p", "memory-index-text", part.content));
          parts.append(row);
        }
        const full = indexButton("查看完整原始记忆", () => {
          original.classList.toggle("hidden");
          full.textContent = original.classList.contains("hidden") ? "查看完整原始记忆" : "收起完整原始记忆";
        });
        original.classList.add("hidden");
        record.append(parts, full, original);
      }
      root.append(record);
    });
    if (result.pages > 1) {
      const previous = indexButton("上一页", () => loadMemoryIndexListing(kind, result.page - 1));
      const next = indexButton("下一页", () => loadMemoryIndexListing(kind, result.page + 1));
      previous.disabled = result.page === 1;
      next.disabled = result.page === result.pages;
      pager.append(previous, memoryElement("span", "muted", `${result.page} / ${result.pages}`), next);
    }
  } catch (error) {
    if (request === indexListingRequest && epoch === memoryPageEpoch) notice.textContent = error.message;
  }
}

breathIndexSearch?.addEventListener("submit", event => {
  event.preventDefault();
  loadMemoryIndexListing("breath");
});
document.querySelector("#historyIndexBack")?.addEventListener("click", backFromMemory);

async function loadRecallTestConversations() {
  const epoch = memoryPageEpoch;
  const select = recallTestForm.elements.conversation;
  const current = select.value;
  try {
    const response = await fetch(`${API}/app/conversations`);
    if (!response.ok) return;
    const result = await response.json();
    if (epoch !== memoryPageEpoch) return;
    const conversations = result.conversations.filter(item => !item.archived || item.id === current);
    select.replaceChildren(...conversations.map(item => new Option(item.title || item.id, item.id)));
    if (!conversations.some(item => item.id === "main")) select.prepend(new Option("主会话", "main"));
    select.value = conversations.some(item => item.id === current) ? current : "main";
  } catch {}
}

recallTestForm?.addEventListener("submit", async event => {
  event.preventDefault();
  const fields = recallTestForm.elements;
  const button = recallTestForm.querySelector("button[type=submit]");
  const notice = document.querySelector("#memoryRecallTestStatus");
  const root = document.querySelector("#memoryRecallTestItems");
  const query = fields.query.value.trim();
  if (!query) return;
  const epoch = memoryPageEpoch;
  button.disabled = true;
  notice.textContent = "正在检索…";
  root.replaceChildren();
  try {
    const result = await memoryCenterRequest("recall/test", "POST", {query, conversation_id: fields.conversation.value});
    if (epoch !== memoryPageEpoch) return;
    const breath = result.items || [];
    const history = result.history || [];
    const items = [...breath, ...history];
    const selected = items.filter(item => item.selected_rank).length;
    notice.textContent = [
      `召回 ${items.length} 条`, `最终选中 ${selected} 条`, result.error, result.history_error,
    ].filter(Boolean).join(" · ");
    if (result.semantic) {
      root.append(memoryFacts(recallDiagnosticFacts(result.semantic)));
    }
    function section(title, rows, isHistory) {
      root.append(memoryElement("h3", "", title));
      if (!rows.length) root.append(memoryElement("p", "muted", "暂无召回结果"));
      const ordered = [...rows].sort((left, right) => (left.selected_rank ?? Infinity) - (right.selected_rank ?? Infinity));
      for (const item of ordered) {
        const name = isHistory ? item.book_title || item.speaker || "历史原话" : item.title || `记忆 #${item.id}`;
        const source = isHistory ? item.conversation_id || item.book_id : item.source_conversation_id;
        const historyTypes = {message: "消息", annotation: "批注", annotation_reply: "批注回复", passage: "读过的原文"};
        const reference = isHistory ? `${historyTypes[item.source_type]} ${item.source_id}`
          : item.source_message_ids.length && `消息 ${item.source_message_ids.join("、")}`;
        const record = indexRecord(root, name, item.content || item.text, [
          item.selected_rank ? `选中 #${item.selected_rank}` : "未选中",
          indexSource(item.source_space || item.space, source), reference,
          `向量相似度 ${item.vector_similarity?.toFixed(3) ?? "—"}`,
          isHistory ? "" : `重排分数 ${item.rerank_score?.toFixed(3) ?? "—"}`,
          item.segment && `命中片段 ${item.segment.part} / ${item.segment.total}`,
        ]);
        if (item.segment) {
          const match = item.segment;
          record.append(memoryElement("small", "memory-index-facts", `片段 ${match.start + 1}–${match.end} 字符 · 相似度 ${match.similarity?.toFixed(3) ?? "—"}`),
            memoryElement("p", "memory-index-text", match.content));
          if (match.matched_parts?.length > 1) record.append(memoryElement("small", "memory-index-facts",
            `达标片段 ${match.matched_parts.map(part => `#${part.part} (${part.similarity.toFixed(3)})`).join("、")}`));
        }
        root.append(record);
      }
    }
    section("Breath 记忆", breath, false);
    section("历史原话与共读来源", history, true);
  } catch (error) {
    if (epoch === memoryPageEpoch) notice.textContent = error.message;
  } finally { button.disabled = false; }
});

const librarySearch = document.querySelector("#memoryLibrarySearch");
const libraryMore = document.querySelector("#moreLibraryMemories");
let libraryCursor = null;
let libraryRequest = 0;
let libraryQuery = "";
const libraryMonths = new Map();
const libraryMonthFormat = new Intl.DateTimeFormat("zh-CN", {year:"numeric", month:"long"});

const ROCK_TYPE_LABELS = { memory: "经历", feel: "感受", dream: "梦境", knowledge: "知识" };
const ROCK_MOOD_LABELS = { warm:"温柔", sweet:"甜", calm:"平静", flutter:"心动", fire:"燃", hope:"期待", joy:"快乐", yearn:"想她", fresh:"清新", rain:"低落", night:"夜深", weary:"累", stuffy:"闷", grit:"咬牙", jolt:"惊", ache:"委屈", awkward:"尴尬", sour:"酸", anger:"气", grieve:"难受" };
function rockTypeLabel(item) { return ROCK_TYPE_LABELS[item.memory_type] || "经历"; }

const coreDayFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "long", day: "numeric",
});
const coreClockFormat = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

function coreDateLabel(value, formatter, fallback = "未记录") {
  if (!value) return fallback;
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? fallback : formatter.format(date);
}

function coreChangeLabel(version) {
  if (version.version === 1) return "首次形成";
  const archived = version.active === false || version.active === 0;
  if (version.operation === "merge") return archived ? "合并归档" : "合并认知";
  if (version.operation === "restore") return "恢复认知";
  if (archived) return "已归档";
  if (version.operation === "write") return "补充或修订";
  return "认知变化";
}

function renderCoreHistory(panel, versions, item, onRestore) {
  const days = new Map();
  for (const version of [...versions].sort((a, b) => a.version - b.version)) {
    const date = coreDateLabel(version.changed_at, coreDayFormat);
    if (!days.has(date)) days.set(date, []);
    days.get(date).push(version);
  }
  for (const [date, changes] of days) {
    const day = memoryElement("section", "mind-core-history-day");
    day.append(memoryElement("h4", "", date));
    const clocks = changes.map(change => coreDateLabel(change.changed_at, coreClockFormat, ""));
    changes.forEach((change, index) => {
      const entry = memoryElement("article", "mind-core-change");
      let time = clocks[index];
      if (time && clocks.indexOf(time) !== clocks.lastIndexOf(time)) {
        const fraction = change.changed_at.match(/\.(\d+)/)?.[1];
        if (fraction) time += "." + fraction;
      }
      const heading = memoryElement("h5", "", [time, coreChangeLabel(change)].filter(Boolean).join(" · "));
      entry.append(heading, memoryElement("p", "mind-core-prose", change.content));
      if (change.reason) entry.append(memoryTextBlock("变化理由", change.reason));
      if (change.source_ids && change.source_ids !== "[]" && change.source_ids.length) {
        const sources = memoryElement("details", "mind-core-sources");
        sources.append(memoryElement("summary", "", "查看来源"), memoryTextBlock("来源消息", change.source_ids));
        entry.append(sources);
      }
      if (change.version !== item.version) {
        const restore = memoryElement("button", "secondary-button", "恢复这条认知");
        restore.type = "button";
        restore.addEventListener("click", async () => {
          restore.disabled = true;
          try {
            await memoryCenterRequest("core/" + item.id + "/restore/" + change.version + "?expected_version=" + item.version, "POST");
            onRestore();
          } catch (error) {
            entry.append(memoryElement("p", "memory-error", error.message));
            restore.disabled = false;
          }
        });
        entry.append(restore);
      }
      day.append(entry);
    });
    panel.append(day);
  }
  if (!days.size) panel.append(memoryElement("p", "muted", "暂无认知变化记录"));
}

async function loadCoreHistory(item) {
  return item.history ??= await (item.historyRequest ??= memoryCenterRequest("core/" + item.id + "/history")
    .then(result => result.items)
    .finally(() => { delete item.historyRequest; }));
}

function coreMemoryCard(item, onRestore) {
  const card = memoryElement("article", "mind-core-card");
  const formed = coreDateLabel(item.created_at, coreDayFormat);
  const revised = coreDateLabel(item.updated_at, coreDayFormat);
  const date = memoryElement("time", "mind-core-formed", "首次形成 · " + formed);
  if (item.created_at) date.dateTime = item.created_at;
  const lastChanged = revised === "未记录" || item.updated_at === item.created_at
    ? revised : revised + " " + coreDateLabel(item.updated_at, coreClockFormat);
  card.append(date, memoryElement("p", "mind-core-prose", item.content));
  card.append(memoryElement("p", "mind-core-meta", "最近修订 · " + lastChanged));
  if (!item.active) card.append(memoryTextBlock("归档原因", item.reason, "未记录"));

  const history = memoryElement("details", "mind-core-history");
  const panel = memoryElement("div", "mind-core-history-body");
  history.append(memoryElement("summary", "", "回望认知的变化"), panel);
  let loading = false, loaded = false;
  history.addEventListener("toggle", async () => {
    if (!history.open || loading || loaded) return;
    loading = true;
    panel.replaceChildren(memoryElement("p", "muted", "正在读取认知变化…"));
    try {
      const items = await loadCoreHistory(item);
      panel.replaceChildren();
      renderCoreHistory(panel, items, item, onRestore);
      loaded = true;
    } catch (error) { panel.replaceChildren(memoryElement("p", "memory-error", error.message)); }
    finally { loading = false; }
  });
  card.append(history);
  return card;
}

function openCoreObservation(item, opener, onRestore) {
  const card = coreMemoryCard(item, () => {
    if (memoryDetailDialog.open && memoryDetailBody.firstElementChild === card) {
      closeSurfaceDialog(memoryDetailDialog);
    }
    onRestore();
  });
  beginMemoryDetail("植物观察手记", opener);
  memoryDetailBody.replaceChildren(card);
}

// Drawing and controls from design/mind/garden-preview.html.
function gardenArt() {
  const seasons=[
    {name:"春",en:"SPRING",months:[3,4,5],bg:"#E6EBDA",ground:"#A3B69B",leaf:"#8FAE86",flower:"#E2B5B6"},
    {name:"夏",en:"SUMMER",months:[6,7,8],bg:"#DDEAE2",ground:"#91AE96",leaf:"#648E79",flower:"#E3D5A3"},
    {name:"秋",en:"AUTUMN",months:[9,10,11],bg:"#F0E5D0",ground:"#B6B497",leaf:"#BA9C6F",flower:"#C98D70"},
    {name:"冬",en:"WINTER",months:[12,1,2],bg:"#E4EBE9",ground:"#ADBFBA",leaf:"#7E9C91",flower:"#E8E1CD"}
  ];
  const svg=(body,viewBox)=>`<svg xmlns="http://www.w3.org/2000/svg" viewBox="${viewBox}" aria-hidden="true" focusable="false">${body}</svg>`;
  function plant(record, seasonIndex = 3) {
    // Stable identity: numeric IDs cycle through the collection; other IDs use a stable hash.
    const key = String(record?.id ?? "");
    const hash = Array.from(key).reduce((h,c)=>(Math.imul(h,31)+c.codePointAt(0))>>>0,0);
    const variant = /^\d+$/.test(key) ? Number(BigInt(key)%12n) : hash%12;
    const palettes=[
      {leaf:"#A1B994",dark:"#809D7B",tint:"#E6C3CD"},
      {leaf:"#85A98C",dark:"#6E937A",tint:"#F1DBA8"},
      {leaf:"#B9A071",dark:"#A68E69",tint:"#D2A181"},
      {leaf:"#93ADA2",dark:"#78958A",tint:"#E6E2D8"}
    ];
    const s=palettes[seasonIndex]||palettes[3];
    const mix=(a,b,t)=>"#"+[1,3,5].map(i=>Math.round(parseInt(a.slice(i,i+2),16)*(1-t)+parseInt(b.slice(i,i+2),16)*t).toString(16).padStart(2,"0")).join("");
    const bloom=c=>mix(c,s.tint,.17);
    const path=(d,fill="none",stroke=s.dark,w=1.4)=>`<path d="${d}" fill="${fill}" stroke="${stroke}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`;
    const line=(d,w=1.6)=>path(d,"none",s.dark,w);
    const ellipse=(x,y,rx,ry,angle,fill=s.leaf,stroke=s.dark,w=.5)=>`<ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" transform="rotate(${angle} ${x} ${y})" fill="${fill}" stroke="${stroke}" stroke-width="${w}"/>`;
    const dot=(x,y,r,fill,stroke="none")=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width=".35"/>`;
    const leaves=(ps)=>ps.map(([x,y,a,rx=6,ry=13])=>ellipse(x,y,rx,ry,a)).join("");
    const radial=(x,y,color,n=5,spread=5,rx=3.9,ry=4.8,center="#C6AC78")=>Array.from({length:n},(_,j)=>{const a=j*2*Math.PI/n;return ellipse(x+spread*Math.cos(a),y+spread*Math.sin(a),rx,ry,j*360/n+90,color,mix(color,"#9D907A",.25),.35)}).join("")+dot(x,y,Math.max(1.5,spread*.53),center);
    let art="";
    switch(variant){
      case 0: // 雏菊
        art=line("M55 113 Q49 75 55 35 M53 85 Q34 73 27 56 M54 73 Q77 65 83 46")+leaves([[43,83,-40],[66,72,45],[34,65,-40]]);
        art+=[[55,30],[27,52],[83,42]].map(([x,y])=>radial(x,y,bloom("#F5EEDD"),8,7,3.5,5.9)).join("");break;
      case 1: // 铃兰
        art=line("M51 113 Q43 62 66 23 Q80 18 84 30")+path("M51 113 Q18 67 30 35 Q53 57 51 113Z",s.leaf)+path("M51 113 Q85 69 85 43 Q59 59 51 113Z",s.leaf);
        for(const [x,y] of [[66,29],[59,44],[53,59],[50,75]]) art+=line(`M${x} ${y} q12 -7 14 3`,.9)+path(`M${x+10} ${y-1} q7 -4 10 2 q-1 5 3 9 q-5 -2 -6 1 q-4 -3 -7 0 q-4 -5 0 -12Z`,bloom("#FAF7EC"),"#BCC5B3",.7);break;
      case 2: // 薰衣草
        for(const [x,j] of [[-17,0],[0,1],[17,2]]){art+=line(`M55 113 Q${55+x} 70 ${55+x} ${18+j%2*8}`,1.3);for(let k=0;k<7;k++)art+=ellipse(55+x+(k%2?3:-3),23+j%2*8+k*5,3.7,5,k%2?35:-35,bloom(k%2?"#B4AAC9":"#A39AB7"),"#A29AB0",.35);}
        art+=path("M55 104 Q20 75 25 63 Q47 74 55 104Z",s.leaf)+path("M55 93 Q78 66 87 65 Q75 86 55 93Z",s.leaf);break;
      case 3: // 山茶
        art=line("M55 113 Q45 72 60 33 M53 83 L28 66 M55 67 L80 50",2)+leaves([[31,68,-55,9,16],[77,54,45,9,16],[44,89,-32,9,16],[66,78,45,9,16]]);
        art+=radial(59,32,bloom("#D5A6A4"),7,9,7,9)+radial(59,32,bloom("#E4B8B2"),5,5,4.8,5)+dot(59,32,3,"#D4B37B");break;
      case 4: // 银杏
        art=line("M55 113 Q50 75 60 30 M53 91 L27 65 M53 74 L84 54");
        for(const [x,y,a] of [[60,30,0],[27,65,-45],[84,54,40],[48,60,-25]])art+=`<g transform="translate(${x} ${y}) rotate(${a})">${path("M0 0 Q-25 -15 -15 -28 Q-7 -35 0 -28 Q9 -35 18 -25 Q25 -14 0 0Z",seasonIndex===2?"#C7B474":mix(s.leaf,"#C5B77C",.35),"#AFA46D",.6)}${path("M0 0 L-12 -23 M0 0 V-27 M0 0 L14 -22","none","#AFA46D",.65)}</g>`;break;
      case 5: // 绣球
        art=line("M55 113 Q48 71 55 45",2)+leaves([[37,79,-43,11,21],[73,70,45,11,21]]);
        for(let j=0;j<19;j++){const x=55+Math.sqrt(j)*6*Math.cos(j*2.4),y=38+Math.sqrt(j)*5*Math.sin(j*2.4);art+=radial(x,y,bloom(j%3?"#A9BCCB":"#C3CAD8"),4,3.2,2.9,3.4,"#EBE5CD");}break;
      case 6: // 三叶草
        for(const [x,y] of [[30,63],[55,33],[81,70]]){art+=line(`M55 113 Q55 85 ${x} ${y}`,1.5);for(let k=0;k<3;k++){const a=k*2*Math.PI/3-Math.PI/2;art+=ellipse(x+8*Math.cos(a),y+8*Math.sin(a),8,10,k*120,s.leaf);}}
        break;
      case 7: // 郁金香
        art=line("M55 113 Q47 72 55 35")+path("M55 111 Q20 83 23 53 Q47 65 55 111Z",s.leaf)+path("M55 102 Q85 79 85 48 Q61 66 55 102Z",s.leaf);
        art+=path("M55 47 Q32 43 33 17 L46 25 L55 13 L65 25 L78 17 Q77 43 55 47Z",bloom("#DAB7BE"),"#C49FA9",.7)+path("M55 47 Q47 31 46 25 M55 47 Q63 32 65 25","none","#C49FA9",.7);break;
      case 8: // 尤加利
        art=line("M55 113 Q67 76 50 16");
        for(const [x,y] of [[55,24],[58,40],[61,57],[60,74],[57,91]])art+=ellipse(x-9,y,7,12,-55,mix(s.leaf,"#9AB6AC",.42))+ellipse(x+10,y-5,7,12,48,mix(s.leaf,"#8FAEA4",.42));break;
      case 9: // 勿忘我
        art=line("M55 113 Q45 76 54 37 M52 79 Q24 60 28 40 M54 66 Q78 48 83 27")+leaves([[30,58,-40,5,12],[66,73,40,5,12],[45,94,-25,5,12]]);
        for(const [x,y] of [[24,36],[36,29],[53,30],[63,19],[79,27],[87,38],[43,47]])art+=radial(x,y,bloom("#9FB7D0"),5,4,3.2,3.5,"#D9C181");break;
      case 10: // 蕨类
        for(const k of [-1,0,1]){art+=line(`M55 113 Q${55+k*22} 61 ${55+k*29} ${22+Math.abs(k)*17}`,1.5);for(let j=0;j<7;j++){const x=55+k*(7+j*3),y=94-j*10+Math.abs(k)*3;art+=`<g transform="translate(${x} ${y}) rotate(${k*22})">${ellipse(-7,-2,9-j*.65,3.2,25,s.leaf)}${ellipse(7,-5,9-j*.65,3.2,-25,mix(s.leaf,s.dark,.28))}</g>`;}}break;
      case 11: // 小苍兰
        art=line("M55 113 Q47 61 66 30 M66 30 Q80 25 94 17")+path("M55 111 Q25 80 31 45 Q48 70 55 111Z",s.leaf)+path("M55 105 Q72 69 81 57 Q78 84 55 105Z",s.leaf);
        for(const [x,y] of [[63,32],[75,27],[86,23],[94,17]])art+=path(`M${x-6} ${y+5} Q${x-10} ${y-9} ${x} ${y-7} Q${x+13} ${y-9} ${x+8} ${y+3}Z`,bloom("#DFCEA0"),"#C9B788",.6);break;
    }
    // Growth marks are additive and driven only by explicit stored history operations.
    // The season and the plant ID do not affect the count.
    const history=Array.isArray(record?.history)?record.history:[];
    const live=v=>v.active!==false&&v.active!==0;
    const revisions=history.filter(v=>Number(v.version)>1&&v.operation==="write"&&live(v)).length;
    const merges=history.filter(v=>v.operation==="merge"&&live(v)).length;
    for(let n=0;n<Math.min(revisions,5);n++){const side=n%2?-1:1,y=101-n*8,x=55+side*(9+n*2);art+=line(`M55 ${y+5} Q${x} ${y+3} ${x} ${y}`, .85)+ellipse(x,y-3,4,7,side*42,"#C0D2A4",s.dark,.45);}
    if(merges)art+=line("M55 113 Q83 101 92 72",1.5)+ellipse(83,89,5,10,45,s.leaf)+ellipse(92,72,5,10,28,s.leaf);
    // Same coordinate system as the original gardenArt().plant(): base (0,0), approx. 140 units tall.
    return `<g transform="scale(1.23) translate(-55 -113)">${art}</g>`;
  }
  function landscape(records,seasonIndex=3,year=2026,selectedId=null) {
    const s=seasons[seasonIndex]||seasons[3], y=Number.isInteger(Number(year))?Number(year):"";
    const shown=records.slice(0,2);
    let scene=`<rect width="340" height="350" rx="16" fill="${s.bg}"/><path d="M15 332 V157 A155 140 0 0 1 325 157 V332 M23 332 V157 A147 132 0 0 1 317 157 V332" fill="none" stroke="#9EAE9C" stroke-width=".9"/><circle cx="170" cy="84" r="34" fill="#F8F0D6" stroke="#D1C6A5" stroke-width=".8"/><path d="M170 42 V31 M170 126 V137 M128 84 H117 M212 84 H223" stroke="#C6B88E" stroke-width=".8"/><text x="170" y="81" text-anchor="middle" font-size="16" font-family="Georgia,serif" fill="#8A9277">${y}</text><text x="170" y="95" text-anchor="middle" font-size="6" letter-spacing="2" fill="#999D83">GROWING</text><path d="M0 252 Q80 191 169 257 Q255 192 340 242 V350 H0Z" fill="${s.ground}" opacity=".3"/><path d="M0 279 Q95 238 173 270 Q250 249 340 276 V350 H0Z" fill="${s.ground}" opacity=".4"/><path d="M152 350 Q210 312 168 284 Q149 273 174 252" fill="none" stroke="#EDE3CD" stroke-width="21"/><path d="M152 350 Q210 312 168 284 Q149 273 174 252" fill="none" stroke="#C5BEA8" stroke-dasharray="2 7" stroke-width="1"/>`;
    for(const x of [35,53,288,304]) scene+=`<path d="M${x} 282 Q${x-3} 247 ${x+4} 216 M${x} 264 q-19 -5 -16 -20 q14 2 16 20 M${x} 248 q16 -3 17 -17 q-14 0 -17 17" fill="${s.leaf}" stroke="${s.leaf}" stroke-width=".8" opacity=".45"/>`;
    shown.forEach((r,i)=>{const x=shown.length===1?170:104+i*132;scene+=`<g transform="translate(${x} 281)" opacity="${selectedId===null||String(r.id)===String(selectedId)?1:.72}">${String(r.id)===String(selectedId)?'<ellipse cy="8" rx="55" ry="17" fill="#F7EBD0" stroke="#B6AA8B" stroke-width=".8" stroke-dasharray="3 3"/>':""}<ellipse rx="42" ry="10" fill="#829480" opacity=".18"/>${plant(r,seasonIndex)}<path d="M-16 3 H16 L12 23 H-12Z" fill="#8C9F8B" stroke="#899780" stroke-width=".6"/><text y="17" text-anchor="middle" font-size="9" fill="#FFFDF2">0${i+1}</text></g>`;});
    for(let i=0;i<22;i++){const x=17+i*14,y=310+i%4*7;scene+=`<path d="M${x} ${y} q-4 -8 -8 -9 m8 9 q3 -9 8 -11" stroke="#819C83" stroke-width=".65" fill="none"/><circle cx="${x}" cy="${y-4}" r="1.4" fill="${i%2?"#F8EFDA":"#D5BFA0"}"/>`;}
    return svg(scene,"0 0 340 350");
  }
  function portrait(record,seasonIndex=3){return svg(`<circle cx="60" cy="52" r="44" fill="#F7F5EB" stroke="#C7D2C0" stroke-width=".6"/><g transform="translate(60 100) scale(.57)">${plant(record,seasonIndex)}</g><path d="M39 103 H81" stroke="#B2BFA9" stroke-width=".8"/>`,"0 0 120 110");}
  function specimen(){return svg(`<rect x="5" y="3" width="55" height="72" rx="3" fill="#F9F4E8" stroke="#C8B99D"/><rect x="9" y="7" width="47" height="64" fill="none" stroke="#DDCFB8" stroke-width=".7"/><path d="M23 60 Q37 44 43 15" stroke="#9D9477" fill="none"/><path d="M25 57 Q5 28 43 15 Q59 43 25 57Z" fill="#C2AD83" stroke="#AC9973" stroke-width=".8"/><path d="M25 57 L43 15 M31 43 L20 30 M34 37 L48 29 M29 47 L42 44" stroke="#958465" stroke-width=".7" fill="none"/><path d="M17 65 H48" stroke="#C7BAA0"/>`,"0 0 65 78");}
  return {seasons,landscape,portrait,specimen};
}
function mountCoreGarden(root, records, restore, state) {
  const art = gardenArt();
  const $=id=>root.querySelector("#"+id);
  const node = memoryElement;
  const btn=(text,onClick,pressed)=>{const b=node("button","",text);b.type="button";if(pressed!==undefined)b.setAttribute("aria-pressed",String(pressed));b.onclick=onClick;return b;};
  const dates=r=>{const d=new Date(r.created_at || NaN);return Number.isNaN(d.valueOf())?null:d;};
  const dateLabel = value => coreDateLabel(value, coreDayFormat);
  const plantDate = new Intl.DateTimeFormat("zh-CN", {month:"long", day:"numeric"});
  const years=[...new Set(records.map(dates).filter(Boolean).map(d=>d.getFullYear()))].sort((a,b)=>b-a);
  const ordered = [...records].sort((a,b) =>
    (dates(a)?.valueOf() ?? Infinity) - (dates(b)?.valueOf() ?? Infinity) || a.id - b.id);
  const living = ordered.filter(r => r.active);
  const archived = ordered.filter(r => !r.active);
  const newest = living.filter(dates).at(-1) ?? archived.filter(dates).at(-1);
  const initial = newest ? dates(newest) : new Date();
  let year = state?.year ?? initial.getFullYear(), month = state?.month ?? initial.getMonth() + 1;
  let season = state?.season ?? art.seasons.findIndex(s => s.months.includes(initial.getMonth()+1));
  let query = state?.query ?? "", selected = state?.selected ?? null;
  if (!years.includes(year)) years.unshift(year);
  $("garden-search").value = query;
  const onRestore = () => restore({year,month,season,query,selected,indexPage,archivePage});
  let refreshArt;
  let indexPage = state?.indexPage ?? 0, archivePage = state?.archivePage ?? 0;
  function pageItems(items, page, pageSize, target, change) {
    const count = Math.max(1, Math.ceil(items.length / pageSize));
    page = Math.min(page, count - 1);
    const prev = btn("上一页", () => change(page - 1));
    const next = btn("下一页", () => change(page + 1));
    prev.disabled = page === 0;
    next.disabled = page === count - 1;
    target.replaceChildren(...(count > 1 ? [prev, node("small", "", (page + 1) + " / " + count), next] : []));
    return {page, items: items.slice(page * pageSize, (page + 1) * pageSize)};
  }
  for(const y of years){const o=node("option","",String(y)+" 年");o.value=String(y);$("garden-year").append(o);}
  $("garden-year").onchange=e=>{year=Number(e.target.value);month=0;indexPage=0;selected=null;render();};
  $("garden-search").oninput=e=>{query=e.target.value.trim();indexPage=0;archivePage=0;selected=null;render();};
  const match=r=>!query||String(r.content||"").toLocaleLowerCase().includes(query.toLocaleLowerCase());
  function render(){
    const active = living.filter(r => match(r) && (query || !dates(r) ||
      (dates(r).getFullYear() === year && (!month || dates(r).getMonth()+1 === month))));
    const index = pageItems(active, indexPage, 4, $("garden-index-pages"), page => {
      indexPage = page;
      render();
    });
    indexPage = index.page;
    $("garden-year").value = String(year);
    const drawLandscape = () => {
      $("garden-scene").style.background = art.seasons[season].bg;
      $("garden-landscape").innerHTML = art.landscape(living, season, year, selected);
    };
    drawLandscape();
    const seasonButtons = art.seasons.map((s,i) => {
      const button = btn("", () => {
        season = i;
        seasonButtons.forEach((control, j) => control.setAttribute("aria-pressed", String(i === j)));
        drawLandscape();
        for (const [record, pic] of portraits) pic.innerHTML = art.portrait(record, season);
      }, i === season);
      button.append(node("strong","",s.name),node("small","",s.en));
      return button;
    });
    $("garden-seasons").replaceChildren(...seasonButtons);
    $("garden-months").replaceChildren(...Array.from({length:12},(_,i) => {
      const m = i+1;
      const count = living.filter(r => dates(r)?.getFullYear() === year && dates(r).getMonth()+1 === m).length;
      return btn(String(m).padStart(2,"0")+(count?" ·":""), () => {
        month = month === m ? 0 : m;
        indexPage = 0;
        selected = null;
        render();
      }, m === month);
    }));
    $("garden-index-title").textContent = query ? "搜索结果" : "生长图鉴";
    $("garden-count").textContent=active.length+" 条认知"+(query?" · 跨年月":month?" · "+year+" 年 "+month+" 月":" · "+year+" 年");
    $("garden-index").replaceChildren();
    const portraits = new Map();
    for (const record of index.items) {
      const button = btn("", () => {
        selected = record.id;
        for (const plant of $("garden-index").children) {
          plant.setAttribute("data-observed", String(plant === button));
        }
        drawLandscape();
        openCoreObservation(record, button, onRestore);
      });
      button.className = "garden-plant";
      button.setAttribute("aria-haspopup", "dialog");
      button.setAttribute("data-observed", String(record.id === selected));
      const picture = node("div");
      picture.innerHTML = art.portrait(record, season);
      portraits.set(record, picture);
      button.append(picture, node("small", "", coreDateLabel(record.created_at, plantDate)),
        node("strong", "", record.content), node("small", "", "查看植物手记"));
      $("garden-index").append(button);
    }
    if (!index.items.length) {
      $("garden-index").append(node("p", "garden-empty", "此索引暂无匹配的认知"));
    }
    renderArchive();
    refreshArt = record => {
      if (portraits.has(record)) portraits.get(record).innerHTML = art.portrait(record, season);
      if (living.indexOf(record) < 2) drawLandscape();
    };
  }
  function renderArchive() {
    const past = archived.filter(match);
    const archive = pageItems(past, archivePage, 8, $("garden-archive-pages"), page => {
      archivePage = page;
      renderArchive();
    });
    archivePage = archive.page;
    $("garden-archive-list").replaceChildren(...archive.items.map(record => {
      const entry = node("details", "archive-entry");
      entry.append(node("summary", "", dateLabel(record.created_at)), coreMemoryCard(record, onRestore));
      return entry;
    }));
    if (!past.length) $("garden-archive-list").append(node("p", "garden-empty", "暂无匹配的归档认知"));
  }
  $("garden-specimen").innerHTML=art.specimen();
  render();
  const pending = records.filter(record => record.active && record.version > 1);
  let next = 0;
  for (let worker = 0; worker < Math.min(4, pending.length); worker++) {
    void (async () => {
      while (root.isConnected && next < pending.length) {
        const record = pending[next++];
        try {
          await loadCoreHistory(record);
          refreshArt(record);
        } catch {
          // Keep base artwork when the version history is unavailable.
        }
      }
    })();
  }
}

async function loadCoreLibrary(list, state) {
  const loading = memoryElement("p", "muted", "正在读取核心认知…");
  list.replaceChildren(loading);
  let garden;
  try {
    const {items} = await memoryCenterRequest("core");
    if (loading.parentNode !== list) return;
    const fragment = document.querySelector("#coreGardenTemplate").content.cloneNode(true);
    garden = fragment.querySelector(".garden");
    list.replaceChildren(fragment);
    mountCoreGarden(garden, items, next => {
      if (garden.parentNode === list) void loadCoreLibrary(list, next);
    }, state);
  } catch (error) {
    if ((garden ?? loading).parentNode === list) {
      list.replaceChildren(memoryElement("p", "memory-error", error.message));
    }
  }
}

async function loadMemoryLibrary(append = false) {
  if (append && !libraryCursor) return;
  const request = ++libraryRequest;
  const list = document.querySelector("#memoryLibraryList");
  const status = document.querySelector("#memoryLibraryStatus");
  libraryMore.disabled = true;
  if (!append) {
    libraryQuery = librarySearch.elements.query.value.trim();
    libraryCursor = null;
    libraryMonths.clear();
    list.replaceChildren();
    await mind.loadRegistry();
    if (request !== libraryRequest) return;
  }
  const params = new URLSearchParams({ query: libraryQuery, category: mind.category, layer: mind.layer });
  if (libraryCursor) params.set("before_id", libraryCursor);
  status.textContent = "正在读取长期记忆…";
  try {
    const { items, next_cursor: next } = await memoryCenterRequest("library?" + params);
    if (request !== libraryRequest) return;
    for (const item of items) {
      const date = mind.dayLabel(item.occurred_at || item.created_at);
      const card = memoryElement("button", "memory-record mind-card mind-memory-card");
      card.type = "button"; card.dataset.layer = item.layer || "";
      card.dataset.day=date;
      card.classList.toggle("mind-dream-card",item.memory_type==="dream");
      const color=mind.moodColor(item.mood);
      card.style.setProperty("--mind-accent",color);
      const head=memoryElement("span","mind-memory-head");
      const dot=memoryElement("span","mind-mood-dot");dot.style.background=color;
      head.append(dot,memoryElement("span","",rockTypeLabel(item)+(item.mood?" · "+mind.label(item.mood):"")));
      if(item.intensity!=null)head.append(memoryElement("span","mind-intensity","强度 "+item.intensity+"/10"));
      if(item.pinned)head.append(memoryElement("span","mind-pin","钉选"));
      const foot=memoryElement("span","mind-memory-foot"),weight=memoryElement("span","mind-weight"),bar=document.createElement("progress");
      bar.max=1;bar.value=Math.max(0,Math.min(1,Number(item.weight??.5)));bar.setAttribute("aria-label","记忆权重");
      weight.append(bar,memoryElement("span","",bar.value.toFixed(2)));
      foot.append(weight,memoryElement("span","","浮起 "+(item.surface_count||0)+" 次"));
      card.append(head,...(item.title?[memoryElement("strong","mind-entry-title",item.title)]:[]),
        memoryElement("span","memory-source-text mind-memory-prose",item.excerpt||""),
        memoryElement("span","mind-entry-date",formatMemoryTime(item.occurred_at||item.created_at)),foot);
      if(item.memory_type==="dream")card.append(memoryElement("span","mind-dream-open","翻开全文 ›"));
      card.addEventListener("click", () => openLibraryMemory(item.id, card));
      const timestamp = new Date(item.occurred_at || item.created_at || NaN);
      const month = Number.isNaN(timestamp.valueOf()) ? -Infinity
        : timestamp.getFullYear() * 12 + timestamp.getMonth();
      if (!libraryMonths.has(month)) {
        const section = memoryElement("section", "mind-library-month");
        section.append(memoryElement("h3", "mind-date-heading",
          month === -Infinity ? "日期未记录" : libraryMonthFormat.format(timestamp)));
        const following = [...libraryMonths.keys()].filter(key => key < month).sort((a,b) => b-a)[0];
        list.insertBefore(section, libraryMonths.get(following) ?? null);
        libraryMonths.set(month, section);
      }
      const section = libraryMonths.get(month);
      card.dataset.timestamp = String(timestamp.valueOf());
      const following = [...section.children].slice(1).find(node =>
        Number(node.dataset.timestamp) < timestamp.valueOf());
      section.insertBefore(card, following ?? null);
    }
    libraryCursor = next;
    status.textContent = list.querySelector(".mind-memory-card") ? "" : "这一层暂时没有记录。";
  } catch (error) {
    if (request === libraryRequest) status.textContent = error.message;
  } finally {
    if (request === libraryRequest) {
      libraryMore.disabled = !libraryCursor;
      libraryMore.classList.toggle("hidden", !libraryCursor);
    }
  }
}

async function openLibraryMemory(id, opener) {
  beginMemoryDetail("长期记忆", opener);
  const stage = memoryElement("div", "memory-library-detail");
  stage.append(memoryElement("p", "muted", "正在读取完整正文…"));
  memoryDetailBody.replaceChildren(stage);
  await showLibraryRecord(stage, id);
}

async function showLibraryRecord(stage, id) {
  try {
    const record = await memoryCenterRequest("library/" + id);
    if (!stage.isConnected) return;
    renderLibraryRecord(stage, record);
  } catch (error) {
    if (stage.isConnected) stage.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

function renderLibraryRecord(stage, record) {
  const actions = memoryElement("div", "memory-panel-actions");
  const status = memoryElement("p", "memory-error");
  status.setAttribute("role", "status");
  for (const [key, label] of [["pinned", record.pinned ? "取消钉选" : "钉选"], ["archived", record.archived ? "恢复" : "归档"]]) {
    const button = memoryElement("button", "secondary-button", label);
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await memoryCenterRequest("library/" + record.id + "/management?" + new URLSearchParams({[key]: !record[key]}), "PATCH");
        await showLibraryRecord(stage, record.id);
        loadMemoryLibrary();
      } catch (error) { status.textContent = error.message; button.disabled = false; }
    });
    actions.append(button);
  }
  stage.replaceChildren(memoryFacts([
    ["类型", rockTypeLabel(record)],
    ["地层", ({pinned:"钉选",active:"活跃",faded:"淡了",sleeping:"沉睡",archived:"归档"})[record.layer] || ""],
    ["浮现次数", record.surface_count || 0],
    ["情绪", record.mood ? mind.label(record.mood) : "未记录"],
    ...(record.intensity == null ? [] : [["情绪强度", record.intensity]]),
    ...(record.weight == null ? [] : [["重要度", record.weight]]),
    ...(record.pinned == null ? [] : [["置顶", record.pinned ? "是" : "否"]]),
    ...(record.title ? [["标题", record.title]] : []),
    ["原始日期", record.occurred_at || record.created_at],
    ["来源系统", record.source || ""],
  ]), memoryTextBlock("完整正文", record.content), actions, status);
  for (const [key, label] of [["sources", "原话证据"], ["revisions", "历史版本"]]) {
    const group = memoryElement("details", "memory-item");
    group.append(memoryElement("summary", "", label + " · " + record[key].length));
    if (!record[key].length) group.append(memoryElement("p", "muted", "暂无记录"));
    for (const entry of record[key]) {
      const item = entry && typeof entry === "object" ? entry : {};
      const text = item.text ?? item.content ?? item.body_md ?? item.source?.content ?? (typeof entry === "string" ? entry : "");
      const sourceId = item.message_id ?? item.ref ?? item.source?.id ?? item.id;
      const title = [item.role === "user" ? "Sienna" : item.role === "assistant" ? "Lucien" : "",
        sourceId == null ? "" : "#" + sourceId, item.conversation_id, item.changed_at ?? item.occurred_at].filter(Boolean).join(" · ");
      if (text) group.append(memoryTextBlock(title || label, text));
      const original = memoryElement("details", "memory-readable-raw");
      original.append(memoryElement("summary", "", "来源与记录字段"),
        memoryTextBlock("原始记录", JSON.stringify(entry, null, 2)));
      group.append(original);
    }
    stage.append(group);
  }
}

librarySearch?.addEventListener("submit", event => {
  event.preventDefault();
  loadMemoryLibrary();
});
libraryMore?.addEventListener("click", () => loadMemoryLibrary(true));
document.querySelector("#newLibraryMemory")?.classList.add("hidden");

const mind = createMindUI({
  api: API, headers: auth, formatTime: formatMemoryTime,
  openLibrary: openLibraryMemory, reloadLibrary: () => loadMemoryLibrary(),
  refreshModelPickerSettings, renderTextModelSelect, textModelSelection,
  showDialog: (dialog, source) => showSurfaceDialog(dialog, source),
  closeDialog: dialog => closeSurfaceDialog(dialog),
});
document.querySelector("#mindSearch")?.addEventListener("submit",e=>{e.preventDefault();showMemoryPage("library",{query:e.currentTarget.elements.query.value.trim()});});

const mindMenu = document.querySelector("#mindMenu");
mindMenu?.addEventListener("keydown", event => {
  if (event.key !== "Escape" || !mindMenu.open) return;
  event.preventDefault();
  mindMenu.open = false;
  mindMenu.querySelector("summary").focus();
});
document.addEventListener("click", event => {
  if (mindMenu?.open && !mindMenu.contains(event.target)) mindMenu.open = false;
});
document.querySelector("#openConversationSummary")?.addEventListener("click", () => {
  if (mindMenu) mindMenu.open = false;
});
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
/* Local-only usage analytics: query lightweight metrics aggregates, never message text. */
let usageStatsRequest = 0;
const usageModelFilter = document.querySelector("#statsModelFilter");
const usagePeriod = document.querySelector("#statsPeriod");

const usageSourceFilter = document.querySelector("#statsSourceFilter");
const usageConnectionFilter = document.querySelector("#statsConnectionFilter");
const usageSources = {
  chat: "普通聊天", legacy_chat: "历史聊天统计", summary_auto: "自动摘要",
  summary_manual: "手动摘要", summary_preview: "摘要预览",
  memory_auto: "自动记忆整理", memory_manual: "手动记忆整理",
  dream_auto: "自动梦境", dream_manual: "手动梦境", hook: "Hook 判断",
  embedding: "检索向量（Embedding）", rerank: "重排（Rerank）",
  embedding_index: "后台向量索引", embedding_index_manual: "手动向量索引",
  reading_auto: "共读主动发言", reading_reconcile: "共读草稿判断",
};
if (usageSourceFilter) {
  for (const [value, label] of Object.entries(usageSources)) {
    usageSourceFilter.add(new Option(label, value));
  }
}

function usagePanelMessage(element, message) {
  element.replaceChildren();
  const note = document.createElement("p");
  note.className = "stats-empty";
  note.textContent = message;
  element.append(note);
}
function usageTile(name, value) {
  const tile = document.createElement("div");
  tile.className = "stats-tile";
  const label = document.createElement("small");
  label.textContent = name;
  const number = document.createElement("strong");
  number.textContent = value;
  tile.append(label, number);
  return tile;
}
let codexQuotaRequested = false;
const codexQuotaButton = document.querySelector("#refreshCodexQuota");
async function refreshCodexQuota() {
  if (codexQuotaButton.disabled) return;
  codexQuotaRequested = true;
  codexQuotaButton.disabled = true;
  const target = document.querySelector("#codexQuotaWindows");
  const status = document.querySelector("#codexQuotaStatus");
  status.textContent = "正在读取额度…";
  try {
    const response = await fetch(API + "/app/codex-rate-limits");
    if (!response.ok) throw new Error("额度接口暂不可用");
    const result = await response.json();
    target.replaceChildren();
    for (const window of result.windows || []) {
      const row = document.createElement("div");
      row.className = "stats-model-row";
      const head = document.createElement("div");
      head.className = "stats-model-head";
      const title = document.createElement("strong");
      const mins = window.duration_minutes;
      const duration = Number.isFinite(mins) && mins > 0
        ? (mins % 1440 === 0 ? mins / 1440 + " 天" : mins % 60 === 0 ? mins / 60 + " 小时" : mins + " 分钟")
        : (window.kind === "primary" ? "主要窗口" : "次要窗口");
      title.textContent = window.name + " · " + duration;
      const amount = document.createElement("span");
      amount.textContent = "已用 " + usagePercent(window.used_percent) + " · 剩余 " + usagePercent(window.remaining_percent);
      head.append(title, amount);
      row.append(head);
      if (Number.isFinite(window.used_percent)) {
        const track = document.createElement("div");
        track.className = "stats-bar";
        const fill = document.createElement("i");
        fill.style.width = window.used_percent + "%";
        track.append(fill);
        row.append(track);
      }
      const reset = document.createElement("small");
      reset.className = "stats-model-detail";
      reset.textContent = "重置时间 " + (Number.isFinite(window.resets_at)
        ? usageTime(new Date(window.resets_at * 1000).toISOString(), true) : "未提供");
      row.append(reset);
      target.append(row);
    }
    status.textContent = (target.childElementCount ? "" : "渠道未提供额度窗口 · ") + "更新于 " + usageTime(result.updated_at, true);
  } catch (error) {
    target.replaceChildren();
    status.textContent = "读取失败：" + error.message;
  } finally {
    codexQuotaButton.disabled = false;
  }
}
codexQuotaButton.addEventListener("click", refreshCodexQuota);

function usageModelName(provider, model) {
  const label = ROUTES.find(([id]) => id === provider)?.[1] || provider || "未知通道";
  return model ? label + " · " + model : label + " · 未报告模型名";
}
function usageCacheRate(row) {
  return Number.isFinite(row?.cache_hit_percent) ? row.cache_hit_percent.toFixed(row.thread ? 2 : 1) + "%" : "未提供";
}
// Date-only values are local calendar dates from the server. Use UTC arithmetic
// here only to advance YYYY-MM-DD keys without browser DST shifts.
const usageDate = day => new Date(day + "T12:00:00Z");
const usageDayKey = date => date.toISOString().slice(0, 10);
function usageShiftDay(day, delta) {
  const date = usageDate(day);
  date.setUTCDate(date.getUTCDate() + delta);
  return usageDayKey(date);
}
function usageDenseDays(rows, startDay, endDay) {
  if (!startDay || !endDay || startDay > endDay) return [];
  const byDay = new Map(rows.map(item => [item.day, item]));
  const all = [];
  for (let day = startDay; day <= endDay; day = usageShiftDay(day, 1)) {
    all.push(byDay.get(day) || { day, replies: 0, cache_hit_percent: null, avg_elapsed_ms: null });
  }
  return all;
}
function usageDailyLine(target, rows, field, format, fixedMax = 0) {
  target.replaceChildren();
  const points = rows.map((row, index) => {
    const value = row[field];
    return { date: row.day, index, value: Number.isFinite(value) ? value : null };
  });
  const available = points.filter(point => point.value !== null);
  if (!available.length) return usagePanelMessage(target, "所选时间内尚无可用数据。");
  const max = fixedMax || Math.max(1, ...available.map(point => point.value));
  const w = 540, h = 190, left = 42, right = 12, top = 18, bottom = 38;
  const plotWidth = w - left - right, plotHeight = h - top - bottom;
  const spaceX = index => left + plotWidth * index / Math.max(1, points.length - 1);
  const spaceY = value => top + plotHeight * (1 - value / max);
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 540 190");
  svg.setAttribute("class", "stats-chart");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "每日" + (field === "cache_hit_percent" ? "缓存命中率" : "调用耗时") + "趋势");
  const node = (name, attrs, value) => {
    const item = document.createElementNS(ns, name);
    for (const [key, val] of Object.entries(attrs)) item.setAttribute(key, String(val));
    if (value != null) item.textContent = value;
    svg.append(item);
    return item;
  };
  for (let step = 0; step <= 4; step++) {
    const v = max * step / 4;
    const y = spaceY(v);
    node("line", { x1: left, y1: y, x2: w-right, y2: y, stroke: "#d9e5ef", "stroke-width": 1 });
    node("text", { x: left-7, y: y+4, "text-anchor": "end", class: "stats-chart-label" }, format(v));
  }
  let path = "";
  let previous = -2;
  for (const point of available) {
    path += (point.index === previous + 1 ? " L" : " M") + spaceX(point.index).toFixed(2) + "," + spaceY(point.value).toFixed(2);
    previous = point.index;
  }
  node("path", { d: path, fill: "none", stroke: "#639bcc", "stroke-width": 3, "stroke-linecap": "round", "stroke-linejoin": "round" });
  for (const point of available) {
    const circle = node("circle", { cx: spaceX(point.index), cy: spaceY(point.value), r: 3.5, fill: "#fff", stroke: "#6097c5", "stroke-width": 2 });
    const tip = document.createElementNS(ns, "title");
    tip.textContent = point.date + " · " + format(point.value);
    circle.append(tip);
  }
  const first = rows[0]?.day || "";
  const last = rows[rows.length - 1]?.day || "";
  node("text", { x: left, y: h-9, class: "stats-chart-label" }, first.slice(5));
  node("text", { x: w-right, y: h-9, "text-anchor": "end", class: "stats-chart-label" }, last.slice(5));
  target.append(svg);
}
function usageModelBreakdown(target, models) {
  target.replaceChildren();
  if (!models.length) return usagePanelMessage(target, "暂无模型统计。");
  const max = Math.max(1, ...models.map(item => item.replies || 0));
  for (const item of models) {
    const row = document.createElement("div");
    row.className = "stats-model-row";
    const head = document.createElement("div");
    head.className = "stats-model-head";
    const title = document.createElement("strong");
    title.textContent = usageModelName(item.provider_id, item.model_id);
    const count = document.createElement("span");
    count.textContent = usageNumber(item.replies) + " 条记录";
    head.append(title, count);
    const track = document.createElement("div");
    track.className = "stats-bar";
    const fill = document.createElement("i");
    fill.style.width = Math.max(0, Math.min(100, (item.replies || 0) / max * 100)) + "%";
    track.append(fill);
    const detail = document.createElement("div");
    detail.className = "stats-model-detail";
    const tokens = document.createElement("span");
    tokens.textContent = "输入 " + (item.input_reported ? usageNumber(item.input_tokens) : "未提供") +
      " · 输出 " + (item.output_reported ? usageNumber(item.output_tokens) : "未提供");
    const cache = document.createElement("span");
    cache.textContent = "缓存 " + usageCacheRate(item);
    detail.append(tokens, cache);
    row.append(head, track, detail);
    target.append(row);
  }
}
function usageActivityHeatmap(target, data, startDay, endDay, period, timeZone) {
  target.replaceChildren();
  if (!data.length || !startDay || !endDay) return usagePanelMessage(target, "暂无记录活跃记录。");
  const byDay = new Map(data.map(item => [item.day, item.replies]));
  // As in Jude, the heatmap is a compact calendar of weeks. For "all"
  // statistics, keep the heatmap to the latest year (totals remain all-time).
  const totalDays = period === 0 ? 365 : Math.min(period, 365);
  const chartStart = usageShiftDay(endDay, -(totalDays - 1));
  const gridStart = usageShiftDay(chartStart, -usageDate(chartStart).getUTCDay());
  const weekEnd = usageShiftDay(endDay, 6 - usageDate(endDay).getUTCDay());
  const weeks = Math.floor((usageDate(weekEnd) - usageDate(gridStart)) / 86400000 / 7) + 1;

  const layout = document.createElement("div");
  layout.className = "stats-heatmap-layout";
  const weekdays = document.createElement("div");
  weekdays.className = "stats-heatmap-weekdays";
  for (const label of ["日", "一", "二", "三", "四", "五", "六"]) {
    const item = document.createElement("span");
    item.textContent = label;
    weekdays.append(item);
  }
  const scroller = document.createElement("div");
  scroller.className = "stats-heatmap-scroll";
  scroller.setAttribute("aria-label", "按周滚动查看每日记录");
  const calendar = document.createElement("div");
  calendar.className = "stats-heatmap-calendar";
  const months = document.createElement("div");
  months.className = "stats-heatmap-months";
  const grid = document.createElement("div");
  grid.className = "stats-heatmap";

  for (let week = 0; week < weeks; week++) {
    const start = usageShiftDay(gridStart, week * 7);
    const month = document.createElement("span");
    for (let dayIndex = 0; dayIndex < 7; dayIndex++) {
      const date = usageShiftDay(start, dayIndex);
      if (date.slice(8) === "01") {
        month.textContent = date.slice(5, 7) === "01" ? date.slice(0, 4) : Number(date.slice(5, 7)) + "月";
        break;
      }
    }
    months.append(month);
    const column = document.createElement("div");
    column.className = "stats-heatmap-week";
    for (let dayIndex = 0; dayIndex < 7; dayIndex++) {
      const date = usageShiftDay(start, dayIndex);
      const square = document.createElement("span");
      if (date < chartStart || date > endDay) {
        square.className = "stats-heatmap-outside";
        square.setAttribute("aria-hidden", "true");
      } else {
        const count = byDay.get(date) || 0;
        square.dataset.level = String(count === 0 ? 0 : count < 3 ? 1 : count < 6 ? 2 : count < 12 ? 3 : 4);
        square.title = date + " · " + count + " 条记录";
      }
      column.append(square);
    }
    grid.append(column);
  }
  calendar.append(months, grid);
  scroller.append(calendar);
  layout.append(weekdays, scroller);
  target.append(layout);
  scroller.scrollLeft = scroller.scrollWidth;
  const footnote = document.createElement("p");
  footnote.className = "stats-hint";
  footnote.textContent = "每列一周、每行一个星期几；颜色越深，记录越多。"
    + (period === 0 ? "全部记录模式只展示最近一年的热力图。" : "")
    + " 日期按 " + (timeZone || "本地时区") + " 统计。";
  target.append(footnote);
}
function usageHistoryTable(target, days) {
  target.replaceChildren();
  if (!days.length) return usagePanelMessage(target, "还没有缓存历史数据。");
  const table = document.createElement("div");
  table.className = "stats-daily-table";
  const header = document.createElement("div");
  header.className = "stats-daily-row";
  for (const text of ["日期（本地）", "缓存命中率", "有缓存统计/记录数"]) {
    const cell = document.createElement("strong");
    cell.textContent = text;
    header.append(cell);
  }
  table.append(header);
  for (const item of [...days].reverse()) {
    const row = document.createElement("div");
    row.className = "stats-daily-row";
    for (const value of [
      item.day,
      usageCacheRate(item),
      (item.cache_reported || 0) + " / " + (item.replies || 0),
    ]) {
      const cell = document.createElement("span");
      cell.textContent = String(value);
      row.append(cell);
    }
    table.append(row);
  }
  target.append(table);
}
const usageCalls = document.querySelector("#statsCalls");
const usageCallsStatus = document.querySelector("#statsCallsStatus");
const usageCallsPrev = document.querySelector("#statsCallsPrev");
const usageCallsNext = document.querySelector("#statsCallsNext");
let usageCallParams;
let usageCallPage = 1;
let usageCallsHaveMore = false;

async function loadUsageCallDetails(page) {
  const params = usageCallParams;
  if (!params || currentView() !== "stats") return;
  usageCallsPrev.disabled = usageCallsNext.disabled = true;
  usageCallsStatus.textContent = "正在读取…";
  const query = new URLSearchParams(params);
  query.set("detail_page", page);
  try {
    const response = await fetch(API + "/app/usage-stats?" + query.toString());
    if (!response.ok) throw new Error("调用明细暂时无法读取");
    const result = await response.json();
    if (params !== usageCallParams || currentView() !== "stats") return;
    usageCallPage = result.page;
    usageCallsHaveMore = result.has_more;
    usageCallsStatus.textContent = "第 " + usageCallPage + " 页";
    usageCalls.replaceChildren();
    if (!result.items.length) usagePanelMessage(usageCalls, "所选范围暂无调用记录。");
    const statuses = {
      succeeded: "成功", failed: "失败", timeout: "超时", interrupted: "中断",
      incomplete: "未完成", blocked: "已阻止", running: "进行中",
    };
    for (const item of result.items) {
      const row = document.createElement("div");
      row.className = "stats-model-row";
      const head = document.createElement("div");
      head.className = "stats-model-head";
      const model = document.createElement("strong");
      model.textContent = usageModelName(item.provider_id, item.model_id);
      const status = document.createElement("span");
      status.textContent = statuses[item.status] || "状态未知";
      head.append(model, status);
      const context = document.createElement("small");
      context.className = "stats-model-detail";
      context.textContent = [
        new Date(item.recorded_at).toLocaleString(),
        usageSources[item.source] || item.source,
        item.connection_name,
        item.thread && "对话 " + item.thread.conversation,
        item.thread && "Thread " + item.thread.state + " "
          + (item.thread.previous ? item.thread.previous + " → " : "") + item.thread.id,
        item.thread?.reason,
      ].filter(Boolean).join(" · ");
      const usage = document.createElement("small");
      usage.className = "stats-model-detail";
      const tokens = value => Number.isFinite(value) ? usageNumber(value) : "未提供";
      usage.textContent = "输入 " + tokens(item.input_tokens) + " · 输出 " + tokens(item.output_tokens)
        + " · 缓存读取 " + tokens(item.cached_input_tokens) + " · 命中 " + usageCacheRate(item)
        + " · 推理 " + tokens(item.reasoning_tokens)
        + " · " + usageSeconds(item.elapsed_ms)
        + (item.transport_retries ? " · 渠道重试 " + usageNumber(item.transport_retries) : "");
      row.append(head, context, usage);
      usageCalls.append(row);
    }
  } catch {
    if (params !== usageCallParams || currentView() !== "stats") return;
    usageCallsStatus.textContent = "调用明细读取失败";
    if (page === 1 && !usageCalls.childElementCount) {
      const retry = document.createElement("button");
      retry.className = "secondary-button";
      retry.type = "button";
      retry.textContent = "重试";
      retry.addEventListener("click", () => {
        retry.remove();
        void loadUsageCallDetails(1);
      });
      usageCalls.append(retry);
    }
  }
  usageCallsPrev.disabled = usageCallPage <= 1;
  usageCallsNext.disabled = !usageCallsHaveMore;
}

usageCallsPrev.addEventListener("click", () => void loadUsageCallDetails(usageCallPage - 1));
usageCallsNext.addEventListener("click", () => void loadUsageCallDetails(usageCallPage + 1));

async function loadUsageStats() {
  if (currentView() !== "stats") return;
  if (!codexQuotaRequested) void refreshCodexQuota();
  const token = ++usageStatsRequest;
  usageCallParams = null;
  usageCallPage = 1;
  usageCallsHaveMore = false;
  usageCalls.replaceChildren();
  usageCallsStatus.textContent = "";
  usageCallsPrev.disabled = usageCallsNext.disabled = true;
  const notice = document.querySelector("#statsNotice");
  notice.textContent = "正在读取本地统计…";
  let provider = "", model = "";
  if (usageModelFilter.value) {
    try { [provider, model] = JSON.parse(usageModelFilter.value); } catch {}
  }
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const params = new URLSearchParams({
    days: usagePeriod.value, provider, model, tz,
    source: usageSourceFilter?.value || "", connection: usageConnectionFilter?.value || "",
  });
  try {
    const response = await fetch(API + "/app/usage-stats?" + params.toString());
    if (!response.ok) throw new Error("统计接口不可用");
    const result = await response.json();
    if (token !== usageStatsRequest || currentView() !== "stats") return;
    const previousChoice = usageModelFilter.value;
    usageModelFilter.replaceChildren(new Option("全部模型", ""));
    for (const item of result.model_options || []) {
      const value = JSON.stringify([item.provider_id, item.model_id]);
      usageModelFilter.add(new Option(usageModelName(item.provider_id, item.model_id), value));
    }
    if ([...usageModelFilter.options].some(opt => opt.value === previousChoice)) usageModelFilter.value = previousChoice;
    else if (previousChoice) { usageModelFilter.value = ""; loadUsageStats(); return; }
    if (usageConnectionFilter) {
      const selected = usageConnectionFilter.value;
      usageConnectionFilter.replaceChildren(new Option("全部渠道", ""));
      for (const item of result.connection_options || []) {
        const providerLabel = ROUTES.find(([id]) => id === item.provider_id)?.[1] || item.provider_id;
        const label = item.connection_name || (item.connection_id.endsWith(":legacy") ? "历史连接未记录" : "默认连接");
        usageConnectionFilter.add(new Option(`${providerLabel} · ${label}`, item.connection_id));
      }
      if ([...usageConnectionFilter.options].some(opt => opt.value === selected)) usageConnectionFilter.value = selected;
      else if (selected) { loadUsageStats(); return; }
    }
    const summary = result.summary || {};
    notice.textContent = "已有 " + usageNumber(result.historical_conversations) + " 个会话、" + usageNumber(result.historical_messages) +
      " 条历史消息。每日统计按 " + (result.time_zone || tz) + " 的本地日期汇总。";
    const tiles = document.querySelector("#statsSummary");
    tiles.replaceChildren(
      usageTile("模型调用尝试", usageNumber(summary.attempts)),
      usageTile("成功调用", usageNumber(summary.succeeded_attempts)),
      usageTile("失败调用", usageNumber(summary.failed_attempts)),
      usageTile("历史回复记录", usageNumber(summary.historical_replies)),
      usageTile("已记录任务", usageNumber(summary.tasks)),
      usageTile("渠道重试", usageNumber(summary.transport_retries)),
      usageTile("已报告输入 Token", summary.input_reported ? usageNumber(summary.input_tokens) : "未提供"),
      usageTile("已报告输出 Token", summary.output_reported ? usageNumber(summary.output_tokens) : "未提供"),
      usageTile("缓存 Token", summary.cache_reported ? usageNumber(summary.cached_tokens) : "未提供"),
      usageTile("总体缓存命中", usageCacheRate(summary)),
      usageTile("平均成功耗时", usageSeconds(summary.avg_elapsed_ms)),
      usageTile("有缓存统计的记录", usageNumber(summary.cache_reported)),
    );
    const calendarDays = usageDenseDays(result.days || [], result.start_day, result.end_day);
    usageDailyLine(document.querySelector("#statsCacheTrend"), calendarDays, "cache_hit_percent", n => n.toFixed(0) + "%", 100);
    usageDailyLine(document.querySelector("#statsLatencyTrend"), calendarDays.map(item => ({
      ...item, elapsed_seconds: Number.isFinite(item.avg_elapsed_ms) ? item.avg_elapsed_ms / 1000 : null,
    })), "elapsed_seconds", n => n.toFixed(1) + "s");
    usageModelBreakdown(document.querySelector("#statsModelSplit"), result.models || []);
    usageActivityHeatmap(document.querySelector("#statsActivity"), result.days || [],
      result.start_day, result.end_day, Number(usagePeriod.value), result.time_zone);
    usageHistoryTable(document.querySelector("#statsCacheHistory"), result.days || []);
    usageCallParams = params;
    void loadUsageCallDetails(1);
  } catch (error) {
    if (token === usageStatsRequest) notice.textContent = "读取失败：" + error.message;
  }
}
usagePeriod.addEventListener("change", loadUsageStats);
usageModelFilter.addEventListener("change", loadUsageStats);
usageSourceFilter?.addEventListener("change", loadUsageStats);
usageConnectionFilter?.addEventListener("change", loadUsageStats);
document.querySelector("#statsBack").addEventListener("click",()=>navigationBack(()=>go("settings",{category:"advanced"})));
const DRAWER_BACKDROP_OPACITY = .1;
let drawerSettleTimer;
let conversationListSignature = null;
let conversationRefreshId = 0;
let conversationItems = null;
const activeConversationList = document.querySelector("#activeConversationList");
const archivedConversationList = document.querySelector("#archivedConversationList");
const archivedConversationCount = document.querySelector("#archivedConversationCount");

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

function imageThumbnailUrl(url) {
  // Uploaded images have immutable random filenames; keep external URLs unchanged.
  return /\/relay\/uploads\/[a-f0-9-]+\.(png|jpe?g|webp|gif)$/i.test(url)
    ? url + "/thumbnail" : url;
}

function openImageViewer(url, alt, allUrls = [url], startIndex = 0, collectionItems = null) {
  const overlay = document.createElement("div");
  overlay.className = "image-viewer";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  overlay.setAttribute("aria-label", "图片预览");
  const image = document.createElement("img");
  image.alt = alt || "图片";
  const close = document.createElement("button");
  close.type = "button";
  close.className = "image-viewer-close";
  close.textContent = "×";
  close.setAttribute("aria-label", "关闭图片");
  const save = document.createElement("a");
  save.className = "image-viewer-save";
  save.textContent = "查看原图";
  save.target = "_blank";
  save.rel = "noopener noreferrer";
  const count = document.createElement("span");
  count.className = "image-viewer-count";
  let index = startIndex;
  let caption, note, noteText, edit;
  if(collectionItems){
    overlay.classList.add("collection-photo-viewer");
    caption=collectionNode("h2","","collection-viewer-title");
    note=collectionNode("details","","collection-viewer-note");
    noteText=collectionNode("p");
    note.append(collectionNode("summary","照片背后的话"),noteText);
    edit=collectionButton("收藏详情",()=>{const item=collectionItems[index];dismiss();collectionGo(item.album_id,item.id,"image");},"collection-viewer-edit");
  }
  function show() {
    image.src = allUrls[index];
    save.href = allUrls[index];
    count.textContent = allUrls.length > 1 ? `${index + 1} / ${allUrls.length}` : "";
    image.classList.remove("zoomed");
    if(collectionItems){
      const item=collectionItems[index];
      image.alt=item.name;
      caption.textContent=item.name;
      noteText.textContent=item.thought||"还没有写下感想。";
      note.open=false;
    }
  }
  const previous = document.createElement("button");
  const next = document.createElement("button");
  previous.className = "image-viewer-prev";
  next.className = "image-viewer-next";
  previous.textContent = "‹";
  next.textContent = "›";
  previous.setAttribute("aria-label", "上一张");
  next.setAttribute("aria-label", "下一张");
  previous.hidden = next.hidden = allUrls.length < 2;
  previous.onclick = () => { index = (index + allUrls.length - 1) % allUrls.length; show(); };
  next.onclick = () => { index = (index + 1) % allUrls.length; show(); };
  image.addEventListener("dblclick", () => image.classList.toggle("zoomed"));
  let touchX = null, touchY = null;
  image.addEventListener("touchstart", e => { if (e.touches.length === 1) {touchX = e.touches[0].clientX;touchY=e.touches[0].clientY;} else touchX=null; }, {passive:true});
  image.addEventListener("touchend", e => {
    if (touchX === null || allUrls.length < 2 || image.classList.contains("zoomed")) return;
    const delta = e.changedTouches[0].clientX - touchX;
    touchX = null;
    if (Math.abs(delta) > 55 && Math.abs(delta)>Math.abs(e.changedTouches[0].clientY-touchY)) (delta > 0 ? previous : next).click();
  }, {passive:true});
  image.addEventListener("touchcancel",()=>{touchX=null;},{passive:true});
  function dismiss() { document.removeEventListener("keydown", keys); overlay.remove(); }
  function keys(e) {
    if (e.key === "Escape") dismiss();
    if (e.key === "ArrowLeft" && allUrls.length > 1) previous.click();
    if (e.key === "ArrowRight" && allUrls.length > 1) next.click();
  }
  close.onclick = dismiss;
  overlay.addEventListener("click", e => { if (e.target === overlay) dismiss(); });
  overlay.append(close, image, previous, next, count, save);
  if(collectionItems)overlay.append(caption,note,edit);
  document.body.append(overlay);
  document.addEventListener("keydown", keys);
  show();
  close.focus();
}

function appendAttachment(bubble, attachment, url) {
  if (attachment.kind !== "image") {
    const link = document.createElement("a");
    link.className = "attachment";
    link.href = url;
    link.target = "_blank";
    link.rel = "noreferrer";
    link.download = attachment.name;
    link.textContent = `附件：${attachment.name}`;
    bubble.append(link);
    return;
  }
  const image = document.createElement("img");
  image.alt = attachment.name || "图片";
  image.loading = "lazy";
  image.decoding = "async";
  const photo = bubble.classList.contains("chat-photo");
  image.addEventListener("load", () => {
    if (photo) bubble.classList.toggle("chat-photo-tall", image.naturalHeight >= image.naturalWidth * 1.9);
    if (followLatest) schedulePinToLatest();
    else updateScrollButton();
  });
  image.addEventListener("error", () => {
    if (image.src.endsWith("/thumbnail")) image.src = url; // Old or unsupported formats.
    else image.classList.add("image-load-error");
  });
  image.src = url.startsWith("blob:") ? url : imageThumbnailUrl(url);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "chat-image";
  button.dataset.cp = "none";
  button.setAttribute("aria-label", "放大查看图片");
  button.append(image);
  button.addEventListener("click", () => openImageViewer(url, attachment.name));
  bubble.append(button);
}

function htmlWorkTitle(source) {
  const match = /<title[^>]*>([\s\S]{1,320}?)<\/title>/i.exec(source);
  const title = match?.[1]?.replace(/<[^>]*>/g, "").replace(/\s+/g, " ").trim();
  return title ? title.slice(0, 120) : "互动作品";
}

function webSourceHost(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return "网页"; }
}

function webSourceIcon(source) {
  const site = webSourceHost(source.url);
  const icon = document.createElement("span");
  icon.className = "web-source-icon";
  icon.setAttribute("aria-hidden", "true");
  const fallback = () => { icon.replaceChildren(document.createTextNode((site[0] || "网").toUpperCase())); };
  if (source.site_icon) {
    const image = document.createElement("img");
    image.alt = "";
    image.loading = "lazy";
    image.referrerPolicy = "no-referrer";
    image.src = source.site_icon;
    image.addEventListener("error", fallback, { once: true });
    icon.append(image);
  } else {
    const image = document.createElement("img");
    image.alt = "";
    image.loading = "lazy";
    image.referrerPolicy = "no-referrer";
    image.src = `https://www.google.com/s2/favicons?domain=${encodeURIComponent(site)}&sz=64`;
    image.addEventListener("error", fallback, { once: true });
    icon.append(image);
  }
  return icon;
}

function webSourceDate(value) {
  if (!value) return "";
  const match = String(value).match(/^(\d{4})[-/.]?(\d{2})?[-/.]?(\d{2})?/);
  if (!match) return String(value);
  return [match[1], match[2], match[3]].filter(Boolean).join(".");
}

function openWebSources(message, source = null) {
  const items = Array.isArray(message.meta?.presentation?.sources) ? message.meta.presentation.sources : [];
  if (!items.length) return;
  const chatScrollTop = messages.scrollTop;
  const dialog = document.createElement("dialog");
  dialog.className = "model-sheet web-sources-sheet";
  dialog.setAttribute("aria-labelledby", "webSourcesTitle");
  const handleZone = document.createElement("div");
  handleZone.className = "sheet-handle-zone";
  handleZone.dataset.cp = "none";
  const handle = document.createElement("span");
  handle.className = "sheet-handle";
  handle.setAttribute("aria-hidden", "true");
  handleZone.append(handle);
  const head = document.createElement("div");
  head.className = "model-sheet-head";
  const heading = document.createElement("h2");
  heading.id = "webSourcesTitle";
  heading.textContent = `来源 · ${items.length}`;
  const close = document.createElement("button");
  close.type = "button";
  close.setAttribute("aria-label", "关闭来源");
  close.textContent = "×";
  close.addEventListener("click", () => closeSurfaceDialog(dialog));
  head.append(heading, close);
  const scroll = document.createElement("div");
  scroll.className = "model-sheet-scroll web-sources-list";
  for (const item of items) {
    const link = document.createElement("a");
    link.className = "web-source-row";
    link.href = item.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const icon = webSourceIcon(item);
    const copy = document.createElement("span");
    copy.className = "web-source-copy";
    const site = document.createElement("strong");
    site.className = "web-source-site";
    site.textContent = item.site_name || webSourceHost(item.url);
    const title = document.createElement("span");
    title.className = "web-source-title";
    title.textContent = item.title || item.url;
    const date = document.createElement("small");
    date.className = "web-source-date";
    date.textContent = webSourceDate(item.published_at);
    copy.append(site, title);
    if (date.textContent) copy.append(date);
    link.append(icon, copy);
    scroll.append(link);
  }
  dialog.append(handleZone, head, scroll);
  dialog.addEventListener("click", event => { if (event.target === dialog) closeSurfaceDialog(dialog); });
  dialog.addEventListener("cancel", event => { event.preventDefault(); closeSurfaceDialog(dialog); });
  dialog.addEventListener("close", () => {
    resetSurfaceDialog(dialog);
    dialog.remove();
    if (messages.scrollTop !== chatScrollTop) messages.scrollTop = chatScrollTop;
  });
  document.body.append(dialog);
  bindSheetDrag(dialog, handleZone);
  showSurfaceDialog(dialog, source);
}

function webSourcesButton(message, source = null) {
  const items = message.meta?.presentation?.sources;
  if (!Array.isArray(items) || !items.length) return null;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "message-tool web-sources-trigger";
  button.dataset.cp = "tiny";
  button.setAttribute("aria-label", `来源 · ${items.length}`);
  const icons = document.createElement("span");
  icons.className = "web-sources-icons";
  for (const item of items.slice(0, 3)) icons.append(webSourceIcon(item));
  const label = document.createElement("span");
  label.className = "web-sources-label";
  label.textContent = "来源";
  button.append(icons, label);
  button.addEventListener("click", () => openWebSources(message, source || button));
  return button;
}

function openVisualWorkSheet(segment, title, source) {
  const chatScrollTop = messages.scrollTop;
  const dialog = document.createElement("dialog");
  dialog.id = "visualWorkSheet";
  dialog.className = "model-sheet visual-work-sheet";
  dialog.setAttribute("aria-labelledby", "visualWorkSheetTitle");
  const handleZone = document.createElement("div");
  handleZone.className = "sheet-handle-zone";
  handleZone.dataset.cp = "none";
  const handle = document.createElement("span");
  handle.className = "sheet-handle";
  handle.setAttribute("aria-hidden", "true");
  handleZone.append(handle);
  const head = document.createElement("div");
  head.className = "model-sheet-head visual-work-sheet-head";
  const heading = document.createElement("h2");
  heading.id = "visualWorkSheetTitle";
  heading.textContent = title;
  const close = document.createElement("button");
  close.type = "button";
  close.setAttribute("aria-label", "关闭作品");
  close.textContent = "×";
  close.addEventListener("click", () => closeSurfaceDialog(dialog));
  head.append(heading, close);
  const body = document.createElement("div");
  body.className = "visual-work-sheet-body";
  if(segment.kind==="svg") renderVisualWork(body,segment);
  else body.append(createVisualWorkFrame(segment));
  dialog.append(handleZone, head, body);
  dialog.addEventListener("click", event => {
    if (event.target === dialog) closeSurfaceDialog(dialog);
  });
  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    closeSurfaceDialog(dialog);
  });
  dialog.addEventListener("close", () => {
    resetSurfaceDialog(dialog);
    dialog.remove();
    if (messages.scrollTop !== chatScrollTop) messages.scrollTop = chatScrollTop;
  });
  document.body.append(dialog);
  bindSheetDrag(dialog, handleZone);
  showSurfaceDialog(dialog, source);
}

function renderHtmlWorkCard(target, segment) {
  if (segment.source.length > 200000) throw new Error("作品源码过大");
  const title = htmlWorkTitle(segment.source);
  const card = document.createElement("button");
  card.type = "button";
  card.className = "chat-visual-card";
  card.setAttribute("aria-label", `打开互动作品：${title}`);
  const icon = document.createElement("span");
  icon.className = "chat-visual-card-icon";
  icon.setAttribute("aria-hidden", "true");
  icon.innerHTML = '<svg viewBox="0 0 24 24"><rect x="4" y="5" width="16" height="14" rx="3"/><path d="m9.5 10-2 2 2 2m5-4 2 2-2 2"/></svg>';
  const copy = document.createElement("span");
  copy.className = "chat-visual-card-copy";
  const name = document.createElement("span");
  name.className = "chat-visual-card-name";
  name.textContent = title;
  const type = document.createElement("span");
  type.className = "chat-visual-card-type";
  type.textContent = "HTML 互动作品";
  copy.append(name, type);
  card.append(icon, copy);
  card.addEventListener("click", () => openVisualWorkSheet(segment, title, card));
  target.append(card);
}

function appendImageGallery(bubbles, attachments) {
  const images = attachments.filter(item => item.kind === "image");
  const files = attachments.filter(item => item.kind !== "image");
  if (images.length) {
    const gallery = document.createElement("div");
    gallery.className = `chat-image-gallery image-count-${Math.min(images.length, 5)}`;
    const visible = images.slice(0, images.length > 4 ? 4 : images.length);
    const urls = images.map(item => item.url);
    visible.forEach((item, index) => {
      const slot = document.createElement("div");
      slot.className = "chat-image-slot";
      appendAttachment(slot, item, item.url);
      const button = slot.querySelector(".chat-image");
      button.onclick = () => openImageViewer(item.url, item.name, urls, index);
      if (images.length > 4 && index === 3) {
        const more = document.createElement("span");
        more.className = "chat-image-more";
        more.textContent = `+${images.length - 4}`;
        slot.append(more);
      }
      gallery.append(slot);
    });
    const wrapper = document.createElement("div");
    wrapper.className = "message image-message";
    wrapper.append(gallery);
    bubbles.push(wrapper);
  }
  if (files.length && !bubbles.length) { const wrapper = document.createElement("div"); wrapper.className = "message"; bubbles.push(wrapper); }
  for (const item of files) appendAttachment(bubbles[bubbles.length - 1], item, item.url);
}

function putMessageInComposer(message, sendNow) {
  input.value = message?.text || "";
  editingMessage = message || null;
  drawReplyDraft();
  drawBubbleEditNotice();
  selectedFiles = [];
  files.value = "";
  showSelectedFiles();
  resizeComposer();
  input.focus();
  if (sendNow) document.querySelector("#composer").requestSubmit();
}

function clearEditMode() {
  editingMessage = null;
  drawReplyDraft();
  drawBubbleEditNotice();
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
  button.dataset.cp = "tiny";
  button.setAttribute("aria-label", label);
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
  const originalLabel = button.getAttribute("aria-label") || "复制";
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
    showMemoryToast("已复制", false, 1600);
    setTimeout(() => {
      button.setAttribute("aria-label", originalLabel);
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
    const guidance = error.message === "current model is not configured for image input"
      ? "当前模型未配置为支持图片输入，请先在设置中确认。"
      : "重试未开始，请稍后再试";
    showMemoryToast(guidance, true, 2200);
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

async function fetchGroupPreview(message) {
  const response = await fetch(
    `${API}/app/messages/${message.id}/resend-preview?conversation_id=${encodeURIComponent(conversationId)}`,
    { headers: auth() },
  );
  const result = await response.json().catch(() => null);
  if (!response.ok) throw new Error(result?.error || "无法读取消息组");
  return result;
}

async function editUserTurn(message) {
  const preview = await fetchGroupPreview(message);
  if (!finishBubbleEdit(true)) return;
  const attachmentPrompt = preview.attachment_prompt || message.meta?.presentation?.attachment_prompt;
  const reply = preview.texts ? preview.replies?.at(-1) : message.meta?.presentation?.message_replies?.[0];
  const editable = { ...message, attachmentPrompt, reply, text: attachmentPrompt ? "" : preview.text };
  if (!preview.texts) return putMessageInComposer(editable, false);
  putMessageInComposer({ ...editable, id: preview.id, text: attachmentPrompt ? "" : preview.texts.at(-1),
    groupBubbles: preview.texts.slice(0, -1).map((text, i) => ({ text, reply: preview.replies?.[i] })) }, false);
  drawTurns();
}

async function resendHistoricalMessage(message, text, submittedDraft = null, bubbles = null) {
  const previewResponse = await fetch(
    `${API}/app/messages/${message.id}/resend-preview?conversation_id=${encodeURIComponent(conversationId)}`,
    { headers: auth() },
  );
  const preview = await previewResponse.json().catch(() => null);
  if (!previewResponse.ok) throw new Error(preview?.error || "无法确认历史消息范围");
  const count = Number(preview.later_message_count || 0);
  const attachmentPrompt = preview.attachment_prompt || message.attachmentPrompt || message.meta?.presentation?.attachment_prompt;
  let reply = submittedDraft !== null ? message.reply : message.meta?.presentation?.message_replies?.[0];
  text ??= attachmentPrompt ? "" : message.text || "";
  if (preview.texts && bubbles === null) {
    bubbles = preview.texts.slice(0, -1).map((text, i) => ({ text, reply: preview.replies?.[i] }));
    text = attachmentPrompt ? "" : preview.texts.at(-1);
    reply = preview.replies?.at(-1);
  }
  if (bubbles?.length && !text.trim() && !attachmentPrompt) {
    bubbles = [...bubbles];
    ({ text, reply } = bubbles.pop());
  }
  const confirmed = window.confirm(
    `将删除这条消息之后的 ${count} 条消息，并替换当前消息后重新生成回复。\n\n` +
    "只截断当前会话；长期记忆不会自动删除。是否继续？",
  );
  if (!confirmed) return false;

  status.textContent = "正在处理";
  showTypingIndicator();
  const response = await fetch(`${API}/app/messages/${preview.id || message.id}/resend`, {
    method: "POST",
    headers: { ...auth(), "Content-Type": "application/json" },
    body: JSON.stringify({
      conversation_id: conversationId,
      ...bubblePayload({ text, reply }),
      expected_later_count: count,
      ...(bubbles !== null ? { bubbles: bubbles.map(bubblePayload) } : {}),
    }),
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    hideTypingIndicator();
    throw new Error(result?.error || "历史消息重发失败");
  }
  clearEditMode();
  if (submittedDraft !== null && input.value === submittedDraft && !composerComposing) {
    input.value = "";
    resizeComposer();
  }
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
  for (const [index, group] of groups.entries()) {
    group.classList.remove("same-speaker");
    const sameTurn = Boolean(group.dataset.turnId && group.dataset.turnId === groups[index-1]?.dataset.turnId);
    group.classList.toggle("turn-continuation", sameTurn);
    group.classList.toggle("turn-before-last", Boolean(group.dataset.turnId && group.dataset.turnId === groups[index+1]?.dataset.turnId));
    const timestamp = Date.parse(group.dataset.timestamp || "");
    if (!sameTurn && previous?.speaker === group.dataset.speaker) group.classList.add("same-speaker");
    if (!sameTurn && chatTimeGap > 0 && Number.isFinite(timestamp) && (!previous?.timestamp || timestamp - previous.timestamp >= chatTimeGap * 60000 || new Date(timestamp).toDateString() !== new Date(previous.timestamp).toDateString())) {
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
      pendingReadingInvitation = Number.isInteger(action.invitationMessageId) ? {
        id: action.invitationMessageId, source: action.invitationConversation || conversationId,
        target: "reading-" + action.book_id,
      } : null;
      readingRoom.openFrom({ bookId: action.book_id, position: action.position, returnView: "chat" });
      go("reading");
    });
    card.append(cover, copy, open);
    return card;
  }
  if (action.type === "source_quote") {
    const card = document.createElement("details");
    card.className = "cross-space-card source-quote-card";
    card.dataset.cp = "none";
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

function appendCollectionSource(bubble,message,attachment){
  const origin=attachment.collection_source||{};
  const index=(message.meta?.attachments||[]).indexOf(attachment)+1;
  if(!origin.message_id){
    bubble.append(collectionNode("small","收藏图片 · 暂无聊天来源","collection-share-origin"));
    return;
  }
  if(!attachment.collection_source_available){
    bubble.append(collectionNode("small","收藏图片 · 原始聊天不可用","collection-share-origin"));
    return;
  }
  const card=presentationCard({type:"source_quote",space:"chat",conversation_id:origin.conversation_id,
    source_id:origin.message_id,created_at:origin.message_created_at,text:"图片消息"});
  card.querySelector("summary").textContent="收藏图片 · 原始聊天";
  const open=card.querySelector("button");
  open.replaceWith(collectionButton("定位原始聊天",async()=>{
    const response=await fetch(API+"/app/collections/share-source/"+message.id+"/"+index,{headers:auth()});
    const result=await response.json();
    if(!response.ok||!result.available){
      card.replaceWith(collectionNode("small","收藏图片 · 原始聊天不可用","collection-share-origin"));
      return;
    }
    await openChatSource({source_id:origin.message_id,conversation_id:origin.conversation_id});
  },"plain-button"));
  bubble.append(card);
}

function collectionFeedbackCard(item) {
  const card = collectionButton("", () => collectionGo(item.album_id, item.id, item.kind==="image"||!item.kind?"image":"work"), "collection-feedback-card");
  const thumbnail = collectionNode("span", "", "collection-feedback-thumb");
  const badge = collectionNode("span", "", "collection-feedback-badge");
  badge.setAttribute("aria-hidden", "true");
  badge.innerHTML = collectionCat;
  thumbnail.append(item.kind&&item.kind!=="image"?collectionWorkCover(item):collectionImage(item.id, item.name), badge);
  const copy = collectionNode("span", "", "collection-feedback-copy");
  const album = collectionNode("strong", item.album_id === 1 ? "未归类" : "收藏相册");
  copy.append(collectionNode("small", "LUCIEN 收藏了"), album,
    collectionNode("span", item.thought || "", "collection-feedback-thought"));
  collectionRequest("albums").then(albums => {
    const found = albums.find(value => value.id === item.album_id);
    if (found) album.textContent = found.name;
  }).catch(() => {});
  card.append(thumbnail, copy);
  return card;
}

const collectionCat = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M4 11V4.5Q4 3 5.3 3.8L10 7h4l4.7-3.2Q20 3 20 4.5V11q2 2 2 5c0 4-4.5 6-10 6S2 20 2 16q0-3 2-5Z"/></svg>';

function appendCollectionButton(bubble,message,attachment,workIndex=0,statusPromise){
  if(!Number.isInteger(message.id))return;
  const index=workIndex||(message.meta?.attachments||[]).indexOf(attachment)+1;
  if(index<=0)return;
  let saved=null;
  function update(){
    button.classList.toggle("saved",Boolean(saved));
    button.setAttribute("aria-pressed",String(Boolean(saved)));
    button.setAttribute("aria-label",saved?"取消收藏":"收藏");
    button.title=saved?"取消收藏":"收藏";
  }
  const button=collectionButton("",async()=>{
    if(saved){
      if(!window.confirm("取消收藏？"))return;
      await collectionRequest("remove",{id:saved});
      saved=null;
      showMemoryToast("已取消收藏");
    }else{
      const key=workIndex?"work_reference":"reference";
      const item=await collectionRequest("add",{[key]:message.id+":"+index});
      saved=item.id;
      showMemoryToast("已收藏到未归类");
    }
    update();
  },"plain-button chat-collect-button");
  button.innerHTML=collectionCat;
  button.dataset.cp="fade";
  button.dataset.collectionMessage=message.id;
  button.dataset.collectionIndex=index;
  button.dataset.collectionKind=workIndex?"work":"image";
  button.refreshCollectionState=items=>{saved=items.find(item=>item.index===index&&item.kind===button.dataset.collectionKind)?.id||null;update();};
  update();
  button.disabled=true;
  statusPromise.then(items=>{
    button.refreshCollectionState(items);
  }).catch(()=>{}).finally(()=>button.disabled=false);
  bubble.classList.add("chat-collectable");
  bubble.append(button);
}

function appendChatPhoto(bubble, message, attachment, collectionStatus) {
  const photo = document.createElement("div");
  photo.className = "chat-photo";
  appendAttachment(photo, attachment, attachment.url);
  appendCollectionButton(photo, message, attachment, 0, collectionStatus);
  bubble.append(photo);
  if (attachment.source === "collection") appendCollectionSource(bubble, message, attachment);
}

// Each reference belongs to one visual bubble. Keep the underlying turn intact.
function replySegments(message) {
  const text = message.text || "";
  const { message_replies: refs = [], poke, poke_offset: pokeOffset } = message.meta?.presentation || {};
  const positioned = poke && Number.isInteger(pokeOffset);
  if (!refs.length && !positioned) return visualSegments(text, chatBubbleStyle);
  const parts = [];
  let start = 0, source = null;
  function add(end) {
    const chunk = text.slice(start, end);
    if (!chunk.trim()) return;
    const items = visualSegments(chunk, chatBubbleStyle);
    items[0].replySource = source;
    parts.push(...items);
  }
  const boundaries = positioned
    ? [...refs, { offset: pokeOffset, poke }].sort((a, b) => a.offset - b.offset)
    : refs;
  for (const ref of boundaries) {
    const offset = ref.offset || 0;
    add(offset);
    start = offset;
    if (ref.poke) {
      parts.push({ type: "poke", text: poke });
      start += poke.length;
      source = null;
    } else source = ref;
  }
  add(text.length);
  return parts;
}

function replyStrip(ref, onClick) {
  const strip = document.createElement(onClick ? "button" : "div");
  strip.className = "reply-strip";
  const name = document.createElement("strong");
  name.textContent = ref.sender === "sienna" ? "Sienna" : "Lucien";
  const line = document.createElement("span");
  line.textContent = chatMarkdownText(ref.text);
  strip.append(name, line);
  if (onClick) {
    strip.type = "button";
    strip.onclick = onClick;
    strip.title = "查看原消息";
  }
  return strip;
}

function composerDraft() {
  return editingMessage || chatDraft();
}

function bubblePayload({ text, reply }) {
  return { text, reply_target: reply?.id ?? null, reply_excerpt: reply?.excerpt ?? reply?.text ?? "" };
}

function drawReplyDraft() {
  const slot = document.querySelector("#replyDraft");
  const state = composerDraft();
  const ref = state.reply;
  slot.replaceChildren();
  slot.hidden = !ref;
  if (slot.hidden) return;
  const close = document.createElement("button");
  close.type = "button";
  close.textContent = "×";
  close.setAttribute("aria-label", "取消回复");
  close.onclick = () => { delete state.reply; drawReplyDraft(); };
  slot.append(replyStrip(ref), close);
}

function replyToBubble(message, segment) {
  if (conversationId !== message.meta.conversation_id) return;
  const text = message.text || "";
  const bubbleText = segment.trim();
  const excerpt = text.includes(bubbleText) ? bubbleText : "";
  composerDraft().reply = { id: message.id, sender: message.from === "human" ? "sienna" : "lucien",
    text: excerpt || text, excerpt };
  drawReplyDraft();
  input.focus();
}

function bindBubbleReply(bubble, message, segment) {
  bubble.classList.add("replyable-bubble");
  let timer, startX, startY, touchPress = false;
  const stop = () => { clearTimeout(timer); timer = undefined; };
  const isControl = event => event.target.closest("button, a, input, textarea, .markdown-code-block");
  bubble.onpointerdown = event => {
    stop();
    touchPress = event.pointerType === "touch" || event.pointerType === "pen";
    if (!touchPress || !event.isPrimary || event.button !== 0 || isControl(event)) return;
    startX = event.clientX;
    startY = event.clientY;
    timer = setTimeout(() => {
      timer = undefined;
      if (bubble.isConnected) replyToBubble(message, segment);
    }, 500);
  };
  bubble.onpointermove = event => {
    if (timer !== undefined && Math.hypot(event.clientX - startX, event.clientY - startY) > 10) stop();
  };
  bubble.onpointerup = bubble.onpointercancel = bubble.onpointerleave = stop;
  bubble.oncontextmenu = event => {
    if (event.defaultPrevented || isControl(event)) return;
    event.preventDefault();
    if (!touchPress || timer !== undefined) {
      stop();
      replyToBubble(message, segment);
    }
  };
}

async function visitReplySource(id, origin) {
  const windowId = conversationId;
  const anchor = messageNodes.get(origin);
  const top = anchor?.getBoundingClientRect().top;
  const back = document.querySelector("#replyReturn");
  try {
    while (!messageNodes.has(id) && historyHasMore && historyBefore > id) {
      const before = historyBefore;
      await loadOlderHistory({ keepPosition: false });
      if (windowId !== conversationId) return;
      if (before === historyBefore) break;
    }
    const node = messageNodes.get(id);
    if (!node) throw Error();
    followLatest = false;
    node.scrollIntoView({ block: "center" });
    node.classList.add("reply-found");
    setTimeout(() => node.classList.remove("reply-found"), 1800);
    back.hidden = false;
    back.onclick = () => {
      back.hidden = true;
      const current = messageNodes.get(origin);
      if (windowId === conversationId && current && anchor) {
        messages.scrollTop += current.getBoundingClientRect().top - top;
      }
    };
  } catch {
    if (windowId !== conversationId) return;
    if (anchor) messages.scrollTop += anchor.getBoundingClientRect().top - top;
    showMemoryToast("暂时找不到这条原消息");
  }
}

function render(message, { autoScroll = true, beforeNode = null, animate = true } = {}) {
  if (message.meta?.conversation_id !== conversationId) return;
  if (message.type === "reply_delta" || message.kind === "reply_delta" || message.id == null) return;
  const wasFollowing = followLatest;
  const previous = messageCache.get(message.id);
  const isHuman = message.from === "human";
  const isBridge = message.from === "bridge";
  const isAutonomous = message.meta?.presentation?.source_type === "autonomous_action";
  // Cached rows may carry an inferred source for the legacy message actions.
  const replyTo = previous?.message === message ? previous.replyTo : message.meta?.reply_to_message_id;
  const sourceMessage = isHuman || isBridge || isAutonomous
    ? null
    : messageCache.get(message.meta?.reply_to_message_id || previous?.message?.meta?.reply_to_message_id)?.message
      || lastHumanMessage;
  if (message.from === "ai" && !message.meta?.reply_to_message_id && sourceMessage?.id) {
    message = { ...message, meta: { ...message.meta, reply_to_message_id: sourceMessage.id } };
  }
  messageCache.set(message.id, { message, replyTo });
  // Turn the streamed preview into the saved message without replacing its DOM node.
  const preview = message.from === "ai" && !isAutonomous ? document.querySelector("#liveReplyPreview") : null;
  const livePreview = preview?.dataset.sourceMessageId === String(replyTo) && message.meta?.reply_status !== "retrying"
    ? preview : null;
  if (livePreview) cancelLiveReplyPaint();
  const previewContent = livePreview?.querySelector(".message-content");
  const previewBubbles = previewContent ? [...previewContent.children] : [];
  empty.remove();
  // A single saved reply can display as several chat bubbles without splitting
  // its message ID, attachments, text or reply-level actions.
  const { poke, silent } = message.meta?.presentation || {};
  const leadingPoke = poke && message.meta.presentation.poke_offset == null;
  const prose = leadingPoke ? message.text.slice(poke.length).trimStart() : message.text;
  const segments = message.meta?.presentation?.attachment_prompt || silent || (poke && !prose) ? [] : isBridge
    ? [{ type: "paragraph", text: message.text || "" }]
    : replySegments(leadingPoke ? { ...message, text: prose } : message);
  const pokeIndex = segments.findIndex(segment => segment.type === "poke");
  if (pokeIndex >= 0) segments.splice(pokeIndex, 1);
  const displayedImages = new Set();
  let collectionStatus;
  const getCollectionStatus=()=>collectionStatus ||= fetch(API+"/app/collections/status/"+message.id,{headers:auth()}).then(response=>{if(!response.ok)throw Error("收藏状态读取失败");return response.json();});
  const jobs = message.meta?.presentation?.visual_jobs || [];
  const bubbles = segments.filter(segment => segment.text?.trim() || !(message.meta?.attachments?.length)).map((segment, index) => {
    const bubble = previewBubbles[index] || document.createElement("div");
    bubble.className = `message ${isBridge ? "bridge" : (isHuman ? "human" : "ai")}`;
    if (segment.type !== "paragraph") bubble.classList.add(`message-${segment.type}-segment`);
    delete bubble.dataset.segmentType;
    if (segment.type === "visual-work" && !isBridge) {
      bubble.replaceChildren();
      try {
        if (segment.kind === "html-work") {
          bubble.className = "chat-visual-card-message";
          renderHtmlWorkCard(bubble, segment);
        } else {
          bubble.className = "chat-visual-work";
          renderVisualWork(bubble, segment);
        }
        appendCollectionButton(bubble,message,null,segments.filter(s=>s.type==="visual-work").indexOf(segment)+1,getCollectionStatus());
      } catch (error) {
        bubble.className = "chat-visual-work";
        bubble.textContent = error.message;
      }
    } else if(segment.type==="collection-work" && !isHuman && !isBridge){
      const attachment=(message.meta?.attachments||[]).find(item=>item.source==="collection"&&String(item.collection_id)===segment.id);
      bubble.replaceChildren();
      if(attachment){
        bubble.className="chat-visual-image chat-collection-image";
        appendChatPhoto(bubble, message, attachment, getCollectionStatus());
        displayedImages.add(attachment.url);
      }else bubble.textContent="收藏图片暂不可用";
    } else if (segment.type === "image-work" && jobs.some(job => job.id === segment.id)) {
      bubble.className = "chat-visual-image chat-generated-image";
      bubble.replaceChildren();
      const attachment = (message.meta?.attachments || []).find(item => item.visual_job === segment.id);
      if (attachment) {
        appendChatPhoto(bubble, message, attachment, getCollectionStatus());
        displayedImages.add(attachment.url);
      } else {
        bubble.textContent = imageJobText(jobs.find(job => job.id === segment.id));
      }
    } else if (isBridge) renderMarkdown(bubble, segment.text);
    else renderChatMarkdown(bubble, segment.text);
    if (segment.replySource) {
      const ref = segment.replySource;
      bubble.prepend(replyStrip(ref, () => visitReplySource(ref.id, message.id)));
    }
    if (!isBridge && segment.type === "paragraph" && segment.text.trim() && !conversationId.startsWith("reading-")
        && (message.meta?.reply_status || "succeeded") === "succeeded") {
      bindBubbleReply(bubble, message, segment.text);
    }
    return bubble;
  });
  if (isHuman && (!lastHumanMessage || message.id > lastHumanMessage.id)) {
    lastHumanMessage = message;
  }
  const remaining = (message.meta?.attachments || []).filter(item => !displayedImages.has(item.url));
  for (const item of remaining.filter(item => item.kind === "image")) {
    const bubble = document.createElement("div");
    bubble.className = "chat-visual-image";
    if (item.source === "generated" || item.visual_job) bubble.classList.add("chat-generated-image");
    appendChatPhoto(bubble, message, item, getCollectionStatus());
    bubbles.push(bubble);
  }
  appendImageGallery(bubbles, remaining.filter(item => item.kind !== "image"));
  if (!segments.length && bubbles.length && message.meta?.presentation?.message_replies?.length) {
    const ref = message.meta.presentation.message_replies[0];
    bubbles[0].prepend(replyStrip(ref, () => visitReplySource(ref.id, message.id)));
  }
  for (const job of jobs) {
    if (job.status === "succeeded") continue;
    const inline = segments.some(segment => segment.id === job.id);
    const hasResult = (message.meta?.attachments || []).some(item => item.visual_job === job.id);
    if (inline && !hasResult) continue;
    const badge = document.createElement("div");
    badge.className = "chat-visual-status";
    badge.textContent = imageJobText(job);
    bubbles.push(badge);
  }
  for (const bubble of bubbles) {
    for (const button of bubble.querySelectorAll(".chat-image")) {
      const image = button.querySelector("img");
      const items = message.meta?.attachments || [];
      const index = items.findIndex(item => image.src.endsWith(item.url) || image.src.endsWith(item.url + "/thumbnail"));
      if (index < 0) continue;
      button.addEventListener("contextmenu", event => {
        event.preventDefault();
        const dialog = document.createElement("dialog");
        dialog.className = "settings-section visual-image-menu";
        const item = items[index];
        const save = document.createElement("a");
        save.href = item.url;
        save.download = item.name || "image";
        save.textContent = "保存图片";
        if (!isBridge && !conversationId.startsWith("reading-")) {
          const reply = document.createElement("button");
          reply.textContent = "回复";
          reply.onclick = () => {
            dialog.close();
            composerDraft().reply = { id: message.id, sender: isHuman ? "sienna" : "lucien", excerpt: "",
              text: segments.length && message.text ? message.text : "［图片或附件］" };
            drawReplyDraft();
            input.focus();
          };
          dialog.append(reply);
        }
        dialog.append(save);
        for (const [label, prefix] of [["引用图片", "图片"], ["继续修图", "请修改图片"]]) {
          const action = document.createElement("button");
          action.type = "button";
          action.textContent = label;
          action.onclick = () => {
            input.value += (input.value ? "\n" : "") + prefix + " " + message.id + ":" + (index + 1) + " ";
            resizeComposer(); dialog.close(); input.focus();
          };
          dialog.append(action);
        }
        const close = document.createElement("button");
        close.textContent = "取消";
        close.onclick = () => dialog.close();
        dialog.append(close);
        dialog.addEventListener("close", () => dialog.remove(), {once:true});
        document.body.append(dialog);
        showSurfaceDialog(dialog, button);
      });
    }
  }
  const group = livePreview || document.createElement("div");
  if (livePreview) {
    group.removeAttribute("id");
    delete group.dataset.sourceMessageId;
    delete group.dataset.text;
    delete group.dataset.sequence;
  }
  group.className = `message-group ${isBridge ? "bridge-group" : (isHuman ? "human-group" : "ai-reply")}`;
  if (!isBridge) group.classList.add(`bubble-style-${chatBubbleStyle}`);
  group.dataset.messageId = String(message.id);
  group.dataset.speaker = message.from;
  if (isHuman && message.meta?.presentation?.turn_id) group.dataset.turnId = message.meta.presentation.turn_id;
  if (message.meta?.reply_status === "retrying") group.classList.add("retry-placeholder");
  group.dataset.timestamp = message.ts || message.created_at || new Date().toISOString();
  const tools = document.createElement("div");
  tools.className = "message-tools";
  let speaker = null;
  if (isHuman) {
    tools.append(messageTool("复制", COPY_ICON, async button => {
      try {
        const preview = await fetchGroupPreview(message);
        copyReply(preview.texts?.join("\n\n") || message.text || "", button);
      } catch (error) { showMemoryToast(error.message, true); }
    }));
    tools.append(messageTool("编辑", EDIT_ICON, () => editUserTurn(message).catch(error => showMemoryToast(error.message, true))));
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
      tools.append(messageTool("记忆详情", MEMORY_ICON, button => openMessageMemory(message.id, button)));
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
      const sourcesButton = webSourcesButton(message);
      if (sourcesButton) tools.append(sourcesButton);
    } else if (replyStatus === "failed") {
      tools.append(messageTool("重试", RETRY_ICON, button => retryReply(message.id, "failure_retry", button)));
    }
  }
  const content = previewContent || document.createElement("div");
  content.className = "message-content";
  const presentation = (message.meta?.presentation?.actions || [])
    .map(action => presentationCard({...action, invitationMessageId: message.id, invitationConversation: message.meta?.conversation_id})).filter(Boolean);
  if (message.from === "ai") {
    for (const receipt of message.meta?.presentation?.collection_actions || []) {
      if (receipt.operation === "collection.add" && receipt.status === "succeeded" && receipt.result?.id) {
        presentation.push(collectionFeedbackCard(receipt.result));
        refreshChatCollectionButtons(receipt.result.source?.message_id);
      }
    }
  }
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
  if (previousPlayer && speaker && bubbles.length) {
    previousPlayer.bind(speaker, bubbles);
    bubbles[bubbles.length - 1].append(previousPlayer.root);
  }
  const usage = message.meta?.usage;
  const usageLine = showChatTokenUsage && message.from === "ai" && usage
    && [usage.input_tokens, usage.output_tokens, usage.elapsed_ms].some(Number.isFinite)
    ? document.createElement("div") : null;
  if (usageLine) {
    usageLine.className = "message-usage-line";
    const summary = [
      Number.isFinite(usage.input_tokens) ? `输入 ${usage.input_tokens.toLocaleString()} tokens` : null,
      Number.isFinite(usage.cached_input_tokens) ? `缓存 ${usage.cached_input_tokens.toLocaleString()}` : null,
      Number.isFinite(usage.output_tokens) ? `输出 ${usage.output_tokens.toLocaleString()}` : null,
      Number.isFinite(usage.elapsed_ms) ? `耗时 ${(usage.elapsed_ms / 1000).toFixed(1)}秒` : null,
    ].filter(Boolean);
    usageLine.textContent = summary.join(" · ");
  }
  const inside = message.from === "ai"
    ? (message.meta?.presentation?.inside || []).map(letter => mind.insideCard(letter, { chat: true }))
    : [];
  const actionFooter = message.from === "ai" && message.kind === "reply" && (message.meta?.reply_status || "succeeded") === "succeeded" ? [mind.actionFooter(message)] : [];
  const historyNotice = message.meta?.presentation?.history_notice ? document.createElement("div") : null;
  if (historyNotice) {
    historyNotice.className = "message-usage-line";
    historyNotice.textContent = message.meta.presentation.history_notice;
  }
  content.replaceChildren(...inside, ...bubbles, ...(historyNotice ? [historyNotice] : []), ...presentation, ...(extraBubble ? [extraBubble] : []), ...actionFooter, ...(usageLine ? [usageLine] : []), tools);
  if (!livePreview) {
    if (isBridge) group.append(content);
    else group.append(messageAvatar(isHuman ? "sienna" : "lucien"), content);
  }
  if (silent) {
    group.className = "";
    group.hidden = true;
    group.replaceChildren();
  } else if (poke) {
    const editable = isHuman && message.meta.sender_id === "sienna" && poke.startsWith("Sienna ");
    const line = document.createElement(editable ? "button" : "div");
    if (editable) {
      line.type = "button";
      line.title = "编辑动作";
      line.onclick = () => openPokeSheet(line, message.meta.conversation_id, message);
    }
    line.className = "poke-line";
    line.textContent = message.from === "human" ? poke.replace(/^Sienna /, "你 ") : poke;
    group.classList.add("with-poke");
    if (!bubbles.length && !extraBubble && !presentation.length) group.replaceChildren(line);
    else if (pokeIndex > 0) content.insertBefore(line, content.children[inside.length + pokeIndex] || null);
    else group.insertBefore(line, group.firstElementChild);
  }
  if (message.from === "ai" && !isAutonomous && (!previous || livePreview)
      && !historyRendering && message.meta?.reply_status !== "retrying") hideTypingIndicator();
  const existing = messageNodes.get(message.id);
  if (animate && !historyRendering && !existing && !beforeNode && !livePreview) group.classList.add("message-enter");
  if (existing && existing !== group) existing.replaceWith(group);
  else if (!livePreview && beforeNode) messages.insertBefore(group, beforeNode);
  else if (!livePreview && !existing) {
    const later = historyRendering && !beforeNode && [...messageNodes].find(([id]) => id > message.id);
    const tail = document.querySelector("#liveReplyPreview") || document.querySelector(".typing-indicator");
    if (later || tail) messages.insertBefore(group, later?.[1] || tail);
    else messages.append(group);
  }
  messageNodes.set(message.id, group);
  if (!historyRendering && !existing) rebuildMessageTimeline();
  if (autoScroll && wasFollowing) {
    schedulePinToLatest();
  } else {
    requestAnimationFrame(updateScrollButton);
  }
  if (message.from !== "human" && !isAutonomous) {
    status.textContent = message.meta?.reply_status === "retrying"
      ? "正在处理"
      : message.meta?.reply_status === "failed" ? "模型回复失败" : "模型响应正常";
  }
}
async function history(scrollAfterLoad = false, resetPage = false) {
  const requestedId = conversationId;
  const params = new URLSearchParams({ conversation_id: conversationId });
  if (!resetPage && messageNodes.size) {
    const retries = [...messageCache.values()].filter(({ message }) => message.meta?.reply_status === "retrying");
    params.set("since", String(Math.min(Math.max(...messageNodes.keys()), ...retries.map(({ message }) => message.id - 1))));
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
  if (result.conversation) summaryUi.refreshProgress(true);
  return result.conversation;
}

async function loadOlderHistory({ keepPosition = true } = {}) {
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
    if (keepPosition) requestAnimationFrame(() => {
      messages.scrollTop += messages.scrollHeight - previousHeight;
      updateScrollButton();
    });
  } finally {
    historyRendering = false;
    historyLoading = false;
  }
}

// Keep receiving every SSE delta; only the DOM paint is capped at roughly 20 fps.
const LIVE_REPLY_PAINT_INTERVAL_MS = 50;
let liveReplyPaintTimer = null;
let liveReplyLastPaintAt = -Infinity;

function cancelLiveReplyPaint() {
  if (liveReplyPaintTimer !== null) clearTimeout(liveReplyPaintTimer);
  liveReplyPaintTimer = null;
}

function resetLiveReplyPaint() {
  cancelLiveReplyPaint();
  liveReplyLastPaintAt = -Infinity;
}

const liveMarkdownSource = new WeakMap();

function paintLiveReply(preview) {
  if (document.querySelector("#liveReplyPreview") !== preview) return;
  const parts = chatMessageSegments(suppressStreamingWorks(preview.dataset.text || ""), chatBubbleStyle);
  const content = preview.querySelector(".message-content");
  while (content.children.length < parts.length) {
    const bubble = document.createElement("div");
    bubble.className = "message ai";
    content.append(bubble);
  }
  while (content.children.length > parts.length) content.lastElementChild.remove();
  parts.forEach((part, index) => {
    const bubble = content.children[index];
    if (liveMarkdownSource.get(bubble) === part.text && bubble.dataset.segmentType === part.type) return;
    bubble.className = "message ai";
    if (part.type !== "paragraph") bubble.classList.add(`message-${part.type}-segment`);
    renderChatMarkdown(bubble, part.text);
    liveMarkdownSource.set(bubble, part.text);
    bubble.dataset.segmentType = part.type;
  });
  liveReplyLastPaintAt = performance.now();
  schedulePinToLatest();
}

function scheduleLiveReplyPaint(preview) {
  if (liveReplyPaintTimer !== null) return;
  const remaining = LIVE_REPLY_PAINT_INTERVAL_MS - (performance.now() - liveReplyLastPaintAt);
  if (remaining <= 0) {
    paintLiveReply(preview);
  } else {
    liveReplyPaintTimer = setTimeout(() => {
      liveReplyPaintTimer = null;
      paintLiveReply(preview);
    }, remaining);
  }
}

function connectStream() {
  stream?.close();
  const params = new URLSearchParams({ conversation_id: conversationId, resume: "true" });
  const source = stream = new EventSource(`${API}/app/stream?${params}`);
  const current = () => source === stream && params.get("conversation_id") === conversationId;
  stream.onopen = () => {
    if (!current()) return;
    status.textContent = "通道已连接";
    history().catch(() => { status.textContent = "历史同步失败，稍后重试"; });
  };
  stream.onmessage = event => {
    if (!current()) return;
    const message = JSON.parse(event.data);
    const incomingPoke = message.from === "ai" && message.meta?.presentation?.poke
      && message.meta.conversation_id === conversationId && message.id != null && !messageCache.has(message.id);
    render(message);
    if (incomingPoke && currentView() === "chat" && document.visibilityState === "visible") {
      messages.animate?.({ transform: [0, -4, 4, -3, 3, -1, 1, 0].map(x => `translateX(${x}px)`) }, 500);
      navigator.vibrate?.(35);
    }
    if (message.meta?.conversation_id === conversationId && message.id != null) summaryUi.refreshProgress(true);
  };
  stream.addEventListener("visual_job", event => {
    const job = JSON.parse(event.data);
    status.textContent = imageJobText(job);
  });
  function receiveDelta(update, snapshot = false) {
    if (!current()) return;
    if (!Number.isInteger(update.message_id) || typeof update.delta !== "string") return;
    let preview = document.querySelector("#liveReplyPreview");
    if (!preview || preview.dataset.sourceMessageId !== String(update.message_id)) {
      const settled = [...messageCache.values()].some(({ message, replyTo }) =>
        message.from === "ai" && replyTo === update.message_id && message.meta.reply_status !== "retrying",
      );
      if (settled) return;
      resetLiveReplyPaint();
      preview?.remove();
      preview = document.createElement("div");
      preview.id = "liveReplyPreview";
      preview.dataset.sourceMessageId = String(update.message_id);
      preview.className = `message-group ai-reply bubble-style-${chatBubbleStyle} message-enter`;
      const content = document.createElement("div");
      content.className = "message-content";
      preview.append(messageAvatar("lucien"), content);
      const indicator = document.querySelector(".typing-indicator");
      if (indicator) messages.insertBefore(preview, indicator);
      else messages.append(preview);
    }
    const expected = Number(preview.dataset.sequence || 0) + 1;
    if (update.sequence < expected && !snapshot) return;
    if (update.sequence !== expected && !snapshot) {
      status.textContent = "正在恢复流式回复…";
      connectStream();
      return;
    }
    preview.dataset.sequence = String(update.sequence);
    preview.dataset.text = snapshot ? update.delta : (preview.dataset.text || "") + update.delta;
    scheduleLiveReplyPaint(preview);
    showTypingIndicator();
  }
  function phase(active) {
    if (!active?.status) return hideTypingIndicator();
    showTypingIndicator(active.status);
    if (typeof typingIndicator !== "undefined" && typingIndicator) typingIndicator.dataset.replySource = String(active.message_id);
  }
  function queue(data) {
    waitingTurns = data.waiting;
    drawTurns();
  }
  stream.addEventListener("reply_snapshot", event => {
    if (!current()) return;
    const data = JSON.parse(event.data);
    queue(data);
    if (data.active?.sequence) receiveDelta(data.active, true);
    phase(data.active);
  });
  stream.addEventListener("reply_queue", event => { if (current()) queue(JSON.parse(event.data)); });
  stream.addEventListener("reply_status", event => { if (current()) phase(JSON.parse(event.data)); });
  stream.addEventListener("reply_delta", event => receiveDelta(JSON.parse(event.data)));
  stream.onerror = () => {
    if (!current()) return;
    status.textContent = "正在重新连接…";
  };
  stream.addEventListener("conversation_deleted", () => current() && leaveDeletedConversation().catch(() => status.textContent = "这个对话已经不在了"));
}

async function prepareWorkroomChatReturn(chat) {
  const firstNeeded = Math.min(chat.anchorId ?? Infinity, chat.editingId ?? Infinity);
  while (!messageNodes.has(firstNeeded) && historyHasMore && historyBefore > firstNeeded) {
    const before = historyBefore;
    await loadOlderHistory({ keepPosition: false });
    if (historyBefore === before) break;
  }
}

async function enter(forceHome = false, initialView = "home") {
  const link = new URL(location.href);
  const target = link.searchParams.get("notification_conversation");
  const bookId = link.searchParams.get("notification_book") || "";
  const saved = !forceHome && !target && !bookId ? readWorkroomReturn() : null;
  if (/^[0-9a-f]{32}$/.test(bookId)) {
    await loadConversation();
    forceHome = false;
    link.searchParams.delete("notification_book");
    link.hash = "#/reading";
    window.history.replaceState(null, "", link);
    readingRoom.openFrom({ bookId, returnView: "home" });
  } else if (target && target.length <= 100) {
    const previous = conversationId;
    conversationId = target;
    try {
      if (await loadConversation()) {
        localStorage.setItem(CONVERSATION_KEY, target);
      } else {
        conversationId = previous;
        await loadConversation();
      }
    } catch (error) {
      conversationId = previous;
      throw error;
    }
    forceHome = false;
    link.searchParams.delete("notification_conversation");
    link.hash = "#/chat";
    window.history.replaceState(null, "", link);
  } else {
    if (saved?.chat) conversationId = saved.chat.conversation;
    await loadConversation();
    if (saved?.chat) {
      await prepareWorkroomChatReturn(saved.chat).catch(() => {});
      followLatest = saved.chat.followLatest;
    }
  }
  startup.classList.add("hidden");
  login?.classList.add("hidden");
  app.classList.remove("hidden");
  loadAvatars().catch(() => {});
  if (forceHome || !/^#\/(home|chat|settings|memory|reading|stats)$/.test(location.hash)) {
    window.history.replaceState(null, "", "#/" + initialView);
  }
  updateHomeTime();
  showView();
  if (saved) finishWorkroomReturn(saved);
  refreshPushButton().catch(() => {
    pushButton.disabled = true;
    localNotificationStatus.textContent = "通知状态读取失败，请重新打开小家重试";
  });
}

async function loadConversation() {
  const requestedId = conversationId;
  reportNotificationPresence();
  send.disabled = true;
  stream?.close();
  resetLiveReplyPaint();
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
  loadChatDraft();
  status.textContent = "连接中";
  summaryUi.refreshProgress(false);
  try {
    const conversation = await history(true, true);
    if (requestedId !== conversationId) return;
    if (conversation) {
      setRoute(conversation.agent_id, conversation.provider_id, true);
      summaryUi.refreshProgress(true);
    }
    connectStream();
    return conversation;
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

const imageFiles = document.querySelector("#imageFiles");
const cameraFile = document.querySelector("#cameraFile");
const attachmentMenu = document.querySelector("#attachmentMenu");
const imageCropDialog = document.querySelector("#imageCropDialog");
const imageCropCanvas = document.querySelector("#imageCropCanvas");
const cropControls = ["cropLeft", "cropTop", "cropRight", "cropBottom"].map(id => document.getElementById(id));
let previewUrls = [];
let cropFile = null;
let cropImage = null;
let cropImageUrl = "";
let cropDrag = null;

function imageType(file) {
  if (file.type.startsWith("image/")) return file.type.toLowerCase();
  return ({jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp", gif: "image/gif", heic: "image/heic", heif: "image/heif"})[file.name.split(".").pop().toLowerCase()] || "";
}

function showSelectedFiles() {
  previewUrls.forEach(URL.revokeObjectURL);
  previewUrls = [];
  pendingFiles.classList.toggle("hidden", !selectedFiles.length);
  const list = document.querySelector("#pendingList");
  list.replaceChildren();
  selectedFiles.forEach((file, index) => {
    const item = document.createElement("div");
    item.className = "pending-item";
    const mime = imageType(file);
    if (mime) {
      const image = document.createElement("img");
      image.src = URL.createObjectURL(file);
      previewUrls.push(image.src);
      image.alt = file.name;
      item.append(image);
      if (mime !== "image/gif") {
        image.addEventListener("click", () => openImageCrop(file));
        item.title = "点击裁剪图片";
      }
    } else {
      const icon = document.createElement("span");
      icon.className = "pending-file-icon";
      icon.textContent = "文件";
      item.append(icon);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "pending-remove";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `移除 ${file.name}`);
    remove.addEventListener("click", () => {
      if (send.disabled) return;
      selectedFiles.splice(index, 1);
      showSelectedFiles();
    });
    item.append(remove);
    list.append(item);
  });
  const add = document.createElement("button");
  add.type = "button";
  add.className = "pending-add";
  add.textContent = "+";
  add.setAttribute("aria-label", "继续添加图片");
  add.onclick = () => imageFiles.click();
  if (selectedFiles.length < 16) list.append(add);
  clearFiles.classList.toggle("hidden", selectedFiles.length < 2);
}

async function selectAttachments(inputNode) {
  const additions = Array.from(inputNode.files);
  for (const file of additions) {
    if (selectedFiles.length >= 16) {
      showMemoryToast("一次最多添加 16 个附件", true, 4000);
      break;
    }
    const mime = imageType(file);
    if (mime && !["image/jpeg", "image/png", "image/webp", "image/gif"].includes(mime)) {
      showMemoryToast(`${file.name} 暂不支持此图片格式，请选择 JPEG、PNG、WebP 或 GIF`, true, 4000);
      continue;
    }
    if (file.size > 50 * 1024 * 1024) {
      showMemoryToast(`${file.name} 超过 50 MB，请选择较小的文件`, true, 4000);
      continue;
    }
    try {
      const data = await file.arrayBuffer();
      selectedFiles.push(new File([data], file.name, {type: mime || file.type, lastModified: file.lastModified}));
    } catch {
      showMemoryToast(`${file.name} 无法读取，请重新选择`, true, 4000);
    }
  }
  inputNode.value = "";
  showSelectedFiles();
}

function drawImageCrop() {
  if (!cropImage) return;
  const context = imageCropCanvas.getContext("2d");
  const w = imageCropCanvas.width, h = imageCropCanvas.height;
  const [left, top, right, bottom] = cropControls.map(control => Number(control.value) / 100);
  context.drawImage(cropImage, 0, 0, w, h);
  context.fillStyle = "rgba(20,37,52,.55)";
  context.fillRect(0, 0, w, top * h);
  context.fillRect(0, bottom * h, w, (1 - bottom) * h);
  context.fillRect(0, top * h, left * w, (bottom - top) * h);
  context.fillRect(right * w, top * h, (1 - right) * w, (bottom - top) * h);
  context.strokeStyle = "white";
  context.lineWidth = 2;
  context.strokeRect(left * w, top * h, (right - left) * w, (bottom - top) * h);
}

function resetImageCrop() {
  [0, 0, 100, 100].forEach((value, index) => { cropControls[index].value = value; });
  drawImageCrop();
}

function cropImageSize() {
  return [cropImage.naturalWidth || cropImage.width, cropImage.naturalHeight || cropImage.height];
}

function sizeCropPreview() {
  const [width, height] = cropImageSize();
  const ratio = Math.min(1, 1000 / Math.max(width, height));
  imageCropCanvas.width = Math.max(1, Math.round(width * ratio));
  imageCropCanvas.height = Math.max(1, Math.round(height * ratio));
  resetImageCrop();
}

function openImageCrop(file) {
  if (send.disabled || cropImage) return;
  document.querySelector("#imageCropStatus").textContent = "";
  cropFile = file;
  cropImage = new Image();
  cropImageUrl = URL.createObjectURL(file);
  cropImage.onload = () => {
    sizeCropPreview();
    imageCropDialog.showModal();
  };
  cropImage.onerror = () => {
    URL.revokeObjectURL(cropImageUrl);
    cropImageUrl = "";
    cropImage = null;
    showMemoryToast("无法读取这张图片，请重新选择", true, 3000);
  };
  cropImage.src = cropImageUrl;
}

imageCropDialog.addEventListener("close", () => {
  if (cropImageUrl) URL.revokeObjectURL(cropImageUrl);
  cropImageUrl = "";
  cropImage = null;
  cropFile = null;
  cropDrag = null;
});
document.querySelector("#imageCropCancel").addEventListener("click", () => window.homeCaramelCloseDialog ? window.homeCaramelCloseDialog(imageCropDialog) : imageCropDialog.close());
document.querySelector("#imageCropReset").addEventListener("click", resetImageCrop);
document.querySelector("#imageCropRotate").addEventListener("click", () => {
  if (!cropImage) return;
  const [width, height] = cropImageSize();
  const scale = Math.min(1, 4096 / Math.max(width, height));
  const rotated = document.createElement("canvas");
  rotated.width = Math.max(1, Math.round(height * scale));
  rotated.height = Math.max(1, Math.round(width * scale));
  const context = rotated.getContext("2d");
  context.translate(rotated.width, 0);
  context.rotate(Math.PI / 2);
  context.drawImage(cropImage, 0, 0, rotated.height, rotated.width);
  cropImage = rotated;
  sizeCropPreview();
});
cropControls.forEach(control => control.addEventListener("input", () => {
  const [left, top, right, bottom] = cropControls.map(node => Number(node.value));
  if (left >= right) (control === cropControls[0] ? cropControls[0] : cropControls[2]).value = control === cropControls[0] ? right - 1 : left + 1;
  if (top >= bottom) (control === cropControls[1] ? cropControls[1] : cropControls[3]).value = control === cropControls[1] ? bottom - 1 : top + 1;
  drawImageCrop();
}));

function cropPoint(event) {
  const rect = imageCropCanvas.getBoundingClientRect();
  return [Math.max(0, Math.min(100, (event.clientX - rect.left) / rect.width * 100)), Math.max(0, Math.min(100, (event.clientY - rect.top) / rect.height * 100))];
}
imageCropCanvas.addEventListener("pointerdown", event => {
  if (!event.isPrimary) return;
  cropDrag = cropPoint(event);
  imageCropCanvas.setPointerCapture(event.pointerId);
});
imageCropCanvas.addEventListener("pointermove", event => {
  if (!cropDrag) return;
  event.preventDefault();
  const point = cropPoint(event);
  [Math.min(cropDrag[0], point[0]), Math.min(cropDrag[1], point[1]), Math.max(cropDrag[0], point[0]), Math.max(cropDrag[1], point[1])].forEach((value, index) => { cropControls[index].value = Math.round(value); });
  drawImageCrop();
});
imageCropCanvas.addEventListener("pointerup", () => { cropDrag = null; });
imageCropCanvas.addEventListener("pointercancel", () => { cropDrag = null; });
document.querySelector("#imageCropApply").addEventListener("click", async () => {
  const file = cropFile, image = cropImage;
  if (!file || !image) return;
  const [left, top, right, bottom] = cropControls.map(control => Number(control.value) / 100);
  if (right - left < .01 || bottom - top < .01) { document.querySelector("#imageCropStatus").textContent = "请拖动选择裁剪范围"; return; }
  const canvas = document.createElement("canvas");
  const [imageWidth, imageHeight] = cropImageSize();
  const width = imageWidth * (right - left), height = imageHeight * (bottom - top);
  const scale = Math.min(1, 4096 / Math.max(width, height));
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext("2d").drawImage(image, imageWidth * left, imageHeight * top, width, height, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
  if (cropFile !== file || cropImage !== image || !imageCropDialog.open) return;
  if (!blob || blob.size > 50 * 1024 * 1024) { document.querySelector("#imageCropStatus").textContent = "裁剪结果无法保存或超过 50 MB，请重新选择范围"; return; }
  const index = selectedFiles.indexOf(file);
  if (index >= 0) selectedFiles[index] = new File([blob], file.name.replace(/\.[^.]+$/, "") + ".png", {type: "image/png"});
  imageCropDialog.close();
  showSelectedFiles();
});

function showUploadFeedback(text, filesToSend) {
  uploadFeedback?.remove();
  empty.remove();
  const group = document.createElement("div");
  group.className = "message-group human-group pending-upload";
  const content = document.createElement("div");
  content.className = "message-content";
  const objectUrls = filesToSend.map(file => URL.createObjectURL(file));
  if (text) {
    const bubble = document.createElement("div");
    bubble.className = "message human";
    bubble.textContent = text;
    content.append(bubble);
  }
  const attachments = filesToSend.map((file, index) => ({
    name: file.name, kind: imageType(file) ? "image" : "file", url: objectUrls[index],
  }));
  const bubbles = [];
  appendImageGallery(bubbles, attachments);
  bubbles.forEach(bubble => content.append(bubble));
  const state = document.createElement("span");
  state.className = "upload-state";
  const spinner = document.createElement("span");
  spinner.className = "upload-spinner";
  spinner.setAttribute("aria-hidden", "true");
  state.append(spinner);
  state.setAttribute("aria-label", "正在上传图片");
  const imageBubble = bubbles.find(bubble => bubble.classList.contains("image-message"));
  if (imageBubble) {
    state.classList.add("image-upload-state");
    imageBubble.append(state);
  } else {
    content.append(state);
  }
  group.append(messageAvatar("sienna"), content);
  messages.append(group);
  schedulePinToLatest();
  return {
    sending() { state.setAttribute("aria-label", "正在发送消息"); },
    fail(message = "上传失败，请重试") {
      spinner.remove();
      state.classList.add("upload-failed");
      state.textContent = message;
    },
    remove() {
      objectUrls.forEach(URL.revokeObjectURL);
      group.remove();
    },
  };
}

const completedImageUploads = new WeakMap();
const completedChatImageUploads = new WeakMap();

async function upload(file, purpose = "original") {
  const completed = purpose === "chat" ? completedChatImageUploads : completedImageUploads;
  const cached = completed.get(file);
  if (cached) return cached;
  const size = `${(file.size / 1024 / 1024).toFixed(2)} MB`;
  let data;
  try {
    data = await file.arrayBuffer();
  } catch {
    throw new Error(`手机无法读取文件 · ${size} · 请重新选择`);
  }
  const type = imageType(file);
  const name = file.name;
  if (type) {
    const bytes = new Uint8Array(data);
    const id = crypto.randomUUID().replaceAll("-", "");
    for (let offset = 0; offset < bytes.length; offset += 128 * 1024) {
      let body;
      try {
        const chunk = bytes.subarray(offset, offset + 128 * 1024);
        let binary = "";
        for (let index = 0; index < chunk.length; index += 8192) {
          binary += String.fromCharCode(...chunk.subarray(index, index + 8192));
        }
        body = JSON.stringify({ id, purpose, offset, total: bytes.length, name: Array.from(name).slice(0, 120).join(""), type, data: btoa(binary) });
      } catch {
        if (offset) fetch(`${API}/app/upload/image-chunk/${id}`, { method: "DELETE", headers: auth() }).catch(() => {});
        throw new Error(`图片编码失败 · ${size} · 请重试`);
      }
      let response;
      let result;
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          response = await fetch(`${API}/app/upload/image-chunk`, {
            method: "POST", headers: { ...auth(), "Content-Type": "application/json" }, body,
          });
          result = response.ok ? await response.json() : await response.json().catch(() => null);
          break;
        } catch {
          if (attempt === 2) {
            fetch(`${API}/app/upload/image-chunk/${id}`, { method: "DELETE", headers: auth() }).catch(() => {});
            throw new Error(`文件已读取 · ${size} · 网络发送中断，请重试`);
          }
          await new Promise(resolve => setTimeout(resolve, 750 * (attempt + 1)));
        }
      }
      if (!response.ok) {
        fetch(`${API}/app/upload/image-chunk/${id}`, { method: "DELETE", headers: auth() }).catch(() => {});
        throw new Error(`上传被拒绝 · HTTP ${response.status} · ${result?.error || result?.detail || "服务器未提供错误说明"}`);
      }
      const received = offset + Math.min(128 * 1024, bytes.length - offset);
      if (received === bytes.length && result?.url) {
        completed.set(file, result);
        return result;
      }
      if (received < bytes.length && result?.received === received) continue;
      fetch(`${API}/app/upload/image-chunk/${id}`, { method: "DELETE", headers: auth() }).catch(() => {});
      throw new Error("上传响应不完整，请重试");
    }
    throw new Error("文件为空，无法上传");
  }
  const body = data;
  let response;
  try {
    response = await fetch(`${API}/app/upload?purpose=${purpose}&name=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": type ? "application/json" : file.type || "application/octet-stream" },
      body,
    });
  } catch {
    throw new Error(`文件已读取 · ${size} · 网络发送中断，请重试`);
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

const localNotificationTest = document.querySelector("#localNotificationTest");
const localNotificationStatus = document.querySelector("#localNotificationStatus");
const localNotificationCategories = document.querySelector("#localNotificationCategories");
const notificationSourceSwitches = [...localNotificationCategories.querySelectorAll("[data-notification-source]")];
let savingNotificationSettings = false;
let localNotificationSettings;
let notificationPresenceClient;
let notificationPresenceSequence = 0;
let lastReportedNotificationConversation = "";

async function localNotificationRequest(path = "", method = "GET", data) {
  const response = await fetch(`${API}/app/local-notifications${path}`, {
    method,
    headers: { ...auth(), "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "无法连接通知服务");
  return result;
}

function showLocalNotificationSettings(settings) {
  localNotificationSettings = settings;
  pushButton.setAttribute("aria-checked", String(settings.enabled));
  pushButton.disabled = Boolean(settings.error && !settings.enabled);
  localNotificationCategories.hidden = false;
  for (const button of notificationSourceSwitches) {
    button.setAttribute("aria-checked", String(Boolean(settings.categories?.[button.dataset.notificationSource])));
    button.disabled = Boolean(settings.error);
  }
  localNotificationTest.hidden = false;
  localNotificationTest.disabled = Boolean(settings.error);
  localNotificationStatus.textContent = settings.error || "";
}

let lastSpaceConversation = sessionStorage.getItem("home-last-space") || "";
let pendingReadingInvitation = null;
let spaceTransitionChain = Promise.resolve();
const pendingSpaceTransitions = [];

function reportSpaceTransition() {
  const view = currentView();
  const target = view === "chat" ? conversationId : view === "reading" ? readingRoom.activeConversationId() : "";
  if (target && target !== lastSpaceConversation) {
    const source = lastSpaceConversation;
    lastSpaceConversation = target;
    sessionStorage.setItem("home-last-space", target);
    const invitation = pendingReadingInvitation;
    const invitationId = invitation?.source === source && invitation?.target === target ? invitation.id : null;
    if (target.startsWith("reading-")) pendingReadingInvitation = null;
    if (source) pendingSpaceTransitions.push({ source, target, invitation_message_id: invitationId });
  }
  if (!pendingSpaceTransitions.length) return spaceTransitionChain;
  spaceTransitionChain = spaceTransitionChain.then(async () => {
    while (pendingSpaceTransitions.length) {
      const response = await fetch(`${API}/app/space-transition`, {
        method: "POST", headers: { ...auth(), "Content-Type": "application/json" },
        body: JSON.stringify(pendingSpaceTransitions[0]), keepalive: true,
      });
      if (!response.ok && response.status !== 422) throw new Error("空间切换记录失败");
      pendingSpaceTransitions.shift();
    }
  }).catch(error => console.warn(error.message));
  return spaceTransitionChain;
}

function reportNotificationPresence(leaving = false) {
  if (!leaving && document.visibilityState === "visible") reportSpaceTransition();
  if (!notificationPresenceClient) return;
  let conversation = "";
  if (!leaving && document.visibilityState === "visible") {
    const view = currentView();
    if (view === "chat") conversation = conversationId;
    if (view === "reading") conversation = readingRoom.activeConversationId() || "";
  }
  const url = `${API}/app/local-notifications/presence`;
  const body = JSON.stringify({ client: notificationPresenceClient, conversation, sequence: ++notificationPresenceSequence, bubble_style: chatBubbleStyle });
  const leftConversation = lastReportedNotificationConversation && lastReportedNotificationConversation !== conversation;
  lastReportedNotificationConversation = conversation;
  if ((!conversation || leftConversation) && navigator.sendBeacon?.(url, new Blob([body], { type: "application/json" }))) return;
  fetch(url, {
    method: "POST",
    headers: { ...auth(), "Content-Type": "application/json" },
    body,
    keepalive: true,
  }).catch(() => {});
}

function startNotificationPresence() {
  if (notificationPresenceClient) return;
  notificationPresenceClient = crypto.randomUUID();
  document.addEventListener("visibilitychange", () => reportNotificationPresence());
  window.addEventListener("pagehide", () => reportNotificationPresence(true));
  window.addEventListener("pageshow", () => reportNotificationPresence());
  window.setInterval(() => {
    if (document.visibilityState === "visible" && ["chat", "reading"].includes(currentView())) reportNotificationPresence();
  }, 3000);
  reportNotificationPresence();
}

localNotificationTest.addEventListener("click", async () => {
  localNotificationTest.disabled = true;
  try {
    await localNotificationRequest("/test", "POST");
    localNotificationStatus.textContent = "已向安卓提交通知。若未收到，请检查 Termux:API 的通知及锁屏显示权限。";
  } catch (error) {
    localNotificationStatus.textContent = error.message;
  } finally {
    localNotificationTest.disabled = false;
  }
});

async function refreshPushButton() {
  const settings = await localNotificationRequest();
  if (settings.mode === "android") {
    showLocalNotificationSettings(settings);
    if (!settings.error) startNotificationPresence();
    return;
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    pushButton.disabled = true;
    localNotificationStatus.textContent = "这台设备不支持网页通知";
    return;
  }
  const subscription = await (await navigator.serviceWorker.ready).pushManager.getSubscription();
  pushButton.setAttribute("aria-checked", String(Boolean(subscription)));
  pushButton.disabled = false;
}

async function saveLocalNotificationSetting(enabled, source = undefined) {
  if (savingNotificationSettings) return;
  savingNotificationSettings = true;
  pushButton.disabled = true;
  for (const button of notificationSourceSwitches) button.disabled = true;
  let errorMessage;
  try {
    localNotificationSettings = await localNotificationRequest("", "PUT", { enabled, source });
  } catch (error) {
    errorMessage = error.message;
  } finally {
    savingNotificationSettings = false;
    showLocalNotificationSettings(localNotificationSettings);
    if (errorMessage) localNotificationStatus.textContent = errorMessage;
  }
}

for (const button of notificationSourceSwitches) {
  button.addEventListener("click", () => {
    const source = button.dataset.notificationSource;
    void saveLocalNotificationSetting(button.getAttribute("aria-checked") !== "true", source);
  });
}

async function togglePush() {
  if (localNotificationSettings) {
    await saveLocalNotificationSetting(!localNotificationSettings.enabled);
    return;
  }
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
    localNotificationStatus.textContent = /[\u3400-\u9fff]/.test(message) ? message : "通知设置失败，请重试";
  } finally {
    pushButton.disabled = false;
  }
}

// Adapted from design/home/music-box-preview.html.
function mountHomeMusicBox(home){
  const host=home.querySelector(".window-home"),windowEl=host?.querySelector(".home-window");
  const topbar=home.querySelector(".home-topbar");
  if(!host||!windowEl||!topbar||host.querySelector(".sl-musicbox"))return;
  const box=document.createElement("div");box.className="sl-musicbox";
  box.innerHTML=`<button type="button" aria-label="播放八音盒" aria-pressed="false"><svg viewBox="0 0 320 270" aria-hidden="true">
  <defs><linearGradient id="sl-box-wood" x2="0" y2="1"><stop stop-color="#fff4df" stop-opacity=".5"/><stop offset="1" stop-color="#745947" stop-opacity=".12"/></linearGradient><radialGradient id="sl-box-light"><stop stop-color="#fff2c9" stop-opacity=".6"/><stop offset="1" stop-color="#fff2c9" stop-opacity="0"/></radialGradient></defs>
  <ellipse cx="160" cy="248" rx="119" ry="12" fill="#a88c71" opacity=".13"/>
  <rect class="sl-wood" x="69" y="24" width="182" height="157" rx="43" stroke="#f5e9d9" stroke-width="5"/>
  <rect class="sl-sky" x="79" y="34" width="162" height="138" rx="34"/>
  <g data-scene="dawn"><circle cx="195" cy="67" r="30" fill="#f9edc9" opacity=".65"/><g class="sl-figure"><path d="M160 151Q149 112 160 82M156 127Q126 98 131 120Q137 134 156 127M159 140Q194 112 188 131Q178 148 159 140" stroke="#839982" fill="#a5b49b" stroke-width="2"/><g fill="#fffcf0"><ellipse cx="160" cy="58" rx="11" ry="18"/><ellipse cx="160" cy="106" rx="11" ry="18"/><ellipse cx="136" cy="82" rx="18" ry="11"/><ellipse cx="184" cy="82" rx="18" ry="11"/><ellipse cx="143" cy="65" rx="10" ry="17" transform="rotate(-45 143 65)"/><ellipse cx="177" cy="99" rx="10" ry="17" transform="rotate(-45 177 99)"/><ellipse cx="177" cy="65" rx="10" ry="17" transform="rotate(45 177 65)"/><ellipse cx="143" cy="99" rx="10" ry="17" transform="rotate(45 143 99)"/></g><circle cx="160" cy="82" r="13" fill="#d8b675"/><circle cx="157" cy="79" r="4" fill="#e8ce91"/></g></g>
  <g data-scene="day"><g fill="#f9f8ef" opacity=".8"><ellipse cx="112" cy="64" rx="24" ry="9"/><ellipse cx="211" cy="127" rx="23" ry="8"/></g><g class="sl-figure"><path d="M160 105C91 36 99 118 160 112C107 165 154 164 160 114C166 164 213 165 160 112C221 118 229 36 160 105" fill="#cda9ad" stroke="#b48d98" stroke-width="1.2"/><path d="M160 103V128M160 103Q147 88 141 91M160 103Q173 88 179 91" stroke="#927f78" stroke-width="2" fill="none" stroke-linecap="round"/><path d="M152 105Q126 73 116 82M168 105Q194 73 204 82" fill="none" stroke="#f2dcce" stroke-width="2"/></g></g>
  <g data-scene="dusk"><g class="sl-figure"><circle cx="160" cy="100" r="65" fill="url(#sl-box-light)"/><circle cx="160" cy="95" r="34" fill="#f9e0ad"/></g><path d="M79 132Q115 103 157 132T241 122V138Q241 172 207 172H113Q79 172 79 138Z" fill="#b79790"/><path d="M79 148Q116 127 163 151T241 141V138Q241 172 207 172H113Q79 172 79 148Z" fill="#9e8990"/></g>
  <g data-scene="night"><g fill="#f5e9c6"><circle cx="105" cy="73" r="1.8"/><circle cx="203" cy="60" r="1.4"/><circle cx="115" cy="132" r="1.3"/><circle cx="218" cy="118" r="2"/><path d="M126 49l2 7 7 2-7 2-2 7-2-7-7-2 7-2z"/><circle cx="189" cy="144" r="1"/></g><g class="sl-figure"><circle cx="160" cy="108" r="64" fill="url(#sl-box-light)"/><path d="M169 63A44 44 0 1 0 201 126A40 40 0 0 1 169 63" fill="#fff0c4"/><path d="M164 119C150 109 156 101 164 108C172 101 178 109 164 119" fill="#e8c9a0"/></g></g>
  <ellipse cx="160" cy="176" rx="106" ry="22" fill="#eddbc4" stroke="#c6aa8d"/>
  <path class="sl-wood" d="M54 176V221Q54 248 160 248Q266 248 266 221V176Q160 217 54 176" stroke="#bca18a"/><path d="M54 176V221Q54 248 160 248Q266 248 266 221V176Q160 217 54 176" fill="url(#sl-box-wood)"/>
  <ellipse cx="160" cy="177" rx="77" ry="14" fill="#c3ae94"/><ellipse cx="160" cy="174" rx="67" ry="10" fill="#ded0b5"/>
  <path d="M67 219Q160 248 253 219" fill="none" stroke="#ead8c0" stroke-width="1.5"/>
  <rect x="124" y="207" width="72" height="24" rx="4" fill="#ecd8b6" stroke="#bfa58a"/>
  <text x="160" y="223" text-anchor="middle" font-family="Georgia,serif" font-size="12" fill="#92765d">S &amp; L</text>
  <g class="sl-crank"><path d="M266 204H278V194" fill="none" stroke="#ad9379" stroke-width="4" stroke-linecap="round"/><circle cx="278" cy="191" r="5" fill="#dcc4a0" stroke="#b69b7d"/></g></svg><span class="sl-hint" aria-live="polite">♪ 轻轻拧动发条</span></button>`;
  windowEl.after(box);
  const toggle=document.createElement("button");toggle.type="button";toggle.className="sl-home-style";toggle.dataset.cp="none";topbar.append(toggle);
  const playButton=box.querySelector("button"),hint=box.querySelector(".sl-hint");playButton.dataset.cp="none";
  const tracks={
    dawn:{title:"晨光来信",beat:.40,notes:[[72,1],[76,1],[79,2],[81,1],[79,1],[76,2],[74,1],[77,1],[81,2],[79,1],[76,1],[74,1],[72,3]]},
    day:{title:"蝴蝶散步",beat:.33,notes:[[76,1],[79,1],[83,1],[81,1],[79,2],[74,1],[78,1],[81,1],[79,1],[76,2],[72,1],[76,1],[79,1],[76,1],[74,1],[72,3]]},
    dusk:{title:"晚霞归途",beat:.46,notes:[[69,2],[72,1],[76,2],[74,1],[72,2],[67,1],[71,1],[74,2],[76,1],[74,1],[71,2],[69,1],[72,1],[71,1],[69,3]]},
    night:{title:"月光留声",beat:.53,notes:[[76,1],[79,1],[74,2],[72,1],[71,1],[69,2],[72,1],[76,1],[77,2],[76,1],[74,1],[72,2],[71,1],[74,1],[72,3]]}
  };
  const key="sienna_home_visual_style";let mode="musicbox";try{if(localStorage.getItem(key)==="window")mode="window"}catch{}
  let ctx=null,timer=null,epoch=0;
  function phase(){return tracks[home.dataset.windowPhase]?home.dataset.windowPhase:"night"}
  function updatePhase(){if(box.dataset.phase!==phase()){if(ctx)stop();box.dataset.phase=phase()}}
  function setPlaying(on,label){box.dataset.playing=String(on);playButton.setAttribute("aria-pressed",String(on));playButton.setAttribute("aria-label",on?"停止八音盒":"播放八音盒");hint.textContent=label||(on?"Ⅱ "+tracks[phase()].title:"♪ 轻轻拧动发条")}
  function stop(label){epoch++;clearTimeout(timer);timer=null;const old=ctx;ctx=null;if(old&&old.state!=="closed")old.close().catch(()=>{});setPlaying(false,typeof label==="string"?label:undefined)}
  function applyMode(){if(mode==="window")stop();windowEl.hidden=mode!=="window";box.hidden=mode!=="musicbox";toggle.textContent=mode==="musicbox"?"切换圆窗":"切换八音盒";toggle.setAttribute("aria-label",toggle.textContent);try{localStorage.setItem(key,mode)}catch{}}
  toggle.addEventListener("click",()=>{mode=mode==="musicbox"?"window":"musicbox";applyMode()});
  playButton.addEventListener("click",async()=>{
    if(ctx){stop();return}
    const id=++epoch;
    try{
      const Audio=window.AudioContext||window.webkitAudioContext;if(!Audio)throw Error("unsupported");
      const audio=new Audio();ctx=audio;await audio.resume();if(id!==epoch)return;
      if(audio.state!=="running")throw Error("blocked");
      const track=tracks[phase()],master=audio.createGain();master.gain.value=.30;master.connect(audio.destination);
      let offset=.04;const start=audio.currentTime;track.notes.forEach(([note,beats],index)=>{
        const t=start+offset;const f=440*Math.pow(2,(note-69)/12);
        [1,2.01,3.015].forEach((harmonic,j)=>{const o=audio.createOscillator(),a=audio.createGain();const tail=1.45-j*.29;o.type="sine";o.frequency.value=f*harmonic;a.gain.setValueAtTime(.0001,t);a.gain.exponentialRampToValueAtTime(.19/(j+1)**2,t+.009);a.gain.exponentialRampToValueAtTime(.0001,t+tail);o.connect(a);a.connect(master);o.start(t);o.stop(t+tail+.02)});
        offset+=beats*track.beat;
      });
      setPlaying(true);timer=setTimeout(()=>{if(id===epoch)stop("♪ 再听一次")},(offset+1.5)*1000);
    }catch{if(id===epoch)stop("暂时无法播放 · 点击重试")}
  });
  const observer=new MutationObserver(()=>{updatePhase();if(home.classList.contains("hidden")||home.hidden||home.getAttribute("aria-hidden")==="true")stop()});
  observer.observe(home,{attributes:true,attributeFilter:["class","hidden","aria-hidden","data-window-phase"]});
  const visibility=()=>{if(document.hidden)stop()};
  document.addEventListener("visibilitychange",visibility);window.addEventListener("pagehide",stop);
  updatePhase();applyMode();
  return {stop,destroy(){stop();observer.disconnect();document.removeEventListener("visibilitychange",visibility);window.removeEventListener("pagehide",stop);box.remove();toggle.remove();windowEl.hidden=false}};
}

let collectionPage = { albumId: null, imageId: null, kind:"image", scroll:0,loaded:0 };
let collectionVisiblePhotos=[];
let collectionChanged=false;
let collectionRenderId = 0;
let collectionThumbnailQueue = Promise.resolve();
let collectionThumbnailAbort = new AbortController();
let collectionThumbnailObserver;
const collectionThumbnailTargets = new WeakMap();
const collectionThumbnailTried = new Set();
const collectionContent = document.querySelector("#collectionContent");
const collectionTitle = document.querySelector("#collectionTitle");
const collectionToolbar = document.querySelector("#collectionToolbar");
const collectionPanels = new Map();
let collectionMountedPage=null, collectionRevision=0, collectionMountedRevision=0;

function rememberCollectionPanel(){
  if(!collectionMountedPage||collectionMountedPage.albumId||collectionMountedPage.imageId||collectionMountedRevision!==collectionRevision)return;
  collectionPanels.set(collectionMountedPage.kind,{page:{...collectionMountedPage,scroll:collectionContent.scrollTop},
    nodes:[...collectionContent.childNodes],photos:collectionVisiblePhotos});
}

function mountCollection(body,page,serial,photos,animate=false){
  const previous=collectionMountedPage;
  const switching=animate&&previous&&!previous.albumId&&!previous.imageId&&!page.albumId&&!page.imageId&&previous.kind!==page.kind&&!activeSurfaceTransition;
  const update=()=>{
    if(serial!==collectionRenderId||currentView()!=="collection")return;
    const root=!page.albumId&&!page.imageId;
    collectionToolbar.hidden=!root;
    if(root){
      collectionTitle.textContent="收藏馆";
      if(!collectionToolbar.children.length)collectionToolbar.append(collectionTabs(page),collectionMenu(page));
      const tabs=collectionToolbar.querySelector(".collection-tabs");
      tabs.dataset.kind=page.kind;
      collectionToolbar.querySelector(".collection-menu").open=false;
      collectionToolbar.querySelector(".collection-menu button").textContent=page.kind==="work"?"新建分类":"新建相册";
      for(const button of tabs.querySelectorAll("button")){
        const active=button.dataset.kind===page.kind;
        button.classList.toggle("active",active);
        button.setAttribute("aria-pressed",String(active));
      }
    }
    collectionContent.replaceChildren(body);
    collectionMountedPage=collectionPage=page;
    collectionMountedRevision=collectionRevision;
    collectionVisiblePhotos=photos;
    let restoredScroll=0;
    const restoreScroll=()=>{
      if(serial!==collectionRenderId||collectionContent.scrollTop!==restoredScroll)return;
      collectionContent.scrollTop=page.scroll;
      restoredScroll=collectionContent.scrollTop;
    };
    collectionContent.scrollTop=0;
    restoreScroll();
    for(const event of ["load","collection-preview-ready"])
      collectionContent.addEventListener(event,restoreScroll,{capture:true,signal:collectionThumbnailAbort.signal});
    if(page.resumed)for(const cover of collectionContent.querySelectorAll(".collection-work-cover"))cover.resumePreview?.();
  };
  if(switching)transitionSurface(update,{direction:page.kind==="work"?"tab-forward":"tab-back",target:collectionContent});
  else update();
}

function collectionNavigationState(){
  const {resumed,tabTransition,...page}=collectionPage;
  return {...page,scroll:collectionContent.scrollTop};
}

async function collectionRequest(operation, values={}){
  const response=await fetch(API+"/app/collections/manage/"+operation,{
    method:"POST",headers:{...auth(),"Content-Type":"application/json"},body:JSON.stringify(values)
  });
  const data=await response.json();
  if(!response.ok)throw Error(typeof data.detail==="string"?data.detail:"收藏操作失败");
  if(["add","update","remove"].includes(operation))collectionChanged=true;
  if(!["albums","list","detail"].includes(operation)){collectionPanels.clear();collectionRevision++;}
  return data;
}

function collectionNode(tag,text="",className=""){
  const node=document.createElement(tag);
  if(text)node.textContent=text;
  if(className)node.className=className;
  return node;
}
function collectionButton(text,action,className="secondary-button"){
  const button=collectionNode("button",text,className);
  button.type="button";
  button.onclick=async()=>{
    if(button.disabled)return;
    button.disabled=true;
    try{await action();}catch(error){showMemoryToast(error.message,true);}
    finally{button.disabled=false;}
  };
  return button;
}
function collectionImage(id,name,thumbnail=true){
  const image=collectionNode("img");
  image.src=API+"/app/collections/image/"+id+(thumbnail?"?thumbnail=true":"");
  image.alt=name||"收藏图片";
  image.loading="lazy";
  image.decoding="async";
  return image;
}
function collectionDisplayTitle(item){
  const title=(item.name||"").trim();
  if(!title||/^(?:互动作品|HTML(?:\s*作品)?|SVG(?:\s*作品)?|图片|收藏图片|未命名(?:作品|图片)?|无标题|image|photo|picture|untitled|attachment)$/i.test(title))return "";
  if(item.kind!=="image")return title;
  if(/\.(?:png|jpe?g|gif|webp|avif|heic|bmp|svg)$/i.test(title))return "";
  if(/^(?:[a-f\d]{16,}|[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}|\d{8,}|(?:image|img|photo|picture|attachment|generated|图片|图像|生成图片)[\s_-]*\d[\w-]*)$/i.test(title))return "";
  return title;
}
function collectionGo(albumId,imageId=null,kind=collectionPage.kind,{replace=false}={}){
  if(currentView()!=="collection"){
    go("collection",{albumId,imageId,kind,scroll:0,listReturn:!!imageId});
    return;
  }
  settleSurfaceTransition();
  const saved=replace&&!albumId&&!imageId?collectionPanels.get(kind)?.page:null;
  pushHomeEntry({view:"collection",albumId,imageId,kind,scroll:saved?.scroll??0,loaded:saved?.loaded??0,tabTransition:replace&&!albumId&&!imageId&&kind!==collectionPage.kind,
    exitDepth:collectionPage.exitDepth,returnView:collectionPage.returnView},{replace});
  showView();
}
function collectionBack(){
  if(collectionPage.imageId&&collectionPage.listReturn){
    collectionGo(collectionPage.albumId,null,collectionPage.kind,{replace:true});
    return;
  }
  if(collectionPage.imageId||collectionPage.albumId){
    navigationBack(()=>collectionGo(collectionPage.imageId?collectionPage.albumId:null));
    return;
  }
  if(closeTopHomeDialog())return;
  settleSurfaceTransition();
  const entry=currentHomeEntry();
  const steps=(entry?.depth??0)-collectionPage.exitDepth;
  if(steps>0){rememberHomeEntry();window.history.go(-steps);return;}
  fallbackNavigation=true;
  try{go(collectionPage.returnView||"home");}finally{fallbackNavigation=false;}
}
document.querySelector("#collectionBack").onclick=collectionBack;

async function renderCollection(entry){
  rememberCollectionPanel();
  collectionThumbnailAbort.abort();
  collectionThumbnailAbort=new AbortController();
  collectionThumbnailObserver?.disconnect();
  collectionThumbnailTried.clear();
  const serial=++collectionRenderId;
  collectionPage={albumId:entry?.albumId??null,imageId:entry?.imageId??null,kind:entry?.kind??"image",listReturn:entry?.listReturn??false,exitDepth:entry?.exitDepth??Math.max(0,(entry?.depth??0)-1),returnView:entry?.returnView??"home",scroll:entry?.scroll??0,loaded:entry?.loaded??0};
  const page=collectionPage;
  const desiredLoaded=page.loaded;
  const photos=[];
  const cached=!page.albumId&&!page.imageId?collectionPanels.get(page.kind):null;
  if(cached){
    const fragment=document.createDocumentFragment();fragment.append(...cached.nodes);
    page.resumed=true;
    mountCollection(fragment,page,serial,cached.photos,!!entry?.tabTransition);
    return;
  }
  if(!collectionContent.children.length)collectionContent.append(collectionNode("p","正在读取收藏…","muted"));
  try{
    const albums=await collectionRequest("albums");
    if(serial!==collectionRenderId||currentView()!=="collection")return;
    const album=albums.find(a=>a.id===page.albumId);
    const body=document.createDocumentFragment();
    if(page.imageId){
      const item=await collectionRequest("detail",{id:page.imageId});
      if(serial!==collectionRenderId||currentView()!=="collection")return;
      collectionTitle.textContent="收藏详情";
      if(item.work){
        const open=collectionButton("",()=>openVisualWorkSheet(item.work,item.name,open),"collection-card");
        open.append(collectionWorkCover(item,item.work),collectionNode("strong","打开作品"));
        body.append(open);
      }else{
        const picture=collectionImage(item.id,item.name,false);
        picture.className="collection-full-image";
        const photos=collectionVisiblePhotos.some(photo=>photo.id===item.id)?collectionVisiblePhotos:[item];
        const open=collectionButton("",()=>openImageViewer(item.url,item.name,photos.map(photo=>photo.url),photos.findIndex(photo=>photo.id===item.id),photos),"collection-photo-open");
        open.append(picture);
        body.append(open);
      }
      const title=collectionDisplayTitle(item);
      if(title)body.append(collectionNode("h2",title,"collection-detail-title"));
      body.append(collectionNode("p",formatMemoryTime(item.created_at),"muted"));
      const note=collectionNode("details","","collection-letter");
      note.append(collectionNode("summary","收藏感想"),collectionNode("p",item.thought||"还没有写下感想。"));
      body.append(note);
      const form=collectionNode("form","","collection-editor");
      const albumInput=collectionNode("select");
      for(const a of albums){const option=new Option(a.name,a.id);albumInput.append(option);}
      albumInput.value=item.album_id;
      const name=collectionNode("input");name.value=item.name;name.maxLength=120;
      const tags=collectionNode("input");tags.value=item.tags.join("、");tags.placeholder="以顿号分隔标签";
      const thought=collectionNode("textarea");thought.value=item.thought;thought.rows=5;thought.maxLength=10000;
      for(const [label,input] of [["标题",name],[item.work?"分类":"相册",albumInput],["标签",tags],["收藏感想",thought]]){
        const field=collectionNode("label",label);field.append(input);form.append(field);
      }
      let cover;
      if(item.work){
        const input=collectionNode("input");input.type="file";input.accept="image/png,image/jpeg,image/gif,image/webp";
        input.onchange=async()=>{if(input.files[0]){
          const file=input.files[0];
          if(file.size>10*1024*1024){showMemoryToast("封面最大 10 MB",true);input.value="";return;}
          cover=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(file);});
        }};
        const label=collectionNode("label","作品封面");label.append(input);form.append(label);
        form.append(collectionButton("恢复默认封面",()=>{cover="";input.value="";showMemoryToast("保存后恢复默认封面");}));
      }
      form.append(collectionButton("保存",async()=>{
        await collectionRequest("update",{id:item.id,name:name.value,album_id:Number(albumInput.value),tags:tags.value.split(/[、,，]/).map(t=>t.trim()).filter(Boolean),thought:thought.value,...(cover!==undefined?{cover}:{})});
        showMemoryToast("收藏信息已保存");
        await renderCollection({...page,albumId:Number(albumInput.value),scroll:collectionContent.scrollTop});
      }));
      form.addEventListener("submit",event=>event.preventDefault());
      const editor=collectionNode("details","","collection-edit-details");
      editor.append(collectionNode("summary","编辑收藏"),form);
      body.append(editor);
      const source=collectionNode("section","","collection-source");
      source.append(collectionNode("strong","原始来源"));
      if(item.source_available){
        source.append(collectionNode("p","消息 #"+item.source.message_id+" · "+(item.work?"作品 ":"图片 ")+item.source.index,"muted"),
          collectionButton("定位原始聊天",()=>openChatSource({source_id:item.source.message_id,conversation_id:item.source.conversation_id})));
      }else source.append(collectionNode("p",item.source.job_id&&!item.source.message_id?"生图任务 "+item.source.job_id+"（暂无聊天来源）":"原始聊天已不可用","muted"));
      body.append(source,collectionButton("取消收藏",async()=>{
        if(!window.confirm("取消收藏这件珍藏？"))return;
        await collectionRequest("remove",{id:item.id});
        collectionBack();
      }));
    }else if(album || page.kind==="work"){
      collectionTitle.textContent=album?.name||"收藏馆";

      if(album)body.append(collectionButton("重命名"+(page.kind==="work"?"分类":"相册"),async()=>{
        const name=window.prompt("相册名称",album.name)?.trim();
        if(name){await collectionRequest("rename_album",{id:album.id,name});await renderCollection(page);}
      }));
      const listing=collectionNode("div","","collection-dates");
      let date="", grid=null, columns=[], columnIndex=0;
      if(page.kind==="work"){
        const filters=collectionNode("div","","collection-controls");
        if(album)filters.append(collectionButton("全部作品",()=>collectionGo(null,null,"work")));
        else for(const a of albums.filter(a=>a.work_count))filters.append(collectionButton(a.name,()=>collectionGo(a.id,null,"work")));
        body.append(filters);
      }
      const more=collectionButton("加载更多",()=>load());
      let before=null, loading=false, loaded=0;
      async function load(){
        if(loading)return;
        loading=true;
        try{
          const result=await collectionRequest("list",{album_id:album?.id??null,kind:page.kind,before_id:before,limit:50});
          if(serial!==collectionRenderId&&!listing.isConnected)return;
          for(const item of result.items){
            if(page.kind==="image")photos.push(item);
            const day=page.kind==="work"?"作品":new Date(item.created_at).toLocaleDateString("zh-CN");
            if(day!==date){
              date=day;columnIndex=0;
              grid=collectionNode("div","",page.kind==="work"?"collection-photo-grid collection-work-grid":"collection-photo-grid");
              columns=[collectionNode("div","","collection-photo-column"),collectionNode("div","","collection-photo-column")];
              grid.append(...columns);listing.append(collectionNode("h2",day),grid);
            }
            const card=collectionButton("",()=>page.kind==="work"?collectionGo(album?.id??null,item.id,page.kind):openImageViewer(item.url,item.name,photos.map(photo=>photo.url),photos.findIndex(photo=>photo.id===item.id),photos.slice()),"collection-card");
            card.append(page.kind==="work"?collectionWorkCover(item):collectionImage(item.id,item.name));
            const title=collectionDisplayTitle(item);
            if(title)card.append(collectionNode("p",title));
            card.setAttribute("aria-label",title||(page.kind==="work"?"查看作品":"查看原图"));
            columns[columnIndex++%2].append(card);
          }
          loaded+=result.items.length;page.loaded=loaded;
          if(listing.isConnected)collectionPage.loaded=loaded;
          before=result.next_before_id;more.hidden=!before;
          if(!listing.children.length)listing.append(collectionNode("p","这里还没有珍藏。","muted"));
        }finally{loading=false;}
      }
      await load();
      while(before && loaded<desiredLoaded && serial===collectionRenderId)await load();
      body.append(listing,more);
    }else{
      collectionTitle.textContent="收藏馆";

      const grid=collectionNode("div","","collection-albums");
      for(const a of albums){
        const card=collectionButton("",()=>collectionGo(a.id),"collection-card");
        card.append(a.cover_id?collectionImage(a.cover_id,a.name):collectionNode("div","等待新的日子","collection-empty-cover"),
          collectionNode("strong",a.name),collectionNode("small",a.count+" 张"));
        grid.append(card);
      }
      body.append(grid);
    }
    if(serial!==collectionRenderId||currentView()!=="collection")return;
    // Decode existing local covers before taking transition snapshots so the
    // incoming masonry has its real heights on its first visible frame.
    const pending=[...body.querySelectorAll("img")].map(image=>{image.loading="eager";return image.decode?.().catch(()=>{});});
    pending.push(...[...body.querySelectorAll(".collection-work-cover")].map(cover=>cover.previewReady));
    let timeout;
    await Promise.race([Promise.all(pending),new Promise(resolve=>{timeout=setTimeout(resolve,1200);})]);
    clearTimeout(timeout);
    if(serial!==collectionRenderId||currentView()!=="collection")return;
    mountCollection(body,page,serial,photos,!!entry?.tabTransition);
  }catch(error){
    if(serial===collectionRenderId)collectionContent.replaceChildren(collectionNode("p",error.message,"muted"));
  }
}

document.querySelector("#collectionImport").onchange=async event=>{
  const file=event.target.files[0];event.target.value="";
  if(!file)return;
  try{
    const response=await fetch(API+"/app/collections/import",{method:"POST",headers:{...auth(),"Content-Type":"application/zip"},body:file});
    const result=await response.json();
    if(!response.ok)throw Error(result.detail||"导入失败");
    collectionChanged=true;collectionPanels.clear();collectionRevision++;
    showMemoryToast("已导入 "+result.added+" 件收藏");
    await renderCollection(collectionPage);
  }catch(error){showMemoryToast(error.message,true);}
};

// Called from a saved chat image. The actual attachment index is resolved by the server.
async function collectChatImage(messageId,index){
  await collectionRequest("add",{reference:messageId+":"+index});
  showMemoryToast("已收藏到未归类");
}

function collectionWorkCover(item,work){
  const cover=collectionNode("div","","collection-work-cover");
  let ready;
  cover.previewReady=new Promise(resolve=>{ready=resolve;});
  const caption=collectionNode("small",item.kind==="svg"?"视觉作品":"互动作品");
  cover.append(collectionNode("span",item.kind==="svg"?"SVG":"HTML"),caption);
  function showImage(url){
    const image=collectionNode("img");image.src=url;image.alt=collectionDisplayTitle(item)||"作品预览";
    image.onload=()=>{
      cover.classList.add("has-preview");cover.replaceChildren(image);
      ready();
      collectionContent.dispatchEvent(new Event("collection-preview-ready"));
    };
    image.onerror=()=>ready();
    return image;
  }
  function populate(work){
    cover.resumePreview=()=>{if(!cover.classList.contains("has-preview"))populate(work);};
    if(work?.cover){showImage(work.cover);return;}
    if(work?.kind==="svg"){
      try{const preview=collectionNode("div");renderVisualWork(preview,work);cover.replaceChildren(...preview.childNodes);ready();return;}catch{}
    }
    if(work?.kind!=="html-work"){ready();return;}
    const image=showImage(API+"/app/collections/thumbnail/"+item.id+"?key="+item.sha256+"&preview=3");
    image.onerror=()=>{
      ready();
      if(currentView()!=="collection")return;
      const signal=collectionThumbnailAbort.signal;
      caption.textContent="等待生成预览";
      const generate=()=>{
        collectionThumbnailQueue=collectionThumbnailQueue.then(async()=>{
          const key=item.id+":"+item.sha256;
          if(signal.aborted||!cover.isConnected||currentView()!=="collection"||collectionThumbnailTried.has(key))return;
          collectionThumbnailTried.add(key);
          caption.textContent="正在生成预览";
          try{
            const png=await captureVisualWorkThumbnail(work,createVisualWorkFrame,{signal});
            if(signal.aborted)return;
            const response=await fetch(API+"/app/collections/thumbnail/"+item.id+"?key="+item.sha256,{
              method:"POST",headers:{...auth(),"Content-Type":"image/png"},
              body:Uint8Array.from(atob(png.split(",")[1]),c=>c.charCodeAt(0)),signal
            });
            if(!response.ok)throw Object.assign(Error("作品预览保存失败"),{stage:"save",reason:"HTTP"+response.status});
            const saved=await response.json();
            if(!signal.aborted&&cover.isConnected)showImage(saved.url+"&ready=1");
          }catch(error){
            if(!signal.aborted){
              caption.textContent="预览暂未生成";
              cover.title="预览未生成；仍可打开完整作品";
              fetch(API+"/app/collections/thumbnail/"+item.id+"/failure?key="+item.sha256,{
                method:"POST",headers:{...auth(),"Content-Type":"application/json"},
                body:JSON.stringify({stage:error.stage||"unknown",reason:error.reason||"Error"})
              }).catch(()=>{});
            }
          }finally{
            if(signal.aborted)collectionThumbnailTried.delete(key);
          }
        }).catch(()=>{});
      };
      if(typeof IntersectionObserver==="undefined"){generate();return;}
      collectionThumbnailObserver??=new IntersectionObserver(entries=>{
        for(const entry of entries)if(entry.isIntersecting){
          collectionThumbnailObserver.unobserve(entry.target);
          collectionThumbnailTargets.get(entry.target)?.();
        }
      },{rootMargin:"150px"});
      collectionThumbnailTargets.set(cover,generate);
      collectionThumbnailObserver.observe(cover);
    };
  }
  if(work)populate(work);
  else collectionRequest("detail",{id:item.id}).then(detail=>{item=detail;populate(detail.work);}).catch(()=>ready());
  return cover;
}

function collectionTabs(page){
  const tabs=collectionNode("nav","","collection-tabs");
  for(const [kind,label] of [["image","相册"],["work","作品"]]){
    const button=collectionButton(label,()=>{if(currentHomeEntry()?.kind!==kind)collectionGo(null,null,kind,{replace:true});},"plain-button");
    button.dataset.kind=kind;
    button.classList.toggle("active",page.kind===kind);
    button.setAttribute("aria-pressed",String(page.kind===kind));
    tabs.append(button);
  }
  const indicator=collectionNode("span","","collection-tab-indicator");
  indicator.setAttribute("aria-hidden","true");
  tabs.append(indicator);
  return tabs;
}

function collectionMenu(page){
  const menu=collectionNode("details","","collection-menu");
  menu.append(collectionNode("summary","···"));
  const controls=collectionNode("div","","collection-menu-options");
  controls.append(collectionButton(page.kind==="work"?"新建分类":"新建相册",async()=>{
    const name=window.prompt(collectionPage.kind==="work"?"分类名称":"相册名称")?.trim();
    if(name){await collectionRequest("create_album",{name});await renderCollection(collectionPage);}
  }),collectionButton("导入 ZIP",()=>{menu.open=false;document.querySelector("#collectionImport").click();}),collectionButton("导出 ZIP",async()=>{
    menu.open=false;
    const response=await fetch(API+"/app/collections/export",{headers:auth()});
    if(!response.ok)throw Error("导出失败");
    const url=URL.createObjectURL(await response.blob());
    const link=collectionNode("a");link.href=url;link.download="collection.zip";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }));
  menu.append(controls);
  return menu;
}

function refreshChatCollectionButtons(messageId){
  if(messageId===undefined&&!collectionChanged)return;
  if(messageId===undefined)collectionChanged=false;
  const groups=new Map();
  for(const button of messages.querySelectorAll("[data-collection-message]")){
    const id=button.dataset.collectionMessage;
    if(messageId!=null&&id!==String(messageId))continue;
    if(!groups.has(id))groups.set(id,[]);
    groups.get(id).push(button);
  }
  for(const [id,buttons] of groups){
    fetch(API+"/app/collections/status/"+id,{headers:auth()})
      .then(response=>response.ok?response.json():Promise.reject())
      .then(items=>buttons.forEach(button=>button.refreshCollectionState?.(items))).catch(()=>{});
  }
}
const chatDrafts = new Map();
let waitingTurns = [];
let draftConversation = conversationId;

function chatDraft(id = conversationId) {
  if (!chatDrafts.has(id)) chatDrafts.set(id, { bubbles: [], text: "" });
  return chatDrafts.get(id);
}

function loadChatDraft() {
  if (draftConversation !== conversationId) {
    chatDraft(draftConversation).text = input.value;
    input.value = chatDraft().text;
    draftConversation = conversationId;
    failedComposerDraft = "";
    resizeComposer();
  }
  document.querySelector("#replyReturn").hidden = true;
  drawReplyDraft();
  drawBubbleEditNotice();
  waitingTurns = [];
  drawTurns();
}

function drawTurns() {
  const tray = document.querySelector("#turnTray");
  tray.replaceChildren();
  function action(row, title, handler) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "plain-button";
    button.textContent = title;
    button.onclick = handler;
    row.append(button);
  }
  function row(text, reply) {
    const line = document.createElement("div");
    line.className = "turn-line";
    if (text) {
      const bubble = document.createElement("div");
      bubble.className = "message human";
      bubble.textContent = text;
      if (reply) bubble.prepend(replyStrip(reply));
      line.append(bubble);
    }
    tray.append(line);
    return line;
  }
  for (const turn of waitingTurns) {
    const line = turn.texts.map(text => row(text)).at(-1) || row();
    const label = document.createElement("small");
    label.textContent = (turn.failed ? "保存失败" : "等待发送") +
      (turn.attachments.length ? " · 附件 " + turn.attachments.length : "");
    line.append(label);
    const id = conversationId;
    action(line, "取消整组", async () => {
      try {
        const response = await fetch(`${API}/app/queue/${turn.turn_id}?conversation_id=${encodeURIComponent(id)}`,
          { method: "DELETE", headers: auth() });
        if (!response.ok) throw new Error();
        if (id === conversationId) {
          waitingTurns = waitingTurns.filter(item => item !== turn);
          drawTurns();
        }
      } catch {
        showMemoryToast("取消未确认，请检查发送状态", true);
      }
    });
  }
  const bubbles = editingMessage ? editingMessage.groupBubbles || [] : chatDraft().bubbles;
  bubbles.forEach((draft, i) => {
    const line = row(draft.text, draft.reply);
    line.classList.add("unsent");
    const bubble = line.firstElementChild;
    bubble.tabIndex = 0;
    bubble.setAttribute("role", "button");
    bubble.setAttribute("aria-label", "编辑待发送消息，长按删除");
    let timer, startX, startY, longPressed = false;
    const stop = () => clearTimeout(timer);
    const remove = () => {
      stop();
      longPressed = true;
      if (window.confirm("删除这条待发送消息？")) {
        bubbles.splice(i, 1);
        if (composerDraft().bubbleEdit?.draft === draft) finishBubbleEdit(false);
        else drawTurns();
      }
    };
    bubble.onpointerdown = event => {
      longPressed = false;
      startX = event.clientX; startY = event.clientY;
      timer = setTimeout(remove, 500);
    };
    bubble.onpointermove = event => {
      if (Math.hypot(event.clientX - startX, event.clientY - startY) > 10) stop();
    };
    bubble.onpointerup = bubble.onpointercancel = bubble.onpointerleave = stop;
    bubble.oncontextmenu = event => { event.preventDefault(); if (!longPressed) remove(); };
    bubble.onclick = () => {
      if (!longPressed) startBubbleEdit(draft);
    };
    bubble.onkeydown = event => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); bubble.click(); }
      if (event.key === "Delete") remove();
    };
  });
  tray.scrollTop = tray.scrollHeight;
}

function drawBubbleEditNotice() {
  const editingBubble = Boolean(composerDraft().bubbleEdit);
  editNotice.classList.toggle("hidden", !editingBubble && !editingMessage);
  editNotice.querySelector("span").textContent = editingBubble ? "正在编辑待发送气泡" : "正在编辑历史消息";
  document.querySelector("#saveBubbleEdit").hidden = !editingBubble;
}

function startBubbleEdit(draft) {
  const state = composerDraft();
  if (composerComposing) return;
  if (state.bubbleEdit?.draft !== draft) {
    if (!finishBubbleEdit(true)) return;
    state.bubbleEdit = { draft, text: input.value, reply: state.reply };
    input.value = draft.text;
    state.reply = draft.reply;
    drawReplyDraft();
    drawBubbleEditNotice();
    resizeComposer();
  }
  input.focus();
}

function finishBubbleEdit(save) {
  const state = composerDraft();
  const edit = state.bubbleEdit;
  if (!edit) return true;
  if (save) {
    const text = input.value.trim();
    if (!text) {
      showMemoryToast("请输入气泡内容");
      return false;
    }
    Object.assign(edit.draft, { text, reply: state.reply });
  }
  input.value = edit.text;
  state.reply = edit.reply;
  delete state.bubbleEdit;
  drawReplyDraft();
  drawBubbleEditNotice();
  resizeComposer();
  drawTurns();
  return true;
}

function stageBubble(event) {
  if ((editingMessage && !editingMessage.groupBubbles) || composerComposing || event.isComposing || conversationId.startsWith("reading-")) return;
  if (event.cancelable !== false) event.preventDefault();
  const state = composerDraft();
  if (state.bubbleEdit) { finishBubbleEdit(true); return; }
  const text = input.value.trim();
  if (!text) return;
  (editingMessage?.groupBubbles || state.bubbles).push({ text, reply: state.reply });
  if (state.reply) {
    delete state.reply;
    drawReplyDraft();
  }
  input.value = "";
  resizeComposer();
  drawTurns();
  schedulePinToLatest();
}

let composerSubmitting = false;
let composerComposing = false;
let failedComposerDraft = "";

function restoreFailedComposerDraft() {
  if (composerComposing || !failedComposerDraft) return;
  const current = input.value;
  const prefix = failedComposerDraft + (current ? "\n" : "");
  const start = input.selectionStart, end = input.selectionEnd;
  input.value = prefix + current;
  failedComposerDraft = "";
  input.setSelectionRange(prefix.length + start, prefix.length + end);
  resizeComposer();
}

document.querySelector("#composer").addEventListener("submit", async event => {
  event.preventDefault();
  if (send.disabled || composerSubmitting || composerComposing) return;
  restoreFailedComposerDraft();
  if (!finishBubbleEdit(true)) return;
  const draft = input.value;
  const text = draft.trim();
  const id = conversationId;
  const state = chatDraft(id);
  const pending = !editingMessage && (state.pokeSave || [...messageCache.values()].some(({message}) =>
    message.meta?.conversation_id === id && message.meta.presentation?.poke_pending &&
    !waitingTurns.some(turn => turn.poke_ids?.includes(message.id))));
  if (!text && !selectedFiles.length && !pending && !(editingMessage ? editingMessage.groupBubbles?.length || editingMessage.attachmentPrompt : state.bubbles.length)) return;
  const keepComposerFocus = !window.matchMedia("(max-width: 760px)").matches;
  if (!keepComposerFocus) input.blur();
  if (editingMessage) {
    if (selectedFiles.length) {
      showMemoryToast("编辑历史消息时不能新增附件", true, 2200);
      return;
    }
    composerSubmitting = true;
    send.disabled = true;
    try {
      await resendHistoricalMessage(editingMessage, text, draft, editingMessage.groupBubbles);
    } catch (error) {
      status.textContent = "编辑重发未开始";
      showMemoryToast(error.message, true, 2600);
    } finally {
      composerSubmitting = false;
      send.disabled = false;
      if (keepComposerFocus) input.focus();
    }
    return;
  }
  const filesToSend = [...selectedFiles];
  const bubbles = state.bubbles.splice(0);
  const reply = text || filesToSend.length ? state.reply : undefined;
  if (reply) { delete state.reply; drawReplyDraft(); }
  const payload = { ...bubblePayload({ text, reply }), bubbles: bubbles.map(bubblePayload) };
  const signature = JSON.stringify([payload, filesToSend.map(file => [file.name, file.size, file.lastModified])]);
  const turnId = state.retry?.signature === signature ? state.retry.turnId : crypto.randomUUID();
  const route = { conversation_id: id, agent_id: agentId, provider_id: providerId };
  if (bubbles.length) drawTurns();
  composerSubmitting = true;
  send.disabled = true;
  conversationsButton.disabled = true;
  files.disabled = true;
  imageFiles.disabled = true;
  cameraFile.disabled = true;
  clearFiles.disabled = true;
  send.setAttribute("aria-busy", "true");
  input.value = "";
  resizeComposer();
  showTypingIndicator();
  let phase = filesToSend.length ? "upload" : "send";
  try {
    if (state.pokeSave && !await state.pokeSave) throw new Error("互动未保存，请检查聊天记录");
    await ensureSelectedProviderVision(filesToSend);
    if (filesToSend.length && id === conversationId) {
      uploadFeedback = showUploadFeedback(text, filesToSend);
      // Already shown in the chat: avoid a duplicate preview in the composer.
      pendingFiles.classList.add("hidden");
    }
    status.textContent = filesToSend.length ? "正在上传…" : "正在发送…";
    const attachments = [];
    for (const file of filesToSend) attachments.push(await upload(file, "chat"));
    phase = "send";
    uploadFeedback?.sending();
    status.textContent = "正在发送…";
    if (id === conversationId) await reportSpaceTransition();
    const response = await fetch(`${API}/app/send`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify({
        ...payload,
        attachments,
        turn_id: turnId, ...route,
        sender_id: SENDER_ID,
      }),
    });
    if (!response.ok) {
      const result = await response.json().catch(() => null);
      throw new Error(result?.error || result?.detail || String(response.status));
    }
    const result = await response.json();
    uploadFeedback?.remove();
    uploadFeedback = null;
    state.retry = null;
    if (id !== conversationId) return;
    if (!result.queued) {
      for (const message of result.messages || []) {
        if (!messageNodes.has(message.id) || message.meta?.presentation?.poke_turn) render(message);
      }
    } else if (stream?.readyState !== 1) connectStream();
    selectedFiles = [];
    files.value = "";
    showSelectedFiles();
    conversationBound = true;
    summaryUi.refreshProgress(true);
    status.textContent = result.queued ? "等待发送" : "已发送";
  } catch (error) {
    // A saved message may arrive over SSE before the HTTP response reaches us.
    const savedByStream = id === conversationId && (waitingTurns.some(turn => turn.turn_id === turnId)
      || [...messageCache.values()].some(({ message }) => message.meta?.presentation?.turn_id === turnId || message.meta?.presentation?.poke_turn === turnId));
    const currentText = id === conversationId ? input.value : state.text;
    const restoreAsBubble = !savedByStream && text && (state.bubbleEdit || state.reply || (reply && currentText));
    if (restoreAsBubble) bubbles.push({ text, reply });
    if (reply && !savedByStream && !state.reply && !restoreAsBubble) {
      state.reply = reply;
      if (id === conversationId) drawReplyDraft();
    }
    if (id !== conversationId) {
      uploadFeedback?.remove();
      uploadFeedback = null;
      state.bubbles.unshift(...bubbles);
      if (!restoreAsBubble) state.text = draft + state.text;
      state.retry = { signature, turnId };
      return;
    }
    if (savedByStream) {
      uploadFeedback?.remove();
      uploadFeedback = null;
      selectedFiles = [];
      files.value = "";
      showSelectedFiles();
      conversationBound = true;
      summaryUi.refreshProgress(true);
      state.retry = null;
    } else {
      if (!typingIndicator?.dataset.replySource) hideTypingIndicator();
      state.retry = { signature, turnId };
      state.bubbles.unshift(...bubbles);
      if (bubbles.length) drawTurns();
      failedComposerDraft = restoreAsBubble ? "" : draft;
      restoreFailedComposerDraft();
      uploadFeedback?.remove();
      uploadFeedback = null;
      // Restore unchanged candidates on failure so retry needs no reselection.
      if (filesToSend.length) pendingFiles.classList.remove("hidden");
      showMemoryToast(error.message, true, 4000);
      status.textContent = phase === "upload" ? error.message
        : error.message === "provider_id is not configured"
          ? "这条线路尚未配置"
          : error.message.includes("图片输入") ? error.message : "发送失败 · 重试";
    }
  } finally {
    composerSubmitting = false;
    send.disabled = false;
    conversationsButton.disabled = false;
    files.disabled = false;
    imageFiles.disabled = false;
    cameraFile.disabled = false;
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
document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => closeSurfaceDialog(document.getElementById(button.dataset.close))));
modelSheet.addEventListener("click", event => {
  if (event.target === modelSheet) closeSurfaceDialog(modelSheet);
});
for (const dialog of [modelSheet, memoryDetailDialog]) {
  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    closeSurfaceDialog(dialog);
  });
  dialog.addEventListener("close", () => resetSurfaceDialog(dialog));
}

let drawerGesture = null;
let suppressDrawerClick = false;
const DRAWER_TRIGGER_RATIO = .28;
const DRAWER_INTENT_DISTANCE = 7;

function startDrawerGesture(event, dialog, opening) {
  if (!event.isPrimary || (event.pointerType === "mouse" && event.button !== 0)) return;
  if (event.target.closest("textarea,input,[contenteditable='true']") || window.getSelection()?.toString()) return;
  if (opening && event.target.closest("button,a,label,summary") && !event.target.closest(".home-edge")) return;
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
for (const surface of [views.home, views.chat]) {
  surface.addEventListener("pointerdown", event => {
    if (conversationDialog.open || settingsDrawer.open || surface.classList.contains("hidden")) return;
    const bounds = surface.getBoundingClientRect();
    if (event.clientX <= bounds.left + bounds.width * DRAWER_TRIGGER_RATIO) startDrawerGesture(event, conversationDialog, true);
    else if (event.clientX >= bounds.right - bounds.width * DRAWER_TRIGGER_RATIO) startDrawerGesture(event, settingsDrawer, true);
  });
  surface.addEventListener("pointermove", moveDrawerGesture);
  surface.addEventListener("pointerup", event => finishDrawerGesture(event));
  surface.addEventListener("pointercancel", event => finishDrawerGesture(event, true));
}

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
document.querySelector("#enterChat").addEventListener("click", () => { closeConversationDrawer(false); go("chat"); });
document.querySelector("#homeConversations").addEventListener("click", openConversations);
document.querySelector("#homeFunctions").addEventListener("click", showSettingsDrawer);
document.querySelector("#backHome").addEventListener("click",()=>navigationBack(()=>go("home")));
document.querySelector("#homeSettings").addEventListener("click", () => { enterDrawerFunction(); openSettings(currentView()); });
document.querySelector("#homeMemory").addEventListener("click", () => { enterDrawerFunction(); openMemoryCenter(); });
document.querySelector("#homeCollection").addEventListener("click", () => { enterDrawerFunction(); go("collection",{albumId:null,imageId:null}); });
document.querySelector("#homeReading").addEventListener("click", () => { enterDrawerFunction(); readingRoom.openFrom({ returnView: currentView() }); go("reading"); });
document.querySelector("#homeWorkroom").addEventListener("click", () => {
  settleSurfaceTransition();
  enterDrawerFunction({ keepOpen: true });
  const query = new URLSearchParams({ drawer: "1", return: currentView() });
  const key = rememberWorkroomReturn();
  if (key) query.set("return_state", key);
  location.href = "/workroom/?" + query;
});
document.querySelector("#settingsHome").addEventListener("click",()=>{
  if(activeSettingsCategory==="updates"&&versionEntry){
    const target = workroomBackUrl();
    if (!window.workroomNavigation?.backTo(target)) location.href = target;
    return;
  }
  if(activeSettingsCategory==="model"&&modelManagerMode==="manage"&&document.querySelector("#modelEditDrawer").open){
    document.querySelector("#modelEditorBack").click();return;
  }
  navigationBack(()=>{
    if(activeSettingsCategory==="updates")location.href="/workroom/?tools=1&return=home";
    else if(activeSettingsCategory==="capability-input")showSettingsCategory("capabilities");
    else if(activeSettingsCategory)showSettingsCategory(["model","voice","imagen"].includes(activeSettingsCategory)?"connections":"");
    else go(settingsReturnView||"home");
  });
});
document.querySelector("#memoryBack").addEventListener("click", backFromMemory);
document.querySelectorAll("[data-memory-target]").forEach(button => {
  button.addEventListener("click", () => {
    const tab = button.hasAttribute("data-mind-nav") || button.hasAttribute("data-memory-tab");
    if (tab && button.getAttribute("aria-current") === "page") return;
    if (button.dataset.mindNav === "home") backFromMemory();
    else showMemoryPage(button.dataset.memoryTarget, { tab });
  });
});
document.querySelectorAll("[data-memory-connections]").forEach(button => {
  button.addEventListener("click", () => {
    modelManagerKind = button.dataset.memoryConnections || "embedding";
    openSettings("memory", "model");
  });
});
document.querySelector("#readingReturn").addEventListener("click", event => {
  if(!currentHomeEntry()?.depth&&!drawerFunctionOrigin)return;
  event.stopImmediatePropagation();
  navigationBack(()=>go(drawerFunctionOrigin||"home"));
}, true);
window.addEventListener("pageshow", event => {
  restoreFunctionDrawer();
  if (!event.persisted) return;
  const saved = readWorkroomReturn();
  if (saved) finishWorkroomReturn(saved, false);
});
document.querySelector("#refreshMemoryRecords").addEventListener("click", () => loadMemoryList(true));
document.querySelector("#memoryAllTab").addEventListener("click", () => setMemoryTab("all"));
document.querySelector("#memoryWritesTab").addEventListener("click", () => setMemoryTab("writes"));
document.querySelector("#memoryInjectionsTab").addEventListener("click", () => setMemoryTab("injections"));
memoryLoadMore.addEventListener("click", () => loadMemoryList(false));
function bindSheetDrag(dialog, handle) {
  let dragStart = 0;
  let dragging = false;
  handle.addEventListener("pointerdown", event => {
    dragStart = event.clientY;
    dragging = true;
    handle.setPointerCapture(event.pointerId);
  });
  handle.addEventListener("pointermove", event => {
    if (!dragging) return;
    dialog.style.setProperty("--sheet-drag", `${Math.max(0, event.clientY - dragStart)}px`);
  });
  const finishDrag = event => {
    if (!dragging) return;
    dragging = false;
    const distance = Math.max(0, event.clientY - dragStart);
    if (distance > 90) closeSurfaceDialog(dialog);
    else dialog.style.removeProperty("--sheet-drag");
  };
  handle.addEventListener("pointerup", finishDrag);
  handle.addEventListener("pointercancel", finishDrag);
}
bindSheetDrag(modelSheet, document.querySelector("#modelSheetHandle"));
installSelectSheet({ show: showSurfaceDialog, close: closeSurfaceDialog, reset: resetSurfaceDialog, bindDrag: bindSheetDrag });
window.addEventListener("popstate",onHomeHistoryChange);
window.addEventListener("hashchange",onHomeHistoryChange);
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
  if (composerDraft().bubbleEdit) {
    finishBubbleEdit(false);
    input.focus();
    return;
  }
  clearEditMode();
  drawTurns();
  input.value = "";
  resizeComposer();
  input.focus();
});
document.querySelector("#saveBubbleEdit").addEventListener("click", () => {
  if (!composerComposing && finishBubbleEdit(true)) input.focus();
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

[files, imageFiles, cameraFile].forEach(inputNode => inputNode.addEventListener("change", async () => {
  send.disabled = true;
  try {
    await selectAttachments(inputNode);
  } finally {
    send.disabled = false;
  }
}));
document.querySelector("#pickAttachment").addEventListener("click", () => {
  if (!send.disabled) files.click();
});
clearFiles.addEventListener("click", () => {
  selectedFiles = [];
  files.value = "";
  showSelectedFiles();
});

input.addEventListener("compositionstart", () => { composerComposing = true; });
function finishComposerComposition() {
  composerComposing = false;
  // Wait for the IME's final input event before restoring a failed send.
  setTimeout(() => {
    if (composerComposing) return;
    restoreFailedComposerDraft();
    resizeComposer();
    schedulePinToLatest();
  }, 0);
}
input.addEventListener("compositionend", finishComposerComposition);
input.addEventListener("blur", () => {
  if (composerComposing) finishComposerComposition();
});
input.addEventListener("input", event => {
  if (composerComposing || event.isComposing) return;
  if (!literalNewline && (!editingMessage || editingMessage.groupBubbles) && !conversationId.startsWith("reading-")
      && ["insertParagraph", "insertLineBreak"].includes(event.inputType)
      && input.value[input.selectionStart - 1] === "\n") {
    input.setRangeText("", input.selectionStart - 1, input.selectionStart, "end");
    stageBubble(event);
    return;
  }
  resizeComposer();
  schedulePinToLatest();
});

let literalNewline = false;
input.addEventListener("keydown", event => {
  literalNewline = event.shiftKey || event.ctrlKey || event.altKey || event.metaKey;
  if (event.key === "Enter" && !literalNewline && event.keyCode !== 229 && event.cancelable !== false) stageBubble(event);
});
input.addEventListener("keyup", () => { literalNewline = false; });
input.addEventListener("beforeinput", event => {
  if (!literalNewline && event.cancelable && ["insertParagraph", "insertLineBreak"].includes(event.inputType)) {
    stageBubble(event);
  }
});

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) updateHomeTime();
  if (app.classList.contains("hidden")) return;
  if (document.hidden) stream?.close();
  else history().then(connectStream).catch(() => status.textContent = "暂时离线");
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).catch(() => {});
}
const oldSecret = localStorage.getItem(SECRET_KEY);
localStorage.removeItem(SECRET_KEY);
localStorage.removeItem("sienna_speak_replies");

function showExternalLogin() {
  if (!login) {
    const template = document.querySelector("#externalLoginTemplate");
    login = template.content.firstElementChild.cloneNode(true);
    template.after(login);
    login.querySelector("form").addEventListener("submit", async event => {
      event.preventDefault();
      const secret = login.querySelector("#secret");
      const button = login.querySelector("button");
      const password = secret.value.trim();
      secret.value = "";
      button.disabled = true;
      try {
        await enterExternalSession(password);
      } catch {
        login.querySelector("#loginError").textContent = "家门密码不对，或电脑后台尚未启动。";
      } finally {
        button.disabled = false;
      }
    });
  }
  startup.classList.add("hidden");
  login.classList.remove("hidden");
}

async function enterExternalSession(secret) {
  const response = await fetch(`${API}/app/session`, {
    method: "POST", headers: { Authorization: `Bearer ${secret}` },
  });
  if (!response.ok) throw new Error(String(response.status));
  await enter(true);
}

let startupTimer;
let startupPending = false;
async function startHome() {
  if (startupPending) return;
  startupPending = true;
  clearTimeout(startupTimer);
  const retry = document.querySelector("#startupRetry");
  const message = document.querySelector("#startupStatus");
  retry.classList.add("hidden");
  message.textContent = "正在回家…";
  try {
    const response = await fetch(`${API}/app/access-mode`, { cache: "no-store" });
    if (!response.ok) throw new Error(String(response.status));
    const { mode } = await response.json();
    if (mode === "mobile") {
      await enter(false, "chat");
    } else if (mode === "external") {
      try {
        if (oldSecret) await enterExternalSession(oldSecret);
        else await enter();
      } catch (error) {
        if (error.message !== "401") throw error;
        showExternalLogin();
      }
    } else {
      throw new Error("unknown access mode");
    }
  } catch {
    message.textContent = "暂时连不上小家，正在自动重连…";
    retry.classList.remove("hidden");
    startupTimer = setTimeout(startHome, 3000);
  } finally {
    startupPending = false;
  }
}

document.querySelector("#startupRetry").addEventListener("click", startHome);
void startHome();

updateHomeTime();
mountHomeMusicBox(views.home);
setInterval(updateHomeTime, 60_000);
