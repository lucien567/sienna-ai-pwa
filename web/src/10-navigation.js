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

function scrollToLatest(smooth = false) {
  followLatest = true;
  messages.scrollTo({ top: messages.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  scrollToLatestButton.classList.add("hidden");
}

function currentView() {
  return location.hash.match(/^#\/(home|chat|settings|memory|reading)$/)?.[1] || "home";
}

function showView() {
  const active = currentView();
  for (const [name, view] of Object.entries(views)) view.classList.toggle("hidden", name !== active);
  if (active !== "settings") apiKey.value = "";
  if (active === "chat") {
    requestAnimationFrame(() => scrollToLatest(false));
    if (!document.hidden) input.focus();
    loadPersonalityGrowthNotice();
  }
  if (active === "settings") loadSettings();
  if (active === "memory") loadMemoryList(true);
  if (active === "reading") readingRoom.enter();
  else readingRoom.leave();
}

function go(view) {
  location.hash = `#/${view}`;
}

function openSettings(returnView) {
  settingsReturnView = returnView;
  document.querySelector("#settingsHome").setAttribute("aria-label", returnView === "chat" ? "返回聊天" : "回家");
  go("settings");
}

function openMemoryCenter(tab = "writes") {
  setMemoryTab(tab, false);
  go("memory");
}

