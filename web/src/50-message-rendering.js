function refreshVoices() {
  voices = speechSynthesis.getVoices();
}

function cleanForSpeech(text) {
  return text
    .replace(/```[\s\S]*?```/g, " 代码块 ")
    .replace(/!\[([^\]]*)\]\([^)]+\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "链接")
    .replace(/[`*_~>#|]/g, "")
    .replace(/^\s*(?:[-+]|\d+[.)])\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

function speak(text) {
  if (!("speechSynthesis" in window) || document.hidden) return;
  const spokenText = cleanForSpeech(text);
  if (!spokenText) return;
  speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(spokenText);
  utterance.lang = "zh-CN";
  utterance.rate = 0.95;
  const voice = voices.find(item => /^zh(?:-|_)/i.test(item.lang));
  if (voice) utterance.voice = voice;
  speechSynthesis.speak(utterance);
}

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
      if (followLatest) scrollToLatest(false);
      else updateScrollButton();
    });
    link.append(image);
  }
  bubble.append(link);
}

function putMessageInComposer(message, sendNow) {
  input.value = message?.text || "";
  selectedFiles = [];
  files.value = "";
  showSelectedFiles();
  input.focus();
  if (sendNow) document.querySelector("#composer").requestSubmit();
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
      button.setAttribute("aria-label", "复制回复");
      button.title = "复制回复";
    }, 1600);
  } catch {
    showMemoryToast("复制失败，请长按正文复制", true, 2200);
  }
}

async function retryReply(messageId, mode, button) {
  button.disabled = true;
  status.textContent = "Lucien 正在重新尝试…";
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
    button.disabled = false;
    status.textContent = error.message === "conversation is busy" ? "Lucien 还在写…" : "重试未开始";
    showMemoryToast("重试未开始，请稍后再试", true, 2200);
  }
}

function render(message, { autoScroll = true, beforeNode = null } = {}) {
  if (message.meta?.conversation_id !== conversationId) return;
  if (message.type === "reply_delta" || message.kind === "reply_delta" || message.id == null) return;
  const wasFollowing = followLatest;
  const previous = messageCache.get(message.id);
  const sourceMessage = message.from === "human"
    ? null
    : messageCache.get(message.meta?.reply_to_message_id || previous?.message?.meta?.reply_to_message_id)?.message
      || lastHumanMessage;
  if (message.from !== "human" && !message.meta?.reply_to_message_id && sourceMessage?.id) {
    message.meta = { ...message.meta, reply_to_message_id: sourceMessage.id };
  }
  messageCache.set(message.id, { message });
  empty.remove();
  // A single saved reply can display as several chat bubbles without splitting
  // its message ID, attachments, text or reply-level actions.
  const paragraphs = message.from === "human"
    ? [message.text || ""]
    : (message.text || "").split(/\r?\n[ \t]*\r?\n+/).filter(part => part.trim());
  if (!paragraphs.length) paragraphs.push("");
  const bubbles = paragraphs.map(paragraph => {
    const bubble = document.createElement("div");
    bubble.className = `message ${message.from === "human" ? "human" : "ai"}`;
    bubble.textContent = paragraph;
    return bubble;
  });
  if (message.from === "human" && (!lastHumanMessage || message.id > lastHumanMessage.id)) {
    lastHumanMessage = message;
  }
  for (const attachment of message.meta?.attachments || []) {
    appendAttachment(bubbles[bubbles.length - 1], attachment, attachment.url);
  }
  const group = document.createElement("div");
  group.className = `message-group ${message.from === "human" ? "human-group" : "ai-reply"}`;
  const tools = document.createElement("div");
  tools.className = "message-tools";
  if (message.from === "human") {
    tools.append(messageTool("编辑", EDIT_ICON, () => putMessageInComposer(message, false)));
  } else if (message.kind === "reply") {
    const replyStatus = message.meta?.reply_status || "succeeded";
    if (replyStatus !== "retrying") {
      tools.append(messageTool("记忆详情", MEMORY_ICON, () => openMessageMemory(message.id)));
      tools.append(messageTool("复制回复", COPY_ICON, button => copyReply(message.text, button)));
    }
    if (replyStatus === "succeeded") {
      const speaker = messageTool("朗读这条回复", SPEAK_ICON, () => speak(message.text));
      speaker.disabled = !("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window);
      tools.append(speaker);
      if (sourceMessage) tools.append(messageTool("重新生成", RETRY_ICON, button => retryReply(message.id, "regenerate", button)));
    } else if (replyStatus === "failed") {
      tools.append(messageTool("重试", RETRY_ICON, button => retryReply(message.id, "failure_retry", button)));
    }
  }
  group.append(...bubbles, tools);
  const existing = messageNodes.get(message.id);
  if (existing) existing.replaceWith(group);
  else if (beforeNode) messages.insertBefore(group, beforeNode);
  else messages.append(group);
  messageNodes.set(message.id, group);
  if (autoScroll && (wasFollowing || message.from === "human")) {
    requestAnimationFrame(() => scrollToLatest(false));
  } else {
    requestAnimationFrame(updateScrollButton);
  }
  if (message.from !== "human") {
    status.textContent = message.meta?.reply_status === "retrying" ? "Lucien 正在重新尝试…" : "在家";
  }
}

