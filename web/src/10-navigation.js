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

function transitionSurface(update) {
  if (document.startViewTransition && !reducedMotion()) document.startViewTransition(update);
  else update();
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
  return location.hash.match(/^#\/(home|chat|settings|memory|reading|stats)$/)?.[1] || "home";
}

function showView() {
  const active = currentView();
  reportNotificationPresence();
  for (const [name, view] of Object.entries(views)) view.classList.toggle("hidden", name !== active);
  if (active !== "settings") apiKey.value = "";
  if (active === "chat") {
    if (!messageNodes.size || followLatest) schedulePinToLatest();
    if (!codexModels.length && !settingsData.length) refreshModelPickerSettings().catch(() => {});
  }
  if (active === "settings") {
    if (versionEntry && !versionEntryOpened) { versionEntryOpened = true; showSettingsCategory("updates"); }
    loadSettings();
  }
  if (active === "memory") showMemoryPage(memoryPage);
  else stopMemoryIndexPolling();
  if (active === "stats") loadUsageStats();
  if (active === "reading") readingRoom.enter();
  else readingRoom.leave();
  restoreFunctionDrawer();
}

const versionEntry = new URLSearchParams(location.search).get("from") === "workroom";
let versionEntryOpened = false;
const entryReturnView = new URLSearchParams(location.search).get("return") === "chat" ? "chat" : "home";
const entryWorkroomSession = new URLSearchParams(location.search).get("workroom_session") || "";
const workroomBackUrl = () => "/workroom/?" + new URLSearchParams({ return: entryReturnView, tools: "1", ...(entryWorkroomSession ? { session: entryWorkroomSession } : {}) });
let drawerFunctionOrigin = "";
function enterDrawerFunction() {
  drawerFunctionOrigin = currentView();
  window.history.replaceState({ ...window.history.state, restoreFunctions: true }, "");
  closeDrawer(settingsDrawer, false);
}
function restoreFunctionDrawer() {
  const url = new URL(location.href);
  const restore = window.history.state?.restoreFunctions || url.searchParams.get("drawer") === "functions";
  if (!restore || !["home", "chat"].includes(currentView()) || app.classList.contains("hidden")) return;
  const next = { ...window.history.state };
  delete next.restoreFunctions;
  url.searchParams.delete("drawer");
  window.history.replaceState(next, "", url);
  drawerFunctionOrigin = "";
  showSettingsDrawer();
}
function returnFromDrawerFunction(target) {
  if (drawerFunctionOrigin === target) {
    window.history.back();
  } else {
    go(target);
  }
}
function go(view) {
  location.hash = `#/${view}`;
}

function openSettings(returnView, category = "") {
  settingsReturnView = returnView;
  showSettingsCategory(category);
  go("settings");
}

let memoryReturnView = "settings";
function openMemoryCenter(page = "overview") {
  const from = currentView();
  if (from !== "memory" && !(from === "settings" && settingsReturnView === "memory")) memoryReturnView = from;
  memoryPage = page;
  if (from === "memory") showMemoryPage(page);
  else go("memory");
}

