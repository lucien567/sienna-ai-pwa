"use strict";

const query = new URLSearchParams(location.search);
const session = query.get("session") || "";
let previewId = query.get("preview") || "";
let target;
try { target = JSON.parse(query.get("target") || "null"); } catch { target = null; }
if (session) target = { kind: "local", session_id: session };
const status = document.querySelector("#preview-status");
const frame = document.querySelector("#app-preview");
const origin = query.get("origin") === "chat" ? "chat" : "home";
const back = new URLSearchParams(query.get("back") || "");
const versionBack = new URLSearchParams({ from: "workroom", return: back.get("return") === "chat" ? "chat" : "home" });
if (back.get("workroom_session")) versionBack.set("workroom_session", back.get("workroom_session"));
if (back.get("return_state")) versionBack.set("return_state", back.get("return_state"));
const workroomBack = new URLSearchParams({ session, return: origin, tools: "1" });
if (query.get("return_state")) workroomBack.set("return_state", query.get("return_state"));
const workroomUrl = session ? "/workroom/?" + workroomBack : "/?" + versionBack + "#/settings";

let sessionRenewal;

async function manager(path, method = "GET", body) {
  const request = () => fetch(`/relay/mobile-manager${path}`, {
    method, cache: "no-store",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let response = await request();
  if (response.status === 401) {
    sessionRenewal ??= fetch("/relay/app/session", { method: "POST", cache: "no-store" })
      .finally(() => { sessionRenewal = undefined; });
    if ((await sessionRenewal).ok) response = await request();
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.error || result.detail || `请求失败（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return result;
}

const refresh = document.querySelector("#refresh-preview");
let refreshing = false;
const close = document.querySelector("#close-preview");
const actions = document.querySelector("#preview-actions");

function showPreview(lease, forceReload = false) {
  const url = new URL("/", lease.url).href;
  if (forceReload || frame.src !== url) frame.src = url;
  status.textContent = "隔离预览";
  status.title = `隔离预览 · ${lease.url}`;
}

async function loadPreview() {
  if (refreshing || close.disabled) return;
  const requestedId = previewId;
  try {
    const lease = await manager("/preview");
    if (refreshing || close.disabled || previewId !== requestedId) return;
    if (lease.status !== "running" || lease.id !== previewId || !lease.url) {
      location.replace(workroomUrl);
      return;
    }
    showPreview(lease);
  } catch (error) {
    if (!refreshing && !close.disabled && previewId === requestedId) status.textContent = error.message;
  }
}

document.querySelector("#return-workroom").href = workroomUrl;
document.querySelector("#continue-editing").addEventListener("click", () => { actions.open = false; location.href = workroomUrl; });
refresh.addEventListener("click", async () => {
  if (!target) return loadPreview();
  refreshing = true;
  refresh.disabled = close.disabled = true;
  status.textContent = "正在更新预览…";
  try {
    const lease = await manager("/preview/start", "POST", target);
    if (lease.status !== "running" || !lease.url) throw new Error(lease.message || "预览启动失败。");
    previewId = lease.id;
    const url = new URL(location.href);
    url.searchParams.set("preview", previewId);
    history.replaceState(null, "", url);
    showPreview(lease, true);
  } catch (error) {
    status.textContent = error.message;
  } finally {
    refresh.disabled = close.disabled = false;
    refreshing = false;
  }
});
close.addEventListener("click", async () => {
  actions.open = false;
  close.disabled = refresh.disabled = true;
  status.textContent = "正在关闭预览…";
  try {
    await manager("/preview/stop", "POST", { id: previewId });
    location.replace(workroomUrl);
  } catch (error) {
    status.textContent = error.message;
    close.disabled = refresh.disabled = false;
    if (error.status === 409) await loadPreview();
  }
});
document.querySelector("#deploy-preview").addEventListener("click", async () => {
  actions.open = false;
  if (!window.confirm("确认部署此开发版本？小家会短暂重启，正式聊天记录、记忆、模型配置、图片和附件将保留。")) return;
  try {
    const result = target && target.kind !== "local"
      ? await manager("/deploy", "POST", target)
      : await manager("/deploy/local", "POST", { session_id: session || target?.session_id });
    status.textContent = result.message || "部署任务已创建。可返回开发会话继续工作。";
  } catch (error) { status.textContent = error.message; }
});

loadPreview();
const polling = window.setInterval(loadPreview, 15000);
window.addEventListener("pagehide", () => window.clearInterval(polling), { once: true });
