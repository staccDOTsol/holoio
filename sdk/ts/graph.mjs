// Live HoloWire graph helpers: dynamic registry models, graph-discovered chat, Arrow route, realtime charges.

/** Fetch live graph manifest/models from the availability-driven registry. */
export async function fetchGraphModels(registryUrl = 'https://rpc.holosol.xyz', { fetchImpl = fetch } = {}) {
  const res = await fetchImpl(`${registryUrl.replace(/\/$/, '')}/v1/models`, { headers: { accept: 'application/json' } });
  if (!res.ok) throw new Error(`graph models failed: HTTP ${res.status}`);
  return res.json();
}

/** True for any live graph-discovered conversational model (registry driven, no hardcoded names). */
export function isGraphChatModel(model) {
  if (!model || typeof model !== 'object') return false;
  return model.domain === 'chat' || model.chat === true || /\/v1\/chat\/completions\/?$/.test(String(model.endpoint || '')) || model.helper === true;
}

/** Pick the preferred graph-discovered chat model from a /v1/models payload. */
export function selectChatModel(payload, preferredId = null) {
  const data = Array.isArray(payload?.data) ? payload.data : [];
  const chats = data.filter(isGraphChatModel);
  if (!chats.length) return null;
  if (preferredId) {
    const hit = chats.find((m) => m.id === preferredId || m.holoio_id === preferredId);
    if (hit) return hit;
  }
  return chats.find((m) => /qwen4/i.test(`${m.id || ''} ${m.model || ''}`)) || chats[0];
}

/** Call an OpenAI-compatible chat completion (aichat.fyi or a graph endpoint). */
export async function chatGraph({ prompt, model = 'holowire-qwen4-35b-a3b', key = null, endpoint = 'https://aichat.fyi/v1/chat/completions', maxTokens = null, fetchImpl = fetch } = {}) {
  if (!prompt) throw new Error('prompt required');
  const headers = { 'content-type': 'application/json', accept: 'application/json' };
  if (key) headers['x-holosol-session'] = key;
  const body = { model, messages: [{ role: 'user', content: prompt }], stream: false };
  if (maxTokens) body.max_tokens = maxTokens;
  const res = await fetchImpl(endpoint, { method: 'POST', headers, body: JSON.stringify(body) });
  const text = await res.text();
  let json = null;
  try { json = text ? JSON.parse(text) : null; } catch { json = { raw: text.slice(0, 400) }; }
  if (!res.ok) {
    const err = new Error(`chat failed: HTTP ${res.status}`);
    err.status = res.status; err.body = json;
    throw err;
  }
  const msg = json?.choices?.[0]?.message || {};
  return { content: msg.content || msg.reasoning_content || '', raw: json, headers: res.headers };
}

/** Arrow route a prompt on a live serve worker (POST /route). Returns chosen category + scores. */
export async function routePrompt(podBaseUrl, prompt, { topK = 3, fetchImpl = fetch } = {}) {
  if (!prompt) throw new Error('prompt required');
  const res = await fetchImpl(`${podBaseUrl.replace(/\/$/, '')}/route`, {
    method: 'POST', headers: { 'content-type': 'application/json', accept: 'application/json' },
    body: JSON.stringify({ prompt, top_k: topK }),
  });
  if (!res.ok) throw new Error(`route failed: HTTP ${res.status}`);
  return res.json();
}

/**
 * Realtime bonding-curve charge: on-use bump + smooth exponential decay, clamped.
 * Mirrors swarm/realtime_pricing.py (server side is authoritative).
 */
export function bondingPriceMicroUsd({ baseMicroUsd, floorMicroUsd = 0, ceilingMicroUsd, bumpMicroUsd = 0, halfLifeSeconds = 60, events = [], now = 0 }) {
  if (!Number.isFinite(baseMicroUsd) || !Number.isFinite(ceilingMicroUsd)) throw new Error('baseMicroUsd and ceilingMicroUsd required');
  if (floorMicroUsd > ceilingMicroUsd) throw new Error('floor > ceiling');
  let bump = 0;
  for (const ev of events) {
    const [ts, units = 1] = ev;
    if (ts > now) throw new Error('event in future');
    bump += bumpMicroUsd * units * Math.pow(0.5, (now - ts) / halfLifeSeconds);
  }
  const raw = baseMicroUsd + bump;
  return Math.max(floorMicroUsd, Math.min(ceilingMicroUsd, Math.round(raw)));
}

/** Value-based choice across price/trust/Arrow-score offers (ties break by id). */
export function chooseBestValue(candidates = []) {
  if (!candidates.length) throw new Error('no candidates');
  let best = null, bestKey = null;
  for (const c of candidates) {
    if (!(c.price_micro_usd > 0)) throw new Error('price_micro_usd must be > 0');
    const value = (Number(c.arrow_score) * Number(c.trust)) / Number(c.price_micro_usd);
    const key = [-value, String(c.id)];
    if (!bestKey || key[0] < bestKey[0] || (key[0] === bestKey[0] && key[1] < bestKey[1])) { best = c; bestKey = key; }
  }
  return { ...best };
}

/** Fetch live scoped bonding-curve pricing quotes from the registry. */
export async function fetchPricing(registryUrl = 'https://rpc.holosol.xyz', { fetchImpl = fetch } = {}) {
  const res = await fetchImpl(`${registryUrl.replace(/\/$/, '')}/holoio/v1/pricing`, { headers: { accept: 'application/json' } });
  if (!res.ok) throw new Error(`pricing failed: HTTP ${res.status}`);
  return res.json();
}


/** Submit a signed+PoW qwg/cairn/1 post to the live cairn API. */
export async function cairnSubmit(post, { api = 'https://rpc.holosol.xyz', bits = 8, fetchImpl = fetch } = {}) {
  const res = await fetchImpl(`${api.replace(/\/$/, '')}/holoio/v1/cairns`, {
    method: 'POST', headers: { 'content-type': 'application/json', accept: 'application/json' },
    body: JSON.stringify({ post, bits }),
  });
  if (!res.ok) throw new Error(`cairn submit failed: HTTP ${res.status}`);
  return res.json();
}

/** Fetch API-derived cairn task state. */
export async function cairnState({ api = 'https://rpc.holosol.xyz', fetchImpl = fetch } = {}) {
  const res = await fetchImpl(`${api.replace(/\/$/, '')}/holoio/v1/cairns/state`, { headers: { accept: 'application/json' } });
  if (!res.ok) throw new Error(`cairn state failed: HTTP ${res.status}`);
  return res.json();
}
