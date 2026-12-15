import { renderMarkdown } from "../markdown.js?v=5";

const byId = id => document.getElementById(id);
const returnParams = new URLSearchParams(location.search);
const returnView = returnParams.get("return") === "chat" ? "chat" : "home";
const returnState = returnParams.get("return_state");
const workroomReturn = byId("workroomReturn");
const homeReturn = new URLSearchParams({ drawer: "functions" });
if (returnState) homeReturn.set("return_state", returnState);
workroomReturn.href = "/?" + homeReturn + "#/" + returnView;
workroomReturn.addEventListener("click", event => {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (returnParams.get("drawer") !== "1") return;
  if (window.workroomNavigation?.backTo(workroomReturn.href)) event.preventDefault();
});
const project = byId("project");
const channel = byId("channel");
const responsesBase = byId("responses-base-url");
const responsesKey = byId("responses-api-key");
const model = byId("model");
const reasoning = byId("reasoning");
const title = byId("title");
const transcript = byId("transcript");
const empty = byId("empty");
const prompt = byId("prompt");
const status = byId("status");
const notice = byId("notice");
const approval = byId("approval");
const fileViewer = byId("viewer");
const statusLabels = {
  idle: "就绪", running: "运行中", completed: "已完成",
  failed: "运行失败", stopped: "已停止", stopping: "正在停止"
};
const channelLabels = { official: "Codex 官方账号", responses: "第三方 Responses API" };
const terminalStates = new Set(["completed", "failed", "stopped", "idle"]);
const sessionPreference = "sienna-workroom-session";

let config;
let responseModels = [];
let current;
let selection = 0;
let pending = false;
let stream;
let connectionRevision = 0;
let retry;
let cursor = 0;
let lastMessage;
let pendingApproval;
let pendingQuestion;
let interactionEventId;
let developmentProcess;
let directory = "";
let fileRequest = 0;
let previewContent;
let gitRevision = 0;
let gitState;
let replyErrorVisible = false;
const allowTools = byId("allow-tools");
const taskResult = byId("task-result");
const drafts = new Map();
const imageDrafts = new Map();
let selectedImages = [];
let imagePreviewUrls = [];
const uploadedImages = new WeakMap();

async function api(path, method = "GET", payload) {
  const options = { method, cache: "no-store" };
  if (payload !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(payload);
  }
  const response = await fetch(`/relay/workroom${path}`, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = new Error(typeof body.detail === "string" ? body.detail : (body.error || `请求失败（${response.status}）`));
    error.status = response.status;
    throw error;
  }
  return response.status === 204 ? null : response.json();
}

function sessionPath(id = current.id) {
  return `/sessions/${encodeURIComponent(id)}`;
}

function displayError(error, allowHome = false, recoverWithReply = false) {
  replyErrorVisible = recoverWithReply;
  notice.replaceChildren(document.createTextNode(error.message));
  if (allowHome) {
    const home = document.createElement("a");
    home.href = "/#/home";
    home.textContent = "前往小家登录";
    notice.append("　", home);
  }
  notice.hidden = false;
}

function clearError() {
  replyErrorVisible = false;
  notice.hidden = true;
  notice.replaceChildren();
}

function clearReplyError() {
  if (replyErrorVisible) clearError();
}

function options(select, entries, value) {
  select.replaceChildren(...entries.map(item => new Option(item.label, item.id)));
  if (entries.some(item => item.id === value)) select.value = value;
}

function isArchived(session = current) {
  return !!session && (session.agent !== "codex" || !config.projects.some(item => item.id === session.project));
}

function updateModels(value) {
  options(model, channel.value === "responses" ? responseModels : config.models, value);
  if (value && ![...model.options].some(item => item.value === value)) {
    model.append(new Option(value, value));
    model.value = value;
  }
  if (!model.options.length) {
    model.append(new Option(channel.value === "responses" ? "请先获取模型" : "暂无可用模型", ""));
  }
}

function updateControls() {
  const running = !!current && !terminalStates.has(current.status);
  const archived = isArchived();
  const connected = !!current && !archived && config.channels[current.channel];
  const statusKey = current?.status ?? "idle";
  const label = archived ? "历史会话 · 只读" : statusLabels[statusKey] || (running ? "运行中" : statusKey);
  if (status.textContent !== label) status.textContent = label;
  status.dataset.running = running;
  byId("send").disabled = pending || running || !connected;
  byId("add-images").disabled = pending || running || !connected;
  for (const button of byId("image-drafts").children) {
    if (button.lastElementChild) button.lastElementChild.disabled = pending || running;
  }
  byId("stop").hidden = !running;
  byId("stop").disabled = pending || statusKey === "stopping";
  byId("save-session").disabled = pending || running || archived || (!current && (!project.value || !model.value || !config.channels[channel.value]));
  byId("new-session").disabled = pending;
  model.disabled = pending || running || archived;
  project.disabled = pending || !!current;
  channel.disabled = pending || !!current;
  const connection = byId("responses-settings");
  connection.hidden = archived || channel.value !== "responses";
  connection.disabled = pending || running || connection.hidden;
  reasoning.disabled = pending || running || archived;
  title.disabled = pending || running || archived;
  approval.hidden = !running || statusKey === "stopping" || !pendingApproval?.id;
  byId("question").hidden = !running || statusKey === "stopping" || !pendingQuestion?.id;
  byId("submit-answer").disabled = pending;
  byId("approve-session").disabled = pending;
  byId("approve").disabled = pending;
  byId("deny").disabled = pending;
  const gitBlocked = pending || running || !gitState?.branch || gitState.branch === "main";
  byId("commit").disabled = gitBlocked || !byId("changes").querySelector(":checked");
  byId("push").disabled = gitBlocked || !gitState?.github;
  byId("create-pull").disabled = gitBlocked || !gitState?.github;
}

function updateHeading() {
  byId("heading").textContent = current?.title || "新会话";
  const projectName = config.projects.find(item => item.id === current?.project)?.name || current?.project;
  const source = current?.agent === "pi" ? "Pi 历史" : channelLabels[current?.channel];
  byId("session-meta").textContent = current ? [projectName, source].filter(Boolean).join(" · ") : "";
  byId("model-summary").textContent = current?.model || "";
}

