import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ENDPOINTS,
  b64uEncode,
  b64uDecode,
  buildChatHeaders,
  buildBuildHeaders,
  buildChatBody,
  parseReceiptHeaders,
  parseHoloReceipt,
  buildSharePayload,
  buildShareUrl,
  parseShareFragment,
  withE2EHarness,
  summarizeE2EMessage,
  parsePricing,
  normalizeComputeInput,
  buildComputeGoodQuery,
  buildComputeGoodUrl,
  buildComputeRentBody,
  parseComputeGoodResponse,
  parseComputeRentResponse,
  createSseDecoder,
  extractChatDeltaFromData,
  consumeChatResponse,
  requestChatCompletion,
  parseBuildRunResponse,
  attachCairn,
  runHealthChecks,
} from '../app/core.mjs';

function fakeReceipt(payload) {
  return `hr1.test-edge.${b64uEncode(JSON.stringify(payload))}.signaturebytes`;
}

test('endpoint constants target live hosts and exact paths', () => {
  assert.equal(ENDPOINTS.models, 'https://aichat.fyi/v1/models');
  assert.equal(ENDPOINTS.chatCompletions, 'https://aichat.fyi/v1/chat/completions');
  assert.equal(ENDPOINTS.buildRun, 'https://aichat.fyi/api/build/run');
  assert.equal(ENDPOINTS.buildCairn, 'https://aichat.fyi/api/build/cairn');
  assert.equal(ENDPOINTS.pricing, 'https://rpc.holosol.xyz/holoio/v1/pricing');
  assert.equal(ENDPOINTS.computeGood, 'https://rpc.holosol.xyz/holoio/v1/compute/good');
  assert.equal(ENDPOINTS.computeRent, 'https://rpc.holosol.xyz/holoio/v1/compute/rent');
  assert.equal(ENDPOINTS.rpcHealth, 'https://rpc.holosol.xyz/health');
});

test('chat headers add X-Holosol-Session only when key is present', () => {
  const withKey = buildChatHeaders('  secret-key  ', { stream: true });
  assert.equal(withKey['X-Holosol-Session'], 'secret-key');
  assert.equal(withKey['content-type'], 'application/json');
  assert.match(withKey.accept, /text\/event-stream/);
  const noKey = buildChatHeaders('', { stream: false });
  assert.equal('X-Holosol-Session' in noKey, false);
  assert.equal(noKey.accept, 'application/json');
});

test('build headers add X-Holosol-Session only when key is present', () => {
  assert.equal(buildBuildHeaders('k1')['X-Holosol-Session'], 'k1');
  assert.equal('X-Holosol-Session' in buildBuildHeaders(''), false);
});

test('chat body keeps model, messages and stream flag', () => {
  const body = buildChatBody({ model: 'm1', messages: [{ role: 'user', content: 'hi' }], stream: true });
  assert.deepEqual(body, { model: 'm1', messages: [{ role: 'user', content: 'hi' }], stream: true });
  assert.equal(buildChatBody({ model: 'm1', messages: [] }).stream, true);
});

test('b64url encode/decode roundtrips unicode and url unsafe bytes', () => {
  const input = JSON.stringify({ title: 'holo build', html: '<h1>ok</h1>', note: 'clean/plus+equals=' });
  const enc = b64uEncode(input);
  assert.equal(/[+/=]/.test(enc), false);
  assert.equal(b64uDecode(enc), input);
  assert.equal(b64uDecode(b64uEncode('héllo')), 'héllo');
});

