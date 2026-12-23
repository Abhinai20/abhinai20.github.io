/* DevOps Toolbox service worker.
 *
 * The site's claim is that the tools work with the network disconnected. That
 * needed two things beyond caching the front page:
 *
 *  1. Every tool page is precached, not just the ones already visited -
 *     otherwise a link to a page you had not opened fell back to the index.
 *  2. The four libraries the tools need (js-yaml, marked, html-docx, mermaid)
 *     are served from this origin instead of a CDN. Cross-origin responses are
 *     deliberately never cached here, so while they came from jsdelivr the
 *     YAML validator, Markdown to Word and Mermaid preview all broke offline
 *     even when their page was cached.
 *
 * Strategy: precache the shell and all pages on install, then cache-first with
 * a background refresh for same-origin GETs. Mermaid (3.5MB) is the one
 * deliberate exception to precaching - it is cached on first use instead, so
 * installing the site does not cost every visitor a 3.5MB download.
 *
 * Bump CACHE whenever the ?v= busters move.
 */
// One version drives both the cache name and the ?v= busters in SHELL. They
// used to be written out separately, which let them drift: bumping CACHE but
// not SHELL precaches the *old* style.css, so the live page asks for the new
// one, misses the cache, and offline falls all the way through to index.html —
// the site renders unstyled with no app.js, i.e. no working tools.
var V = '38';
var CACHE = 'devops-toolbox-v' + V;

var TOOLS = [
  'chmod', 'cidr', 'cidroverlap', 'cron', 'cronbuilder', 'cronnext', 'curl',
  'dockerlint', 'envparser', 'findbuilder', 'iampolicy', 'jsonpath',
  'jsonschema', 'jsonyaml', 'jwt', 'k8sgen', 'k8slint', 'k8squantity',
  'md2word', 'mermaid', 'nginxfmt', 'paraphraser', 'regex', 'resourcequota',
  'restmock', 'secretscanner', 'sedbuilder', 'semver', 'slo', 'structdiff',
  'subnetplanner', 'tf', 'timestamp', 'timezone', 'tlsdecoder', 'xmljson'
];

var SHELL = [
  './',
  './index.html',
  './manifest.webmanifest',
  './assets/style.css?v=' + V,
  './assets/fonts.css?v=' + V,
  // The two families are variable fonts, so one file per subset covers every
  // weight. Precached because a missing font offline falls back to a system
  // face and reflows the whole page.
  './assets/fonts/Inter-latin.woff2',
  './assets/fonts/Inter-latin-ext.woff2',
  './assets/fonts/JetBrainsMono-latin.woff2',
  './assets/fonts/JetBrainsMono-latin-ext.woff2',
  './assets/app.js?v=' + V,
  './assets/vendor/js-yaml.min.js',
  './assets/vendor/marked.umd.min.js',
  './assets/vendor/html-docx.js'
].concat(TOOLS.map(function (t) { return './tools/' + t + '.html'; }));

self.addEventListener('install', function (e) {
  e.waitUntil(
    caches.open(CACHE)
      // allSettled, not addAll: one 404 must not fail the whole install.
      .then(function (c) {
        return Promise.allSettled(SHELL.map(function (u) { return c.add(u); }));
      })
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
  if (url.origin !== self.location.origin) return;   // ads and anything else remote

  e.respondWith(
    caches.match(req).then(function (hit) {
      var live = fetch(req).then(function (res) {
        if (res && res.ok) {
          var copy = res.clone();
          caches.open(CACHE).then(function (c) { c.put(req, copy); });
        }
        return res;
      }).catch(function () {
        // Offline. Try the page without its ?q= payload, then the index, so a
        // shared link still opens to something useful rather than an error.
        return hit
          || caches.match(url.pathname)
          || caches.match('./index.html');
      });
      return hit || live;
    })
  );
});
