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
      input.focus();
    }
    return;
  }
  const filesToSend = [...selectedFiles];
  send.disabled = true;
  input.readOnly = true;
  for (const button of [newChat, conversationsButton, document.querySelector("#agentButton")]) button.disabled = true;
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
    showTypingIndicator();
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
    for (const button of [newChat, conversationsButton, document.querySelector("#agentButton")]) button.disabled = false;
    files.disabled = false;
    clearFiles.disabled = false;
    send.removeAttribute("aria-busy");
    input.focus();
  }
});

function startConversation() {
  setRoute(agentId, providerId, false);
  conversationDialog.close();
  if (chatMenuDialog.open) chatMenuDialog.close();
  go("chat");
  return switchConversation(`chat-${crypto.randomUUID()}`);
}
newChat.addEventListener("click", () => startConversation());
document.querySelector("#listNewChat").addEventListener("click", () => startConversation());
conversationsButton.addEventListener("click", () => {
  if (chatMenuDialog.open) chatMenuDialog.close();
  openConversations();
});
document.querySelector("#closeConversations").addEventListener("click", () => conversationDialog.close());
document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => document.getElementById(button.dataset.close).close()));
for (const dialog of [chatMenuDialog, conversationDialog, modelSheet]) {
  dialog.addEventListener("click", event => {
    if (event.target === dialog) dialog.close();
  });
}
pushButton.addEventListener("click", togglePush);
document.querySelector("#enterChat").addEventListener("click", () => go("chat"));
document.querySelector("#backHome").addEventListener("click", () => {
  chatMenuDialog.close();
  go("home");
});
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
document.querySelector("#chatMenuButton").addEventListener("click", () => chatMenuDialog.showModal());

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
    if (resized && followLatest && currentView() === "chat") requestAnimationFrame(() => scrollToLatest(false));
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

input.addEventListener("input", resizeComposer);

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

if ("speechSynthesis" in window) {
  refreshVoices();
  speechSynthesis.addEventListener("voiceschanged", refreshVoices);
}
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