test('parseReceiptHeaders reads headers case-insensitively and invents nothing', () => {
  const h = new Headers({
    'X-Holo-Receipt': 'hr1.x.y.z',
    'X-Holosol-Credits-Charged': '3',
    'X-Holosol-Credits-Remaining': '12',
    'X-Holoio-Price-Mode': 'scoped_bonding_curve',
  });
  const p = parseReceiptHeaders(h);
  assert.equal(p.receipt, 'hr1.x.y.z');
  assert.equal(p.creditsCharged, '3');
  assert.equal(p.creditsChargedNumber, 3);
  assert.equal(p.creditsRemainingNumber, 12);
  assert.equal(p.priceMode, 'scoped_bonding_curve');
  const empty = parseReceiptHeaders({});
  assert.deepEqual(empty, {});
  const plain = parseReceiptHeaders({ 'x-holosol-credits-charged': 'not-a-number' });
  assert.equal(plain.creditsCharged, 'not-a-number');
  assert.equal('creditsChargedNumber' in plain, false);
});

test('parseHoloReceipt decodes hr1 payload fields', () => {
  const raw = fakeReceipt({
    slot: 482741797,
    kind: 'inference',
    verification: { status: 'unverified', ref: null },
    payment: null,
    model_sha: 'abc123',
    f: 'holo-f/1',
    v: 'holo/receipt/1',
  });
  const parsed = parseHoloReceipt(raw);
  assert.equal(parsed.decoded, true);
  assert.equal(parsed.slot, 482741797);
  assert.equal(parsed.kind, 'inference');
  assert.equal(parsed.verification.status, 'unverified');
  assert.equal(parsed.model_sha, 'abc123');
  assert.equal(parsed.signaturePresent, true);
  assert.equal(parseHoloReceipt('hr1.bad.payload.sig').decoded, false);
  assert.equal(parseHoloReceipt('not-a-receipt').decoded, false);
  assert.equal(parseHoloReceipt(null), null);
});

test('share link encodes private payload and roundtrips', () => {
  const payload = buildSharePayload({
    id: 'b-123',
    title: 'My Build',
    html: '<!doctype html><html><head><title>x</title></head><body><button>go</button></body></html>',
    e2e: { ok: true, checks: { title: true, body: true, interactive: 1 }, passed: 3, total: 3 },
  });
  const url = buildShareUrl(payload, { visibility: 'private' });
  assert.match(url, /^https:\/\/aichat\.fyi\/build#b=[A-Za-z0-9_-]+&v=private$/);
  const parsed = parseShareFragment(url);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.visibility, 'private');
  assert.equal(parsed.deploy, false);
  assert.equal(parsed.cairn, null);
  assert.equal(parsed.payload.id, 'b-123');
  assert.equal(parsed.payload.html, payload.html);
  assert.equal(parsed.payload.e2e.ok, true);
});

test('share link appends deploy and cairn only for public links', () => {
  const payload = buildSharePayload({ id: 'b-1', title: 'T', html: '<html><body>t</body></html>' });
  const pub = buildShareUrl(payload, { visibility: 'public', deploy: true, cairn: 'abc123' });
  assert.match(pub, /&v=public&deploy=1&cairn=abc123$/);
  const parsed = parseShareFragment(pub);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.visibility, 'public');
  assert.equal(parsed.deploy, true);
  assert.equal(parsed.cairn, 'abc123');
  const priv = buildShareUrl(payload, { visibility: 'private', cairn: 'should-not-appear' });
  assert.equal(priv.includes('cairn='), false);
  assert.equal(parseShareFragment(priv).cairn, null);
});

test('share fragment accepts raw fragment and reports invalid input', () => {
  const payload = buildSharePayload({ id: 'x', title: 'X', html: '<p>x</p>' });
  const url = buildShareUrl(payload, { visibility: 'public' });
  const hash = `#${url.split('#')[1]}`;
  const parsed = parseShareFragment(hash);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.payload.title, 'X');
  assert.equal(parseShareFragment('').ok, false);
  assert.equal(parseShareFragment('https://aichat.fyi/build').error, 'no_share_fragment');
  assert.equal(parseShareFragment('#b=%%%&v=public').ok, false);
  const badJson = b64uEncode('not json');
  assert.equal(parseShareFragment(`#b=${badJson}&v=public`).error, 'invalid_json');
  const noHtml = b64uEncode(JSON.stringify({ title: 't' }));
  assert.equal(parseShareFragment(`#b=${noHtml}&v=public`).error, 'invalid_payload');
});

