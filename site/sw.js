/* Backline project site service worker — installable, offline-friendly.
 *
 * GitHub Pages hosts prod (/backline/) and dev (/backline/dev/) on the same
 * origin, and CacheStorage is origin-scoped, not path-scoped. Every cache is
 * therefore namespaced by the worker's scope so the two environments never
 * delete each other's offline copies.
 */
'use strict';

const VERSION = '1';
const SCOPE = new URL(self.registration.scope);
const BASE = new URL('./', self.location);
const PREFIX = `backline-site:${SCOPE.pathname}:`;
const SHELL_CACHE = `${PREFIX}shell-v${VERSION}`;
const RUNTIME_CACHE = `${PREFIX}runtime-v${VERSION}`;

const SHELL = [
  '',
  'index.html',
  'styles.css',
  'main.js',
  'favicon.svg',
  'manifest.webmanifest',
  'assets/icons/icon-192.png',
  'assets/icons/icon-512.png',
  'assets/icons/icon-maskable-512.png',
].map((path) => new URL(path, BASE).href);

const INDEX = new URL('index.html', BASE).href;

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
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
            if (!key.startsWith(PREFIX)) return undefined;
            if (key === SHELL_CACHE || key === RUNTIME_CACHE) return undefined;
            return caches.delete(key);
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

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response && response.ok) {
            const copy = response.clone();
            caches.open(SHELL_CACHE).then((cache) => cache.put(INDEX, copy)).catch(() => {});
          }
          return response;
        })
        .catch(() => caches.match(INDEX).then((cached) => cached || caches.match(BASE.href))),
    );
    return;
  }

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