function row(list, label, action) {
  const item = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.addEventListener("click", action);
  item.append(button);
  list.append(item);
  return button;
}

function renderHistory() {
  const list = byId("sessions");
  list.replaceChildren();
  for (const session of config.sessions) {
    const button = row(list, session.title || "未命名会话", () => {
      if (pending) return;
      byId("history").close();
      openSession(session.id).catch(displayError);
    });
    if (session.id === current?.id) button.setAttribute("aria-current", "true");
    const item = button.parentElement;
    item.className = "session-row";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "session-delete";
    remove.textContent = "删除";
    remove.setAttribute("aria-label", `删除会话：${session.title || "未命名会话"}`);
    remove.disabled = !terminalStates.has(session.status);
    remove.addEventListener("click", () => deleteSession(session));
    item.append(remove);
  }
}

function deleteSession(session) {
  if (pending || !terminalStates.has(session.status)) return;
  if (!window.confirm(`删除「${session.title || "未命名会话"}」及其工作间聊天记录？此操作不可撤销，不会删除项目代码或 Git 分支。`)) return;
  closeDrawer(byId("history"), false);
  return perform(async () => {
    await api(sessionPath(session.id), "DELETE");
    config.sessions = config.sessions.filter(item => item.id !== session.id);
    if (current?.id === session.id) newSession();
    else renderHistory();
    drafts.delete(session.id);
    imageDrafts.delete(session.id);
  });
}

function updateHistory() {
  const position = config.sessions.findIndex(item => item.id === current.id);
  if (position < 0) config.sessions.unshift(current);
  else config.sessions[position] = current;
  renderHistory();
}

function resetTranscript() {
  transcript.replaceChildren(empty, taskResult);
  updateUsage({});
  resetTaskTests();
  empty.hidden = false;
  developmentProcess = undefined;
  lastMessage = undefined;
  pendingApproval = undefined;
  pendingQuestion = undefined;
  interactionEventId = undefined;
  cursor = 0;
}

function paintMessage(message) {
  if (message.role !== "assistant") {
    message.body.textContent = message.text;
  } else if (!message.paintPending) {
    message.paintPending = true;
    requestAnimationFrame(() => {
      message.paintPending = false;
      const atBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 100;
      renderMarkdown(message.body, message.text);
      if (atBottom && message.body.isConnected) transcript.scrollTop = transcript.scrollHeight;
    });
  }
}

function appendMessage(role, text, delta) {
  if ((delta && lastMessage?.role === role) || (role === "assistant" && lastMessage?.delta && !delta)) {
    if (delta) lastMessage.text += text;
    else if (text.startsWith(lastMessage.text)) lastMessage.text = text;
    else if (!lastMessage.text.endsWith(text)) lastMessage.text += text;
    lastMessage.delta = delta;
    paintMessage(lastMessage);
    return;
  }
  const element = document.createElement("article");
  const label = document.createElement("p");
  const body = document.createElement("div");
  element.className = "message";
  element.dataset.role = role;
  label.className = "message-label";
  label.textContent = role === "user" ? "你" : (current.agent === "pi" ? "Pi" : "Codex");
  body.className = "message-text";
  element.append(label, body);
  empty.hidden = true;
  transcript.insertBefore(element, taskResult);
  lastMessage = { role, body, text, delta };
  paintMessage(lastMessage);
}

function startDevelopmentProcess() {
  const element = document.createElement("details");
  const summary = document.createElement("summary");
  const entries = document.createElement("ol");
  element.className = "development-process panel";
  element.open = false;
  entries.className = "logs panel-body";
  element.append(summary, entries);
  transcript.insertBefore(element, taskResult);
  developmentProcess = { summary, entries, status: "running", step: "" };
  updateProcessStatus("running");
}

function updateProcessStatus(status) {
  if (!developmentProcess) return;
  const process = developmentProcess;
  process.status = status;
  const step = status === "running" && process.step ? ` · ${process.step}` : "";
  process.summary.textContent = `开发过程 · ${statusLabels[status] || status}${step}`;
}

function appendProcess(label, message, step) {
  if (!developmentProcess) startDevelopmentProcess();
  if (label || message) {
    const line = document.createElement("li");
    line.textContent = label ? `${label} · ${message}` : message;
    developmentProcess.entries.append(line);
  }
  if (step) {
    developmentProcess.step = step.split("\n")[0].trim().slice(0, 90);
    updateProcessStatus(developmentProcess.status);
  }
}

function appendCallout(message, className) {
  const section = document.createElement("p");
  section.className = className;
  section.textContent = message;
  transcript.insertBefore(section, taskResult);
  empty.hidden = true;
}

function appendEvent(event, historical = false) {
  const atBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 100;
  const message = String(event.text ?? "");
  switch (event.type) {
    case "user":
      archiveTaskTests();
      resetTaskTests();
      appendMessage("user", message, false);
      startDevelopmentProcess();
      break;
    case "user_images":
      try { appendUserImages(JSON.parse(message)); } catch { /* Ignore malformed history. */ }
      break;
    case "assistant":
      if (message.trim() && !historical) clearReplyError();
      appendMessage("assistant", message, false);
      break;
    case "delta":
      if (message.trim() && !historical) clearReplyError();
      appendMessage("assistant", message, true);
      break;
    case "status":
      if (Object.hasOwn(statusLabels, message)) {
        current.status = message;
        updateProcessStatus(message);
      }
      if (message === "completed" && !historical) clearReplyError();
      if (terminalStates.has(message)) {
        if (message !== "completed") {
          archiveTaskTests();
          resetTaskTests();
        }
        pendingApproval = undefined;
        pendingQuestion = undefined;
        interactionEventId = undefined;
        lastMessage = undefined;
        developmentProcess = undefined;
      }
      break;
    case "usage":
      try { updateUsage(JSON.parse(message)); } catch { /* Ignore malformed provider metrics. */ }
      break;
    case "test_result":
      try {
        const result = JSON.parse(message);
        appendTestResult(result);
        appendProcess("测试", `${result.tool} · ${result.passed ? "通过" : "未通过"}`);
      } catch { /* Ignore malformed tool results. */ }
      break;
    case "approval":
      appendProcess("审批请求", message, "等待权限审批");
      break;
    case "question":
      try {
        const questions = JSON.parse(message);
        appendCallout(questions.map(question => question.question).join("\n"), "workroom-question-record");
        appendProcess("", "", "等待你的回答");
      } catch { /* Ignore malformed question history. */ }
      break;
    case "question_message":
      appendCallout(message, "workroom-question-record");
      break;
    case "approval_result":
    case "question_result":
      pendingApproval = undefined;
      pendingQuestion = undefined;
      interactionEventId = undefined;
      appendProcess("", "", "继续运行");
      break;
    case "error":
      appendCallout(message, "workroom-blocker");
      break;
    case "step":
      appendProcess("", message, message);
      break;
    case "progress":
      appendProcess("", message, message);
      break;
    case "tool":
      appendProcess("工具", message, message);
      break;
    case "tool_status":
      appendProcess("工具状态", message, message);
      break;
    case "log":
      appendProcess("日志", message);
      break;
    default:
      appendProcess(event.type, message);
  }
  if (atBottom) transcript.scrollTop = transcript.scrollHeight;
}

