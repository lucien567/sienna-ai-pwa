const imageFiles = document.querySelector("#imageFiles");
const cameraFile = document.querySelector("#cameraFile");
const attachmentMenu = document.querySelector("#attachmentMenu");
const imageCropDialog = document.querySelector("#imageCropDialog");
const imageCropCanvas = document.querySelector("#imageCropCanvas");
const cropControls = ["cropLeft", "cropTop", "cropRight", "cropBottom"].map(id => document.getElementById(id));
let previewUrls = [];
let cropFile = null;
let cropImage = null;
let cropImageUrl = "";
let cropDrag = null;

function imageType(file) {
  if (file.type.startsWith("image/")) return file.type.toLowerCase();
  return ({jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp", gif: "image/gif", heic: "image/heic", heif: "image/heif"})[file.name.split(".").pop().toLowerCase()] || "";
}

function showSelectedFiles() {
  previewUrls.forEach(URL.revokeObjectURL);
  previewUrls = [];
  pendingFiles.classList.toggle("hidden", !selectedFiles.length);
  const list = document.querySelector("#pendingList");
  list.replaceChildren();
  selectedFiles.forEach((file, index) => {
    const item = document.createElement("div");
    item.className = "pending-item";
    const mime = imageType(file);
    if (mime) {
      const image = document.createElement("img");
      image.src = URL.createObjectURL(file);
      previewUrls.push(image.src);
      image.alt = file.name;
      item.append(image);
      if (mime !== "image/gif") {
        image.addEventListener("click", () => openImageCrop(file));
        item.title = "点击裁剪图片";
      }
    } else {
      const icon = document.createElement("span");
      icon.className = "pending-file-icon";
      icon.textContent = "文件";
      item.append(icon);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "pending-remove";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `移除 ${file.name}`);
    remove.addEventListener("click", () => {
      if (send.disabled) return;
      selectedFiles.splice(index, 1);
      showSelectedFiles();
    });
    item.append(remove);
    list.append(item);
  });
  const add = document.createElement("button");
  add.type = "button";
  add.className = "pending-add";
  add.textContent = "+";
  add.setAttribute("aria-label", "继续添加图片");
  add.onclick = () => imageFiles.click();
  if (selectedFiles.length < 16) list.append(add);
  clearFiles.classList.toggle("hidden", selectedFiles.length < 2);
}

async function selectAttachments(inputNode) {
  const additions = Array.from(inputNode.files);
  for (const file of additions) {
    if (selectedFiles.length >= 16) {
      showMemoryToast("一次最多添加 16 个附件", true, 4000);
      break;
    }
    const mime = imageType(file);
    if (mime && !["image/jpeg", "image/png", "image/webp", "image/gif"].includes(mime)) {
      showMemoryToast(`${file.name} 暂不支持此图片格式，请选择 JPEG、PNG、WebP 或 GIF`, true, 4000);
      continue;
    }
    if (file.size > 50 * 1024 * 1024) {
      showMemoryToast(`${file.name} 超过 50 MB，请选择较小的文件`, true, 4000);
      continue;
    }
    try {
      const data = await file.arrayBuffer();
      selectedFiles.push(new File([data], file.name, {type: mime || file.type, lastModified: file.lastModified}));
    } catch {
      showMemoryToast(`${file.name} 无法读取，请重新选择`, true, 4000);
    }
  }
  inputNode.value = "";
  showSelectedFiles();
}

function drawImageCrop() {
  if (!cropImage) return;
  const context = imageCropCanvas.getContext("2d");
  const w = imageCropCanvas.width, h = imageCropCanvas.height;
  const [left, top, right, bottom] = cropControls.map(control => Number(control.value) / 100);
  context.drawImage(cropImage, 0, 0, w, h);
  context.fillStyle = "rgba(20,37,52,.55)";
  context.fillRect(0, 0, w, top * h);
  context.fillRect(0, bottom * h, w, (1 - bottom) * h);
  context.fillRect(0, top * h, left * w, (bottom - top) * h);
  context.fillRect(right * w, top * h, (1 - right) * w, (bottom - top) * h);
  context.strokeStyle = "white";
  context.lineWidth = 2;
  context.strokeRect(left * w, top * h, (right - left) * w, (bottom - top) * h);
}

function resetImageCrop() {
  [0, 0, 100, 100].forEach((value, index) => { cropControls[index].value = value; });
  drawImageCrop();
}

function cropImageSize() {
  return [cropImage.naturalWidth || cropImage.width, cropImage.naturalHeight || cropImage.height];
}

function sizeCropPreview() {
  const [width, height] = cropImageSize();
  const ratio = Math.min(1, 1000 / Math.max(width, height));
  imageCropCanvas.width = Math.max(1, Math.round(width * ratio));
  imageCropCanvas.height = Math.max(1, Math.round(height * ratio));
  resetImageCrop();
}

function openImageCrop(file) {
  if (send.disabled || cropImage) return;
  document.querySelector("#imageCropStatus").textContent = "";
  cropFile = file;
  cropImage = new Image();
  cropImageUrl = URL.createObjectURL(file);
  cropImage.onload = () => {
    sizeCropPreview();
    imageCropDialog.showModal();
  };
  cropImage.onerror = () => {
    URL.revokeObjectURL(cropImageUrl);
    cropImageUrl = "";
    cropImage = null;
    showMemoryToast("无法读取这张图片，请重新选择", true, 3000);
  };
  cropImage.src = cropImageUrl;
}

imageCropDialog.addEventListener("close", () => {
  if (cropImageUrl) URL.revokeObjectURL(cropImageUrl);
  cropImageUrl = "";
  cropImage = null;
  cropFile = null;
  cropDrag = null;
});
document.querySelector("#imageCropCancel").addEventListener("click", () => window.homeCaramelCloseDialog ? window.homeCaramelCloseDialog(imageCropDialog) : imageCropDialog.close());
document.querySelector("#imageCropReset").addEventListener("click", resetImageCrop);
document.querySelector("#imageCropRotate").addEventListener("click", () => {
  if (!cropImage) return;
  const [width, height] = cropImageSize();
  const scale = Math.min(1, 4096 / Math.max(width, height));
  const rotated = document.createElement("canvas");
  rotated.width = Math.max(1, Math.round(height * scale));
  rotated.height = Math.max(1, Math.round(width * scale));
  const context = rotated.getContext("2d");
  context.translate(rotated.width, 0);
  context.rotate(Math.PI / 2);
  context.drawImage(cropImage, 0, 0, rotated.height, rotated.width);
  cropImage = rotated;
  sizeCropPreview();
});
cropControls.forEach(control => control.addEventListener("input", () => {
  const [left, top, right, bottom] = cropControls.map(node => Number(node.value));
  if (left >= right) (control === cropControls[0] ? cropControls[0] : cropControls[2]).value = control === cropControls[0] ? right - 1 : left + 1;
  if (top >= bottom) (control === cropControls[1] ? cropControls[1] : cropControls[3]).value = control === cropControls[1] ? bottom - 1 : top + 1;
  drawImageCrop();
}));

function cropPoint(event) {
  const rect = imageCropCanvas.getBoundingClientRect();
  return [Math.max(0, Math.min(100, (event.clientX - rect.left) / rect.width * 100)), Math.max(0, Math.min(100, (event.clientY - rect.top) / rect.height * 100))];
}
imageCropCanvas.addEventListener("pointerdown", event => {
  if (!event.isPrimary) return;
  cropDrag = cropPoint(event);
  imageCropCanvas.setPointerCapture(event.pointerId);
});
imageCropCanvas.addEventListener("pointermove", event => {
  if (!cropDrag) return;
  event.preventDefault();
  const point = cropPoint(event);
  [Math.min(cropDrag[0], point[0]), Math.min(cropDrag[1], point[1]), Math.max(cropDrag[0], point[0]), Math.max(cropDrag[1], point[1])].forEach((value, index) => { cropControls[index].value = Math.round(value); });
  drawImageCrop();
});
imageCropCanvas.addEventListener("pointerup", () => { cropDrag = null; });
imageCropCanvas.addEventListener("pointercancel", () => { cropDrag = null; });
document.querySelector("#imageCropApply").addEventListener("click", async () => {
  const file = cropFile, image = cropImage;
  if (!file || !image) return;
  const [left, top, right, bottom] = cropControls.map(control => Number(control.value) / 100);
  if (right - left < .01 || bottom - top < .01) { document.querySelector("#imageCropStatus").textContent = "请拖动选择裁剪范围"; return; }
  const canvas = document.createElement("canvas");
  const [imageWidth, imageHeight] = cropImageSize();
  const width = imageWidth * (right - left), height = imageHeight * (bottom - top);
  const scale = Math.min(1, 4096 / Math.max(width, height));
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext("2d").drawImage(image, imageWidth * left, imageHeight * top, width, height, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
  if (cropFile !== file || cropImage !== image || !imageCropDialog.open) return;
  if (!blob || blob.size > 50 * 1024 * 1024) { document.querySelector("#imageCropStatus").textContent = "裁剪结果无法保存或超过 50 MB，请重新选择范围"; return; }
  const index = selectedFiles.indexOf(file);
  if (index >= 0) selectedFiles[index] = new File([blob], file.name.replace(/\.[^.]+$/, "") + ".png", {type: "image/png"});
  imageCropDialog.close();
  showSelectedFiles();
});

function showUploadFeedback(text, filesToSend) {
  uploadFeedback?.remove();
  empty.remove();
  const group = document.createElement("div");
  group.className = "message-group human-group pending-upload";
  const content = document.createElement("div");
  content.className = "message-content";
  const objectUrls = filesToSend.map(file => URL.createObjectURL(file));
  if (text) {
    const bubble = document.createElement("div");
    bubble.className = "message human";
    bubble.textContent = text;
    content.append(bubble);
  }
  const attachments = filesToSend.map((file, index) => ({
    name: file.name, kind: imageType(file) ? "image" : "file", url: objectUrls[index],
  }));
  const bubbles = [];
  appendImageGallery(bubbles, attachments);
  bubbles.forEach(bubble => content.append(bubble));
  const state = document.createElement("span");
  state.className = "upload-state";
  const spinner = document.createElement("span");
  spinner.className = "upload-spinner";
  spinner.setAttribute("aria-hidden", "true");
  state.append(spinner);
  state.setAttribute("aria-label", "正在上传图片");
  const imageBubble = bubbles.find(bubble => bubble.classList.contains("image-message"));
  if (imageBubble) {
    state.classList.add("image-upload-state");
    imageBubble.append(state);
  } else {
    content.append(state);
  }
  group.append(messageAvatar("sienna"), content);
  messages.append(group);
  schedulePinToLatest();
  return {
    sending() { state.setAttribute("aria-label", "正在发送消息"); },
    fail(message = "上传失败，请重试") {
      spinner.remove();
      state.classList.add("upload-failed");
      state.textContent = message;
    },
    remove() {
      objectUrls.forEach(URL.revokeObjectURL);
      group.remove();
    },
  };
}

const completedImageUploads = new WeakMap();

function isAnimatedImage(data, type) {
  const bytes = new Uint8Array(data);
  const view = new DataView(data);
  const word = offset => String.fromCharCode(...bytes.subarray(offset, offset + 4));
  if (type === "image/png") {
    if (bytes.length < 8 || word(0) !== "\x89PNG" || word(4) !== "\r\n\x1a\n") return true;
    for (let offset = 8; offset + 12 <= bytes.length;) {
      const size = view.getUint32(offset);
      if (size > bytes.length - offset - 12) return true;
      const chunk = word(offset + 4);
      if (chunk === "acTL") return true;
      if (chunk === "IDAT") return false;
      offset += size + 12;
    }
    return true;
  }
  if (type === "image/webp") {
    if (bytes.length < 12 || word(0) !== "RIFF" || word(8) !== "WEBP" || view.getUint32(4, true) + 8 !== bytes.length) return true;
    for (let offset = 12; offset + 8 <= bytes.length;) {
      const size = view.getUint32(offset + 4, true);
      if (size > bytes.length - offset - 8) return true;
      const chunk = word(offset);
      if (chunk === "ANIM" || (chunk === "VP8X" && size >= 1 && (bytes[offset + 8] & 2))) return true;
      offset += 8 + size + (size % 2);
    }
    return false;
  }
  return false;
}

async function preparePhoto(file) {
  const type = imageType(file);
  if (!["image/jpeg", "image/png", "image/webp"].includes(type) || typeof createImageBitmap !== "function") return file;
  let image;
  try {
    if (type !== "image/jpeg" && isAnimatedImage(await file.arrayBuffer(), type)) return file;
    image = await createImageBitmap(file);
    const scale = Math.min(1, 1280 / Math.max(image.width, image.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
    const outputType = type === "image/png" ? "image/webp" : type;
    const blob = await new Promise(resolve => canvas.toBlob(resolve, outputType, 0.65));
    if (blob && blob.type === outputType && blob.size < file.size) return blob;
  } catch {
    // Keep the original if the browser cannot compress this photo.
  } finally {
    image?.close();
  }
  return file;
}

async function upload(file) {
  const cached = completedImageUploads.get(file);
  if (cached) return cached;
  const size = `${(file.size / 1024 / 1024).toFixed(2)} MB`;
  let data;
  let prepared;
  try {
    prepared = await preparePhoto(file);
    data = await prepared.arrayBuffer();
  } catch {
    throw new Error(`手机无法读取文件 · ${size} · 请重新选择`);
  }
  const type = prepared === file ? imageType(file) : prepared.type;
  const name = prepared !== file && type === "image/webp" && imageType(file) === "image/png"
    ? file.name.replace(/\.[^.]+$/, "") + ".webp" : file.name;
  if (type) {
    const bytes = new Uint8Array(data);
    const id = crypto.randomUUID().replaceAll("-", "");
    for (let offset = 0; offset < bytes.length; offset += 128 * 1024) {
      let body;
      try {
        const chunk = bytes.subarray(offset, offset + 128 * 1024);
        let binary = "";
        for (let index = 0; index < chunk.length; index += 8192) {
          binary += String.fromCharCode(...chunk.subarray(index, index + 8192));
        }
        body = JSON.stringify({ id, offset, total: bytes.length, name: Array.from(name).slice(0, 120).join(""), type, data: btoa(binary) });
      } catch {
        if (offset) fetch(`${API}/app/upload/image-chunk/${id}`, { method: "DELETE", headers: auth() }).catch(() => {});
        throw new Error(`图片编码失败 · ${size} · 请重试`);
      }
      let response;
      let result;
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          response = await fetch(`${API}/app/upload/image-chunk`, {
            method: "POST", headers: { ...auth(), "Content-Type": "application/json" }, body,
          });
          result = response.ok ? await response.json() : await response.json().catch(() => null);
          break;
        } catch {
          if (attempt === 2) {
            fetch(`${API}/app/upload/image-chunk/${id}`, { method: "DELETE", headers: auth() }).catch(() => {});
            throw new Error(`文件已读取 · ${size} · 网络发送中断，请重试`);
          }
          await new Promise(resolve => setTimeout(resolve, 750 * (attempt + 1)));
        }
      }
      if (!response.ok) {
        fetch(`${API}/app/upload/image-chunk/${id}`, { method: "DELETE", headers: auth() }).catch(() => {});
        throw new Error(`上传被拒绝 · HTTP ${response.status} · ${result?.error || result?.detail || "服务器未提供错误说明"}`);
      }
      const received = offset + Math.min(128 * 1024, bytes.length - offset);
      if (received === bytes.length && result?.url) {
        completedImageUploads.set(file, result);
        return result;
      }
      if (received < bytes.length && result?.received === received) continue;
      fetch(`${API}/app/upload/image-chunk/${id}`, { method: "DELETE", headers: auth() }).catch(() => {});
      throw new Error("上传响应不完整，请重试");
    }
    throw new Error("文件为空，无法上传");
  }
  const body = data;
  let response;
  try {
    response = await fetch(`${API}/app/upload?name=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": type ? "application/json" : file.type || "application/octet-stream" },
      body,
    });
  } catch {
    throw new Error(`文件已读取 · ${size} · 网络发送中断，请重试`);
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

const localNotificationTest = document.querySelector("#localNotificationTest");
const localNotificationStatus = document.querySelector("#localNotificationStatus");
const localNotificationCategories = document.querySelector("#localNotificationCategories");
const notificationSourceSwitches = [...localNotificationCategories.querySelectorAll("[data-notification-source]")];
let savingNotificationSettings = false;
let localNotificationSettings;
let notificationPresenceClient;
let notificationPresenceSequence = 0;
let lastReportedNotificationConversation = "";

async function localNotificationRequest(path = "", method = "GET", data) {
  const response = await fetch(`${API}/app/local-notifications${path}`, {
    method,
    headers: { ...auth(), "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "无法连接通知服务");
  return result;
}

function showLocalNotificationSettings(settings) {
  localNotificationSettings = settings;
  pushButton.setAttribute("aria-checked", String(settings.enabled));
  pushButton.disabled = Boolean(settings.error && !settings.enabled);
  localNotificationCategories.hidden = false;
  for (const button of notificationSourceSwitches) {
    button.setAttribute("aria-checked", String(Boolean(settings.categories?.[button.dataset.notificationSource])));
    button.disabled = Boolean(settings.error);
  }
  localNotificationTest.hidden = false;
  localNotificationTest.disabled = Boolean(settings.error);
  localNotificationStatus.textContent = settings.error || "";
}

function reportNotificationPresence(leaving = false) {
  if (!notificationPresenceClient) return;
  let conversation = "";
  if (!leaving && document.visibilityState === "visible") {
    const view = currentView();
    if (view === "chat") conversation = conversationId;
    if (view === "reading") conversation = readingRoom.activeConversationId() || "";
  }
  const url = `${API}/app/local-notifications/presence`;
  const body = JSON.stringify({ client: notificationPresenceClient, conversation, sequence: ++notificationPresenceSequence });
  const leftConversation = lastReportedNotificationConversation && lastReportedNotificationConversation !== conversation;
  lastReportedNotificationConversation = conversation;
  if ((!conversation || leftConversation) && navigator.sendBeacon?.(url, new Blob([body], { type: "application/json" }))) return;
  fetch(url, {
    method: "POST",
    headers: { ...auth(), "Content-Type": "application/json" },
    body,
    keepalive: true,
  }).catch(() => {});
}

function startNotificationPresence() {
  if (notificationPresenceClient) return;
  notificationPresenceClient = crypto.randomUUID();
  document.addEventListener("visibilitychange", () => reportNotificationPresence());
  window.addEventListener("pagehide", () => reportNotificationPresence(true));
  window.addEventListener("pageshow", () => reportNotificationPresence());
  window.setInterval(() => {
    if (document.visibilityState === "visible" && ["chat", "reading"].includes(currentView())) reportNotificationPresence();
  }, 3000);
  reportNotificationPresence();
}

localNotificationTest.addEventListener("click", async () => {
  localNotificationTest.disabled = true;
  try {
    await localNotificationRequest("/test", "POST");
    localNotificationStatus.textContent = "已向安卓提交通知。若未收到，请检查 Termux:API 的通知及锁屏显示权限。";
  } catch (error) {
    localNotificationStatus.textContent = error.message;
  } finally {
    localNotificationTest.disabled = false;
  }
});

async function refreshPushButton() {
  const settings = await localNotificationRequest();
  if (settings.mode === "android") {
    showLocalNotificationSettings(settings);
    if (!settings.error) startNotificationPresence();
    return;
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    pushButton.disabled = true;
    localNotificationStatus.textContent = "这台设备不支持网页通知";
    return;
  }
  const subscription = await (await navigator.serviceWorker.ready).pushManager.getSubscription();
  pushButton.setAttribute("aria-checked", String(Boolean(subscription)));
  pushButton.disabled = false;
}

async function saveLocalNotificationSetting(enabled, source = undefined) {
  if (savingNotificationSettings) return;
  savingNotificationSettings = true;
  pushButton.disabled = true;
  for (const button of notificationSourceSwitches) button.disabled = true;
  let errorMessage;
  try {
    localNotificationSettings = await localNotificationRequest("", "PUT", { enabled, source });
  } catch (error) {
    errorMessage = error.message;
  } finally {
    savingNotificationSettings = false;
    showLocalNotificationSettings(localNotificationSettings);
    if (errorMessage) localNotificationStatus.textContent = errorMessage;
  }
}

for (const button of notificationSourceSwitches) {
  button.addEventListener("click", () => {
    const source = button.dataset.notificationSource;
    void saveLocalNotificationSetting(button.getAttribute("aria-checked") !== "true", source);
  });
}

async function togglePush() {
  if (localNotificationSettings) {
    await saveLocalNotificationSetting(!localNotificationSettings.enabled);
    return;
  }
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
    localNotificationStatus.textContent = /[\u3400-\u9fff]/.test(message) ? message : "通知设置失败，请重试";
  } finally {
    pushButton.disabled = false;
  }
}

