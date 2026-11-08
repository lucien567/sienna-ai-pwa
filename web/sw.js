const CACHE = "sienna-ai-v93";
const SHELL = ["/", "/index.html", "/app.css?v=85", "/app.js?v=90", "/voice-player.js?v=6", "/voice-settings.js?v=7", "/voice-tags.js?v=2", "/vendor/nest-voice-captions/caption-core.mjs", "/memory-ui.js?v=48", "/summary-ui.js?v=1", "/markdown.js?v=2", "/reading.js?v=67", "/reading-note-babys-breath.png", "/reading-note-lily-of-the-valley.png", "/reading-note-forget-me-not.png", "/manifest.webmanifest?v=65", "/icon-192.png", "/icon-512.png"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(key => key !== CACHE).map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", event => {
  if (new URL(event.request.url).pathname.startsWith("/relay/")) return;
  if (event.request.mode === "navigate") {
    event.respondWith(fetch(event.request).catch(() => caches.match("/index.html")));
    return;
  }
  if (event.request.method === "GET") {
    event.respondWith(caches.match(event.request).then(cached => cached || fetch(event.request)));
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