function showApproval(request) {
  const purpose = request.purpose || "在当前项目中执行代理请求的终端命令。";
  byId("approval-purpose").textContent = request.can_remember
    ? `${purpose} 会话授权涵盖查看暂存区差异、跟踪文件、当前分支和最近提交的指定 Git 命令。`
    : purpose;
  byId("approval-command").textContent = request.command;
  byId("approval-details").open = false;
  byId("approve-session").hidden = !request.can_remember;
}

function showQuestion(request) {
  byId("question-fields").replaceChildren(...request.questions.map((question, index) => {
    const label = document.createElement("label");
    label.append(document.createTextNode(question.question));
    let input;
    if (!question.secret && question.options.length && !question.other) {
      input = document.createElement("select");
      input.append(new Option("请选择", ""), ...question.options.map(option =>
        new Option([option.label, option.description].filter(Boolean).join(" · "), option.label)));
    } else {
      input = document.createElement("input");
      input.type = question.secret ? "password" : "text";
      input.maxLength = 4000;
      if (question.options.length) {
        const suggestions = document.createElement("datalist");
        suggestions.id = `question-options-${index}`;
        suggestions.append(...question.options.map(option => new Option(option.description, option.label)));
        input.setAttribute("list", suggestions.id);
        label.append(suggestions);
      }
    }
    input.name = question.id;
    input.required = true;
    label.append(input);
    return label;
  }));
}

function updateUsage(value) {
  const parts = [];
  const number = key => Number.isSafeInteger(value?.[key]) && value[key] >= 0 ? value[key].toLocaleString() : "";
  if (number("tokens")) parts.push(`会话 Token ${number("tokens")}`);
  if (number("cached")) parts.push(`缓存 ${number("cached")}`);
  if (number("context")) parts.push(`上下文 ${number("context")}${number("window") ? ` / ${number("window")}` : ""}`);
  else if (number("window")) parts.push(`上下文窗口 ${number("window")}`);
  const output = byId("session-usage");
  output.textContent = parts.join(" · ");
  output.hidden = !parts.length;
}

function archiveTaskTests() {
  const results = byId("task-tests").children;
  if (!results.length) return;
  const section = document.createElement("section");
  const title = document.createElement("h2");
  const list = document.createElement("ul");
  section.className = "task-result panel";
  title.textContent = "测试结果";
  list.className = "item-list panel-body";
  for (const result of results) {
    const item = document.createElement("li");
    item.textContent = result.textContent;
    list.append(item);
  }
  section.append(title, list);
  transcript.insertBefore(section, taskResult);
}

function resetTaskTests() {
  byId("task-tests").replaceChildren();
  byId("task-tests-status").hidden = false;
}

function appendTestResult(result) {
  if (typeof result?.tool !== "string" || typeof result?.passed !== "boolean") return;
  const item = document.createElement("li");
  item.textContent = `${result.tool} · ${result.passed ? "通过" : "未通过"}`;
  byId("task-tests").append(item);
  byId("task-tests-status").hidden = true;
}

function showTaskResult(refresh = false) {
  const visible = current?.status === "completed";
  const scrollToResult = visible && taskResult.hidden &&
    transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 100;
  taskResult.hidden = !visible;
  const host = byId(visible ? "task-release" : "release-home");
  const actions = byId("release-actions");
  if (actions.parentNode !== host) host.append(actions);
  if (scrollToResult) transcript.scrollTop = transcript.scrollHeight;
  if (visible && refresh && !isArchived()) loadGit();
}

function applyDetail(detail, fresh) {
  const serverStatus = detail.status;
  if (fresh) resetTranscript();
  const events = detail.events || [];
  for (const event of events) {
    if (event.id <= cursor) continue;
    appendEvent(event, fresh);
    cursor = event.id ?? cursor + 1;
  }
  Object.assign(current, detail, { status: serverStatus });
  if (Object.hasOwn(detail, "pending_approval")) {
    if (detail.pending_approval && pendingApproval?.id !== detail.pending_approval.id) showApproval(detail.pending_approval);
    pendingApproval = detail.pending_approval;
  }
  if (Object.hasOwn(detail, "pending_question")) {
    if (detail.pending_question && pendingQuestion?.id !== detail.pending_question.id) showQuestion(detail.pending_question);
    pendingQuestion = detail.pending_question;
  }
  updateProcessStatus(serverStatus);
  updateHeading();
  updateControls();
  showTaskResult();
}

async function resolveInteraction(id, eventId, type) {
  try {
    const detail = await api(`${sessionPath(id)}?after=${eventId - 1}`);
    const latest = detail.events.findLast(event =>
      ["approval", "approval_result", "question", "question_result", "status"].includes(event.type));
    if (current?.id !== id || interactionEventId !== eventId || latest?.id !== eventId) return;
    if (type === "approval" && detail.pending_approval) {
      pendingApproval = detail.pending_approval;
      showApproval(pendingApproval);
    }
    if (type === "question" && detail.pending_question) {
      pendingQuestion = detail.pending_question;
      showQuestion(pendingQuestion);
    }
    updateControls();
  } catch (error) {
    if (current?.id === id && interactionEventId === eventId) {
      displayError(error, error.status === 401, true);
      disconnectStream();
      retry = setTimeout(() => refreshAndConnect(id), 1500);
    }
  }
}

