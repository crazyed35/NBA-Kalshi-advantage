/* Offline-first shell: the page, styles and scripts come from the network when the server answers quickly, and
   from this browser's cache when it doesn't (the free server can take ~30-60s to wake up). Data (/api) always
   goes to the network; the page shows its saved board copy meanwhile. */
const SHELL = "shell-v2";
const FILES = ["/", "/static/styles.css", "/static/themes.js", "/static/app.js", "/static/bets.js", "/static/picklog.js"];
const WAIT_MS = 1500;
let slowUntil = 0;           // once the server looks asleep, serve the rest of the page from cache right away

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES)).catch(() => {}));
  self.skipWaiting();
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k.startsWith("shell-") && k !== SHELL).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  const shell = e.request.mode === "navigate" || url.pathname === "/" || (url.pathname.startsWith("/static/") && url.pathname !== "/static/sw.js");
  if (!shell) return;
  const key = e.request.mode === "navigate" ? "/" : url.pathname;
  e.respondWith((async () => {
    const cache = await caches.open(SHELL);
    const net = fetch(e.request).then((r) => { if (r.ok) cache.put(key, r.clone()); return r; });
    const cached = await cache.match(key);
    if (!cached) return net;
    if (Date.now() < slowUntil) { e.waitUntil(net.catch(() => {})); return cached; }
    // fresh copy if it comes back fast, otherwise the cached one now (the fresh one still updates the cache)
    const timer = new Promise((res) => setTimeout(() => res(null), WAIT_MS));
    const first = await Promise.race([net.catch(() => null), timer]);
    if (first) return first;
    slowUntil = Date.now() + 30000;
    e.waitUntil(net.catch(() => {}));
    return cached;
  })());
});
