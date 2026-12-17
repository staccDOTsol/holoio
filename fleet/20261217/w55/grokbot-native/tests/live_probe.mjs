import { spawnSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const WORKER_ROOT = path.resolve(ROOT, '..');
const OUT_FILE = path.join(WORKER_ROOT, 'results', 'grokbot_native_ui.json');
const TIMEOUT_MS = 30000;

const ENDPOINTS = {
  buildPage: 'https://aichat.fyi/build',
  models: 'https://aichat.fyi/v1/models',
  buildRun: 'https://aichat.fyi/api/build/run',
  buildCairn: 'https://aichat.fyi/api/build/cairn',
  pricing: 'https://rpc.holosol.xyz/holoio/v1/pricing',
  computeGood: 'https://rpc.holosol.xyz/holoio/v1/compute/good',
  computeRent: 'https://rpc.holosol.xyz/holoio/v1/compute/rent',
  health: 'https://rpc.holosol.xyz/health',
};

function parseJson(text) {
  try { return JSON.parse(text); } catch { return null; }
}

async function request(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  const text = await res.text();
  return { status: res.status, ok: res.ok, text, json: parseJson(text), headers: res.headers };
}

function record(id, description, ok, status, detail, extra = {}) {
  return { id, description, ok: Boolean(ok), status: status ?? null, detail, ...extra };
}

async function main() {
  const checks = [];

  try {
    const r = await request(ENDPOINTS.buildPage);
    const hasDropdown = r.text.includes('buildDropdownBtn');
    const hasSheet = r.text.includes('buildSheet');
    const hasGenerate = r.text.includes('buildGenerateBtn');
    checks.push(record(
      'build_page',
      'GET https://aichat.fyi/build returns 200 with buildDropdownBtn and canvas UI',
      r.status === 200 && hasDropdown && hasSheet && hasGenerate,
      r.status,
      `HTTP ${r.status}, bytes ${r.text.length}, buildDropdownBtn ${hasDropdown}, buildSheet ${hasSheet}, buildGenerateBtn ${hasGenerate}`
    ));
  } catch (err) {
    checks.push(record('build_page', 'GET https://aichat.fyi/build', false, null, String(err && err.message || err)));
  }

  try {
    const r = await request(ENDPOINTS.models);
    const data = Array.isArray(r.json && r.json.data) ? r.json.data : [];
    const sample = data.slice(0, 5).map((m) => m.id);
    checks.push(record(
      'models',
      'GET https://aichat.fyi/v1/models returns model list',
      r.status === 200 && data.length > 0,
      r.status,
      `HTTP ${r.status}, models ${data.length}, sample ${sample.join(', ')}`,
      { model_count: data.length }
    ));
  } catch (err) {
    checks.push(record('models', 'GET https://aichat.fyi/v1/models', false, null, String(err && err.message || err)));
  }

  try {
    const r = await request(ENDPOINTS.pricing);
    const mode = r.json && r.json.mode;
    const modelCount = r.json && r.json.models ? Object.keys(r.json.models).length : 0;
    checks.push(record(
      'pricing',
      'GET https://rpc.holosol.xyz/holoio/v1/pricing reports mode scoped_bonding_curve',
      r.status === 200 && mode === 'scoped_bonding_curve',
      r.status,
      `HTTP ${r.status}, mode ${mode}, models ${modelCount}, micro_usd_per_credit ${r.json && r.json.micro_usd_per_credit}`,
      { mode, models: modelCount }
    ));
  } catch (err) {
    checks.push(record('pricing', 'GET pricing', false, null, String(err && err.message || err)));
  }

  try {
    const r = await request(`${ENDPOINTS.computeGood}?duration=day`);
    const offers = Array.isArray(r.json && r.json.offers) ? r.json.offers : [];
    const selected = r.json && r.json.selected;
    checks.push(record(
      'compute_good_default',
      'GET compute/good default duration day returns ranked offer and selected quote',
      r.status === 200 && offers.length >= 1 && Boolean(selected),
      r.status,
      `HTTP ${r.status}, offers ${offers.length}, selected ${selected ? `${selected.provider}/${selected.id} $${selected.price_usd}/${selected.duration}` : 'none'}`,
      { offers: offers.length, selected: selected ? { id: selected.id, provider: selected.provider, price_usd: selected.price_usd, duration: selected.duration } : null }
    ));
  } catch (err) {
    checks.push(record('compute_good_default', 'GET compute/good default', false, null, String(err && err.message || err)));
  }

  try {
    const url = `${ENDPOINTS.computeGood}?duration=hour&capability=gpu&min_vram_gb=24`;
    const r = await request(url);
    const offers = Array.isArray(r.json && r.json.offers) ? r.json.offers : [];
    const rejected = Array.isArray(r.json && r.json.rejected_offers) ? r.json.rejected_offers : [];
    const reasons = rejected.flatMap((x) => Array.isArray(x.reasons) ? x.reasons : []);
    checks.push(record(
      'compute_good_filter_gpu',
      'GET compute/good capability=gpu&min_vram_gb=24 returns rejection reasons when no GPU offer fits',
      r.status === 200 && offers.length === 0 && rejected.length > 0 && reasons.includes('capability:gpu'),
      r.status,
      `HTTP ${r.status}, offers ${offers.length}, rejected ${rejected.length}, reasons ${reasons.join(', ')}`,
      { offers: offers.length, rejected: rejected.length, reasons }
    ));
  } catch (err) {
    checks.push(record('compute_good_filter_gpu', 'GET compute/good gpu filter', false, null, String(err && err.message || err)));
  }

  try {
    const url = `${ENDPOINTS.computeGood}?duration=hour&capability=build,preview`;
    const r = await request(url);
    const offers = Array.isArray(r.json && r.json.offers) ? r.json.offers : [];
    const matched = offers.some((o) => Array.isArray(o.capabilities) && o.capabilities.includes('build') && o.capabilities.includes('preview'));
    checks.push(record(
      'compute_good_filter_build_preview',
      'GET compute/good capability=build,preview matches the native build isolate offer',
      r.status === 200 && offers.length >= 1 && matched,
      r.status,
      `HTTP ${r.status}, offers ${offers.length}, matched build+preview ${matched}`,
      { offers: offers.length }
    ));
  } catch (err) {
    checks.push(record('compute_good_filter_build_preview', 'GET compute/good build,preview filter', false, null, String(err && err.message || err)));
  }

  try {
    const r = await request(ENDPOINTS.computeRent, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ duration: 'week', capability: ['build'], resource: [] }),
    });
    const accepts = Array.isArray(r.json && r.json.accepts) ? r.json.accepts : [];
    const quote = r.json && r.json.quote;
    checks.push(record(
      'compute_rent_quote',
      'POST compute/rent week build returns 402 x402 accepts quote',
      r.status === 402 && accepts.length >= 1 && Boolean(quote),
      r.status,
      `HTTP ${r.status}, accepts ${accepts.length}, quote ${quote ? `${quote.id} $${quote.price_usd}/${quote.duration}` : 'none'}`,
      { accepts: accepts.length }
    ));
  } catch (err) {
    checks.push(record('compute_rent_quote', 'POST compute/rent week build', false, null, String(err && err.message || err)));
  }

  try {
    const r = await request(ENDPOINTS.computeRent, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ duration: 'month', capability: ['gpu'], min_vram_gb: 24 }),
    });
    const rejected = Array.isArray(r.json && r.json.rejected_offers) ? r.json.rejected_offers : [];
    checks.push(record(
      'compute_rent_no_match',
      'POST compute/rent month gpu returns 503 no_compute_offer_matches_capability_resources',
      r.status === 503 && r.json && r.json.error === 'no_compute_offer_matches_capability_resources' && rejected.length > 0,
      r.status,
      `HTTP ${r.status}, error ${r.json && r.json.error}, rejected ${rejected.length}`,
      { rejected: rejected.length }
    ));
  } catch (err) {
    checks.push(record('compute_rent_no_match', 'POST compute/rent month gpu', false, null, String(err && err.message || err)));
  }

  try {
    const r = await request(ENDPOINTS.buildRun, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ prompt: 'probe no key', title: 'probe', duration: 'run' }),
    });
    const errorCode = r.json && r.json.error;
    checks.push(record(
      'build_run_no_key',
      'POST /api/build/run without key returns 402 build_compute_requires_prepaid_key',
      r.status === 402 && errorCode === 'build_compute_requires_prepaid_key',
      r.status,
      `HTTP ${r.status}, error ${errorCode}, message ${r.json && r.json.message}`,
      { error: errorCode }
    ));
  } catch (err) {
    checks.push(record('build_run_no_key', 'POST /api/build/run no key', false, null, String(err && err.message || err)));
  }

  try {
    const r = await request(ENDPOINTS.buildCairn, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        build_id: `b-probe-${Date.now()}`,
        title: 'probe',
        html: '<!doctype html><html><head><title>probe</title></head><body><p>probe</p></body></html>',
        visibility: 'public',
        action: 'share',
        e2e: { ok: true, checks: { title: true, body: true, interactive: 0 }, passed: 2, total: 3 },
        use_cairn: false,
      }),
    });
    checks.push(record(
      'build_cairn_off',
      'POST /api/build/cairn with use_cairn false returns ok true and cairn_used false',
      r.status === 200 && r.json && r.json.ok === true && r.json.cairn_used === false && r.json.reason === 'cairn_optional_off',
      r.status,
      `HTTP ${r.status}, ok ${r.json && r.json.ok}, cairn_used ${r.json && r.json.cairn_used}, reason ${r.json && r.json.reason}`,
      { reason: r.json && r.json.reason }
    ));
  } catch (err) {
    checks.push(record('build_cairn_off', 'POST /api/build/cairn use_cairn false', false, null, String(err && err.message || err)));
  }

  try {
    const r = await request(ENDPOINTS.health);
    checks.push(record(
      'rpc_health',
      'GET https://rpc.holosol.xyz/health returns JSON',
      r.status === 200 && r.json && typeof r.json === 'object',
      r.status,
      `HTTP ${r.status}, json ${Boolean(r.json)}`
    ));
  } catch (err) {
    checks.push(record('rpc_health', 'GET rpc /health', false, null, String(err && err.message || err)));
  }

  const syntaxFiles = [
    'main.js',
    'preload.js',
    'server.mjs',
    'app/core.mjs',
    'app/app.js',
    'tests/core.test.mjs',
    'tests/server.test.mjs',
    'tests/live_probe.mjs',
  ];
  const syntaxChecks = syntaxFiles.map((rel) => {
    const full = path.join(ROOT, rel);
    const res = spawnSync(process.execPath, ['--check', full], { encoding: 'utf8' });
    return { file: rel, ok: res.status === 0, detail: res.status === 0 ? 'node --check ok' : (res.stderr || '').trim().slice(0, 400) };
  });
  const syntaxOk = syntaxChecks.every((c) => c.ok);

  const testRes = spawnSync(
    process.execPath,
    ['--test', '--test-reporter=tap', path.join(ROOT, 'tests/core.test.mjs'), path.join(ROOT, 'tests/server.test.mjs')],
    { cwd: ROOT, encoding: 'utf8', timeout: 120000 }
  );
  const testOut = `${testRes.stdout || ''}\n${testRes.stderr || ''}`;
  const passMatch = testOut.match(/# pass (\d+)/);
  const failMatch = testOut.match(/# fail (\d+)/);
  const testsMatch = testOut.match(/# tests (\d+)/);
  const unit = {
    ok: testRes.status === 0 && Boolean(passMatch) && Number(passMatch[1]) > 0 && Number(failMatch ? failMatch[1] : 0) === 0,
    exit_code: testRes.status,
    tests: testsMatch ? Number(testsMatch[1]) : null,
    pass: passMatch ? Number(passMatch[1]) : null,
    fail: failMatch ? Number(failMatch[1]) : null,
    output_tail: testRes.status === 0 ? '' : testOut.slice(-2000),
  };

  const liveAll = checks.every((c) => c.ok);
  const allChecksTrue = liveAll && syntaxOk && unit.ok;

  const result = {
    worker: 'w55_grokbot_native_ui',
    generated_at: new Date().toISOString(),
    node: process.version,
    platform: `${process.platform} ${process.arch}`,
    checks,
    live_checks_passed: checks.filter((c) => c.ok).length,
    live_checks_total: checks.length,
    live_all_checks_true: liveAll,
    syntax_checks: syntaxChecks,
    syntax_all_ok: syntaxOk,
    unit_tests: unit,
    all_checks_true: allChecksTrue,
    honest_limits: [
      'Electron app not launched headless in this environment; renderer UI verified by static server, node --check, unit tests and live API probes only.',
      'No paid chat or /api/build/run E2E without a prepaid Holosol key; the 402 gate is verified live and the billing path is not exercised.',
      'electron-builder installers (mac dmg arm64/x64, win nsis arm64/x64, linux AppImage arm64/x64) were not built here; target config is checked statically.',
      'No browser screenshot captured; the Grok Bot dark aesthetic is verified from CSS tokens (#262626 assistant pills, #57575c user pills, pill input bar) and source structure.',
      'Live /api/build/cairn verified with use_cairn false only; public cairn publishing with use_cairn true was not repeated to avoid posting test cairns.',
      'Live compute offer availability depends on registry state at probe time; absent GPU or container offers are reported as rejected reasons.',
    ],
    notes: {
      endpoints: ENDPOINTS,
      source_root: ROOT,
      test_files: syntaxFiles,
    },
  };

  mkdirSync(path.dirname(OUT_FILE), { recursive: true });
  writeFileSync(OUT_FILE, JSON.stringify(result, null, 2) + '\n');
  console.log(JSON.stringify({
    out: OUT_FILE,
    live_checks_passed: result.live_checks_passed,
    live_checks_total: result.live_checks_total,
    syntax_all_ok: syntaxOk,
    unit_tests: { ok: unit.ok, tests: unit.tests, pass: unit.pass, fail: unit.fail },
    all_checks_true: allChecksTrue,
  }, null, 2));
  if (!allChecksTrue) process.exitCode = 1;
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
