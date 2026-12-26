// Service worker: app-shell caching for the installed PWA.
// Bump VERSION on every release that changes shell/OCR assets: cache
// names derive from it and activate() deletes every older cache, so a
// new deploy never serves a stale shell forever.
const VERSION = 'v4';
const SHELL = `app-shell-${VERSION}`;
const ASSETS = `app-assets-${VERSION}`;
const OCR = `app-ocr-${VERSION}`;
const KEEP = [SHELL, ASSETS, OCR];
const SHELL_URLS = ['/', '/index.html', '/manifest.webmanifest',
  '/icons/icon-192.png', '/icons/icon-512.png', '/favicon.svg'];

self.addEventListener('install', (e) => {
  // Per-asset tolerance: one missing icon must not fail the whole
  // install (cache.addAll is all-or-nothing).
  e.waitUntil(
    caches.open(SHELL)
      .then((cache) => Promise.allSettled(SHELL_URLS.map((u) => cache.add(u))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => !KEEP.includes(k)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// Stale-while-revalidate: serve the cached copy instantly, refresh it
// from the network in the background for next time.
async function staleWhileRevalidate(e, cacheName) {
  const cache = await caches.open(cacheName);
  const hit = await cache.match(e.request);
  const network = fetch(e.request).then((r) => {
    if (r.ok) cache.put(e.request, r.clone());
    return r;
  });
  if (hit) {
    e.waitUntil(network.catch(() => {}));
    return hit;
  }
  return network;
}

self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  if (u.pathname.startsWith('/api/')) return; // authenticated API data is never cached

  if (u.pathname.startsWith('/ocr/')) {
    // Screenshot reading (tesseract.js) runs in a Web Worker and compiles
    // WebAssembly. The server CSP (script-src 'self') blocks wasm compile,
    // so serve the OCR worker/core scripts with a CSP that allows it, and
    // cache the OCR assets so repeat reads are fast and work offline.
    e.respondWith((async () => {
      const r = await staleWhileRevalidate(e, OCR);
      if (u.pathname.endsWith('.js')) {
        const headers = new Headers(r.headers);
        headers.set('Content-Security-Policy',
          "script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'");
        return new Response(r.body, { status: r.status, statusText: r.statusText, headers });
      }
      return r;
    })());
    return;
  }

  if (e.request.mode === 'navigate') {
    // Network-first for pages so a new deploy shows immediately;
    // cached shell only when offline.
    e.respondWith(
      fetch(e.request)
        .then((r) => {
          if (r.ok) {
            const copy = r.clone();
            caches.open(SHELL).then((c) => c.put('/index.html', copy));
          }
          return r;
        })
        .catch(() => caches.match('/index.html'))
    );
    return;
  }

  e.respondWith(staleWhileRevalidate(e, ASSETS));
});
