function showSelectedFiles() {
  pendingFiles.classList.toggle("hidden", !selectedFiles.length);
  pendingFiles.querySelector("span").textContent = selectedFiles.map(file => file.name).join("、");
}

function showUploadFeedback(text, filesToSend) {
  uploadFeedback?.remove();
  empty.remove();
  const bubble = document.createElement("div");
  const group = document.createElement("div");
  const content = document.createElement("div");
  const state = document.createElement("span");
  const objectUrls = [];
  group.className = "message-group human-group pending-upload";
  content.className = "message-content";
  bubble.className = "message human";
  bubble.textContent = text || "请查看我发送的附件。";
  for (const file of filesToSend) {
    const url = URL.createObjectURL(file);
    objectUrls.push(url);
    appendAttachment(bubble, { name: file.name, kind: file.type.startsWith("image/") ? "image" : "file" }, url);
  }
  state.className = "upload-state";
  state.textContent = "正在上传…";
  bubble.append(state);
  content.append(bubble);
  group.append(messageAvatar("sienna"), content);
  messages.append(group);
  schedulePinToLatest();
  return {
    fail(message = "上传失败，请重试") {
      state.classList.add("upload-failed");
      state.textContent = message;
    },
    remove() {
      objectUrls.forEach(URL.revokeObjectURL);
      group.remove();
    },
  };
}

async function upload(file) {
  const size = `${(file.size / 1024 / 1024).toFixed(2)} MB`;
  let data;
  try {
    data = await file.arrayBuffer();
  } catch {
    throw new Error(`手机无法读取这张图片 · ${size} · 请重新选择原图`);
  }
  let response;
  try {
    response = await fetch(`${API}/app/upload?name=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": file.type || "application/octet-stream" },
      body: data,
    });
  } catch {
    throw new Error(`图片已读取 · ${size} · 网络发送中断`);
  }
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    const detail = result?.error || result?.detail || "服务器未提供错误说明";
    throw new Error(`上传被拒绝 · HTTP ${response.status} · ${detail}`);
  }
  return response.json();
}

function urlBase64ToUint8Array(value) {
  const padding = "=".repeat((4 - value.length % 4) % 4);
  const data = atob((value + padding).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(data, char => char.charCodeAt(0));
}

async function refreshPushButton() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    pushButton.disabled = true;
    pushButton.title = "这台设备不支持网页通知";
    return;
  }
  const subscription = await (await navigator.serviceWorker.ready).pushManager.getSubscription();
  pushButton.textContent = subscription ? "通知✓" : "通知";
  pushButton.title = subscription ? "关闭锁屏通知" : "开启锁屏通知";
}

async function togglePush() {
  pushButton.disabled = true;
  try {
    const registration = await navigator.serviceWorker.ready;
    const existing = await registration.pushManager.getSubscription();
    if (existing) {
      await fetch(`${API}/app/unsubscribe`, {
        method: "POST",
        headers: { ...auth(), "Content-Type": "application/json" },
        body: JSON.stringify({ endpoint: existing.endpoint }),
      }).catch(() => {});
      await existing.unsubscribe();
      status.textContent = "通知已关闭";
    } else {
      const ios = /iPhone|iPad|iPod/.test(navigator.userAgent);
      const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
      if (ios && !standalone) throw new Error("iPhone 请先添加到主屏幕，再从主屏图标打开");
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("通知权限未开启");
      const keyResponse = await fetch(`${API}/app/vapid_public`, { headers: auth() });
      if (!keyResponse.ok) throw new Error("无法读取通知公钥");
      const key = (await keyResponse.json()).key;
      if (!key) throw new Error("服务器通知尚未配置");
      const subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(key),
      });
      try {
        const saved = await fetch(`${API}/app/subscribe`, {
          method: "POST",
          headers: { ...auth(), "Content-Type": "application/json" },
          body: JSON.stringify(subscription.toJSON()),
        });
        if (!saved.ok) throw new Error("保存通知订阅失败");
      } catch (error) {
        await subscription.unsubscribe();
        throw error;
      }
      status.textContent = "通知已开启";
      await fetch(`${API}/app/push_test`, { method: "POST", headers: auth(), body: "{}" });
    }
    await refreshPushButton();
  } catch (error) {
    const message = String(error.message || "");
    status.textContent = /[\u3400-\u9fff]/.test(message) ? message : "通知开启失败，请在手机 PWA 中重试";
  } finally {
    pushButton.disabled = false;
  }
}