test('withE2EHarness injects the postMessage harness and preserves the build', () => {
  const doc = '<!doctype html><html><head><title>X</title></head><body><h1>Hi</h1><button>b</button></body></html>';
  const out = withE2EHarness(doc);
  assert.match(out, /holoio-build-e2e/);
  assert.match(out, /postMessage/);
  assert.match(out, /querySelectorAll/);
  assert.match(out, /<h1>Hi<\/h1>/);
  assert.ok(out.indexOf('holoio-build-e2e') < out.indexOf('</head>'));
  const fragment = withE2EHarness('<div>snippet</div>');
  assert.match(fragment, /^<!doctype html>/);
  assert.match(fragment, /holoio-build-e2e/);
  assert.match(fragment, /<div>snippet<\/div>/);
  const htmlOnly = withE2EHarness('<html><body>only html</body></html>');
  assert.match(htmlOnly, /<head><script>/);
  assert.match(htmlOnly, /only html/);
});

test('summarizeE2EMessage computes pass, fail, interactive count and error', () => {
  const pass = summarizeE2EMessage({
    type: 'holoio-build-e2e',
    checks: { title: true, body: true, interactive: 2 },
    title: 'T',
    text_len: 42,
  });
  assert.equal(pass.ok, true);
  assert.equal(pass.passed, 3);
  assert.equal(pass.total, 3);
  assert.equal(pass.checks.interactive, 2);
  const noBody = summarizeE2EMessage({ checks: { title: true, body: false, interactive: 1 } });
  assert.equal(noBody.ok, false);
  assert.equal(noBody.passed, 2);
  const noInteractive = summarizeE2EMessage({ checks: { title: true, body: true, interactive: 0 } });
  assert.equal(noInteractive.ok, true);
  assert.equal(noInteractive.passed, 2);
  const err = summarizeE2EMessage({ error: 'boom' });
  assert.equal(err.ok, false);
  assert.equal(err.error, 'boom');
  assert.equal(err.passed, 0);
});

test('parsePricing reads mode, quote and fallback fields', () => {
  const data = {
    mode: 'scoped_bonding_curve',
    service: 'holoio-pricing/1',
    micro_usd_per_credit: 50,
    credit_rule: 'rule',
    generated_unix: 100,
    base_micro_usd: 100,
    ceiling_micro_usd: 5000,
    fallback_credits_equiv: '2',
    fallback_effective_price_micro_usd: 100,
    paid_obligation_events: 7,
    models: {
      'm1': {
        model: 'm1',
        credits_equiv: '2',
        effective_price_micro_usd: 100,
        paid_events: 38,
        surges_bps: { base: 10000 },
      },
    },
  };
  const p = parsePricing(data, 'm1');
  assert.equal(p.mode, 'scoped_bonding_curve');
  assert.equal(p.micro_usd_per_credit, 50);
  assert.equal(p.models_count, 1);
  assert.equal(p.quote.credits_equiv, '2');
  assert.equal(p.quote.paid_events, 38);
  assert.equal(parsePricing(data, 'missing').quote, null);
  assert.equal(parsePricing(null, 'm1'), null);
});

test('compute query builder maps duration, capability chips and resource inputs', () => {
  const q = buildComputeGoodQuery({
    duration: 'week',
    capability: ['build', 'sandbox', 'build', ''],
    min_vram_gb: '24',
    min_ram_gb: '16',
    min_cpu_cores: '4',
    max_usd: '20',
    region: ' global ',
    verified: true,
    container: false,
  });
  const params = new URLSearchParams(q);
  assert.equal(params.get('duration'), 'week');
  assert.equal(params.get('capability'), 'build,sandbox');
  assert.equal(params.get('min_vram_gb'), '24');
  assert.equal(params.get('min_ram_gb'), '16');
  assert.equal(params.get('min_cpu_cores'), '4');
  assert.equal(params.get('max_usd'), '20');
  assert.equal(params.get('region'), 'global');
  assert.equal(params.get('verified'), 'true');
  assert.equal(params.get('container'), 'false');
  assert.equal(params.has('min_storage_gb'), false);
});

