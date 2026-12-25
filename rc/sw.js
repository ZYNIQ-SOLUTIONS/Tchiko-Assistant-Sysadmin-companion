/* Tchiko RC home-screen shell. Network-first so a new desktop build is not stuck behind an old cache. */
const CACHE_PREFIX = "tchiko-rc-shell-";
const CACHE_NAME = "tchiko-rc-shell-v3";
const SHELL = [
  "./",
  "./index.html",
  "./css/rc.css",
  "./js/app.js",
  "./js/pwa.js",
  "./js/boopface.js",
  "./js/channel.js",
  "./js/live_audio.js",
  "./js/markdown.js",
  "./js/scanner.js",
  "./js/sigil.js",
  "./js/ui.js",
  "./manifest.webmanifest",
  "./assets/tchiko-icon.svg",
  "./assets/apple-touch-icon.png",
  "./assets/favicon-32.png",
  "./assets/icon-192.png",
  "./assets/icon-512.png",
  "./assets/icon-maskable-192.png",
  "./assets/icon-maskable-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      )
    ).then(() => self.clients.claim())
  );
});

function isShellNavigation(req) {
  return req.mode === "navigate" || req.destination === "document";
}

function cachedOrFallback(req, fallbackResponse) {
  return caches.match(req).then((cached) => {
    if (cached) return cached;
    if (isShellNavigation(req)) {
      return caches.match("./index.html").then((shell) => shell || fallbackResponse);
    }
    return fallbackResponse;
  });
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname === "/ws" || url.pathname === "/health") return;

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res && res.ok && res.type === "basic") {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, copy)).catch(() => {});
          return res;
        }
        return cachedOrFallback(req, res);
      })
      .catch(() => cachedOrFallback(req, Response.error()))
  );
});
