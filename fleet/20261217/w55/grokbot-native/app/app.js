import {
  ENDPOINTS,
  requestChatCompletion,
  parseReceiptHeaders,
  parseHoloReceipt,
  parsePricing,
  parseBuildRunResponse,
  buildBuildHeaders,
  buildComputeGoodUrl,
  buildComputeRentBody,
  parseComputeGoodResponse,
  parseComputeRentResponse,
  buildShareUrl,
  parseShareFragment,
  withE2EHarness,
  summarizeE2EMessage,
  attachCairn,
  runHealthChecks,
} from './core.mjs';

const LS_STATE = 'grokbot_native_ui_v1';
const LS_KEY = 'grokbot_native_key_v1';
const LS_BUILD = 'grokbot_native_build_v1';

const DEFAULT_BUILD_HTML = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>HoloIO Build</title>
<style>
body{font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;background:#0b0b0d;color:#ececec;padding:28px}
button{background:#b8f240;border:0;border-radius:10px;padding:10px 14px;font-weight:700;cursor:pointer}
code{background:#1c1c1e;padding:2px 6px;border-radius:6px}
</style></head><body>
<h1>HoloIO Build</h1>
<p>Single file app running inside the sandboxed preview.</p>
<p><button id="b">Clicks: <span id="c">0</span></button></p>
<p><code>isolated build sandbox</code></p>
<script>let n=0;document.getElementById("b").onclick=function(){n++;document.getElementById("c").textContent=String(n)};<\/script>
</body></html>`;

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function uid(prefix = 'c') {
  return `${prefix}-${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36)}`;
}

function fmt(value, fallback = 'not reported') {
  return value == null || value === '' ? fallback : String(value);
}

function defaultBuild() {
  return {
    id: uid('b'),
    title: 'HoloIO Build',
    html: DEFAULT_BUILD_HTML,
    duration: 'run',
    e2e: null,
    shareUrl: '',
    lastRunInfo: '',
  };
}

function newConversation() {
  return { id: uid('c'), title: 'New chat', model: state.selectedModel || '', messages: [] };
}

const state = {
  view: 'chat',
  conversations: [],
  activeId: null,
  selectedModel: '',
  models: [],
  modelsLoaded: false,
  modelsError: null,
  key: '',
  pricingRaw: null,
  pricingError: null,
  creditsRemaining: null,
  lastCharged: null,
  streaming: false,
  build: defaultBuild(),
  compute: {
    duration: 'day',
    capability: [],
    minVram: '',
    minRam: '',
    minCpu: '',
    maxUsd: '',
    loading: false,
    result: null,
    error: null,
    rent: null,
    rentLoading: false,
  },
  health: { checks: [], checkedAt: null, loading: false, ok: null },
};

function activeConv() {
  let conv = state.conversations.find((c) => c.id === state.activeId);
  if (!conv) {
    conv = state.conversations[0] || newConversation();
    if (!state.conversations.length) state.conversations.push(conv);
    state.activeId = conv.id;
  }
  return conv;
}

function loadStorage() {
  try {
    const raw = localStorage.getItem(LS_STATE);
    if (raw) {
      const saved = JSON.parse(raw);
      if (Array.isArray(saved.conversations)) state.conversations = saved.conversations;
      if (saved.activeId) state.activeId = saved.activeId;
      if (saved.selectedModel) state.selectedModel = saved.selectedModel;
    }
  } catch { /* ignore corrupt local storage */ }
  if (!state.conversations.length) {
    const c = newConversation();
    state.conversations.push(c);
    state.activeId = c.id;
  }
  if (!state.conversations.find((c) => c.id === state.activeId)) state.activeId = state.conversations[0].id;
  try {
    const rawBuild = localStorage.getItem(LS_BUILD);
    if (rawBuild) {
      const b = JSON.parse(rawBuild);
      if (b && typeof b.html === 'string') state.build = { ...defaultBuild(), ...b };
    }
  } catch { /* ignore corrupt build storage */ }
  try { state.key = localStorage.getItem(LS_KEY) || ''; }
  catch { state.key = ''; }
}

function saveState() {
  try {
    const conversations = state.conversations.map((c) => ({
      id: c.id,
      title: c.title,
      model: c.model || '',
      messages: (c.messages || []).map((m) => ({
        role: m.role,
        content: m.content || '',
        receipt: m.receipt || null,
        error: Boolean(m.error),
      })),
    }));
    localStorage.setItem(LS_STATE, JSON.stringify({
      conversations,
      activeId: state.activeId,
      selectedModel: state.selectedModel,
    }));
  } catch { /* ignore quota */ }
}

function saveBuild() {
  try {
    localStorage.setItem(LS_BUILD, JSON.stringify({
      id: state.build.id,
      title: state.build.title,
      html: state.build.html,
      duration: state.build.duration,
      e2e: state.build.e2e,
      shareUrl: state.build.shareUrl,
      lastRunInfo: state.build.lastRunInfo,
    }));
  } catch { /* ignore quota */ }
}

function saveKey(key) {
  state.key = String(key || '').trim();
  try {
    if (state.key) localStorage.setItem(LS_KEY, state.key);
    else localStorage.removeItem(LS_KEY);
  } catch { /* ignore */ }
}

function showToast(text) {
  const el = $('toast');
  if (!el) return;
  el.textContent = text;
  el.classList.add('show');
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => el.classList.remove('show'), 1500);
}

async function copyText(text) {
  const value = String(text ?? '');
  if (!value) return false;
  let ok = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(value);
      ok = true;
    }
  } catch { /* fall through to Electron bridge */ }
  if (!ok && window.electronAPI && window.electronAPI.copyText) {
    try { ok = await window.electronAPI.copyText(value); } catch { ok = false; }
  }
  showToast(ok ? 'copied' : 'copy failed');
  return ok;
}

function openExternal(url) {
  const u = String(url || '');
  if (!/^https?:\/\//i.test(u)) return;
  if (window.electronAPI && window.electronAPI.openExternal) window.electronAPI.openExternal(u);
  else window.open(u, '_blank', 'noopener');
}

function currentPricing() {
  if (!state.pricingRaw) return null;
  return parsePricing(state.pricingRaw, state.selectedModel);
}

function pricingSummary() {
  if (!state.pricingRaw) return state.pricingError ? 'pricing unavailable' : 'pricing loading...';
  const p = currentPricing();
  if (!p) return 'pricing unavailable';
  const q = p.quote;
  if (q) {
    const credits = fmt(q.credits_equiv, '?');
    const micro = fmt(q.effective_price_micro_usd, '?');
    return `${p.mode || 'mode ?'} · ${credits} cr (${micro} micro-USD)`;
  }
  if (p.fallback_credits_equiv != null) {
    return `${p.mode || 'mode ?'} · fallback ${p.fallback_credits_equiv} cr (${fmt(p.fallback_effective_price_micro_usd, '?')} micro-USD)`;
  }
  return `${p.mode || 'mode ?'} · quote not listed`;
}

function dockPricingMode() {
  if (!state.pricingRaw) return state.pricingError ? 'error' : 'loading';
  const p = currentPricing();
  return p && p.mode ? p.mode : 'unknown';
}

function dockQuote() {
  if (!state.pricingRaw) return state.pricingError ? 'error' : 'loading';
  const p = currentPricing();
  if (!p) return 'n/a';
  if (p.quote) return `${fmt(p.quote.credits_equiv, '?')} cr`;
  if (p.fallback_credits_equiv != null) return `${p.fallback_credits_equiv} cr`;
  return 'n/a';
}

function viewMeta() {
  if (state.view === 'chat') {
    const conv = activeConv();
    return {
      title: conv.title || 'Chat',
      sub: `POST ${ENDPOINTS.chatCompletions}${state.selectedModel ? ` · ${state.selectedModel}` : ''}`,
    };
  }
  if (state.view === 'build') {
    return { title: 'Build canvas', sub: 'isolated build compute, sandboxed preview, self-contained share links' };
  }
  if (state.view === 'compute') {
    return { title: 'Compute', sub: 'what is good compute · x402 offers, quotes and prepaid build path' };
  }
  return { title: 'Status', sub: 'endpoints, key state, live pricing and health checks' };
}

function renderHeader() {
  const meta = viewMeta();
  $('viewTitle').textContent = meta.title;
  $('viewSub').textContent = meta.sub;

  const keyPill = $('keyPill');
  keyPill.textContent = state.key ? 'key connected' : 'no key';
  keyPill.classList.toggle('on', Boolean(state.key));

  const pricingPill = $('pricingPill');
  pricingPill.textContent = pricingSummary();
  pricingPill.classList.toggle('warn', Boolean(state.pricingError));
  const p = currentPricing();
  pricingPill.title = p && p.credit_rule ? p.credit_rule : 'Live pricing from rpc.holosol.xyz/holoio/v1/pricing';

  const creditsPill = $('creditsPill');
  if (state.creditsRemaining != null) {
    creditsPill.textContent = `credits remaining ${state.creditsRemaining}`;
    creditsPill.classList.add('on');
  } else if (state.lastCharged != null) {
    creditsPill.textContent = `last charge ${state.lastCharged} cr`;
    creditsPill.classList.remove('on');
  } else {
    creditsPill.textContent = 'credits not reported';
    creditsPill.classList.remove('on');
  }
  creditsPill.title = 'From X-Holosol-Credits-Remaining and X-Holosol-Credits-Charged headers only';

  $('dockKey').textContent = state.key ? 'connected' : 'no';
  $('dockKey').className = `dv${state.key ? ' on' : ''}`;
  $('dockMode').textContent = dockPricingMode();
  $('dockQuote').textContent = dockQuote();
  $('dockCredits').textContent = state.creditsRemaining != null
    ? String(state.creditsRemaining)
    : (state.lastCharged != null ? `${state.lastCharged} cr` : 'not reported');

  const dots = state.health.checks.map((c) => `<span class="dot ${c.ok ? 'ok' : 'fail'}" title="${esc(c.label)}: ${esc(c.detail)}"></span>`).join('');
  $('dockDots').innerHTML = dots || '<span class="dot" title="health pending"></span>';
}

function renderKeyBar() {
  const input = $('keyInput');
  input.value = '';
  input.placeholder = state.key ? 'Key connected (stored locally)' : 'Paste X-Holosol-Session key';
  $('keySaveBtn').textContent = state.key ? 'Update key' : 'Connect key';
  $('keyDisconnectBtn').hidden = !state.key;
  const st = $('keyState');
  st.textContent = state.key
    ? 'Connected. Stored locally only, sent as X-Holosol-Session.'
    : 'Not connected. Stored locally only, sent as X-Holosol-Session.';
  st.className = `status-text ${state.key ? 'ok-text' : 'muted'}`;
}

function renderThreads() {
  const q = ($('threadSearch').value || '').trim().toLowerCase();
  const rows = state.conversations.filter((c) => {
    if (!q) return true;
    if ((c.title || '').toLowerCase().includes(q)) return true;
    return (c.messages || []).some((m) => (m.content || '').toLowerCase().includes(q));
  });
  const host = $('threads');
  if (!rows.length) {
    host.innerHTML = '<div class="thread-empty">No conversations match.</div>';
    return;
  }
  host.innerHTML = rows.map((c) => {
    const last = [...(c.messages || [])].reverse().find((m) => m.content);
    const prev = last ? String(last.content).replace(/\s+/g, ' ').slice(0, 52) : 'empty';
    return `<div class="thread-row${c.id === state.activeId ? ' active' : ''}" data-thread-id="${esc(c.id)}" role="button" tabindex="0">
      <span class="thread-avatar">H</span>
      <span class="thread-meta"><span class="thread-name">${esc(c.title || 'New chat')}</span><span class="thread-prev">${esc(prev)}</span></span>
      <button class="thread-del" data-delete-thread="${esc(c.id)}" title="Delete conversation" aria-label="Delete conversation" type="button">x</button>
    </div>`;
  }).join('');
}

function receiptPresent(receipt) {
  if (!receipt || typeof receipt !== 'object') return false;
  return Boolean(receipt.receipt || receipt.creditsCharged || receipt.creditsRemaining || receipt.priceMode || receipt.priceMicroUsd);
}

function renderReceipt(receipt) {
  if (!receiptPresent(receipt)) return '';
  const bits = [];
  if (receipt.creditsCharged != null) bits.push(`${receipt.creditsCharged} cr charged`);
  if (receipt.creditsRemaining != null) bits.push(`${receipt.creditsRemaining} cr remaining`);
  if (receipt.priceMode) bits.push(`price mode ${receipt.priceMode}`);
  if (receipt.priceMicroUsd != null) bits.push(`${receipt.priceMicroUsd} micro-USD`);
  const decoded = receipt.receipt ? parseHoloReceipt(receipt.receipt) : null;
  if (decoded && decoded.decoded) {
    if (decoded.slot != null) bits.push(`slot ${decoded.slot}`);
    if (decoded.kind) bits.push(`kind ${decoded.kind}`);
    if (decoded.verification && decoded.verification.status) bits.push(`verification ${decoded.verification.status}`);
  } else if (receipt.receipt) {
    bits.push('receipt hr1 present');
  }
  const summary = bits.length ? bits.join(' · ') : 'receipt headers present';
  let detail = '';
  if (decoded && decoded.decoded) {
    detail = JSON.stringify({
      receipt_prefix: decoded.prefix,
      slot: decoded.slot,
      kind: decoded.kind,
      verification: decoded.verification,
      payment: decoded.payment,
      model_sha: decoded.model_sha,
      f: decoded.f,
      v: decoded.v,
      signature_present: decoded.signaturePresent,
    }, null, 2);
  } else if (receipt.receipt) {
    detail = receipt.receipt;
  } else {
    detail = JSON.stringify(receipt, null, 2);
  }
  return `<details class="receipt"><summary><span class="receipt-line">${esc(summary)}</span></summary><pre>${esc(detail)}</pre></details>`;
}

function renderChat() {
  const conv = activeConv();
  const log = $('log');
  if (!conv.messages || !conv.messages.length) {
    const modelInfo = state.modelsError
      ? `Model list error: ${state.modelsError}. Retry by reloading or reopening Status.`
      : (state.modelsLoaded ? `${state.models.length} models loaded from aichat.fyi/v1/models.` : 'Loading models from aichat.fyi/v1/models...');
    log.innerHTML = `<div class="empty-state">
      <div class="avatar" aria-hidden="true"><svg viewBox="0 0 40 40"><rect width="40" height="40" rx="20" fill="#1c1c1e"/><circle cx="20" cy="22" r="11" fill="#2c2c2e"/><circle cx="15.5" cy="20" r="2.2" fill="#b8f240"/><circle cx="24.5" cy="20" r="2.2" fill="#b8f240"/><path d="M15 26c1.6 1.6 3.3 2.3 5 2.3s3.4-.7 5-2.3" stroke="#b8f240" stroke-width="1.6" fill="none" stroke-linecap="round"/></svg></div>
      <h3>Start a conversation</h3>
      <p>${esc(modelInfo)} Connect a prepaid key above, choose a model, and send a message. Streamed replies and receipt headers render in place.</p>
    </div>`;
    return;
  }
  const html = [];
  for (const m of conv.messages) {
    if (m.role === 'user') {
      html.push(`<div class="row user"><div class="bubble">${esc(m.content)}</div></div>`);
    } else {
      const pending = m.streaming && !m.content;
      const body = pending ? '<span class="dots"><span></span><span></span><span></span></span>' : esc(m.content || '');
      html.push(`<div class="row bot${m.error ? ' error' : ''}"><div class="msgcol"><div class="bubble">${body}</div>${renderReceipt(m.receipt)}</div></div>`);
    }
  }
  log.innerHTML = html.join('');
  log.scrollTop = log.scrollHeight;
}

function updateLiveBubble(content) {
  const bubbles = $('log').querySelectorAll('.row.bot .bubble');
  const last = bubbles[bubbles.length - 1];
  if (last) last.textContent = content;
  $('log').scrollTop = $('log').scrollHeight;
}

function updateSendState() {
  const inp = $('inp');
  const btn = $('send');
  btn.disabled = state.streaming || !(inp.value || '').trim();
}

function renderModelSelect() {
  const sel = $('modelSelect');
  const current = state.selectedModel;
  sel.innerHTML = '';
  if (!state.models.length) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = state.modelsError ? 'models unavailable' : 'models loading...';
    sel.appendChild(opt);
    sel.disabled = true;
    return;
  }
  sel.disabled = false;
  for (const m of state.models) {
    const opt = document.createElement('option');
    opt.value = m.id;
    opt.textContent = m.id;
    if (m.id === current) opt.selected = true;
    sel.appendChild(opt);
  }
  if (current && state.models.some((m) => m.id === current)) sel.value = current;
}

function setChatHint() {
  const hint = $('chatHint');
  if (state.modelsError) {
    hint.textContent = `Model list request failed: ${state.modelsError}`;
    hint.className = 'chat-hint error-text';
    return;
  }
  if (!state.key) {
    hint.textContent = 'Connect a prepaid key to chat. The key is stored locally and sent as X-Holosol-Session. Receipts only from response headers.';
    hint.className = 'chat-hint';
    return;
  }
  hint.textContent = 'Live chat via POST /v1/chat/completions. Streaming SSE when supported, JSON fallback. Receipts only from response headers.';
  hint.className = 'chat-hint';
}

async function loadModels() {
  state.modelsError = null;
  try {
    const res = await fetch(ENDPOINTS.models);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const json = await res.json();
    const data = Array.isArray(json && json.data) ? json.data : [];
    const models = data
      .filter((m) => m && m.id && m.available !== false)
      .map((m) => ({
        id: String(m.id),
        owned_by: m.owned_by || '',
        chat: m.chat !== false,
        self_run: Boolean(m.self_run),
        endpoint: m.endpoint || '',
      }))
      .sort((a, b) => {
        if (a.self_run !== b.self_run) return a.self_run ? -1 : 1;
        if (a.chat !== b.chat) return a.chat ? -1 : 1;
        return a.id.localeCompare(b.id);
      });
    state.models = models;
    state.modelsLoaded = true;
    if (!models.length) state.modelsError = 'no models returned';
    const ids = models.map((m) => m.id);
    if (!state.selectedModel || !ids.includes(state.selectedModel)) {
      const preferred = ['Qwen/Qwen3.5-0.8B-abliteration-v3', 'Qwen/Qwen3.5-0.8B']
        .find((id) => ids.includes(id));
      state.selectedModel = preferred || ids[0] || '';
    }
  } catch (err) {
    state.modelsError = String((err && err.message) || err);
    state.modelsLoaded = true;
  }
  renderModelSelect();
  setChatHint();
  renderHeader();
  renderChat();
  saveState();
}

async function loadPricing() {
  state.pricingError = null;
  try {
    const res = await fetch(ENDPOINTS.pricing);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const json = await res.json();
    state.pricingRaw = json;
  } catch (err) {
    state.pricingError = String((err && err.message) || err);
  }
  renderHeader();
  renderStatusPricing();
}

function applyReceiptToHeader(headers) {
  if (!headers) return;
  if (headers.creditsRemainingNumber != null) state.creditsRemaining = headers.creditsRemainingNumber;
  if (headers.creditsChargedNumber != null) state.lastCharged = headers.creditsChargedNumber;
}

function receiptFromHeaders(headers) {
  const parsed = headers && typeof headers === 'object' ? headers : parseReceiptHeaders(null);
  return receiptPresent(parsed) ? parsed : null;
}

async function sendMessage() {
  if (state.streaming) return;
  const conv = activeConv();
  const input = $('inp');
  const text = input.value.trim();
  if (!text) return;
  if (!state.key) {
    conv.messages.push({
      role: 'assistant',
      content: 'Connect a prepaid key first. Click the key bar above and save your X-Holosol-Session key.',
      error: true,
    });
    saveState();
    renderChat();
    renderThreads();
    $('keyInput').focus();
    return;
  }
  const model = $('modelSelect').value || state.selectedModel;
  if (!model) {
    conv.messages.push({ role: 'assistant', content: 'No model selected. Wait for the model list or check Status.', error: true });
    renderChat();
    return;
  }
  state.selectedModel = model;
  conv.model = model;
  input.value = '';
  conv.messages.push({ role: 'user', content: text });
  if (!conv.title || conv.title === 'New chat') conv.title = text.slice(0, 42);
  const assistant = { role: 'assistant', content: '', streaming: true, receipt: null };
  conv.messages.push(assistant);
  state.streaming = true;
  updateSendState();
  renderChat();
  renderThreads();
  renderHeader();
  saveState();

  const apiMessages = conv.messages
    .filter((m) => m !== assistant && !m.error && (m.role === 'user' || m.role === 'assistant') && m.content)
    .map((m) => ({ role: m.role, content: m.content }));

  try {
    const result = await requestChatCompletion({
      fetchImpl: fetch,
      key: state.key,
      model,
      messages: apiMessages,
      stream: true,
      onDelta: (delta) => {
        assistant.content += delta;
        updateLiveBubble(assistant.content);
      },
    });
    assistant.streaming = false;
    if (!result.ok) {
      assistant.error = true;
      assistant.content = `Error: ${result.error}${result.status ? ` (HTTP ${result.status})` : ''}`;
    } else {
      assistant.content = result.text || assistant.content || '(empty response)';
      if (result.headers) {
        assistant.receipt = receiptFromHeaders(result.headers);
        applyReceiptToHeader(result.headers);
      }
    }
  } catch (err) {
    assistant.streaming = false;
    assistant.error = true;
    assistant.content = `Network error: ${(err && err.message) || err}`;
  } finally {
    state.streaming = false;
    updateSendState();
    saveState();
    renderChat();
    renderThreads();
    renderHeader();
  }
}

function renderPreview() {
  const preview = $('buildPreview');
  if (!preview) return;
  preview.srcdoc = withE2EHarness(state.build.html || DEFAULT_BUILD_HTML);
}

function syncBuildFromInputs() {
  state.build.title = ($('buildTitle').value || 'HoloIO Build').slice(0, 80);
  state.build.html = $('buildHtml').value || '';
  state.build.duration = $('buildDuration').value || 'run';
  if (!state.build.id) state.build.id = uid('b');
  saveBuild();
}

function renderBuild() {
  $('buildTitle').value = state.build.title || 'HoloIO Build';
  $('buildHtml').value = state.build.html || DEFAULT_BUILD_HTML;
  $('buildDuration').value = state.build.duration || 'run';
  $('buildShareUrl').value = state.build.shareUrl || '';
  if (state.build.lastRunInfo) {
    $('buildRunInfo').textContent = state.build.lastRunInfo;
    $('buildRunInfo').className = 'run-info';
  }
  if (state.build.e2e) showE2E(state.build.e2e, false);
  renderPreview();
}

function setBuildStatus(text) {
  const el = $('buildStatus');
  el.textContent = text;
  el.className = 'status-text muted';
}

function showE2E(e2e, persist = true) {
  const out = $('buildE2eOut');
  if (!e2e) {
    out.textContent = 'E2E not run yet. The postMessage harness checks title, non-empty body, interactive controls and page errors.';
    out.className = 'run-info muted';
    return;
  }
  const c = e2e.checks || {};
  const label = e2e.ok ? 'E2E PASS' : 'E2E FAIL';
  const interactive = Number.isFinite(Number(c.interactive)) ? Number(c.interactive) : 0;
  const text = `${label} · title ${c.title ? 'yes' : 'no'} · body ${c.body ? 'yes' : 'no'} · interactive ${interactive} (${fmt(e2e.passed, 0)}/${fmt(e2e.total, 3)})${e2e.error ? ` · ${e2e.error}` : ''}`;
  out.textContent = text;
  out.className = `run-info ${e2e.ok ? 'ok-text' : 'error-text'}`;
  if (persist) {
    state.build.e2e = e2e;
    saveBuild();
  }
}

function runE2E() {
  return new Promise((resolve) => {
    let done = false;
    const preview = $('buildPreview');
    const finish = (result) => {
      if (done) return;
      done = true;
      window.removeEventListener('message', handler);
      clearTimeout(timer);
      resolve(result);
    };
    const handler = (ev) => {
      if (!ev.data || ev.data.type !== 'holoio-build-e2e') return;
      if (ev.source !== preview.contentWindow) return;
      finish(summarizeE2EMessage(ev.data));
    };
    const timer = setTimeout(() => {
      finish({
        ok: false,
        checks: { title: false, body: false, interactive: 0 },
        passed: 0,
        total: 3,
        error: 'sandbox timeout',
      });
    }, 2600);
    window.addEventListener('message', handler);
    renderPreview();
  });
}

async function runE2EFromUI() {
  setBuildStatus('Running sandboxed E2E...');
  const e2e = await runE2E();
  showE2E(e2e);
  setBuildStatus(e2e.ok ? 'E2E passed.' : `E2E failed${e2e.error ? `: ${e2e.error}` : ''}.`);
}

async function generateBuild() {
  syncBuildFromInputs();
  const prompt = ($('buildPrompt').value || '').trim();
  if (!prompt) {
    setBuildStatus('Type a prompt first.');
    $('buildPrompt').focus();
    return;
  }
  const btn = $('buildGenerateBtn');
  btn.disabled = true;
  setBuildStatus('Running isolated build compute (curve priced)...');
  const info = $('buildRunInfo');
  info.textContent = 'POST /api/build/run in flight.';
  info.className = 'run-info muted';
  try {
    const body = {
      prompt,
      html: state.build.html,
      title: state.build.title,
      duration: $('buildDuration').value || 'run',
      build_id: state.build.id,
    };
    const res = await fetch(ENDPOINTS.buildRun, {
      method: 'POST',
      headers: buildBuildHeaders(state.key),
      body: JSON.stringify(body),
    });
    let text = '';
    try { text = await res.text(); } catch { /* ignore */ }
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch { json = null; }
    const parsed = parseBuildRunResponse({ status: res.status, headers: res.headers, json, text });
    if (!parsed.ok) {
      const code = parsed.errorCode ? ` (${parsed.errorCode})` : '';
      const msg = parsed.message || parsed.error || `HTTP ${res.status}`;
      info.textContent = `Build failed HTTP ${res.status}: ${msg}${code}. Connect a prepaid key in Chat and try again.`;
      info.className = 'run-info error-text';
      setBuildStatus(`Build error HTTP ${res.status}.`);
      return;
    }
    if (parsed.html) {
      state.build.html = parsed.html;
      $('buildHtml').value = parsed.html;
    }
    if (parsed.title) {
      state.build.title = parsed.title;
      $('buildTitle').value = parsed.title;
    }
    if (parsed.buildId) state.build.id = parsed.buildId;

    const chargeParts = [];
    if (parsed.chargedCredits != null) chargeParts.push(`${parsed.chargedCredits} cr charged`);
    if (parsed.baseCurveCredits != null && parsed.durationMultiplier != null) {
      chargeParts.push(`base curve ${parsed.baseCurveCredits} x${parsed.durationMultiplier}`);
    } else if (parsed.baseCurveCredits != null) {
      chargeParts.push(`base curve ${parsed.baseCurveCredits}`);
    }
    const chargeText = chargeParts.length ? chargeParts.join(', ') : 'charge not reported';
    const isoText = parsed.isolated
      ? `isolated${parsed.isolatedHeader ? ` (${parsed.isolatedHeader})` : ''}`
      : 'isolation not reported';
    const offer = parsed.computeOffer;
    const offerText = offer
      ? `offer ${offer.provider || offer.id || 'unknown'} $${offer.price_usd ?? offer.hourly_usd ?? '?'}/${offer.duration || '?'}`
      : 'compute offer not reported';
    const parts = [
      parsed.buildId ? `build ${parsed.buildId}` : '',
      isoText,
      chargeText,
      offerText,
      parsed.priceMode ? `price mode ${parsed.priceMode}` : '',
    ].filter(Boolean);
    const infoText = parts.join(' · ');
    state.build.lastRunInfo = infoText;
    info.textContent = infoText;
    info.className = 'run-info';
    const badge = $('buildIsoBadge');
    badge.textContent = parsed.isolated ? `isolation: ${parsed.isolationLabel || 'isolated per-build'}` : 'isolation: not reported';
    badge.className = `badge ${parsed.isolated ? 'good' : 'muted'}`;
    saveBuild();
    renderPreview();
    setBuildStatus('Build finished. Running E2E...');
    const e2e = await runE2E();
    showE2E(e2e);
    setBuildStatus(`Build finished. E2E ${e2e.ok ? 'passed' : 'failed'}.`);
  } catch (err) {
    const msg = String((err && err.message) || err);
    info.textContent = `Build network error: ${msg}`;
    info.className = 'run-info error-text';
    setBuildStatus('Build network error.');
  } finally {
    btn.disabled = false;
  }
}

async function shareBuild(visibility, action) {
  syncBuildFromInputs();
  setBuildStatus(`Running E2E before ${action === 'deploy' ? 'deploy' : (visibility === 'private' ? 'private share' : 'public share')}...`);
  const e2e = await runE2E();
  showE2E(e2e);
  const useCairn = $('buildUseCairn').checked;
  let cairn = null;
  let cairnNote = '';
  if (visibility === 'public') {
    setBuildStatus(useCairn ? 'Attaching optional cairn...' : 'Generating public link without cairn...');
    const result = await attachCairn({
      fetchImpl: fetch,
      build: {
        id: state.build.id,
        title: state.build.title,
        html: state.build.html,
        visibility,
      },
      e2e: state.build.e2e,
      action: action === 'deploy' ? 'deploy' : 'share',
      useCairn,
    });
    if (result.cairn_used && result.cairn_hash) {
      cairn = result.cairn_hash;
      cairnNote = `Cairn attached ${String(cairn).slice(0, 12)}.`;
    } else if (result.reason === 'cairn_optional_off') {
      cairnNote = 'Cairn optional off.';
    } else if (result.cairn_error) {
      cairnNote = `Cairn optional skipped (${result.cairn_error}).`;
    } else {
      cairnNote = `Cairn not attached (${result.reason || 'optional'}).`;
    }
  } else {
    cairnNote = 'Private share, no cairn posted.';
  }
  const payload = {
    v: 1,
    id: state.build.id,
    title: state.build.title,
    html: state.build.html,
    e2e: state.build.e2e,
  };
  const url = buildShareUrl(payload, {
    visibility,
    deploy: action === 'deploy',
    cairn,
  });
  state.build.shareUrl = url;
  $('buildShareUrl').value = url;
  saveBuild();
  const label = visibility === 'private' ? 'Private link ready' : (action === 'deploy' ? 'Deployed link ready' : 'Public link ready');
  $('buildCairnNote').textContent = `${label}. ${cairnNote} Cairn is never required for share or deploy.`;
  setBuildStatus(`${label}. Link copied.`);
  await copyText(url);
}

function loadSharedFragment(input) {
  const parsed = parseShareFragment(input);
  if (!parsed.ok) {
    setBuildStatus(`Shared link error: ${parsed.error}.`);
    return false;
  }
  const p = parsed.payload;
  state.build = {
    ...state.build,
    id: p.id || uid('b'),
    title: p.title || 'Shared build',
    html: p.html,
    e2e: p.e2e || null,
    shareUrl: parsed.hash,
  };
  $('buildTitle').value = state.build.title;
  $('buildHtml').value = state.build.html;
  $('buildShareUrl').value = state.build.shareUrl;
  saveBuild();
  renderPreview();
  if (state.build.e2e) showE2E(state.build.e2e, false);
  switchView('build');
  const bits = [`visibility ${parsed.visibility}`];
  if (parsed.deploy) bits.push('deployed');
  if (parsed.cairn) bits.push(`cairn ${String(parsed.cairn).slice(0, 12)}`);
  setBuildStatus(`Shared build loaded (${bits.join(', ')}).`);
  return true;
}

function handleHash() {
  const h = window.location.hash || '';
  if (h.includes('b=')) loadSharedFragment(h);
}

function readComputeInput() {
  return {
    duration: $('computeDuration').value || 'day',
    capability: [...document.querySelectorAll('#capChips .chip-toggle.active')].map((b) => b.dataset.cap),
    min_vram_gb: $('minVram').value,
    min_ram_gb: $('minRam').value,
    min_cpu_cores: $('minCpu').value,
    max_usd: $('maxUsd').value,
  };
}

function acceptsHtml(accepts) {
  if (!Array.isArray(accepts) || !accepts.length) return '<div class="offer-sub">x402 accepts: none reported</div>';
  const rows = accepts.map((a) => {
    const extra = a && a.extra && typeof a.extra === 'object' ? a.extra : {};
    const symbol = extra.symbol || 'asset';
    const decimals = Number.isFinite(Number(extra.decimals)) ? Number(extra.decimals) : null;
    const rawAmount = a && a.amount != null ? a.amount : null;
    let amountText = rawAmount == null ? '?' : String(rawAmount);
    if (rawAmount != null && decimals != null) {
      const n = Number(rawAmount);
      if (Number.isFinite(n)) amountText = `${rawAmount} (${(n / Math.pow(10, decimals)).toFixed(2)} ${symbol})`;
    }
    const asset = a && a.asset ? String(a.asset) : 'n/a';
    const payTo = a && a.payTo ? String(a.payTo) : 'n/a';
    return `<div class="accept-row">
      <span>${esc((a && a.network) || 'network ?')}</span>
      <span>${esc((a && a.scheme) || 'scheme ?')}</span>
      <span>${esc(symbol)}</span>
      <span>${esc(amountText)}</span>
      <span title="${esc(asset)}">asset ${esc(asset.length > 14 ? `${asset.slice(0, 14)}...` : asset)}</span>
      <span title="${esc(payTo)}">payTo ${esc(payTo.length > 14 ? `${payTo.slice(0, 14)}...` : payTo)}</span>
    </div>`;
  }).join('');
  return `<div class="accepts-list">${rows}</div>`;
}

function offerPriceText(offer) {
  if (offer && offer.price_usd != null) return `$${offer.price_usd} / ${offer.duration || '?'}`;
  if (offer && offer.hourly_usd != null) return `$${offer.hourly_usd} / hr`;
  return 'price not reported';
}

function resourcesText(resources) {
  if (!resources || typeof resources !== 'object') return 'resources not reported';
  const bits = [];
  if (resources.cpu_cores != null) bits.push(`cpu ${resources.cpu_cores}`);
  if (resources.ram_gb != null) bits.push(`ram ${resources.ram_gb} GB`);
  if (resources.vram_gb != null) bits.push(`vram ${resources.vram_gb} GB`);
  if (resources.gpu_count != null) bits.push(`gpu_count ${resources.gpu_count}`);
  if (resources.gpu_model != null) bits.push(`gpu ${resources.gpu_model}`);
  if (resources.storage_gb != null) bits.push(`storage ${resources.storage_gb} GB`);
  if (resources.region != null) bits.push(`region ${resources.region}`);
  if (resources.runtime != null) bits.push(`runtime ${resources.runtime}`);
  return bits.length ? bits.join(' · ') : 'resources not reported';
}

function offerCardHtml(offer, index, selected) {
  const caps = Array.isArray(offer.capabilities) ? offer.capabilities : [];
  const accepts = (offer.x402 && Array.isArray(offer.x402.accepts))
    ? offer.x402.accepts
    : (Array.isArray(offer.accepts) ? offer.accepts : []);
  const badges = [];
  if (offer.available === false) badges.push('<span class="badge bad">unavailable</span>');
  if (offer.isolated === true) badges.push('<span class="badge good">isolated</span>');
  if (offer.sandbox === true) badges.push('<span class="badge good">sandbox</span>');
  if (offer.container === true) badges.push('<span class="badge">container</span>');
  if (offer.verified === true) badges.push('<span class="badge good">verified</span>');
  if (offer.verified === false) badges.push('<span class="badge">verified false</span>');
  if (offer.score != null) badges.push(`<span class="badge">score ${esc(offer.score)}</span>`);
  const subParts = [];
  if (offer.hourly_usd != null && offer.price_usd != null) subParts.push(`hourly $${offer.hourly_usd}`);
  if (offer.credits_equiv != null) subParts.push(`credits_equiv ${offer.credits_equiv}`);
  if (offer.quote_expires_unix != null) subParts.push(`quote expires ${offer.quote_expires_unix}`);
  if (offer.description) subParts.push(offer.description);
  const canBuild = caps.includes('build') || String(offer.id || '').includes('build');
  return `<div class="offer-card${selected ? ' selected' : ''}">
    <div class="offer-head">
      <span class="offer-title">${esc(offer.id || 'offer')}</span>
      <span class="offer-provider">${esc(offer.provider || 'provider ?')}</span>
      ${selected ? '<span class="badge good">selected</span>' : ''}
      ${badges.join(' ')}
      <span class="offer-price">${esc(offerPriceText(offer))}</span>
    </div>
    <div class="offer-line">${caps.map((c) => `<span class="cap-chip">${esc(c)}</span>`).join(' ') || '<span class="offer-sub">capabilities not reported</span>'}</div>
    <div class="offer-sub">${esc(resourcesText(offer.resources))}</div>
    ${subParts.length ? `<div class="offer-sub">${esc(subParts.join(' · '))}</div>` : ''}
    ${acceptsHtml(accepts)}
    <div class="form-row">
      <button class="secondary" data-action="rent-offer" data-offer-index="${index}" type="button">Rent</button>
      ${canBuild ? `<button class="secondary" data-action="build-prepaid" data-offer-index="${index}" type="button">Run on prepaid credits</button>` : ''}
    </div>
  </div>`;
}

function renderRentResult() {
  const r = state.compute.rent;
  if (!r) return '';
  if (state.compute.rentLoading) {
    return '<div class="card rent-box"><div class="run-info muted">POST /holoio/v1/compute/rent in flight...</div></div>';
  }
  const accepts = r.accepts || [];
  const quote = r.quote;
  let head = `HTTP ${fmt(r.status, '?')}`;
  if (r.kind === 'quote') head = `402 x402 quote · HTTP 402`;
  else if (r.kind === 'no_match') head = `503 no offer matches · HTTP 503`;
  else if (r.kind === 'accepted') head = `200 accepted · HTTP 200`;
  const cls = r.kind === 'quote' ? 'quote' : (r.kind === 'no_match' ? 'no-match' : '');
  const lines = [];
  if (r.error) lines.push(`<div class="run-info error-text">${esc(r.error)}</div>`);
  if (r.message) lines.push(`<div class="run-info muted">${esc(r.message)}</div>`);
  if (quote) {
    lines.push(`<div class="offer-line"><span class="cap-chip">${esc(quote.provider || 'provider ?')}</span><span class="cap-chip">${esc(quote.id || 'offer')}</span><span class="offer-price">${esc(offerPriceText(quote))}</span></div>`);
    lines.push(`<div class="offer-sub">${esc(resourcesText(quote.resources))}</div>`);
  }
  if (r.kind === 'quote' && accepts.length) {
    lines.push(`<div class="offer-sub">x402 accepts</div>${acceptsHtml(accepts)}`);
  }
  if (r.prepaidAlternative) {
    const pa = r.prepaidAlternative;
    lines.push(`<div class="run-info muted">Prepaid alternative: POST ${esc(pa.endpoint || 'https://aichat.fyi/api/build/run')} with ${esc(pa.header || 'X-Holosol-Session')}. ${esc(pa.rule || '')}</div>`);
    lines.push('<div class="form-row"><button class="secondary" data-action="build-prepaid" data-offer-index="-1" type="button">Run build on prepaid credits</button></div>');
  }
  if (Array.isArray(r.rejectedOffers) && r.rejectedOffers.length) {
    const rej = r.rejectedOffers.map((x) => `<div class="rejected-row"><b>${esc(x.id || 'offer')}</b> (${esc(x.provider || 'provider ?')}): ${esc(Array.isArray(x.reasons) ? x.reasons.join(', ') : String(x.reasons || 'no reason'))}</div>`).join('');
    lines.push(`<div class="offer-sub">Rejected offers</div>${rej}`);
  }
  return `<div class="card rent-box ${cls}"><div class="offer-title">${esc(head)}</div>${lines.join('')}</div>`;
}

function renderComputeResults() {
  const host = $('computeResults');
  if (state.compute.loading) {
    host.innerHTML = '<div class="card"><div class="run-info muted">Loading live compute offers...</div></div>';
    return;
  }
  if (state.compute.error) {
    host.innerHTML = `<div class="card"><div class="run-info error-text">Compute query error: ${esc(state.compute.error)}</div></div>`;
    return;
  }
  const result = state.compute.result;
  if (!result) {
    host.innerHTML = '<div class="card"><div class="run-info muted">No query yet. Pick a duration and capability chips, then click Find good compute.</div></div>';
    return;
  }
  const offers = result.offers || [];
  const rejected = result.rejectedOffers || [];
  const selected = result.selected || null;
  const parts = [];
  const summaryBits = [
    `duration ${fmt(result.duration, '?')}`,
    `offers ${fmt(result.offerCount, offers.length)}`,
    result.checkedUnix != null ? `checked ${result.checkedUnix}` : '',
    result.rediscovery && result.rediscovery.mode ? `rediscovery ${result.rediscovery.mode}` : '',
  ].filter(Boolean);
  parts.push(`<div class="card">
    <div class="offer-head"><span class="offer-title">Good compute result</span><span class="offer-price">${esc(offers.length ? `${offers.length} ranked` : '0 offers')}</span></div>
    <div class="offer-sub">${esc(summaryBits.join(' · '))}</div>
    <div class="offer-sub">capabilities_known: ${esc((result.capabilitiesKnown || []).join(', ') || 'none')}</div>
    ${result.resourcesKnown ? `<div class="offer-sub">resources_known: ${esc(JSON.stringify(result.resourcesKnown))}</div>` : ''}
    ${selected ? `<div class="offer-line"><span class="cap-chip">selected</span><span class="cap-chip">${esc(selected.id || 'offer')}</span><span class="cap-chip">${esc(selected.provider || 'provider ?')}</span><span class="offer-price">${esc(offerPriceText(selected))}</span></div>
      <div class="form-row"><button class="secondary" data-action="rent-offer" data-offer-index="-1" type="button">Rent selected</button><button class="secondary" data-action="build-prepaid" data-offer-index="-1" type="button">Run selected build on prepaid credits</button></div>` : ''}
  </div>`);

  if (offers.length) {
    parts.push(offers.map((offer, idx) => offerCardHtml(offer, idx, Boolean(selected && offer.id === selected.id && offer.provider === selected.provider && (offer.duration || '') === (selected.duration || '')))).join(''));
  } else {
    parts.push('<div class="card"><div class="run-info muted">No offers matched these requirements. Check the rejected reasons below.</div></div>');
  }

  if (rejected.length) {
    const rej = rejected.map((x) => `<div class="rejected-row"><b>${esc(x.id || 'offer')}</b> (${esc(x.provider || 'provider ?')}): ${esc(Array.isArray(x.reasons) ? x.reasons.join(', ') : String(x.reasons || 'no reason'))}</div>`).join('');
    parts.push(`<div class="card"><div class="offer-title">Rejected offers</div>${rej}</div>`);
  } else {
    parts.push('<div class="card"><div class="offer-sub">Rejected offers: none</div></div>');
  }
  parts.push(renderRentResult());
  host.innerHTML = parts.join('');
}

async function loadComputeGood() {
  const input = readComputeInput();
  state.compute.loading = true;
  state.compute.error = null;
  state.compute.rent = null;
  const url = buildComputeGoodUrl(input);
  $('computeStatus').textContent = `GET ${url}`;
  renderComputeResults();
  try {
    const res = await fetch(url);
    let text = '';
    try { text = await res.text(); } catch { /* ignore */ }
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch { json = null; }
    if (!res.ok) {
      const msg = (json && (json.message || json.error)) || text.slice(0, 200) || `HTTP ${res.status}`;
      state.compute.error = `HTTP ${res.status}: ${msg}`;
      state.compute.result = null;
      $('computeStatus').textContent = `GET ${url} failed: HTTP ${res.status}`;
    } else {
      state.compute.result = parseComputeGoodResponse(json);
      state.compute.error = null;
      $('computeStatus').textContent = `GET ${url} · ${state.compute.result.offers.length} offers, ${state.compute.result.rejectedOffers.length} rejected`;
    }
  } catch (err) {
    state.compute.error = String((err && err.message) || err);
    state.compute.result = null;
    $('computeStatus').textContent = `Compute query network error: ${state.compute.error}`;
  } finally {
    state.compute.loading = false;
    renderComputeResults();
  }
}

async function rentOffer(offer) {
  if (!offer) return;
  const input = readComputeInput();
  const body = buildComputeRentBody(input, offer);
  state.compute.rentLoading = true;
  state.compute.rent = null;
  $('computeStatus').textContent = `POST ${ENDPOINTS.computeRent} with provider ${offer.provider || 'any'}`;
  renderComputeResults();
  try {
    const res = await fetch(ENDPOINTS.computeRent, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    });
    let text = '';
    try { text = await res.text(); } catch { /* ignore */ }
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch { json = null; }
    const parsed = parseComputeRentResponse({ status: res.status, json, text });
    state.compute.rent = parsed;
    $('computeStatus').textContent = `POST ${ENDPOINTS.computeRent} · HTTP ${res.status} · ${parsed.kind}`;
  } catch (err) {
    state.compute.rent = {
      kind: 'error',
      status: null,
      error: `Network error: ${(err && err.message) || err}`,
      accepts: [],
      rejectedOffers: [],
      quote: null,
      prepaidAlternative: null,
    };
    $('computeStatus').textContent = `Rent network error: ${state.compute.rent.error}`;
  } finally {
    state.compute.rentLoading = false;
    renderComputeResults();
  }
}

function runBuildOnPrepaid(offer) {
  const duration = (offer && offer.duration) ||
    (state.compute.result && state.compute.result.duration) ||
    $('computeDuration').value || 'hour';
  if (['run', 'hour', 'day', 'week', 'month'].includes(duration)) {
    state.build.duration = duration;
    $('buildDuration').value = duration;
  }
  syncBuildFromInputs();
  switchView('build');
  const info = $('buildRunInfo');
  const sel = offer || (state.compute.result && (state.compute.result.selected || (state.compute.result.offers || [])[0]));
  const offerBit = sel ? ` Selected offer ${sel.provider || ''}/${sel.id || ''} priced at ${offerPriceText(sel)}.` : '';
  info.textContent = `Prepaid path: POST ${ENDPOINTS.buildRun} with X-Holosol-Session and duration ${duration}.${offerBit} Enter a prompt and click Generate build.`;
  info.className = 'run-info';
  setBuildStatus('Ready to run on prepaid credits.');
  $('buildPrompt').focus();
}

function endpointRow(label, url) {
  return `<div class="endpoint-row"><span class="ep-label">${esc(label)}</span><span class="ep-url">${esc(url)}</span></div>`;
}

function renderStatusEndpoints() {
  const rows = [
    ['aichat website', ENDPOINTS.aichat],
    ['build canvas page', ENDPOINTS.aichatBuildPage],
    ['models', ENDPOINTS.models],
    ['chat completions', ENDPOINTS.chatCompletions],
    ['build run', ENDPOINTS.buildRun],
    ['build cairn', ENDPOINTS.buildCairn],
    ['rpc health', ENDPOINTS.rpcHealth],
    ['pricing', ENDPOINTS.pricing],
    ['compute good', ENDPOINTS.computeGood],
    ['compute rent', ENDPOINTS.computeRent],
  ];
  $('statusEndpoints').innerHTML = `<h3>Endpoints</h3>${rows.map(([l, u]) => endpointRow(l, u)).join('')}`;
}

function renderStatusKey() {
  $('statusKey').innerHTML = `<h3>Prepaid key</h3>
    <div class="kv">
      <span class="k">state</span><span class="v ${state.key ? 'ok-text' : ''}">${state.key ? 'connected (stored locally)' : 'not connected'}</span>
      <span class="k">header</span><span class="v mono">X-Holosol-Session</span>
      <span class="k">storage</span><span class="v">localStorage key ${esc(LS_KEY)} only. Key value is never rendered.</span>
    </div>
    <div class="status-actions">
      <button class="secondary" data-switch-view="chat" type="button">Open Chat key bar</button>
      ${state.key ? '<button class="secondary" data-disconnect-key type="button">Disconnect key</button>' : ''}
    </div>
    <div class="link-row">
      <button class="secondary" data-external="${esc(ENDPOINTS.aichat)}" type="button">Open aichat.fyi</button>
      <button class="secondary" data-external="${esc(ENDPOINTS.aichatBuildPage)}" type="button">Open /build</button>
    </div>`;
}

function renderStatusHealth() {
  const checks = state.health.checks || [];
  const rows = checks.length
    ? checks.map((c) => `<div class="health-row"><span class="dot ${c.ok ? 'ok' : 'fail'}"></span><div class="health-meta"><div class="health-label">${esc(c.label)}</div><div class="health-detail">${esc(c.detail)}</div></div></div>`).join('')
    : '<div class="run-info muted">No health checks run yet.</div>';
  $('statusHealth').innerHTML = `<h3>Live health checks</h3>
    <div class="offer-sub">${state.health.loading ? 'Running checks...' : (state.health.checkedAt ? `Last checked ${esc(state.health.checkedAt)} · overall ${state.health.ok ? 'pass' : 'fail'}` : 'Pending')}</div>
    ${rows}`;
}

function renderStatusPricing() {
  const p = currentPricing();
  if (!p) {
    $('statusPricing').innerHTML = `<h3>Live pricing</h3><div class="run-info ${state.pricingError ? 'error-text' : 'muted'}">${state.pricingError ? `Pricing error: ${esc(state.pricingError)}` : 'Loading GET /holoio/v1/pricing...'}</div>`;
    return;
  }
  const q = p.quote;
  const rows = [
    ['mode', p.mode],
    ['service', p.service],
    ['micro-USD per credit', p.micro_usd_per_credit],
    ['base / ceiling micro-USD', `${fmt(p.base_micro_usd, '?')} / ${fmt(p.ceiling_micro_usd, '?')}`],
    ['model quote', q ? `${q.model}: ${fmt(q.credits_equiv, '?')} cr, ${fmt(q.effective_price_micro_usd, '?')} micro-USD, paid_events ${fmt(q.paid_events, '?')}` : 'no entry for selected model'],
    ['fallback quote', `${fmt(p.fallback_credits_equiv, '?')} cr, ${fmt(p.fallback_effective_price_micro_usd, '?')} micro-USD`],
    ['models listed', p.models_count],
    ['generated_unix', p.generated_unix],
  ];
  $('statusPricing').innerHTML = `<h3>Live pricing</h3>
    <div class="kv">${rows.map(([k, v]) => `<span class="k">${esc(k)}</span><span class="v">${esc(fmt(v, 'not reported'))}</span>`).join('')}</div>
    ${p.credit_rule ? `<div class="offer-sub">${esc(p.credit_rule)}</div>` : ''}
    <div class="status-actions"><button class="secondary" id="pricingRefreshBtn" type="button">Refresh pricing</button></div>`;
  const btn = $('pricingRefreshBtn');
  if (btn) btn.addEventListener('click', () => loadPricing());
}

function renderStatus() {
  renderStatusEndpoints();
  renderStatusKey();
  renderStatusHealth();
  renderStatusPricing();
}

async function runHealthChecksUI() {
  state.health.loading = true;
  renderStatusHealth();
  renderHeader();
  const result = await runHealthChecks({ fetchImpl: fetch });
  state.health = { loading: false, checks: result.checks, checkedAt: result.checkedAt, ok: result.ok };
  renderStatusHealth();
  renderHeader();
}

function switchView(view) {
  state.view = view;
  document.querySelectorAll('.view').forEach((el) => {
    el.classList.toggle('active', el.id === `view-${view}`);
  });
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === view);
  });
  renderHeader();
  if (view === 'chat') {
    renderChat();
    renderThreads();
  }
  if (view === 'status') renderStatus();
}

function bindEvents() {
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.addEventListener('click', () => switchView(btn.dataset.view));
  });
  $('keyPill').addEventListener('click', () => {
    switchView('chat');
    $('keyInput').focus();
  });

  $('newChatBtn').addEventListener('click', () => {
    const c = newConversation();
    state.conversations.unshift(c);
    state.activeId = c.id;
    saveState();
    switchView('chat');
    renderThreads();
    renderHeader();
    $('inp').focus();
  });

  $('threadSearch').addEventListener('input', renderThreads);
  $('threads').addEventListener('click', (ev) => {
    const del = ev.target.closest('[data-delete-thread]');
    if (del) {
      ev.stopPropagation();
      const id = del.dataset.deleteThread;
      state.conversations = state.conversations.filter((c) => c.id !== id);
      if (!state.conversations.length) state.conversations.push(newConversation());
      if (!state.conversations.find((c) => c.id === state.activeId)) state.activeId = state.conversations[0].id;
      saveState();
      renderThreads();
      renderChat();
      renderHeader();
      return;
    }
    const row = ev.target.closest('[data-thread-id]');
    if (!row) return;
    state.activeId = row.dataset.threadId;
    saveState();
    switchView('chat');
    renderThreads();
    renderHeader();
  });

  $('keySaveBtn').addEventListener('click', () => {
    const value = $('keyInput').value.trim();
    if (!value) {
      showToast('paste a key first');
      $('keyInput').focus();
      return;
    }
    saveKey(value);
    renderKeyBar();
    renderHeader();
    setChatHint();
    showToast('key saved locally');
  });
  $('keyInput').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      $('keySaveBtn').click();
    }
  });
  $('keyDisconnectBtn').addEventListener('click', () => {
    saveKey('');
    renderKeyBar();
    renderHeader();
    setChatHint();
    showToast('key disconnected');
  });

  $('modelSelect').addEventListener('change', () => {
    state.selectedModel = $('modelSelect').value || '';
    renderHeader();
    renderStatusPricing();
    saveState();
  });

  $('inp').addEventListener('input', updateSendState);
  $('inp').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey) {
      ev.preventDefault();
      sendMessage();
    }
  });
  $('send').addEventListener('click', sendMessage);

  let previewTimer = null;
  $('buildTitle').addEventListener('input', () => { syncBuildFromInputs(); renderHeader(); });
  $('buildDuration').addEventListener('change', syncBuildFromInputs);
  $('buildHtml').addEventListener('input', () => {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(() => {
      syncBuildFromInputs();
      renderPreview();
    }, 280);
  });
  $('buildGenerateBtn').addEventListener('click', generateBuild);
  $('buildPrompt').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      generateBuild();
    }
  });
  $('buildE2eBtn').addEventListener('click', runE2EFromUI);
  $('buildPrivateBtn').addEventListener('click', () => shareBuild('private', 'share'));
  $('buildPublicBtn').addEventListener('click', () => shareBuild('public', 'share'));
  $('buildDeployBtn').addEventListener('click', () => shareBuild('public', 'deploy'));
  $('buildCopyBtn').addEventListener('click', () => {
    if ($('buildShareUrl').value) copyText($('buildShareUrl').value);
  });
  $('buildOpenBtn').addEventListener('click', () => {
    if ($('buildShareUrl').value) openExternal($('buildShareUrl').value);
  });
  $('buildLoadBtn').addEventListener('click', () => {
    const value = ($('buildLoadUrl').value || '').trim() || window.location.hash;
    if (!value) {
      setBuildStatus('Paste a shared link or fragment first.');
      return;
    }
    loadSharedFragment(value);
  });
  $('buildLoadUrl').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      $('buildLoadBtn').click();
    }
  });

  $('capChips').addEventListener('click', (ev) => {
    const btn = ev.target.closest('.chip-toggle');
    if (!btn) return;
    btn.classList.toggle('active');
    btn.setAttribute('aria-pressed', btn.classList.contains('active') ? 'true' : 'false');
  });
  $('computeFindBtn').addEventListener('click', loadComputeGood);
  $('computeResults').addEventListener('click', (ev) => {
    const btn = ev.target.closest('[data-action]');
    if (!btn) return;
    const action = btn.dataset.action;
    const idx = Number(btn.dataset.offerIndex);
    const result = state.compute.result;
    const offer = idx >= 0
      ? (result && result.offers ? result.offers[idx] : null)
      : (result && (result.selected || (result.offers && result.offers[0])));
    if (action === 'rent-offer') rentOffer(offer);
    if (action === 'build-prepaid') runBuildOnPrepaid(offer);
  });

  $('healthRunBtn').addEventListener('click', runHealthChecksUI);

  document.addEventListener('click', (ev) => {
    const ext = ev.target.closest('[data-external]');
    if (ext) {
      ev.preventDefault();
      openExternal(ext.dataset.external);
      return;
    }
    const sw = ev.target.closest('[data-switch-view]');
    if (sw) {
      switchView(sw.dataset.switchView);
      return;
    }
    const disc = ev.target.closest('[data-disconnect-key]');
    if (disc) {
      saveKey('');
      renderKeyBar();
      renderHeader();
      renderStatus();
      setChatHint();
      showToast('key disconnected');
    }
  });

  window.addEventListener('hashchange', handleHash);
}

function renderAll() {
  renderKeyBar();
  renderThreads();
  renderModelSelect();
  setChatHint();
  renderBuild();
  renderComputeResults();
  renderStatus();
  renderHeader();
  renderChat();
  updateSendState();
}

loadStorage();
bindEvents();
renderAll();
loadModels();
loadPricing();
runHealthChecksUI();
handleHash();
