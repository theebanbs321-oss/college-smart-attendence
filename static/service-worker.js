/**
 * service-worker.js — Offline-friendly PWA Service Worker for AVS Smart Attendance.
 * Strategy:
 *  - Pre-cache core app shell assets (CSS, JS, icons, offline page).
 *  - Static assets: Cache-first with background refresh.
 *  - HTML navigation requests: Network-first so attendance data stays live,
 *    falling back cleanly to /offline when the device has no internet.
 */

const CACHE_NAME = "avs-attendance-v1";
const APP_SHELL = [
  "/static/css/style.css",
  "/static/js/main.js",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/apple-touch-icon.png",
  "/static/manifest.json",
  "/offline",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Never intercept non-GET requests (logins, attendance saves, imports).
  if (request.method !== "GET") {
    return;
  }

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) {
    return;
  }

  // Never cache dynamic QR codes or CSV/Excel downloads.
  if (
    url.pathname.startsWith("/qr/") ||
    url.pathname.includes("/export") ||
    url.pathname.includes("/template/")
  ) {
    return;
  }

  // Static assets: cache-first
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      caches.match(request).then(
        (cached) =>
          cached ||
          fetch(request).then((response) => {
            if (response && response.ok) {
              const copy = response.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
            }
            return response;
          })
      )
    );
    return;
  }

  // HTML pages: network-first, fall back to offline page
  if (request.mode === "navigate" || (request.headers.get("accept") || "").includes("text/html")) {
    event.respondWith(
      fetch(request).catch(() => caches.match("/offline"))
    );
  }
});