function disconnectStream() {
  ++connectionRevision;
  interactionEventId = undefined;
  stream?.close();
  stream = undefined;
  clearTimeout(retry);
}

function connectStream(id) {
  disconnectStream();
  if (document.hidden) return;
  const source = new EventSource(`/relay/workroom${sessionPath(id)}/events?after=${cursor}`);
  stream = source;
  source.onmessage = event => {
    if (source !== stream || current?.id !== id) return;
    const eventId = Number(event.lastEventId) || cursor + 1;
    if (eventId <= cursor) return;
    try {
      const message = JSON.parse(event.data);
      appendEvent(message);
      cursor = eventId;
      if (message.type === "approval" || message.type === "question") {
        interactionEventId = eventId;
        resolveInteraction(id, eventId, message.type);
      }
      updateControls();
      if (terminalStates.has(current.status)) {
        disconnectStream();
        if (byId("files").open) loadFiles(directory);
        showTaskResult(current.status === "completed");
        if (current.status !== "completed" && byId("git").open) loadGit();
      }
    } catch (error) {
      displayError(error, false, true);
    }
  };
  source.onerror = () => {
    if (source !== stream) return;
    disconnectStream();
    retry = setTimeout(() => refreshAndConnect(id), 1500);
  };
}

async function refreshAndConnect(id) {
  disconnectStream();
  const revision = selection;
  const connection = connectionRevision;
  try {
    const detail = await api(`${sessionPath(id)}?after=${cursor}`);
    if (selection !== revision || connection !== connectionRevision || current?.id !== id) return;
    applyDetail(detail, false);
    clearReplyError();
    if (!terminalStates.has(current.status)) {
      connectStream(id);
    } else {
      showTaskResult(current.status === "completed" && detail.events.length > 0);
    }
  } catch (error) {
    if (selection !== revision || connection !== connectionRevision || current?.id !== id) return;
    displayError(error, error.status === 401, true);
    if (error.status !== 401 && error.status !== 404) retry = setTimeout(() => refreshAndConnect(id), 3500);
  }
}

function bindWorkroomLifecycle() {
  let suspended = document.hidden;
  const suspend = () => {
    if (suspended) return;
    suspended = true;
    disconnectStream();
  };
  const restore = () => {
    if (!suspended || document.hidden) return;
    suspended = false;
    if (current) return refreshAndConnect(current.id);
  };
  document.addEventListener("visibilitychange", () => document.hidden ? suspend() : restore());
  window.addEventListener("pagehide", suspend);
  window.addEventListener("pageshow", event => {
    if (!event.persisted) return;
    if (!byId("workspace").hidden) restoreToolsDrawer();
    return restore();
  });
}

function resetFiles() {
  ++fileRequest;
  directory = "";
  byId("directory").textContent = "项目根目录";
  byId("up").hidden = true;
  byId("file-list").replaceChildren();
  byId("file-status").textContent = "";
  if (fileViewer.open) fileViewer.close();
}

function rememberDraft() {
  if (current) {
    drafts.set(current.id, prompt.value);
    imageDrafts.set(current.id, selectedImages);
  }
}

function showImage(url) {
  byId("full-image").src = url;
  byId("image-viewer").showModal();
}

byId("image-viewer").addEventListener("close", () => byId("full-image").removeAttribute("src"));

function imageButton(url, name) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "workroom-image-button";
  const image = document.createElement("img");
  image.src = url;
  image.alt = name;
  button.append(image);
  button.addEventListener("click", () => showImage(url));
  return button;
}

function renderImageDrafts() {
  imagePreviewUrls.forEach(url => URL.revokeObjectURL(url));
  imagePreviewUrls = [];
  const host = byId("image-drafts");
  host.replaceChildren();
  host.hidden = !selectedImages.length;
  selectedImages.forEach((file, index) => {
    const url = URL.createObjectURL(file);
    imagePreviewUrls.push(url);
    const item = document.createElement("div");
    item.className = "workroom-image-item";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "workroom-image-remove";
    remove.textContent = "×";
    remove.setAttribute("aria-label", "移除 " + file.name);
    remove.addEventListener("click", () => {
      if (pending || !terminalStates.has(current?.status)) return;
      selectedImages.splice(index, 1);
      renderImageDrafts();
    });
    item.append(imageButton(url, file.name), remove);
    host.append(item);
  });
}

function appendUserImages(names) {
  if (lastMessage?.role !== "user" || !Array.isArray(names)) return;
  const list = document.createElement("div");
  list.className = "workroom-message-images";
  for (const name of names) {
    if (typeof name !== "string" || !/^[a-f0-9-]+\.(?:png|jpg|jpeg|webp)$/i.test(name)) continue;
    list.append(imageButton("/relay/workroom" + sessionPath() + "/images/" + encodeURIComponent(name), "需求图片"));
  }
  lastMessage.body.append(list);
}

byId("add-images").addEventListener("click", () => {
  byId("pick-images").click();
});

byId("pick-images").addEventListener("change", async () => {
  const id = current?.id;
  const picker = byId("pick-images");
  const files = Array.from(picker.files || []);
  picker.value = "";
  for (const file of files) {
    if (current?.id !== id || pending || !terminalStates.has(current?.status)) break;
    const type = file.type.toLowerCase() || ({jpg:"image/jpeg",jpeg:"image/jpeg",png:"image/png",webp:"image/webp"})[file.name.split(".").pop().toLowerCase()];
    if (!["image/jpeg","image/png","image/webp"].includes(type)) { displayError(new Error("请选择 JPEG、PNG 或 WebP 图片")); continue; }
    if (selectedImages.length >= 8 || file.size > 8 * 1024 * 1024 ||
        selectedImages.reduce((sum, image) => sum + image.size, 0) + file.size > 16 * 1024 * 1024) {
      displayError(new Error("一次最多 8 张图片，单张 8 MB、合计 16 MB")); break;
    }
    try {
      const bytes = await file.arrayBuffer();
      if (current?.id !== id || pending || !terminalStates.has(current?.status)) break;
      selectedImages.push(new File([bytes], file.name, {type, lastModified:file.lastModified}));
    } catch { displayError(new Error("无法读取图片，请重新选择")); }
  }
  if (current?.id === id) renderImageDrafts();
});

