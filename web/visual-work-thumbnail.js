// Capture runs inside the existing opaque-origin work sandbox. Only raster PNG
// leaves it; the parent never gains DOM access or evaluates serialized markup.
function installThumbnailCapture(token) {
  const send = parent.postMessage.bind(parent);
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const forbidden = new Set(["script", "style", "link", "meta", "iframe", "object", "embed", "audio", "video"]);
  let count = 0;
  let stage = "scene";
  function inlineStyle(source, target, pseudo) {
    const style = getComputedStyle(source, pseudo);
    for (const property of style) target.style.setProperty(property, style.getPropertyValue(property));
    target.style.setProperty("animation", "none", "important");
    target.style.setProperty("transition", "none", "important");
    return style;
  }
  function rasterImage(source) {
    const canvas = document.createElement("canvas");
    canvas.width = source.naturalWidth || source.width;
    canvas.height = source.naturalHeight || source.height;
    if (canvas.width * canvas.height > 4000000) throw Error("image size");
    canvas.getContext("2d").drawImage(source, 0, 0);
    const image = document.createElement("img");
    image.src = canvas.toDataURL("image/png");
    return image;
  }
  function clone(source) {
    if (source.nodeType === Node.TEXT_NODE) return source.cloneNode();
    if (source.nodeType !== Node.ELEMENT_NODE || forbidden.has(source.localName.toLowerCase())) return null;
    if (++count > 1200) throw Error("snapshot size");
    const target = source.localName === "canvas" || source.localName === "img"
      ? rasterImage(source) : source.cloneNode(false);
    for (const attr of [...target.attributes]) {
      if (/^on/i.test(attr.name) || ["srcset", "autofocus"].includes(attr.name)) target.removeAttribute(attr.name);
    }
    inlineStyle(source, target);
    // Canvas content and loaded images are frozen into pixels before cloning.
    if (["canvas", "img"].includes(source.localName)) return target;
    if (source.localName === "input") target.setAttribute("value", source.value);
    for (const position of ["::before", "::after"]) {
      if (source.namespaceURI !== "http://www.w3.org/1999/xhtml") continue;
      const style = getComputedStyle(source, position);
      if (!style.content || ["none", "normal"].includes(style.content)) continue;
      const pseudo = document.createElement("span");
      inlineStyle(source, pseudo, position);
      // Only literal generated text; CSS counters and URL content are omitted.
      if (/^".*"$/.test(style.content)) {
        try { pseudo.textContent = JSON.parse(style.content); } catch {}
      }
      if (position === "::before") target.append(pseudo);
      else target._snapshotAfter = pseudo;
    }
    for (const child of [...source.childNodes]) {
      const copy = clone(child);
      if (copy) target.append(copy);
    }
    if (target._snapshotAfter) target.append(target._snapshotAfter);
    return target;
  }
  addEventListener("load", async () => {
    try {
      await delay(800); // Let inline scripts draw their initial scene.
      stage = "clone";
      const root = clone(document.documentElement);
      root.setAttribute("xmlns", "http://www.w3.org/1999/xhtml");
      const markup = new XMLSerializer().serializeToString(root);
      if (markup.length > 2000000) throw Error("snapshot size");
      const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"><foreignObject width="100%" height="100%">' + markup + '</foreignObject></svg>';
      stage = "decode";
      const image = new Image();
      await new Promise((resolve, reject) => {
        image.onload = resolve; image.onerror = reject;
        // A self-contained data image avoids blob-SVG origin-clean differences.
        image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
      });
      const canvas = document.createElement("canvas");
      canvas.width = 480; canvas.height = 360;
      const context = canvas.getContext("2d");
      context.fillStyle = "#fff"; context.fillRect(0, 0, 480, 360);
      context.drawImage(image, 0, 0, 480, 360);
      stage = "encode";
      const png = canvas.toDataURL("image/png");
      if (png.length > 700000) throw Error("snapshot size");
      send({homeVisualThumbnail: token, png}, "*");
    } catch (error) {
      send({homeVisualThumbnail: token, failed: true, stage, reason: error?.name || "Error"}, "*");
    }
  }, {once: true});
}

export function visualThumbnailScript(token) {
  return "(" + installThumbnailCapture.toString() + ")(" + JSON.stringify(token) + ");";
}

export function captureVisualWorkThumbnail(work, createFrame, {signal} = {}) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) { reject(Error("预览已取消")); return; }
    const token = crypto.randomUUID();
    const frame = createFrame(work, {thumbnailToken: token});
    Object.assign(frame.style, {position:"fixed", left:"-10000px", top:"0", width:"800px", height:"600px", border:"0", pointerEvents:"none"});
    frame.setAttribute("aria-hidden", "true");
    frame.tabIndex = -1;
    const timer = setTimeout(() => finish(Object.assign(Error("作品预览生成超时"), {stage:"timeout", reason:"TimeoutError"})), 8000);
    function finish(error, png) {
      clearTimeout(timer);
      window.removeEventListener("message", receive);
      signal?.removeEventListener("abort", abort);
      URL.revokeObjectURL(frame.src);
      frame.remove();
      if (error) reject(error); else resolve(png);
    }
    function abort() { finish(Error("预览已取消")); }
    function receive(event) {
      if (event.source !== frame.contentWindow || event.origin !== "null" || event.data?.homeVisualThumbnail !== token) return;
      const png = event.data.png;
      if (event.data.failed || typeof png !== "string" || !/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(png) || png.length > 700000) {
        const stage = ["scene", "clone", "decode", "encode"].includes(event.data.stage) ? event.data.stage : "message";
        const reason = /^[A-Za-z0-9_]{1,40}$/.test(event.data.reason || "") ? event.data.reason : "Error";
        finish(Object.assign(Error("作品预览生成失败"), {stage, reason})); return;
      }
      finish(null, png);
    }
    window.addEventListener("message", receive);
    signal?.addEventListener("abort", abort, {once:true});
    document.body.append(frame);
  });
}
