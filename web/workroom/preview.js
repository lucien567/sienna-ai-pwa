"use strict";

const query = new URLSearchParams(location.search);
const session = query.get("session") || "";
let previewId = query.get("preview") || "";
let target;
try { target = JSON.parse(query.get("target") || "null"); } catch { target = null; }
if (session) target = { kind: "local", session_id: session };
const status = document.querySelector("#preview-status");
const frame = document.querySelector("#app-preview");
const workroomUrl = session ? `/workroom/?session=${encodeURIComponent(session)}` : "/#/settings";

async function manager(path, method = "GET", body) {
  const response = await fetch(`/relay/mobile-manager${path}`, {
    method, cache: "no-store",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || result.detail || `请求失败（${response.status}）`);
  return result;
}

const refresh = document.querySelector("#refresh-preview");
let refreshing = false;

function showPreview(lease, forceReload = false) {
  const url = new URL("/", lease.url).href;
  if (forceReload || frame.src !== url) frame.src = url;
  status.textContent = `隔离预览 · ${lease.url}`;
}

async function loadPreview() {
  if (refreshing) return;
  const requestedId = previewId;
  try {
    const lease = await manager("/preview");
    if (refreshing || previewId !== requestedId) return;
    if (lease.status !== "running" || lease.id !== previewId || !lease.url) {
      throw new Error(lease.message || "预览已停止，请返回开发会话重新启动。");
    }
    showPreview(lease);
  } catch (error) {
    if (!refreshing && previewId === requestedId) status.textContent = error.message;
  }
}

document.querySelector("#return-workroom").href = workroomUrl;
document.querySelector("#continue-editing").addEventListener("click", () => { location.href = workroomUrl; });
refresh.addEventListener("click", async () => {
  if (!target) return loadPreview();
  refreshing = true;
  refresh.disabled = true;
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
    refresh.disabled = false;
    refreshing = false;
  }
});
document.querySelector("#close-preview").addEventListener("click", async () => {
  try { await manager("/preview/stop", "POST", { id: previewId }); }
  catch (error) { status.textContent = error.message; return; }
  location.href = workroomUrl;
});
document.querySelector("#deploy-preview").addEventListener("click", async () => {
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