test('compute query defaults to day and ignores invalid numbers and durations', () => {
  const n = normalizeComputeInput({ duration: 'run', min_vram_gb: 'abc' });
  assert.equal(n.duration, 'day');
  assert.equal('min_vram_gb' in n, false);
  const q = new URLSearchParams(buildComputeGoodQuery({}));
  assert.equal(q.get('duration'), 'day');
  assert.equal(q.has('capability'), false);
  assert.equal(buildComputeGoodUrl({ duration: 'hour' }), `${ENDPOINTS.computeGood}?duration=hour`);
});

test('compute rent body mirrors requirements and selected offer provider', () => {
  const body = buildComputeRentBody(
    { duration: 'week', capability: ['build'], min_ram_gb: 2, max_usd: 10 },
    { provider: 'holoio-local', id: 'holoio-build-isolate' }
  );
  assert.equal(body.duration, 'week');
  assert.deepEqual(body.capability, ['build']);
  assert.deepEqual(body.resource, []);
  assert.equal(body.min_ram_gb, 2);
  assert.equal(body.max_usd, 10);
  assert.equal(body.provider, 'holoio-local');
  assert.equal('offer_id' in body, false);
});

test('parseComputeGoodResponse normalizes offers and rejected reasons', () => {
  const parsed = parseComputeGoodResponse({
    duration: 'day',
    offer_count: 1,
    offers: [{ id: 'o1', provider: 'p1' }],
    selected: { id: 'o1' },
    rejected_offers: [{ id: 'o2', reasons: ['capability:gpu'] }],
    capabilities_known: ['build'],
    resources_known: { regions: ['global'] },
    checked_unix: 123,
  });
  assert.equal(parsed.offerCount, 1);
  assert.equal(parsed.offers.length, 1);
  assert.equal(parsed.selected.id, 'o1');
  assert.deepEqual(parsed.rejectedOffers[0].reasons, ['capability:gpu']);
  assert.deepEqual(parsed.capabilitiesKnown, ['build']);
  const empty = parseComputeGoodResponse(null);
  assert.equal(empty.offerCount, 0);
  assert.deepEqual(empty.offers, []);
});

test('parseComputeRentResponse classifies 402 quote, 503 no match and accepted', () => {
  const quote = parseComputeRentResponse({
    status: 402,
    json: {
      accepts: [{ network: 'solana', scheme: 'exact', amount: '8400000' }],
      quote: { id: 'holoio-build-isolate', price_usd: 8.4, duration: 'week' },
      prepaid_alternative: { endpoint: 'https://aichat.fyi/api/build/run' },
    },
  });
  assert.equal(quote.kind, 'quote');
  assert.equal(quote.ok, false);
  assert.equal(quote.accepts.length, 1);
  assert.equal(quote.quote.price_usd, 8.4);
  const noMatch = parseComputeRentResponse({
    status: 503,
    json: { error: 'no_compute_offer_matches_capability_resources', rejected_offers: [{ id: 'o1', reasons: ['capability:gpu'] }] },
  });
  assert.equal(noMatch.kind, 'no_match');
  assert.equal(noMatch.error, 'no_compute_offer_matches_capability_resources');
  assert.equal(noMatch.rejectedOffers.length, 1);
  const ok = parseComputeRentResponse({ status: 200, json: { ok: true, id: 'rental-1' } });
  assert.equal(ok.kind, 'accepted');
  assert.equal(ok.ok, true);
});

test('SSE decoder handles split chunks, multiple data lines and DONE', () => {
  const decoder = createSseDecoder();
  assert.deepEqual(decoder.push('data: {"a":1}\n'), []);
  assert.deepEqual(decoder.push('\ndata: line one\ndata: line two\n\n'), ['{"a":1}', 'line one\nline two']);
  assert.deepEqual(decoder.push('data: [DONE]\n\n'), ['[DONE]']);
  assert.deepEqual(decoder.flush(), []);
});

