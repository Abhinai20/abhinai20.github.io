// Cloudflare Worker backing the "Synonym Rephraser" tool on DevOps Toolbox
// (https://abhinai20.github.io/devops-toolbox/tools/paraphraser.html).
//
// Why this exists: GitHub Pages (where the toolbox lives) is static-only —
// it can't run server code or hold a secret. A real paraphrase (fluent,
// grammatical, typo-fixing, like QuillBot) needs a real generative model,
// and calling that model's API directly from the browser would expose the
// API key to anyone who opens dev tools. This Worker is the minimal proxy:
// it holds the Gemini API key as a Cloudflare secret (never in this file,
// never in the public devops-toolbox repo), accepts the pasted text from
// the browser, calls Gemini server-side, and returns just the rewritten
// text. The full pasted text IS sent here and on to Gemini — this is a
// real, disclosed change from the rest of the site's "nothing ever leaves
// your browser" claim, scoped to this one tool.

// Was '*'. An open endpoint with no origin check and no rate limit means
// anyone who reads the page source can spend this account's Gemini quota,
// and the 2000-char cap bounds one request, not the number of them. These
// two controls are what a static site can enforce from here; neither stops
// a determined caller forging an Origin header with curl, so the backstop
// is a Cloudflare rate-limiting rule in the dashboard (see README).
const ALLOWED_ORIGINS = [
  'https://abhinai20.github.io',
  'http://127.0.0.1:8099', // local preview
  'http://localhost:8099',
];
const MAX_INPUT_CHARS = 2000; // keeps latency/cost bounded on an unauthenticated public endpoint
const RATE_LIMIT_PER_MIN = 12; // per client IP; a human rephrasing cannot exceed this
const GEMINI_MODEL = 'gemini-3.5-flash-lite'; // same model already used by this account's blog automation

function allowedOrigin(request) {
  const origin = request.headers.get('Origin');
  return ALLOWED_ORIGINS.includes(origin) ? origin : null;
}

function corsHeaders(origin) {
  return {
    'Access-Control-Allow-Origin': origin || ALLOWED_ORIGINS[0],
    'Vary': 'Origin',
    'Access-Control-Allow-Methods': 'POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type',
  };
}

// Per-IP counter held in the Worker cache. This is best-effort by design:
// the cache is per-colo, so a distributed caller gets one bucket per colo.
// It is here to stop one script hammering the endpoint, not to be airtight.
async function overRateLimit(request) {
  const ip = request.headers.get('CF-Connecting-IP') || 'unknown';
  const minute = Math.floor(Date.now() / 60000);
  const key = new Request(`https://ratelimit.invalid/${ip}/${minute}`);
  const cache = caches.default;
  let count = 0;
  const hit = await cache.match(key);
  if (hit) count = Number(await hit.text()) || 0;
  if (count >= RATE_LIMIT_PER_MIN) return true;
  await cache.put(
    key,
    new Response(String(count + 1), {
      headers: { 'Cache-Control': 'max-age=60' },
    })
  );
  return false;
}

function jsonResponse(body, status = 200, origin = null) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...corsHeaders(origin) },
  });
}

// Mode-specific instructions layered onto the same base rewrite task.
// "standard" is deliberately the least aggressive - the other modes lean
// harder into their specific angle, since a user picking a named mode
// wants to see it actually reflected in the output.
const MODE_INSTRUCTIONS = {
  standard: 'Rewrite it so it reads naturally and fluently.',
  fluency: 'Rewrite it to flow smoothly and read naturally, smoothing over any awkward phrasing.',
  formal: 'Rewrite it in a more formal, professional register - no contractions, no casual phrasing.',
  diplomatic: 'Rewrite it more diplomatically and tactfully - soften any blunt, confrontational, or negative phrasing while keeping the actual meaning intact.',
  simple: 'Rewrite it in simple, plain language - short sentences, common words, easy to read quickly.',
  shorten: 'Rewrite it to be noticeably shorter while keeping every key point.',
};

function buildPrompt(text, mode) {
  const instruction = MODE_INSTRUCTIONS[mode] || MODE_INSTRUCTIONS.standard;
  return `Rewrite the following text. ${instruction} Fix any spelling or grammar mistakes. Keep the original meaning - do not add new facts, opinions, or filler${mode === 'shorten' ? '' : ', and keep roughly the same length'}. Respond with ONLY the rewritten text - no quotes, no preamble, no explanation.

Text: ${text}`;
}

async function callGemini(apiKey, text, mode) {
  const url = `https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_MODEL}:generateContent?key=${apiKey}`;
  const body = {
    contents: [{ parts: [{ text: buildPrompt(text, mode) }] }],
    generationConfig: { temperature: 0.7, maxOutputTokens: 512 },
  };
  const resp = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!resp.ok) {
    const errText = await resp.text().catch(() => '');
    throw new Error(`Gemini API error ${resp.status}: ${errText.slice(0, 300)}`);
  }
  const data = await resp.json();
  const raw = data?.candidates?.[0]?.content?.parts?.[0]?.text;
  if (!raw) throw new Error('Gemini returned no usable content');
  let out = raw.trim();
  if (/^".*"$/.test(out)) out = out.slice(1, -1).trim();
  return out;
}

export default {
  async fetch(request, env) {
    const origin = allowedOrigin(request);

    if (request.method === 'OPTIONS') {
      if (!origin) return new Response(null, { status: 403 });
      return new Response(null, { status: 204, headers: corsHeaders(origin) });
    }
    if (request.method !== 'POST') {
      return jsonResponse({ error: 'Only POST is supported.' }, 405, origin);
    }
    if (!origin) {
      // No CORS headers on this one on purpose: an unrecognised caller gets
      // a plain refusal rather than permission to read the body.
      return new Response(
        JSON.stringify({ error: 'This endpoint only serves the DevOps Toolbox site.' }),
        { status: 403, headers: { 'Content-Type': 'application/json' } }
      );
    }
    if (await overRateLimit(request)) {
      return jsonResponse(
        { error: 'Too many rewrites in a short time. Wait a minute and try again.' },
        429,
        origin
      );
    }
    if (!env.GEMINI_API_KEY) {
      return jsonResponse({ error: 'Server misconfigured: missing API key.' }, 500, origin);
    }

    let payload;
    try {
      payload = await request.json();
    } catch (e) {
      return jsonResponse({ error: 'Request body must be JSON.' }, 400, origin);
    }

    const text = typeof payload.text === 'string' ? payload.text.trim() : '';
    if (!text) return jsonResponse({ error: 'No text provided.' }, 400, origin);
    if (text.length > MAX_INPUT_CHARS) {
      return jsonResponse({ error: `Text too long — max ${MAX_INPUT_CHARS} characters.` }, 400, origin);
    }
    const mode = typeof payload.mode === 'string' && MODE_INSTRUCTIONS[payload.mode] ? payload.mode : 'standard';

    try {
      const rewritten = await callGemini(env.GEMINI_API_KEY, text, mode);
      return jsonResponse({ rewritten }, 200, origin);
    } catch (err) {
      return jsonResponse({ error: 'Could not generate a rewrite. Please try again.' }, 502, origin);
    }
  },
};
