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
