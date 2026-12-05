const CACHE = "sienna-lucien-home-shell-v55";
const CACHE_PREFIX = "sienna-lucien-home-shell-";
const SHELL = ["/", "/index.html", "/vendor/caramel-pudding/caramel-pudding.js?v=1.0.0", "/caramel-home.js?v=1", "/app.css?v=146", "/app.js?v=182", "/mind-ui.js?v=10", "/voice-player.js?v=6", "/select-sheet.js?v=2", "/voice-settings.js?v=11", "/voice-tags.js?v=3", "/vendor/nest-voice-captions/caption-core.mjs", "/memory-ui.js?v=48", "/markdown.js?v=5", "/reading.js?v=73", "/summary-ui.js?v=7", "/reading-note-babys-breath.png", "/reading-note-lily-of-the-valley.png", "/reading-note-forget-me-not.png", "/manifest.webmanifest?v=68", "/icon-192.png", "/icon-512.png"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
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
  if (event.request.mode === "navigate") {
    event.respondWith(fetch(event.request).catch(() => caches.open(CACHE).then(cache => cache.match("/index.html"))));
    return;
  }
  if (event.request.method === "GET") {
    event.respondWith(caches.open(CACHE).then(cache => cache.match(event.request)).then(cached => cached || fetch(event.request)));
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
