#!/usr/bin/env node
// Guards the offline promise.
//
// sw.js precaches assets by their exact ?v= URL, and Cache API matching counts
// the query string. So if the HTML asks for style.css?v=36 while sw.js
// precached ?v=35, the offline lookup misses, falls through, and the fetch
// handler hands back index.html for a CSS request: the site loads unstyled
// with no app.js, which means no working tools. Nothing errors — it just
// quietly stops being an offline site.
//
// Run: node scripts/check_cache_version.js

const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..', 'devops-toolbox');
const sw = fs.readFileSync(path.join(root, 'sw.js'), 'utf8');

const vMatch = /var V = '(\d+)'/.exec(sw);
if (!vMatch) {
  console.error('FAIL sw.js has no `var V = \'<n>\'` to check against.');
  process.exit(1);
}
const V = vMatch[1];

const pages = ['index.html', ...fs.readdirSync(path.join(root, 'tools')).map((f) => path.join('tools', f))].filter(
  (f) => f.endsWith('.html')
);

const bad = [];
for (const rel of pages) {
  const html = fs.readFileSync(path.join(root, rel), 'utf8');
  for (const m of html.matchAll(/(style\.css|app\.js)\?v=(\d+)/g)) {
    if (m[2] !== V) bad.push(`${rel}: ${m[1]}?v=${m[2]} but sw.js V is ${V}`);
  }
}

// The cache name must move too, or returning visitors keep the old precache.
if (!sw.includes(`'devops-toolbox-v' + V`)) {
  bad.push('sw.js CACHE is not derived from V');
}

if (bad.length) {
  console.error(`FAIL cache-busting drift (${bad.length}):`);
  bad.slice(0, 10).forEach((b) => console.error('  ' + b));
  process.exit(1);
}

console.log(`ok   ${pages.length} pages all reference ?v=${V}, matching sw.js`);
