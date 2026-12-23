# Synonym Rephraser backend (Cloudflare Worker)

Backs the "Synonym Rephraser" tool at
https://abhinai20.github.io/devops-toolbox/tools/paraphraser.html.

GitHub Pages (where the toolbox lives) is static-only and can't hold a
secret or run server code. This Worker is the minimal proxy: it holds the
Gemini API key as a Cloudflare secret, accepts pasted text from the
browser, calls Gemini server-side, and returns the rewritten text. No
secret is ever in this repo — `src/index.js` only reads `env.GEMINI_API_KEY`
at runtime.

**Privacy note (also disclosed on the tool page itself):** unlike the rest
of the site, the full text you paste into this one tool IS sent off-device
— to this Worker, then to Google's Gemini API. Every other tool on
DevOps Toolbox stays 100% client-side.

## One-time setup

```bash
cd rephraser-worker
npm install
npx wrangler login          # opens a browser to authorize this CLI
npx wrangler secret put GEMINI_API_KEY   # paste the key when prompted
```

## Deploy

```bash
npx wrangler deploy
```

This prints the live Worker URL, something like
`https://devops-toolbox-rephraser.<your-subdomain>.workers.dev` — that URL
gets wired into `devops-toolbox/assets/app.js` (the `REPHRASE_ENDPOINT`
constant) on the site side.

## Local testing

```bash
npx wrangler dev
```

Then `curl -X POST http://localhost:8787 -H "Content-Type: application/json" -d '{"text":"This cant be discussed immedialtely."}'`

## Abuse controls (added 2026-12-23, NOT YET DEPLOYED)

The Worker used to accept any origin with no rate limit. Anyone who read the
page source could spend this account's Gemini quota, and the 2000-character
cap bounds one request, not the number of them.

Two controls now live in `src/index.js`:

- **Origin allowlist.** Only `https://abhinai20.github.io` and the local
  preview origins get CORS headers; anything else gets a 403 with no CORS
  headers at all.
- **Per-IP rate limit**, 12 rewrites a minute, held in the Worker cache.

Neither stops a determined caller forging an `Origin` header with curl, and
the cache is per-colo so a distributed caller gets one bucket per location.
They raise the cost of casual abuse; they are not a guarantee.

**The real backstop is a Cloudflare rate-limiting rule**, configured in the
dashboard, not in this repo:

> Cloudflare dashboard -> your Worker -> Security -> WAF -> Rate limiting
> rules. The free plan allows one rule.

**This change is in the repo but not live.** Deploying needs your Cloudflare
login:

```bash
npx wrangler deploy
```

Until it runs, production still accepts any origin. Nothing on the site
breaks either way — the site's own origin is on the allowlist.
