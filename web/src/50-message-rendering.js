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