// Same 128 KiB chunk protocol as home chat; keep screenshot pixels intact.
async function uploadWorkroomImage(id, file) {
  const saved = uploadedImages.get(file);
  if (saved?.session === id) return saved.name;
  const bytes = new Uint8Array(await file.arrayBuffer());
  const uploadId = crypto.randomUUID().replaceAll("-", "");
  const endpoint = sessionPath(id) + "/images/chunk";
  try {
    for (let offset = 0; offset < bytes.length; offset += 128 * 1024) {
      const chunk = bytes.subarray(offset, offset + 128 * 1024);
      let binary = "";
      for (let i = 0; i < chunk.length; i += 8192) binary += String.fromCharCode(...chunk.subarray(i, i + 8192));
      const payload = {id:uploadId, offset, total:bytes.length, name:Array.from(file.name).slice(0,120).join(""), type:file.type, data:btoa(binary)};
      let result;
      for (let attempt = 0; attempt < 3; attempt++) {
        try { result = await api(endpoint, "POST", payload); break; }
        catch (error) {
          if (error.status || attempt === 2) throw error;
          await new Promise(resolve => setTimeout(resolve, 750 * (attempt + 1)));
        }
      }
      const received = offset + chunk.length;
      if (received === bytes.length && result?.name) {
        uploadedImages.set(file, {session:id, name:result.name});
        return result.name;
      }
      if (received >= bytes.length || result?.received !== received) throw new Error("图片上传不完整，请重试");
    }
    throw new Error("图片为空");
  } catch (error) {
    api(endpoint + "/" + uploadId, "DELETE").catch(() => {});
    throw error;
  }
}

async function openSession(id) {
  const revision = ++selection;
  clearError();
  const detail = await api(sessionPath(id));
  if (revision !== selection) return;

  rememberDraft();
  disconnectStream();
  resetFiles();
  current = { ...detail };
  prompt.value = drafts.get(id) || "";
  selectedImages = imageDrafts.get(id) || [];
  renderImageDrafts();
  project.value = detail.project;
  channel.value = detail.channel;
  updateModels(detail.model);
  const effort = detail.reasoning === "off" ? "none" : detail.reasoning;
  reasoning.value = [...reasoning.options].some(option => option.value === effort) ? effort : "";
  title.value = detail.title || "";
  project.disabled = true;
  byId("title-field").hidden = false;
  byId("save-session").textContent = "保存设置";
  byId("composer").hidden = isArchived();
  byId("files").hidden = isArchived();
  byId("empty-tools").hidden = true;
  resetGit(false);
  byId("files").open = false;
  byId("settings").open = false;
  if (byId("history").open) byId("history").close();
  applyDetail(detail, true);
  transcript.scrollTop = transcript.scrollHeight;
  updateHistory();
  if (!terminalStates.has(current.status)) connectStream(id);
  else showTaskResult(current.status === "completed");
  const url = new URL(location.href);
  url.searchParams.set("session", id);
  history.replaceState(history.state, "", url);
  try { sessionStorage.setItem(sessionPreference, id); } catch { /* The URL still identifies the session. */ }
}

function newSession() {
  ++selection;
  rememberDraft();
  disconnectStream();
  current = undefined;
  resetTranscript();
  resetFiles();
  clearError();
  prompt.value = "";
  selectedImages = [];
  renderImageDrafts();
  project.disabled = false;
  if (config.default_project) project.value = config.default_project;
  if (!channel.value || channel.selectedOptions[0]?.disabled) {
    channel.value = config.channels.official ? "official" : "responses";
  }
  updateModels();
  title.value = "";
  byId("title-field").hidden = true;
  byId("save-session").textContent = "创建会话";
  byId("composer").hidden = true;
  byId("files").hidden = true;
  byId("files").open = false;
  byId("empty-tools").hidden = false;
  showTaskResult();
  resetGit(true);
  if (byId("history").open) byId("history").close();
  byId("settings").open = true;
  updateHeading();
  updateControls();
  renderHistory();
  const url = new URL(location.href);
  url.searchParams.delete("session");
  history.replaceState(history.state, "", url);
}

async function perform(action) {
  if (pending) return;
  pending = true;
  clearError();
  updateControls();
  try {
    await action();
  } catch (error) {
    displayError(error, error.status === 401);
  } finally {
    pending = false;
    updateControls();
  }
}

byId("setup").addEventListener("submit", event => {
  event.preventDefault();
  if (byId("save-session").disabled) return;
  const settings = { model: model.value, reasoning: reasoning.value };
  perform(async () => {
    if (!current) {
      const session = await api("/sessions", "POST", { ...settings, project: project.value, channel: channel.value });
      config.sessions.unshift(session);
      renderHistory();
      await openSession(session.id);
      prompt.focus();
      return;
    }
    const id = current.id;
    const changes = {};
    if (settings.model !== current.model) changes.model = settings.model;
    if (settings.reasoning !== current.reasoning) changes.reasoning = settings.reasoning;
    if (title.value.trim()) changes.title = title.value.trim();
    await api(sessionPath(id), "PATCH", changes);
    const detail = await api(sessionPath(id));
    applyDetail(detail, false);
    title.value = current.title;
    updateHistory();
    byId("settings").open = false;
  });
});

byId("composer").addEventListener("submit", event => {
  event.preventDefault();
  const text = prompt.value.trim();
  if ((!text && !selectedImages.length) || byId("send").disabled) return;
  const id = current.id;
  const files = [...selectedImages];
  perform(async () => {
    const images = [];
    for (const file of files) images.push(await uploadWorkroomImage(id, file));
    const accepted = await api(`${sessionPath(id)}/prompt`, "POST", {
      text, allow_tools: allowTools.checked, images
    });
    if (current?.id !== id) return;
    if (prompt.value.trim() === text) prompt.value = "";
    selectedImages = selectedImages.filter(file => !files.includes(file));
    imageDrafts.set(id, selectedImages);
    renderImageDrafts();
    current.status = accepted?.status || "running";
    showTaskResult();
    updateControls();
    connectStream(id);
  });
});

