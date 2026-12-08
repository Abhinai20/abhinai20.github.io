/* DevOps Toolbox service worker.
 *
 * The site's claim is that the tools work with the network disconnected. That
 * was only true once the page had loaded; this makes it true of the page too.
 *
 * Strategy: precache the shell on install, then serve cache-first for same
 * origin GETs and refresh in the background. Bump CACHE when assets change -
 * the HTML already carries ?v= cache busters, so a stale shell is the only
 * risk, and the version below is bumped with them.
 */
var CACHE = 'devops-toolbox-v32';
var SHELL = [
  './',
  './index.html',
  './assets/style.css?v=32',
  './assets/app.js?v=32',
  './manifest.webmanifest'
];

self.addEventListener('install', function (e) {
  e.waitUntil(
    caches.open(CACHE)
      // addAll fails the whole install if any one entry 404s; tolerate that.
      .then(function (c) { return Promise.allSettled(SHELL.map(function (u) { return c.add(u); })); })
      .then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function (e) {
  e.waitUntil(
    caches.keys()
      .then(function (keys) {
        return Promise.all(keys.map(function (k) {
          return k === CACHE ? null : caches.delete(k);
        }));
      })
      .then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (e) {
  var req = e.request;
  if (req.method !== 'GET') return;

  var url;
  try { url = new URL(req.url); } catch (err) { return; }
  if (url.origin !== self.location.origin) return;   // never cache the CDNs

  e.respondWith(
    caches.match(req, { ignoreSearch: false }).then(function (hit) {
      var live = fetch(req).then(function (res) {
        if (res && res.ok) {
          var copy = res.clone();
          caches.open(CACHE).then(function (c) { c.put(req, copy); });
        }
        return res;
      }).catch(function () {
        // Offline: fall back to the cached page, then to the shell.
        return hit || caches.match('./index.html');
      });
      return hit || live;
    })
  );
});
