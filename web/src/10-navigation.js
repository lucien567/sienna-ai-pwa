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

function showTypingIndicator() {
  if (typingIndicator?.isConnected) return;
  typingIndicator = document.createElement("div");
  typingIndicator.className = "message-group ai-reply typing-indicator";
  typingIndicator.setAttribute("aria-label", "Lucien 正在输入");
  typingIndicator.innerHTML = '<span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span>';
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