byId("stop").addEventListener("click", () => {
  perform(async () => {
    const id = current.id;
    await api(`${sessionPath(id)}/stop`, "POST");
    if (current?.id === id) await refreshAndConnect(id);
  });
});

function respondToApproval(allow, remember = false) {
  perform(async () => {
    const request = pendingApproval;
    if (!request?.id) return;
    await api(`${sessionPath()}/approval`, "POST", { allow, remember, id: request.id });
    if (request === pendingApproval) pendingApproval = undefined;
  });
}

byId("approve").addEventListener("click", () => respondToApproval(true));
byId("approve-session").addEventListener("click", () => respondToApproval(true, true));
byId("question").addEventListener("submit", event => {
  event.preventDefault();
  const request = pendingQuestion;
  if (!request) return;
  const answers = Object.fromEntries(new FormData(event.currentTarget));
  perform(async () => {
    await api(`${sessionPath()}/answer`, "POST", { id: request.id, answers });
    if (pendingQuestion === request) pendingQuestion = undefined;
  });
});
byId("deny").addEventListener("click", () => respondToApproval(false));
byId("new-session").addEventListener("click", newSession);
// Adapt the existing chat drawer motion and gesture implementation from
// src/40-conversations.js and src/80-events-and-startup.js. Keep the same
// intent, trigger zones, velocity, drag progress and settle thresholds.
const DRAWER_BACKDROP_OPACITY = .1;
let drawerSettleTimer;
const drawerSurface = byId("workspace");
const workroomDrawers = [byId("history"), byId("tools-menu")];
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
  const button = byId(dialog.dataset.drawerSide === "left" ? "open-history" : "open-tools");
  button.setAttribute("aria-expanded", String(open));
}

