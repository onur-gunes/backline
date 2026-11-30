/* Backline service worker — installable app shell with an offline fallback.
 *
 * The real work happens in the local FastAPI backend, so API calls and audio
 * are deliberately never cached: they are either large or would go stale.
 * Caching the shell is what makes the app installable and lets the UI open
 * (and explain the problem) when the server is unreachable.
 */
'use strict';

const VERSION = '6';
const SHELL_CACHE = `backline-shell-v${VERSION}`;
const RUNTIME_CACHE = `backline-runtime-v${VERSION}`;

const SHELL = [
  '/',
  '/static/style.css',
  '/static/app.js',
  '/favicon.svg',
  '/manifest.webmanifest',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/icon-maskable-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      // Precache per asset so one missing file cannot reject the whole shell.
      .then((cache) => Promise.all(SHELL.map((url) => cache.add(url).catch(() => {}))))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.map((key) => {
            if (key !== SHELL_CACHE && key !== RUNTIME_CACHE) return caches.delete(key);
            return undefined;
          }),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // Job state, peaks, stems and exports are all live server data.
  if (url.pathname.startsWith('/api/')) return;

  // Navigations: network-first so a new build is picked up, cache fallback
  // when the local server is down.
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response && response.ok) {
            const copy = response.clone();
            caches.open(SHELL_CACHE).then((cache) => cache.put('/', copy)).catch(() => {});
          }
          return response;
        })
        .catch(() => caches.match('/').then((cached) => cached || caches.match('/static/app.js'))),
    );
    return;
  }

  // Static assets: stale-while-revalidate.
  event.respondWith(
    caches.match(request).then((cached) => {
      const network = fetch(request)
        .then((response) => {
          if (response && response.ok) {
            const copy = response.clone();
            caches.open(RUNTIME_CACHE).then((cache) => cache.put(request, copy)).catch(() => {});
          }
          return response;
        })
        .catch(() => cached);
      return cached || network;
    }),
  );
});
