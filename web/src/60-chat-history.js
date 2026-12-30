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

