const CACHE = "sienna-lucien-home-shell-v15891764946060676586";
const CACHE_PREFIX = "sienna-lucien-home-shell-";
const SHELL = ["/visual-work-thumbnail.js?v=15891764946060676586", "/", "/index.html", "/vendor/caramel-pudding/caramel-pudding.js?v=15891764946060676586", "/caramel-home.js?v=15891764946060676586", "/workroom-navigation.css?v=15891764946060676586", "/workroom-navigation.js?v=15891764946060676586", "/app.css?v=15891764946060676586", "/app.js?v=15891764946060676586", "/mind-ui.js?v=15891764946060676586", "/voice-player.js?v=15891764946060676586", "/select-sheet.js?v=15891764946060676586", "/voice-settings.js?v=15891764946060676586", "/voice-tags.js?v=15891764946060676586", "/vendor/nest-voice-captions/caption-core.mjs", "/memory-ui.js?v=15891764946060676586", "/chat-markdown.js?v=15891764946060676586", "/vendor/chat-markdown/engine.mjs?v=15891764946060676586", "/markdown.js?v=15891764946060676586", "/reading.js?v=15891764946060676586", "/summary-ui.js?v=15891764946060676586", "/reading-note-babys-breath.png", "/reading-note-lily-of-the-valley.png", "/reading-note-forget-me-not.png", "/manifest.webmanifest?v=15891764946060676586", "/icon-192.png", "/icon-512.png"];

const shellAssets = new Map(SHELL.map(path => [new URL(path, self.location.origin).pathname, path]));

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL.map(path => new Request(path, { cache: "reload" })))).then(() => self.skipWaiting()));
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key.startsWith(CACHE_PREFIX) && key !== CACHE).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", event => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/relay/")) return;
  if (event.request.method !== "GET") return;
  if (event.request.mode === "navigate") {
    if (url.pathname === "/" || url.pathname === "/index.html") {
      event.respondWith(fetch(event.request, { cache: "no-cache" })
        .catch(() => caches.open(CACHE).then(cache => cache.match("/index.html"))));
    }
    return;
  }
  const shellAsset = shellAssets.get(url.pathname);
  if (shellAsset === url.pathname + url.search && url.search) {
    // A content-versioned URL is safe to serve from this build's shell.
    event.respondWith(caches.open(CACHE).then(cache => cache.match(event.request))
      .then(cached => cached || fetch(event.request, { cache: "no-cache" })));
  } else if (shellAsset && (!url.search || /^\?v=\d{1,4}$/.test(url.search))) {
    // Standalone modules can still import shared dependencies by their old short URLs.
    event.respondWith(fetch(event.request, { cache: "no-cache" })
      .catch(() => caches.open(CACHE).then(cache => cache.match(shellAsset))));
  }
});

self.addEventListener("push", event => {
  let data = {};
  try { data = event.data?.json() || {}; } catch {}
  event.waitUntil(self.registration.showNotification("Lucien", {
    body: "Lucien 发来一条新消息",
    tag: data.id ? `sienna-${data.id}` : "sienna-message",
    icon: "/icon-192.png",
    badge: "/icon-192.png",
    data: { url: data.url || "/" },
  }));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const target = event.notification.data?.url || "/";
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(clients => {
    const client = clients[0];
    return client ? client.focus() : self.clients.openWindow(target);
  }));
});