test('extractChatDeltaFromData supports delta, message, text, usage and DONE', () => {
  assert.deepEqual(extractChatDeltaFromData('[DONE]').done, true);
  assert.equal(extractChatDeltaFromData(JSON.stringify({ choices: [{ delta: { content: 'hi' } }] })).delta, 'hi');
  assert.equal(extractChatDeltaFromData(JSON.stringify({ choices: [{ message: { content: 'hello' } }] })).delta, 'hello');
  assert.equal(extractChatDeltaFromData(JSON.stringify({ choices: [{ text: 'plain' }] })).delta, 'plain');
  assert.equal(extractChatDeltaFromData('not-json').invalid, true);
  const withUsage = extractChatDeltaFromData(JSON.stringify({ choices: [{ delta: {} }], usage: { total_tokens: 4 } }));
  assert.deepEqual(withUsage.usage, { total_tokens: 4 });
});

test('consumeChatResponse streams SSE text and exposes only present receipt headers', async () => {
  const sse = [
    'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n',
    'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n',
    'data: [DONE]\n\n',
  ].join('');
  const res = new Response(sse, {
    status: 200,
    headers: {
      'content-type': 'text/event-stream',
      'X-Holo-Receipt': 'hr1.a.b.c',
      'X-Holosol-Credits-Charged': '3',
      'X-Holosol-Credits-Remaining': '9',
    },
  });
  const deltas = [];
  const out = await consumeChatResponse(res, { onDelta: (d) => deltas.push(d) });
  assert.equal(out.ok, true);
  assert.equal(out.streamed, true);
  assert.equal(out.text, 'Hello');
  assert.deepEqual(deltas, ['Hel', 'lo']);
  assert.equal(out.headers.creditsChargedNumber, 3);
  assert.equal(out.headers.creditsRemainingNumber, 9);
  assert.equal(out.headers.priceMode, undefined);
});

test('consumeChatResponse falls back to JSON response shape', async () => {
  const res = new Response(JSON.stringify({
    choices: [{ message: { role: 'assistant', content: 'JSON reply' } }],
    usage: { total_tokens: 3 },
  }), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  });
  const deltas = [];
  const out = await consumeChatResponse(res, { onDelta: (d) => deltas.push(d) });
  assert.equal(out.streamed, false);
  assert.equal(out.text, 'JSON reply');
  assert.deepEqual(deltas, ['JSON reply']);
  assert.deepEqual(out.headers, {});
});

test('requestChatCompletion sends key header, streams SSE and returns receipt info', async () => {
  const calls = [];
  const fakeFetch = async (url, init) => {
    calls.push({ url, init });
    return new Response('data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n', {
      status: 200,
      headers: {
        'content-type': 'text/event-stream',
        'X-Holo-Receipt': fakeReceipt({ slot: 7, kind: 'inference' }),
        'X-Holosol-Credits-Charged': '3',
      },
    });
  };
  const out = await requestChatCompletion({
    fetchImpl: fakeFetch,
    key: 'prepaid-key',
    model: 'model-x',
    messages: [{ role: 'user', content: 'hi' }],
    stream: true,
  });
  assert.equal(out.ok, true);
  assert.equal(out.text, 'ok');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, ENDPOINTS.chatCompletions);
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(calls[0].init.headers['X-Holosol-Session'], 'prepaid-key');
  const body = JSON.parse(calls[0].init.body);
  assert.equal(body.model, 'model-x');
  assert.equal(body.stream, true);
  assert.equal(out.headers.receipt, fakeReceipt({ slot: 7, kind: 'inference' }));
  assert.equal(out.headers.creditsChargedNumber, 3);
});