function showDrawer(dialog) {
  for (const other of workroomDrawers) {
    if (other !== dialog && other.open) closeDrawer(other, false);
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

let drawerGesture = null;
let suppressDrawerClick = false;
const DRAWER_TRIGGER_RATIO = .28;
const DRAWER_INTENT_DISTANCE = 7;

function startDrawerGesture(event, dialog, opening) {
  if (!event.isPrimary || (event.pointerType === "mouse" && event.button !== 0)) return;
  if (event.target.closest("textarea,input,select,[contenteditable='true'],pre,.markdown-table-wrap") || window.getSelection()?.toString()) return;
  if (opening && event.target.closest("button,a,label,summary")) return;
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
      showDrawer(dialog);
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
drawerSurface.addEventListener("pointerdown", event => {
  if (drawerSurface.hidden || workroomDrawers.some(dialog => dialog.open) || fileViewer.open) return;
  const bounds = drawerSurface.getBoundingClientRect();
  if (event.clientX <= bounds.left + bounds.width * DRAWER_TRIGGER_RATIO) {
    startDrawerGesture(event, workroomDrawers[0], true);
  } else if (event.clientX >= bounds.right - bounds.width * DRAWER_TRIGGER_RATIO) {
    startDrawerGesture(event, workroomDrawers[1], true);
  }
});
drawerSurface.addEventListener("pointermove", moveDrawerGesture);
drawerSurface.addEventListener("pointerup", event => finishDrawerGesture(event));
drawerSurface.addEventListener("pointercancel", event => finishDrawerGesture(event, true));
drawerSurface.addEventListener("click", event => {
  if (!suppressDrawerClick) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  suppressDrawerClick = false;
}, true);

for (const dialog of workroomDrawers) {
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

for (const [trigger, drawer] of [["open-history", "history"], ["open-tools", "tools-menu"]]) {
  byId(trigger).addEventListener("click", () => showDrawer(byId(drawer)));
}
for (const drawer of workroomDrawers) {
  drawer.addEventListener("submit", event => {
    if (event.target.getAttribute("method") !== "dialog") return;
    event.preventDefault();
    closeDrawer(drawer);
  });
}
const toolPreference = "sienna.workroom.allow-tools";
try { allowTools.checked = localStorage.getItem(toolPreference) !== "off"; } catch { /* Storage can be disabled. */ }
allowTools.addEventListener("change", () => {
  try { localStorage.setItem(toolPreference, allowTools.checked ? "on" : "off"); } catch { /* Keep the in-page choice. */ }
});
if (window.visualViewport) {
  const resize = () => {
    if (window.visualViewport.scale === 1) {
      document.documentElement.style.setProperty("--workroom-height", `${window.visualViewport.height}px`);
    }
  };
  window.visualViewport.addEventListener("resize", resize);
  resize();
}
channel.addEventListener("change", () => {
  updateModels();
  updateControls();
});
byId("refresh-models").addEventListener("click", () => perform(async () => {
  const result = await api("/responses/models", "POST", {
    base_url: responsesBase.value.trim(), api_key: responsesKey.value,
  });
  config.channels.responses = result.available;
  responseModels = result.models;
  updateResponsesSettings(result.responses);
  if (channel.value === "responses" && !isArchived()) {
    const selected = responseModels.some(item => item.id === model.value) ? model.value : "";
    updateModels(selected);
  }
}));
project.addEventListener("change", updateControls);
model.addEventListener("change", updateControls);

async function loadFiles(path) {
  const request = ++fileRequest;
  const message = byId("file-status");
  message.textContent = "正在读取目录…";
  try {
    const result = await api(`${sessionPath()}/files?${new URLSearchParams({ path })}`);
    if (request !== fileRequest) return;
    directory = result.path || "";
    byId("directory").textContent = directory || "项目根目录";
    byId("up").hidden = !directory;
    const list = byId("file-list");
    list.replaceChildren();
    for (const entry of result.entries) {
      row(list, entry.directory ? `▸ ${entry.name}` : entry.name, () => {
        if (entry.directory) loadFiles(entry.path);
        else openFile(entry.path);
      });
    }
    message.textContent = result.entries.length ? "" : "此目录为空";
  } catch (error) {
    if (request === fileRequest) message.textContent = error.message;
  }
}

async function openFile(path) {
  const request = ++fileRequest;
  const message = byId("file-status");
  message.textContent = "正在读取文件…";
  try {
    const result = await api(`${sessionPath()}/file?${new URLSearchParams({ path })}`);
    if (request !== fileRequest) return;
    message.textContent = "";
    previewContent = result.preview && /\.html?$/i.test(result.path) ? result.text : undefined;
    byId("file-name").textContent = result.path;
    byId("file-text").textContent = result.preview ? result.text : "无法预览此文件。";
    byId("file-text").hidden = false;
    byId("preview").textContent = "HTML 预览";
    byId("preview").hidden = previewContent === undefined;
    byId("file-preview").hidden = true;
    byId("file-preview").removeAttribute("srcdoc");
    if (!fileViewer.open) fileViewer.showModal();
  } catch (error) {
    if (request === fileRequest) message.textContent = error.message;
  }
}

function previewDocument(source) {
  const safeTags = new Set((
    "article aside b blockquote br caption cite code col colgroup dd del details div dl dt em figcaption figure " +
    "footer h1 h2 h3 h4 h5 h6 header hr i img li main mark ol p pre s samp section small span strong style " +
    "sub summary sup table tbody td th thead tfoot time tr u ul"
  ).split(" "));
  const safeAttributes = new Set(["class", "id", "style", "lang", "dir", "alt", "width", "height", "colspan", "rowspan"]);
  const template = document.createElement("template");
  template.innerHTML = source;
  for (const node of [...template.content.querySelectorAll("*")]) {
    if (node.tagName === "A") {
      const span = template.content.ownerDocument.createElement("span");
      span.append(...node.childNodes);
      node.replaceWith(span);
      continue;
    }
    if (node.namespaceURI !== "http://www.w3.org/1999/xhtml" || !safeTags.has(node.localName)) {
      node.remove();
      continue;
    }
    for (const attr of [...node.attributes]) {
      const inlineImage = node.tagName === "IMG" && attr.name === "src" &&
        /^data:image\/(?:png|jpeg|gif|webp);base64,[a-z0-9+/=\s]+$/i.test(attr.value);
      if (!safeAttributes.has(attr.name) && !inlineImage) node.removeAttribute(attr.name);
    }
  }
  const policy = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'";
  return `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta http-equiv="Content-Security-Policy" content="${policy}">${template.innerHTML}`;
}

byId("preview").addEventListener("click", () => {
  const frame = byId("file-preview");
  const show = frame.hidden;
  if (show && !frame.hasAttribute("srcdoc")) frame.srcdoc = previewDocument(previewContent);
  byId("preview").textContent = show ? "查看源码" : "HTML 预览";
  frame.hidden = !show;
  byId("file-text").hidden = show;
});

fileViewer.addEventListener("close", () => {
  byId("file-preview").removeAttribute("srcdoc");
  byId("file-text").textContent = "";
  previewContent = undefined;
});

byId("files").addEventListener("toggle", () => {
  if (byId("files").open && current) loadFiles(directory);
});
byId("up").addEventListener("click", () => loadFiles(directory.split("/").slice(0, -1).join("/")));
byId("refresh-files").addEventListener("click", () => loadFiles(directory));

function resetGit(hidden) {
  ++gitRevision;
  gitState = undefined;
  byId("git").hidden = hidden;
  byId("git").open = false;
  byId("github-tools").hidden = true;
  byId("git-branch").textContent = "";
  byId("git-status").textContent = "";
  byId("release-status").textContent = "";
  byId("changes").replaceChildren();
  byId("task-files").replaceChildren();
  byId("task-files-status").textContent = "";
  byId("pulls").replaceChildren();
  byId("commit-form").reset();
  byId("pull-form").reset();
}

async function loadGit() {
  if (!current || isArchived()) return;
  const revision = ++gitRevision;
  const output = byId("git-status");
  output.textContent = "正在读取 Git 状态…";
  try {
    const detail = await api(`${sessionPath()}/git`);
    if (revision !== gitRevision) return;
    gitState = detail;
    byId("git-branch").textContent = detail.branch ? `分支 · ${detail.branch}` : "当前未检出分支";
    byId("github-tools").hidden = !detail.github;
    const list = byId("changes");
    const selected = new Set([...list.querySelectorAll(":checked")].map(input => input.value));
    list.replaceChildren();
    const taskFiles = byId("task-files");
    taskFiles.replaceChildren();
    for (const change of detail.changes) {
      const item = document.createElement("li");
      item.textContent = `${change.status} ${change.path}`;
      taskFiles.append(item);
      const label = document.createElement("label");
      const input = document.createElement("input");
      label.className = "path-choice";
      input.type = "checkbox";
      input.value = change.path;
      input.checked = selected.has(change.path);
      label.append(input, `${change.status} ${change.path}`);
      list.append(label);
    }
    output.textContent = detail.changes.length ? "" : "工作区干净";
    byId("task-files-status").textContent = output.textContent;
    updateControls();
  } catch (error) {
    if (revision !== gitRevision) return;
    gitState = undefined;
    output.textContent = error.message;
    byId("task-files").replaceChildren();
    byId("task-files-status").textContent = error.message;
    updateControls();
  }
}

function appendPull(list, pull) {
  const item = document.createElement("li");
  const label = `#${pull.number} ${pull.title} · ${pull.state}`;
  try {
    const url = new URL(pull.url);
    if (url.protocol !== "https:" || url.hostname !== "github.com") throw new Error();
    const link = document.createElement("a");
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = label;
    item.append(link);
  } catch {
    item.textContent = label;
  }
  list.append(item);
}

async function loadPulls() {
  if (!current || isArchived()) return;
  const id = current.id;
  byId("git-status").textContent = "正在读取 Pull Requests…";
  try {
    const result = await api(`${sessionPath(id)}/git/pulls`);
    if (current?.id !== id) return;
    const list = byId("pulls");
    list.replaceChildren();
    for (const pull of result.pulls) appendPull(list, pull);
    byId("git-status").textContent = result.pulls.length ? "" : "暂无 Pull Request";
  } catch (error) {
    if (current?.id === id) byId("git-status").textContent = error.message;
  }
}

byId("git").addEventListener("toggle", () => {
  if (byId("git").open && current) loadGit();
});
byId("refresh-git").addEventListener("click", loadGit);
async function mobileManager(path, method = "GET", payload) {
  const response = await fetch(`/relay/mobile-manager${path}`, {
    method, cache: "no-store",
    headers: payload === undefined ? {} : { "Content-Type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.detail || `版本管理失败（${response.status}）`);
  return result;
}

byId("preview-app").addEventListener("click", async () => {
  if (!current) { byId("release-status").textContent = "请先选择或创建一个开发会话。"; return; }
  const button = byId("preview-app");
  button.disabled = true;
  byId("release-status").textContent = "正在启动隔离预览…";
  try {
    const preview = await mobileManager("/preview/start", "POST", { kind: "local", session_id: current.id });
    const query = new URLSearchParams({ session: current.id, preview: preview.id, origin: returnView });
    if (returnState) query.set("return_state", returnState);
    location.href = "/workroom/preview.html?" + query;
  } catch (error) {
    byId("release-status").textContent = error.message;
    button.disabled = false;
  }
});

byId("deploy-local").addEventListener("click", async () => {
  if (!current) { byId("release-status").textContent = "请先选择或创建一个开发会话。"; return; }
  if (!window.confirm("确认直接部署当前项目修改？小家会短暂重启，正式聊天记录、记忆、模型配置、图片及附件将保留。")) return;
  byId("release-status").textContent = "正在提交部署任务…";
  try {
    const job = await mobileManager("/deploy/local", "POST", { session_id: current.id });
    byId("release-status").textContent = job.message;
  } catch (error) { byId("release-status").textContent = error.message; }
});
byId("changes").addEventListener("change", updateControls);
byId("load-pulls").addEventListener("click", loadPulls);
byId("commit-form").addEventListener("submit", event => {
  event.preventDefault();
  if (byId("commit").disabled) return;
  const message = byId("commit-message").value.trim();
  const paths = [...byId("changes").querySelectorAll(":checked")].map(input => input.value);
  if (!message || !paths.length) return;
  perform(async () => {
    await api(`${sessionPath()}/git/commit`, "POST", { message, paths });
    byId("commit-message").value = "";
    await loadGit();
  });
});
byId("push").addEventListener("click", () => {
  const branch = gitState?.branch;
  if (!branch || !window.confirm(`将 ${branch} 推送到远端？`)) return;
  perform(async () => {
    await api(`${sessionPath()}/git/push`, "POST", {});
    byId("git-status").textContent = `已推送 ${branch}`;
  });
});
byId("pull-form").addEventListener("submit", event => {
  event.preventDefault();
  if (byId("create-pull").disabled) return;
  const title = byId("pull-title").value.trim();
  const body = byId("pull-body").value;
  const base = byId("pull-base").value.trim();
  if (!title || !base || !window.confirm(`以 ${gitState.branch} → ${base} 创建草稿 PR？`)) return;
  perform(async () => {
    await api(`${sessionPath()}/git/pulls`, "POST", { title, body, base });
    byId("pull-form").reset();
    await loadPulls();
  });
});

byId("workroomVersions").addEventListener("click", event => {
  event.preventDefault();
  const query = new URLSearchParams({ from: "workroom", return: returnView });
  if (current?.id) query.set("workroom_session", current.id);
  if (returnState) query.set("return_state", returnState);
  if (byId("tools-menu").open) history.replaceState({ ...history.state, restoreWorkroomTools: true }, "");
  location.href = "/?" + query + "#/settings";
});

function restoreToolsDrawer({ fromUrl = false } = {}) {
  const state = { ...history.state };
  if (!state.restoreWorkroomTools && !(fromUrl && new URLSearchParams(location.search).get("tools") === "1")) return;
  if (state.restoreWorkroomTools) {
    delete state.restoreWorkroomTools;
    history.replaceState(state, "");
  }
  const drawer = byId("tools-menu");
  showDrawer(drawer);
  drawer.classList.add("drawer-ready");
}

function updateResponsesSettings(settings) {
  responsesBase.value = settings.base_url;
  responsesKey.value = "";
  responsesKey.placeholder = settings.configured ? "已保存，留空沿用" : "";
}

async function boot() {
  bindWorkroomLifecycle();
  try {
    try {
      config = await api("/bootstrap");
    } catch (error) {
      if (error.status !== 401) throw error;
      const response = await fetch("/relay/app/session", { method: "POST" });
      if (!response.ok) throw error;
      config = await api("/bootstrap");
    }
    const id = new URLSearchParams(location.search).get("session");
    options(project, config.projects.map(item => ({ id: item.id, label: item.name })));
    if (!config.projects.length) project.append(new Option("未找到 sienna-home-dev", ""));
    channel.options[0].disabled = !config.channels.official;
    channel.value = config.channels.official ? "official" : "responses";
    updateResponsesSettings(config.responses);
    byId("workspace").hidden = false;
    byId("open-history").hidden = false;
    byId("open-tools").hidden = false;
    let remembered;
    try { remembered = sessionStorage.getItem(sessionPreference); } catch { /* Storage can be disabled. */ }
    const recent = config.sessions.find(item => item.id === id)
      ?? config.sessions.find(item => !terminalStates.has(item.status))
      ?? config.sessions.find(item => item.id === remembered)
      ?? config.sessions[0];
    if (!recent) newSession();
    restoreToolsDrawer({ fromUrl: true });
    if (recent) {
      const revision = selection + 1;
      try {
        await openSession(recent.id);
      } catch (error) {
        if (selection === revision) newSession();
        throw error;
      }
    } else if (!config.channels.official && !config.channels.responses) {
      displayError(new Error("可在项目与模型中配置 Responses API，或登录 Codex 官方账号。"));
    }
  } catch (error) {
    status.textContent = "连接失败";
    displayError(error, error.status === 401);
  }
}

boot();
