/**
 * web/sw.js
 * Service Worker for GsMusicLyre Progressive Web App (PWA)
 * Enables 100% offline playback (including lazy-loaded standalone engine, built-in songs,
 * and cross-origin Material Symbols / Google Fonts) with Stale-While-Revalidate caching.
 */

const CACHE_NAME = 'gsmusiclyre-v12-pro';
const ASSETS_TO_CACHE = [
  './',
  './index.html',
  './manifest.json',
  './css/tailwind.min.css',
  './css/liquid_glass.css',
  './js/app.js',
  './js/standalone_player.js',
  './js/builtin_songs.js',
  './assets/favicon.ico',
  './assets/logo_header.png',
  './assets/icon-192.png',
  './assets/icon-512.png'
];

function isCacheableResponse(request, response) {
  if (!response || response.status !== 200) return false;
  if (response.type === 'basic') return true;
  if (response.type === 'cors') {
    const url = request.url || '';
    return url.includes('fonts.googleapis.com') || url.includes('fonts.gstatic.com');
  }
  return false;
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll(ASSETS_TO_CACHE).catch((err) => {
        console.warn('PWA caching non-fatal warning:', err);
      });
    }).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    }).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;

  const reqUrl = new URL(event.request.url);
  if (reqUrl.protocol !== 'http:' && reqUrl.protocol !== 'https:') return;

  event.respondWith(
    caches.match(event.request).then((exactMatch) => {
      if (exactMatch) return exactMatch;
      if (reqUrl.origin === self.location.origin) {
        return caches.match(event.request, { ignoreSearch: true });
      }
      return null;
    }).then((cachedResponse) => {
      if (cachedResponse) {
        // Stale-While-Revalidate: return cached immediately and refresh in background
        fetch(event.request).then((networkResponse) => {
          if (isCacheableResponse(event.request, networkResponse)) {
            caches.open(CACHE_NAME).then((cache) => {
              cache.put(event.request, networkResponse);
            });
          }
        }).catch(() => {});
        return cachedResponse;
      }

      return fetch(event.request).then((response) => {
        if (!isCacheableResponse(event.request, response)) {
          return response;
        }
        const responseToCache = response.clone();
        caches.open(CACHE_NAME).then((cache) => {
          cache.put(event.request, responseToCache);
        });
        return response;
      }).catch(() => {
        if (event.request.mode === 'navigate') {
          return caches.match('./index.html');
        }
      });
    })
  );
});
