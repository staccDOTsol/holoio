// Shared API, link, SSE and parsing helpers for the Holo Bot native UI.
// This module has no DOM dependencies so node:test can import it directly.

export const ENDPOINTS = Object.freeze({
  aichat: 'https://aichat.fyi',
  aichatBuildPage: 'https://aichat.fyi/build',
  models: 'https://aichat.fyi/v1/models',
  chatCompletions: 'https://aichat.fyi/v1/chat/completions',
  buildRun: 'https://aichat.fyi/api/build/run',
  buildCairn: 'https://aichat.fyi/api/build/cairn',
  rpc: 'https://rpc.holosol.xyz',
  rpcHealth: 'https://rpc.holosol.xyz/health',
  pricing: 'https://rpc.holosol.xyz/holoio/v1/pricing',
  computeGood: 'https://rpc.holosol.xyz/holoio/v1/compute/good',
  computeRent: 'https://rpc.holosol.xyz/holoio/v1/compute/rent',
  cairns: 'https://rpc.holosol.xyz/holoio/v1/cairns',
});

export const BUILD_DURATIONS = Object.freeze(['run', 'hour', 'day', 'week', 'month']);
export const COMPUTE_DURATIONS = Object.freeze(['hour', 'day', 'week', 'month']);
export const CAPABILITY_CHIPS = Object.freeze(['build', 'sandbox', 'gpu', 'container', 'preview']);
export const DURATION_MULTIPLIERS = Object.freeze({ run: 3, hour: 3, day: 72, week: 504, month: 2160 });

export function headerGet(headers, name) {
  if (!headers) return null;
  if (typeof headers.get === 'function') {
    const v = headers.get(name);
    return v == null ? null : String(v);
  }
  const lower = String(name).toLowerCase();
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === lower) {
      const v = headers[key];
      return v == null ? null : String(v);
    }
  }
  return null;
}