test('requestChatCompletion reports 402 error without inventing success', async () => {
  const fakeFetch = async () => new Response(JSON.stringify({
    error: { type: 'invalid_request_error', code: 'payment_required', message: 'Prepaid key required' },
  }), { status: 402, headers: { 'content-type': 'application/json' } });
  const out = await requestChatCompletion({
    fetchImpl: fakeFetch,
    key: '',
    model: 'm',
    messages: [{ role: 'user', content: 'hi' }],
    stream: true,
  });
  assert.equal(out.ok, false);
  assert.equal(out.status, 402);
  assert.equal(out.error, 'Prepaid key required');
  assert.equal(out.errorCode, 'payment_required');
});

test('requestChatCompletion retries JSON when stream is rejected', async () => {
  const calls = [];
  const fakeFetch = async (_url, init) => {
    const body = JSON.parse(init.body);
    calls.push(body.stream);
    if (body.stream) {
      return new Response(JSON.stringify({ error: { message: 'stream unsupported' } }), {
        status: 400,
        headers: { 'content-type': 'application/json' },
      });
    }
    return new Response(JSON.stringify({ choices: [{ message: { content: 'fallback json' } }] }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  };
  const out = await requestChatCompletion({
    fetchImpl: fakeFetch,
    key: 'k',
    model: 'm',
    messages: [{ role: 'user', content: 'hi' }],
    stream: true,
  });
  assert.equal(out.ok, true);
  assert.equal(out.streamed, false);
  assert.equal(out.text, 'fallback json');
  assert.deepEqual(calls, [true, false]);
});

test('parseBuildRunResponse reads body and headers and never invents numbers', () => {
  const ok = parseBuildRunResponse({
    status: 200,
    headers: new Headers({
      'X-Holoio-Build-Isolated': '1',
      'X-Holoio-Build-Id': 'b-hdr',
      'X-Holoio-Price-Mode': 'scoped_bonding_curve_build_x3',
      'X-Holosol-Credits-Charged': '3',
    }),
    json: {
      ok: true,
      build_id: 'b-body',
      title: 'Built',
      html: '<html><body>ok</body></html>',
      charged_credits: 3,
      charge: { base_curve_credits: 1, duration_multiplier: 3 },
      compute_offer: { provider: 'holoio-local', price_usd: 1.2, duration: 'day' },
    },
  });
  assert.equal(ok.ok, true);
  assert.equal(ok.buildId, 'b-body');
  assert.equal(ok.chargedCredits, 3);
  assert.equal(ok.baseCurveCredits, 1);
  assert.equal(ok.durationMultiplier, 3);
  assert.equal(ok.isolated, true);
  assert.equal(ok.isolatedHeader, '1');
  assert.equal(ok.priceMode, 'scoped_bonding_curve_build_x3');
  assert.equal(ok.computeOffer.provider, 'holoio-local');

  const minimal = parseBuildRunResponse({ status: 200, headers: {}, json: { ok: true, html: '<p>x</p>' } });
  assert.equal(minimal.chargedCredits, null);
  assert.equal(minimal.baseCurveCredits, null);
  assert.equal(minimal.durationMultiplier, null);
  assert.equal(minimal.computeOffer, null);
  assert.equal(minimal.isolated, false);

  const err = parseBuildRunResponse({
    status: 402,
    headers: {},
    json: {
      ok: false,
      error: 'build_compute_requires_prepaid_key',
      message: 'Connect a Holosol prepaid key to run isolated build compute.',
    },
  });
  assert.equal(err.ok, false);
  assert.equal(err.errorCode, 'build_compute_requires_prepaid_key');
  assert.equal(err.message, 'Connect a Holosol prepaid key to run isolated build compute.');
});

test('attachCairn skips private and cairn-off without any fetch', async () => {
  let called = 0;
  const fakeFetch = async () => { called += 1; return new Response('{}', { status: 200 }); };
  const base = { id: 'b-1', title: 'T', html: '<html></html>' };
  const priv = await attachCairn({ fetchImpl: fakeFetch, build: { ...base, visibility: 'private' }, useCairn: true });
  assert.equal(priv.cairn_used, false);
  assert.equal(priv.reason, 'private_not_published_optional_cairn');
  assert.equal(priv.requested, false);
  const off = await attachCairn({ fetchImpl: fakeFetch, build: { ...base, visibility: 'public' }, useCairn: false });
  assert.equal(off.cairn_used, false);
  assert.equal(off.reason, 'cairn_optional_off');
  assert.equal(off.requested, false);
  assert.equal(called, 0);
});

test('attachCairn posts optional cairn for public builds and returns hash', async () => {
  const calls = [];
  const fakeFetch = async (url, init) => {
    calls.push({ url, init });
    return new Response(JSON.stringify({ ok: true, cairn_used: true, cairn_hash: 'deadbeef' }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  };
  const res = await attachCairn({
    fetchImpl: fakeFetch,
    build: { id: 'b-2', title: 'Pub', html: '<html><body>x</body></html>', visibility: 'public' },
    e2e: { ok: true, checks: { title: true, body: true, interactive: 1 }, passed: 3, total: 3 },
    action: 'deploy',
    useCairn: true,
  });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, ENDPOINTS.buildCairn);
  const body = JSON.parse(calls[0].init.body);
  assert.equal(body.build_id, 'b-2');
  assert.equal(body.visibility, 'public');
  assert.equal(body.action, 'deploy');
  assert.equal(body.use_cairn, true);
  assert.equal(body.e2e.passed, 3);
  assert.equal(res.cairn_used, true);
  assert.equal(res.cairn_hash, 'deadbeef');
});

test('attachCairn always returns ok true on optional failure or network error', async () => {
  const failHttp = await attachCairn({
    fetchImpl: async () => new Response(JSON.stringify({ ok: false, error: 'cairn_relay_down' }), { status: 502 }),
    build: { id: 'b', title: 'T', html: '<p>x</p>', visibility: 'public' },
    useCairn: true,
  });
  assert.equal(failHttp.ok, true);
  assert.equal(failHttp.cairn_used, false);
  assert.equal(failHttp.cairn_error, 'cairn_relay_down');
  const netErr = await attachCairn({
    fetchImpl: async () => { throw new Error('offline'); },
    build: { id: 'b', title: 'T', html: '<p>x</p>', visibility: 'public' },
    useCairn: true,
  });
  assert.equal(netErr.ok, true);
  assert.equal(netErr.cairn_used, false);
  assert.equal(netErr.reason, 'cairn_network_error');
  assert.match(netErr.cairn_error, /offline/);
});

test('runHealthChecks reports pass dots and one failure', async () => {
  const okFetch = async (url) => {
    if (url === ENDPOINTS.aichatBuildPage) {
      return new Response('<html>buildDropdownBtn</html>', { status: 200 });
    }
    if (url === ENDPOINTS.rpcHealth) return new Response('{"ok":true}', { status: 200 });
    if (url === ENDPOINTS.pricing) return new Response('{"mode":"scoped_bonding_curve"}', { status: 200 });
    if (url.startsWith(ENDPOINTS.computeGood)) return new Response('{"offers":[{"id":"o1"}]}', { status: 200 });
    return new Response('no', { status: 404 });
  };
  const good = await runHealthChecks({ fetchImpl: okFetch });
  assert.equal(good.ok, true);
  assert.equal(good.checks.length, 4);
  assert.deepEqual(good.checks.map((c) => c.id), ['build_page', 'rpc_health', 'pricing', 'compute_good']);
  assert.match(good.checks[0].detail, /buildDropdownBtn found/);
  assert.match(good.checks[3].detail, /1 offers/);

  const badFetch = async (url) => {
    if (url === ENDPOINTS.aichatBuildPage) return new Response('<html>no button</html>', { status: 200 });
    return okFetch(url);
  };
  const bad = await runHealthChecks({ fetchImpl: badFetch });
  assert.equal(bad.ok, false);
  assert.equal(bad.checks[0].ok, false);
  assert.match(bad.checks[0].detail, /missing/);
});