function numberOrNull(value) {
  if (value == null || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function b64uEncode(text) {
  const str = String(text ?? '');
  const bytes = new TextEncoder().encode(str);
  if (typeof Buffer !== 'undefined') return Buffer.from(bytes).toString('base64url');
  let bin = '';
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function b64uDecode(text) {
  const s = String(text ?? '').replace(/-/g, '+').replace(/_/g, '/');
  const pad = s + '='.repeat((4 - (s.length % 4)) % 4);
  if (typeof Buffer !== 'undefined') return Buffer.from(pad, 'base64').toString('utf8');
  const bin = atob(pad);
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

export function buildChatHeaders(key, { stream = true } = {}) {
  const headers = {
    'content-type': 'application/json',
    accept: stream ? 'text/event-stream, application/json' : 'application/json',
  };
  const k = String(key ?? '').trim();
  if (k) headers['X-Holosol-Session'] = k;
  return headers;
}

export function buildBuildHeaders(key) {
  const headers = { 'content-type': 'application/json' };
  const k = String(key ?? '').trim();
  if (k) headers['X-Holosol-Session'] = k;
  return headers;
}

export function buildChatBody({ model, messages, stream = true }) {
  return {
    model: String(model || ''),
    messages: Array.isArray(messages) ? messages : [],
    stream: stream !== false,
  };
}

export function parseReceiptHeaders(headers) {
  const out = {};
  const pairs = [
    ['receipt', 'X-Holo-Receipt'],
    ['creditsCharged', 'X-Holosol-Credits-Charged'],
    ['creditsRemaining', 'X-Holosol-Credits-Remaining'],
    ['priceMode', 'X-Holoio-Price-Mode'],
    ['priceMicroUsd', 'X-Holosol-Price-Micro-Usd'],
    ['modelSha', 'X-Holoio-Model-Sha'],
    ['inputSha', 'X-Holoio-Input-Sha'],
    ['outputSha', 'X-Holoio-Output-Sha'],
    ['buildIsolated', 'X-Holoio-Build-Isolated'],
    ['buildId', 'X-Holoio-Build-Id'],
    ['requestId', 'X-Request-Id'],
  ];
  for (const [key, header] of pairs) {
    const raw = headerGet(headers, header);
    if (raw == null || raw === '') continue;
    out[key] = raw;
  }
  if (out.creditsCharged != null) {
    const n = numberOrNull(out.creditsCharged);
    if (n != null) out.creditsChargedNumber = n;
  }
  if (out.creditsRemaining != null) {
    const n = numberOrNull(out.creditsRemaining);
    if (n != null) out.creditsRemainingNumber = n;
  }
  if (out.priceMicroUsd != null) {
    const n = numberOrNull(out.priceMicroUsd);
    if (n != null) out.priceMicroUsdNumber = n;
  }
  return out;
}

export function parseHoloReceipt(value) {
  if (!value) return null;
  const raw = String(value);
  const parts = raw.split('.');
  if (parts.length < 4 || parts[0] !== 'hr1') {
    return { decoded: false, raw, prefix: parts[1] || null, signaturePresent: parts.length >= 4 };
  }
  try {
    const payload = JSON.parse(b64uDecode(parts[2]));
    return {
      decoded: true,
      raw,
      prefix: parts[1] || null,
      payload,
      slot: payload.slot ?? null,
      kind: payload.kind ?? null,
      verification: payload.verification ?? null,
      payment: payload.payment ?? null,
      model_sha: payload.model_sha ?? null,
      f: payload.f ?? null,
      f_version: payload.f_version ?? null,
      v: payload.v ?? null,
      signaturePresent: Boolean(parts[3]),
    };
  } catch {
    return { decoded: false, raw, prefix: parts[1] || null, signaturePresent: Boolean(parts[3]) };
  }
}

export function parseSseBlock(block) {
  const dataLines = [];
  for (const line of String(block || '').split('\n')) {
    if (!line || line.startsWith(':')) continue;
    const idx = line.indexOf(':');
    const field = idx === -1 ? line : line.slice(0, idx);
    let value = idx === -1 ? '' : line.slice(idx + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'data') dataLines.push(value);
  }
  return dataLines.length ? dataLines.join('\n') : null;
}

export function createSseDecoder() {
  let buffer = '';
  return {
    push(chunk) {
      buffer += String(chunk ?? '');
      buffer = buffer.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
      const events = [];
      let idx;
      while ((idx = buffer.indexOf('\n\n')) !== -1) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        const data = parseSseBlock(block);
        if (data !== null) events.push(data);
      }
      return events;
    },
    flush() {
      const data = buffer.trim() ? parseSseBlock(buffer) : null;
      buffer = '';
      return data !== null ? [data] : [];
    },
  };
}

export function extractChatDeltaFromData(dataStr) {
  if (dataStr === '[DONE]') return { done: true, delta: '' };
  let json;
  try { json = JSON.parse(dataStr); }
  catch { return { done: false, delta: '', invalid: true }; }
  const choice = json && Array.isArray(json.choices) ? json.choices[0] : null;
  let delta = '';
  if (choice) {
    if (choice.delta && typeof choice.delta.content === 'string') delta = choice.delta.content;
    else if (choice.message && typeof choice.message.content === 'string') delta = choice.message.content;
    else if (typeof choice.text === 'string') delta = choice.text;
  }
  if (!delta && json && typeof json.content === 'string') delta = json.content;
  return {
    done: false,
    delta,
    finishReason: choice ? (choice.finish_reason ?? null) : null,
    usage: json ? (json.usage ?? null) : null,
    raw: json,
  };
}

export async function consumeChatResponse(response, { onDelta } = {}) {
  const receipts = parseReceiptHeaders(response.headers);
  const contentType = String(headerGet(response.headers, 'content-type') || '').toLowerCase();
  if (contentType.includes('text/event-stream')) {
    let text = '';
    let usage = null;
    let done = false;
    const decoder = createSseDecoder();
    const handle = (data) => {
      if (data === '[DONE]') { done = true; return true; }
      const parsed = extractChatDeltaFromData(data);
      if (parsed.usage) usage = parsed.usage;
      if (parsed.delta) {
        text += parsed.delta;
        if (onDelta) onDelta(parsed.delta, parsed);
      }
      return false;
    };
    if (response.body && typeof response.body.getReader === 'function') {
      const reader = response.body.getReader();
      const td = new TextDecoder();
      while (!done) {
        const { value, done: readDone } = await reader.read();
        if (value) {
          const chunk = td.decode(value, { stream: true });
          for (const data of decoder.push(chunk)) {
            if (handle(data)) break;
          }
        }
        if (readDone) {
          const tail = td.decode();
          if (tail) {
            for (const data of decoder.push(tail)) {
              if (handle(data)) break;
            }
          }
          for (const data of decoder.flush()) {
            if (handle(data)) break;
          }
          break;
        }
      }
    } else if (typeof response.text === 'function') {
      const bodyText = await response.text();
      for (const data of decoder.push(bodyText)) {
        if (handle(data)) break;
      }
      if (!done) {
        for (const data of decoder.flush()) {
          if (handle(data)) break;
        }
      }
    }
    return { ok: true, text, streamed: true, headers: receipts, receipts, usage, raw: null };
  }

  const json = await response.json();
  const choice = json && Array.isArray(json.choices) ? json.choices[0] : null;
  let text = '';
  if (choice && choice.message && typeof choice.message.content === 'string') text = choice.message.content;
  else if (choice && typeof choice.text === 'string') text = choice.text;
  else if (json && typeof json.content === 'string') text = json.content;
  if (text && onDelta) onDelta(text, { raw: json });
  return {
    ok: true,
    text,
    streamed: false,
    headers: receipts,
    receipts,
    usage: json ? (json.usage ?? null) : null,
    raw: json,
  };
}

function safeParseJson(text) {
  if (!text) return null;
  try { return JSON.parse(text); }
  catch { return null; }
}

function errorFromResponse(status, detailText, json, headers) {
  const err = json && typeof json === 'object' ? json.error : null;
  const message = (json && typeof json === 'object' && (json.message || (err && err.message))) ||
    (typeof err === 'string' ? err : null) ||
    (detailText && !json ? detailText.slice(0, 400) : null) ||
    `HTTP ${status}`;
  const errorCode = (err && typeof err === 'object' && err.code) ||
    (typeof err === 'string' ? err : null) ||
    (json && json.error_code) ||
    null;
  return {
    ok: false,
    status,
    error: String(message),
    errorCode: errorCode == null ? null : String(errorCode),
    json,
    headers: parseReceiptHeaders(headers),
    raw: json,
  };
}

export async function requestChatCompletion({
  fetchImpl = fetch,
  endpoint = ENDPOINTS.chatCompletions,
  key = '',
  model = '',
  messages = [],
  stream = true,
  signal,
  onDelta,
} = {}) {
  const doFetch = (useStream) => fetchImpl(endpoint, {
    method: 'POST',
    headers: buildChatHeaders(key, { stream: useStream }),
    body: JSON.stringify(buildChatBody({ model, messages, stream: useStream })),
    signal,
  });

  let response = await doFetch(stream);
  if (!response.ok) {
    let detailText = '';
    try { detailText = await response.text(); } catch { /* ignore */ }
    const json = safeParseJson(detailText);
    if (stream && [400, 415, 422, 501].includes(response.status) && /stream/i.test(detailText)) {
      response = await doFetch(false);
      if (response.ok) {
        const result = await consumeChatResponse(response, { onDelta });
        return result;
      }
      let retryText = '';
      try { retryText = await response.text(); } catch { /* ignore */ }
      return errorFromResponse(response.status, retryText, safeParseJson(retryText), response.headers);
    }
    return errorFromResponse(response.status, detailText, json, response.headers);
  }
  return consumeChatResponse(response, { onDelta });
}

export function parseBuildRunResponse({ status, headers, json, text } = {}) {
  const hdr = parseReceiptHeaders(headers);
  const body = json && typeof json === 'object' ? json : {};
  const bodyError = body.error;
  const message = body.message ||
    (bodyError && typeof bodyError === 'object' ? bodyError.message : null) ||
    (typeof bodyError === 'string' ? bodyError : null) ||
    (text && !json ? String(text).slice(0, 400) : null) ||
    null;
  const errorCode = (bodyError && typeof bodyError === 'object' ? bodyError.code : null) ||
    (typeof bodyError === 'string' ? bodyError : null) ||
    body.error_code ||
    null;
  const ok = status >= 200 && status < 300 && body.ok !== false;
  const chargedCredits = numberOrNull(body.charged_credits) ?? numberOrNull(hdr.creditsCharged);
  const baseCurveCredits = numberOrNull(body.charge && body.charge.base_curve_credits) ??
    numberOrNull(body.base_curve_credits);
  const durationMultiplier = numberOrNull(body.charge && body.charge.duration_multiplier) ??
    numberOrNull(body.duration_multiplier);
  const computeOffer = body.compute_offer || (body.good_compute && body.good_compute.selected) || null;
  const isolated = hdr.buildIsolated === '1' ||
    body.isolated === true ||
    Boolean(body.isolation && body.isolation.isolated === true) ||
    Boolean(body.container_equivalent);
  return {
    ok,
    status,
    error: ok ? null : (message || errorCode || `HTTP ${status}`),
    errorCode: errorCode == null ? null : String(errorCode),
    message,
    buildId: body.build_id || hdr.buildId || null,
    title: body.title ?? null,
    html: typeof body.html === 'string' ? body.html : null,
    chargedCredits,
    baseCurveCredits,
    durationMultiplier,
    priceMode: hdr.priceMode || body.price_mode || (body.charge && body.charge.price_mode) || null,
    isolated,
    isolatedHeader: hdr.buildIsolated || null,
    computeOffer,
    isolationLabel: (body.isolation && body.isolation.label) || body.container_equivalent || null,
    headers: hdr,
    raw: body,
  };
}

export function parsePricing(data, modelId) {
  if (!data || typeof data !== 'object') return null;
  const models = data.models && typeof data.models === 'object' ? data.models : {};
  let quote = null;
  if (modelId && models[modelId] && typeof models[modelId] === 'object') {
    const q = models[modelId];
    quote = {
      model: q.model || modelId,
      credits_equiv: q.credits_equiv ?? null,
      effective_price_micro_usd: q.effective_price_micro_usd ?? null,
      paid_events: q.paid_events ?? null,
      surges_bps: q.surges_bps ?? null,
      profile: q.profile ?? null,
    };
  }
  return {
    mode: data.mode ?? null,
    service: data.service ?? null,
    micro_usd_per_credit: data.micro_usd_per_credit ?? null,
    credit_rule: data.credit_rule ?? null,
    generated_unix: data.generated_unix ?? null,
    base_micro_usd: data.base_micro_usd ?? null,
    ceiling_micro_usd: data.ceiling_micro_usd ?? null,
    floor_micro_usd: data.floor_micro_usd ?? null,
    fallback_credits_equiv: data.fallback_credits_equiv ?? null,
    fallback_effective_price_micro_usd: data.fallback_effective_price_micro_usd ?? null,
    paid_obligation_events: data.paid_obligation_events ?? null,
    models_count: Object.keys(models).length,
    models,
    quote,
  };
}

export function normalizeComputeInput(input = {}) {
  const raw = input && typeof input === 'object' ? input : {};
  const duration = COMPUTE_DURATIONS.includes(raw.duration) ? raw.duration : 'day';
  const capSource = Array.isArray(raw.capability)
    ? raw.capability
    : Array.isArray(raw.capabilities)
      ? raw.capabilities
      : typeof raw.capability === 'string'
        ? raw.capability.split(',')
        : [];
  const capability = [...new Set(capSource.map((x) => String(x).trim()).filter(Boolean))];
  const resSource = Array.isArray(raw.resource)
    ? raw.resource
    : Array.isArray(raw.resources)
      ? raw.resources
      : typeof raw.resource === 'string'
        ? raw.resource.split(',')
        : [];
  const resource = [...new Set(resSource.map((x) => String(x).trim()).filter(Boolean))];
  const out = { duration, capability, resource };
  for (const key of ['min_vram_gb', 'min_ram_gb', 'min_cpu_cores', 'min_storage_gb', 'gpu_count', 'max_usd']) {
    const value = raw[key];
    if (value === '' || value == null) continue;
    const n = Number(value);
    if (Number.isFinite(n)) out[key] = n;
  }
  for (const key of ['region', 'provider', 'gpu_model', 'runtime']) {
    if (raw[key] != null && String(raw[key]).trim()) out[key] = String(raw[key]).trim();
  }
  for (const key of ['container', 'isolated', 'sandbox', 'verified', 'gpu']) {
    if (typeof raw[key] === 'boolean') out[key] = raw[key];
  }
  return out;
}

export function buildComputeGoodQuery(input = {}) {
  const n = normalizeComputeInput(input);
  const q = new URLSearchParams();
  q.set('duration', n.duration);
  if (n.capability.length) q.set('capability', n.capability.join(','));
  if (n.resource.length) q.set('resource', n.resource.join(','));
  for (const key of ['min_vram_gb', 'min_ram_gb', 'min_cpu_cores', 'min_storage_gb', 'gpu_count', 'max_usd', 'region', 'provider', 'gpu_model', 'runtime']) {
    if (n[key] !== undefined) q.set(key, String(n[key]));
  }
  for (const key of ['container', 'isolated', 'sandbox', 'verified', 'gpu']) {
    if (typeof n[key] === 'boolean') q.set(key, n[key] ? 'true' : 'false');
  }
  return q.toString();
}

export function buildComputeGoodUrl(input = {}) {
  const query = buildComputeGoodQuery(input);
  return query ? `${ENDPOINTS.computeGood}?${query}` : ENDPOINTS.computeGood;
}

export function buildComputeRentBody(input = {}, offer = null) {
  const n = normalizeComputeInput(input);
  const body = {
    duration: n.duration,
    capability: n.capability,
    resource: n.resource,
  };
  for (const key of ['min_vram_gb', 'min_ram_gb', 'min_cpu_cores', 'min_storage_gb', 'gpu_count', 'max_usd', 'region', 'provider', 'gpu_model', 'runtime']) {
    if (n[key] !== undefined) body[key] = n[key];
  }
  for (const key of ['container', 'isolated', 'sandbox', 'verified', 'gpu']) {
    if (typeof n[key] === 'boolean') body[key] = n[key];
  }
  if (offer && offer.provider) body.provider = offer.provider;
  return body;
}

export function parseComputeGoodResponse(data) {
  const src = data && typeof data === 'object' ? data : {};
  const offers = Array.isArray(src.offers) ? src.offers : [];
  const rejectedOffers = Array.isArray(src.rejected_offers) ? src.rejected_offers : [];
  return {
    duration: src.duration ?? null,
    offerCount: typeof src.offer_count === 'number' ? src.offer_count : offers.length,
    offers,
    selected: src.selected ?? null,
    rejectedOffers,
    requirements: src.requirements ?? null,
    capabilitiesKnown: Array.isArray(src.capabilities_known) ? src.capabilities_known : [],
    resourcesKnown: src.resources_known ?? null,
    checkedUnix: src.checked_unix ?? null,
    cacheAgeMs: src.cache_age_ms ?? null,
    rediscovery: src.rediscovery ?? null,
    question: src.question ?? null,
    rubric: Array.isArray(src.rubric) ? src.rubric : [],
    raw: src,
  };
}

export function parseComputeRentResponse({ status, json, text } = {}) {
  const body = json && typeof json === 'object' ? json : {};
  let kind = 'error';
  if (status === 402) kind = 'quote';
  else if (status === 503) kind = 'no_match';
  else if (status >= 200 && status < 300 && body.ok !== false) kind = 'accepted';
  const accepts = Array.isArray(body.accepts) ? body.accepts : [];
  return {
    kind,
    ok: kind === 'accepted',
    status,
    error: body.error ?? null,
    message: body.message ?? (typeof body.note === 'string' ? body.note : null) ?? null,
    accepts,
    quote: body.quote ?? null,
    prepaidAlternative: body.prepaid_alternative ?? null,
    rejectedOffers: Array.isArray(body.rejected_offers) ? body.rejected_offers : [],
    requirements: body.requirements ?? null,
    capabilitiesKnown: Array.isArray(body.capabilities_known) ? body.capabilities_known : [],
    whatIsGoodCompute: Array.isArray(body.what_is_good_compute) ? body.what_is_good_compute : [],
    note: body.note ?? null,
    raw: body,
    text: !json && text ? String(text).slice(0, 400) : null,
  };
}

export function buildSharePayload({ id, title, html, e2e } = {}) {
  return {
    v: 1,
    id: String(id || ''),
    title: String(title || ''),
    html: typeof html === 'string' ? html : '',
    e2e: e2e && typeof e2e === 'object' ? e2e : null,
  };
}

export function buildShareUrl(payload, { visibility = 'private', deploy = false, cairn = null, base = ENDPOINTS.aichatBuildPage } = {}) {
  const vis = visibility === 'public' ? 'public' : 'private';
  const encoded = b64uEncode(JSON.stringify(payload));
  const baseUrl = String(base || ENDPOINTS.aichatBuildPage).replace(/#.*$/, '').replace(/\/+$/, '');
  let url = `${baseUrl}#b=${encoded}&v=${vis}`;
  if (deploy) url += '&deploy=1';
  if (vis === 'public' && cairn) url += `&cairn=${encodeURIComponent(String(cairn))}`;
  return url;
}

export function parseShareFragment(input) {
  const rawInput = String(input || '').trim();
  if (!rawInput) return { ok: false, error: 'empty_share_link' };
  let fragment = rawInput;
  const hashIdx = fragment.indexOf('#');
  if (hashIdx !== -1) fragment = fragment.slice(hashIdx + 1);
  else if (fragment.startsWith('?')) fragment = fragment.slice(1);
  const params = new URLSearchParams(fragment);
  let b = params.get('b');
  if (!b) {
    const m = fragment.match(/(?:^|&)b=([^&]+)/);
    if (m) b = m[1];
  }
  if (!b) return { ok: false, error: 'no_share_fragment' };
  let decoded;
  try {
    decoded = b64uDecode(decodeURIComponent(b));
  } catch {
    return { ok: false, error: 'invalid_base64' };
  }
  let payload;
  try {
    payload = JSON.parse(decoded);
  } catch {
    return { ok: false, error: 'invalid_json' };
  }
  if (!payload || typeof payload !== 'object' || typeof payload.html !== 'string') {
    return { ok: false, error: 'invalid_payload' };
  }
  const v = params.get('v');
  const visibility = v === 'public' ? 'public' : 'private';
  const deploy = params.get('deploy') === '1';
  const cairn = params.get('cairn') || null;
  return {
    ok: true,
    payload: buildSharePayload(payload),
    visibility,
    deploy,
    cairn,
    hash: `#${fragment}`,
  };
}

export function summarizeE2EMessage(data) {
  if (data && data.error) {
    return {
      ok: false,
      checks: { title: false, body: false, interactive: 0 },
      passed: 0,
      total: 3,
      error: String(data.error),
      title: '',
      text_len: 0,
    };
  }
  const c = data && data.checks && typeof data.checks === 'object' ? data.checks : {};
  const interactive = numberOrNull(c.interactive) ?? 0;
  const checks = {
    title: Boolean(c.title),
    body: Boolean(c.body),
    interactive,
  };
  const keys = ['title', 'body', 'interactive'];
  const passed = keys.filter((k) => Boolean(checks[k])).length;
  return {
    ok: Boolean(c.title && c.body),
    checks,
    passed,
    total: 3,
    error: null,
    title: data && data.title ? String(data.title) : '',
    text_len: numberOrNull(data && data.text_len) ?? 0,
  };
}

export function withE2EHarness(html) {
  const source = typeof html === 'string' ? html : '';
  const harness = '<script>(function(){function send(o){try{parent.postMessage(Object.assign({type:"holoio-build-e2e"},o),"*")}catch(e){}}' +
    'window.addEventListener("error",function(e){send({error:String(e.message||e)})});' +
    'window.addEventListener("unhandledrejection",function(e){send({error:String(e.reason&&e.reason.message||e.reason||"unhandledrejection")})});' +
    'window.addEventListener("load",function(){setTimeout(function(){try{' +
    'var c={title:!!(document.title&&document.title.trim()),body:!!(document.body&&document.body.innerText.trim().length>0),interactive:document.querySelectorAll("button,a,input,textarea,select").length};' +
    'send({checks:c,title:document.title,text_len:document.body?document.body.innerText.length:0})' +
    '}catch(e){send({error:String(e.message||e)})}},220)});})();<\/script>';
  if (/<head[^>]*>/i.test(source)) {
    return source.replace(/<head[^>]*>/i, (m) => m + harness);
  }
  if (/<html[^>]*>/i.test(source)) {
    return source.replace(/<html[^>]*>/i, (m) => `${m}<head>${harness}</head>`);
  }
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>HoloIO Build</title>${harness}</head><body>${source}</body></html>`;
}

export async function attachCairn({
  fetchImpl = fetch,
  build = {},
  e2e = null,
  action = 'share',
  useCairn = true,
  endpoint = ENDPOINTS.buildCairn,
} = {}) {
  const visibility = build.visibility === 'public' ? 'public' : 'private';
  if (visibility === 'private') {
    return {
      ok: true,
      cairn_used: false,
      reason: 'private_not_published_optional_cairn',
      requested: false,
    };
  }
  if (!useCairn) {
    return {
      ok: true,
      cairn_used: false,
      reason: 'cairn_optional_off',
      requested: false,
    };
  }
  const e = e2e && typeof e2e === 'object' ? e2e : { ok: false, checks: {}, passed: 0, total: 0 };
  const payload = {
    build_id: build.id || '',
    title: build.title || '',
    html: typeof build.html === 'string' ? build.html : '',
    visibility,
    action: action === 'deploy' ? 'deploy' : 'share',
    e2e: {
      ok: Boolean(e.ok),
      checks: e.checks || {},
      passed: e.passed ?? 0,
      total: e.total ?? 0,
    },
    use_cairn: true,
  };
  try {
    const res = await fetchImpl(endpoint, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    });
    let text = '';
    try { text = await res.text(); } catch { /* ignore */ }
    const json = safeParseJson(text);
    if (!res.ok) {
      return {
        ok: true,
        cairn_used: false,
        reason: 'cairn_request_failed',
        cairn_error: (json && (json.error || json.message)) || `HTTP ${res.status}`,
        status: res.status,
        requested: true,
        raw: json,
      };
    }
    if (json && json.ok && json.cairn_used && json.cairn_hash) {
      return {
        ok: true,
        cairn_used: true,
        cairn_hash: json.cairn_hash,
        status: res.status,
        requested: true,
        raw: json,
      };
    }
    if (json && json.cairn_used === false) {
      return {
        ok: true,
        cairn_used: false,
        reason: json.reason || 'cairn_optional_skipped',
        cairn_error: json.cairn_error || null,
        status: res.status,
        requested: true,
        raw: json,
      };
    }
    return {
      ok: true,
      cairn_used: false,
      reason: 'cairn_not_published',
      status: res.status,
      requested: true,
      raw: json,
    };
  } catch (err) {
    return {
      ok: true,
      cairn_used: false,
      reason: 'cairn_network_error',
      cairn_error: String((err && err.message) || err),
      requested: true,
    };
  }
}

function timeoutSignal(ms) {
  if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function') {
    try { return AbortSignal.timeout(ms); } catch { return undefined; }
  }
  return undefined;
}

export async function checkBuildPage({ fetchImpl = fetch, timeoutMs = 15000 } = {}) {
  try {
    const res = await fetchImpl(ENDPOINTS.aichatBuildPage, { signal: timeoutSignal(timeoutMs) });
    const text = await res.text();
    const hasButton = text.includes('buildDropdownBtn');
    return {
      id: 'build_page',
      label: 'aichat /build page',
      ok: Boolean(res.ok && hasButton),
      status: res.status,
      detail: `HTTP ${res.status}${hasButton ? ', buildDropdownBtn found' : ', buildDropdownBtn missing'}`,
    };
  } catch (err) {
    return {
      id: 'build_page',
      label: 'aichat /build page',
      ok: false,
      status: null,
      detail: String((err && err.message) || err),
    };
  }
}

export async function checkRpcHealth({ fetchImpl = fetch, timeoutMs = 15000 } = {}) {
  try {
    const res = await fetchImpl(ENDPOINTS.rpcHealth, { signal: timeoutSignal(timeoutMs) });
    let json = null;
    try { json = await res.json(); } catch { /* ignore */ }
    return {
      id: 'rpc_health',
      label: 'rpc /health',
      ok: Boolean(res.ok && json && typeof json === 'object'),
      status: res.status,
      detail: `HTTP ${res.status}${json ? ', json ok' : ', non-json body'}`,
    };
  } catch (err) {
    return {
      id: 'rpc_health',
      label: 'rpc /health',
      ok: false,
      status: null,
      detail: String((err && err.message) || err),
    };
  }
}

export async function checkPricing({ fetchImpl = fetch, timeoutMs = 15000 } = {}) {
  try {
    const res = await fetchImpl(ENDPOINTS.pricing, { signal: timeoutSignal(timeoutMs) });
    let json = null;
    try { json = await res.json(); } catch { /* ignore */ }
    const mode = json && json.mode ? String(json.mode) : null;
    return {
      id: 'pricing',
      label: 'holoio pricing',
      ok: Boolean(res.ok && mode),
      status: res.status,
      detail: `HTTP ${res.status}${mode ? `, mode ${mode}` : ', mode missing'}`,
    };
  } catch (err) {
    return {
      id: 'pricing',
      label: 'holoio pricing',
      ok: false,
      status: null,
      detail: String((err && err.message) || err),
    };
  }
}

export async function checkComputeGood({ fetchImpl = fetch, timeoutMs = 15000 } = {}) {
  try {
    const url = buildComputeGoodUrl({ duration: 'day' });
    const res = await fetchImpl(url, { signal: timeoutSignal(timeoutMs) });
    let json = null;
    try { json = await res.json(); } catch { /* ignore */ }
    const offers = json && Array.isArray(json.offers) ? json.offers : null;
    return {
      id: 'compute_good',
      label: 'compute good (day)',
      ok: Boolean(res.ok && offers),
      status: res.status,
      detail: `HTTP ${res.status}${offers ? `, ${offers.length} offers` : ', offers missing'}`,
    };
  } catch (err) {
    return {
      id: 'compute_good',
      label: 'compute good (day)',
      ok: false,
      status: null,
      detail: String((err && err.message) || err),
    };
  }
}

export async function runHealthChecks({ fetchImpl = fetch, timeoutMs = 15000 } = {}) {
  const checks = await Promise.all([
    checkBuildPage({ fetchImpl, timeoutMs }),
    checkRpcHealth({ fetchImpl, timeoutMs }),
    checkPricing({ fetchImpl, timeoutMs }),
    checkComputeGood({ fetchImpl, timeoutMs }),
  ]);
  return {
    ok: checks.every((c) => c.ok),
    checks,
    checkedAt: new Date().toISOString(),
  };
}
