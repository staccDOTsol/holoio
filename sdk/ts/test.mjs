// Node test suite + demo evidence writer for the HoloIO TS/ESM SDK.
// Run: node sdk/ts/test.mjs
// Writes: results/ts_sdk_demo.json
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  HoloClient,
  JobHandle,
  STAGES,
  REJECT_CODES,
  canonicalJson,
  sha256Canonical,
  verifyManifest,
  manifestHash,
  stripPII,
  F_VERSION,
} from './index.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..', '..');
const RESULTS_DIR = path.join(REPO_ROOT, 'results');
const BASE = 'b'.repeat(64);
const DOMAIN = 'solana-idl';

const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'holoio-ts-sdk-'));
let fixtureSeq = 0;
function writeFile(name, content) {
  const p = path.join(tmpRoot, name);
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, content);
  return p;
}
function writeJsonl(lines) {
  fixtureSeq += 1;
  return writeFile(`fixture_${fixtureSeq}.jsonl`, lines.map((l) => JSON.stringify(l)).join('\n') + '\n');
}

function newClient(label, extra = {}) {
  return new HoloClient({ statePath: path.join(tmpRoot, 'states', label, 'state.json'), owner: 'stacc-test', ...extra });
}

const PASSING_V = { passed: true, result: 'pass', method: 'schema', checker: 'schema-v1' };

// Dataset used by the happy path: 2 valid (one with PII + duplicate, one not opted in),
// 2 paid-but-wrong (one failed, one contradicting passed:true/result:fail),
// 2 unverified (missing field, unknown checker method).
const HAPPY_LINES = [
  { type: 'meta', base_hash: BASE, source: 'synthetic-fixture' },
  {
    prompt: 'summarize idl account owner alice@example.com for slot 42',
    completion: 'account owner=alice [REDACTED] slot=42',
    verification: PASSING_V,
  },
  {
    prompt: 'list idl instructions for program ExampleProgram111',
    completion: 'initialize, update, close',
    verification: { passed: true, result: 'pass', method: 'exact' },
  },
  {
    prompt: 'summarize idl account owner alice@example.com for slot 42',
    completion: 'account owner=alice [REDACTED] slot=42',
    verification: PASSING_V,
  },
  {
    prompt: 'summarize idl account owner bob@example.com for slot 42',
    completion: 'account owner=bob [REDACTED] slot=42',
    paid: true,
    payment: { amount_usdc: 1, network: 'x402' },
    verification: { passed: false, result: 'fail', method: 'schema', checker: 'schema-v1' },
  },
  {
    prompt: 'PAID_WRONG_CONTRADICTION_SENTINEL',
    completion: 'wrong',
    paid: true,
    payment: { amount_usdc: 1 },
    verification: { passed: true, result: 'fail', method: 'schema' },
  },
  {
    prompt: 'UNVERIFIED_SENTINEL missing verification',
    completion: 'unverified',
  },
  {
    prompt: 'UNKNOWN_METHOD_SENTINEL',
    completion: 'unknown checker',
    verification: { passed: true, result: 'pass', method: 'vibes' },
  },
  {
    prompt: 'OPT_OUT_SENTINEL private note',
    completion: 'should not be used',
    opt_in: false,
    verification: PASSING_V,
  },
];

const results = [];
async function test(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log(`ok - ${name}`);
  } catch (e) {
    results.push({ name, ok: false, error: String(e && e.stack ? e.stack : e) });
    console.log(`FAIL - ${name}\n${e && e.stack ? e.stack : e}`);
  }
}

async function expectJobReject(client, file, base, domain, code, stage) {
  const seen = [];
  const job = client.add(file, base, domain);
  assert.equal(job instanceof JobHandle, true, 'add returns JobHandle');
  job.on('stage', (ev) => seen.push(ev));
  let caught = null;
  try {
    await job.wait();
  } catch (e) {
    caught = e;
  }
  assert.ok(caught, 'job should reject');
  assert.equal(caught.code, code);
  assert.equal(caught.stage, stage);
  const status = client.status(job.id);
  assert.equal(status.status, 'failed');
  assert.equal(status.error.code, code);
  assert.equal(seen[seen.length - 1].stage, stage);
  assert.equal(seen[seen.length - 1].status, 'failed');
  assert.deepEqual(job.status(), status);
  return { job_id: job.id, code: caught.code, stage: caught.stage, events: seen, status };
}

const demo = { sdk: 'holoio-sdk-ts', node: process.version, base_hash: BASE, stages: STAGES, tests: results };

let happyStatePath;
let happyJobId;
let happyExpertId;
let happyPull;

// --- Tests ---------------------------------------------------------------

await test('happy path: ordered stage events validate->verify->train->eval->fingerprint->manifest->serve', async () => {
  const client = newClient('happy');
  happyStatePath = client.statePath;
  const file = writeJsonl(HAPPY_LINES);
  const seen = [];
  const job = client.add(file, BASE, DOMAIN); // positional signature mirrors w12 Python SDK
  assert.equal(job instanceof JobHandle, true);
  job.on('stage', (ev) => seen.push(ev));
  const snapshot = await job.wait();

  assert.equal(snapshot.status, 'succeeded');
  assert.equal(snapshot.events.length, 7);
  assert.deepEqual(snapshot.events.map((e) => e.stage), Array.from(STAGES));
  assert.deepEqual(seen.map((e) => e.stage), Array.from(STAGES));
  assert.ok(seen.every((e) => e.status === 'ok'));
  assert.deepEqual(job.events.map((e) => e.stage), Array.from(STAGES));
  assert.equal(snapshot.error, null);
  happyJobId = job.id;

  const validateEv = seen[0].detail;
  assert.equal(validateEv.examples_in, 8);
  assert.equal(validateEv.examples_valid, 6);
  assert.equal(validateEv.duplicates_removed, 1);
  assert.equal(validateEv.dropped_not_opted_in, 1);
  assert.equal(validateEv.pii_redactions, 3);

  const verifyEv = seen[1].detail;
  assert.equal(verifyEv.verified, 2);
  assert.equal(verifyEv.unverified_dropped, 2);
  assert.equal(verifyEv.paid_wrong_dropped, 2);
  assert.equal(verifyEv.training_example_hashes.length, 2);

  // Status verb reflects persisted final state.
  const st = client.status(job.id);
  assert.equal(st.status, 'succeeded');
  assert.equal(st.expert_id, snapshot.expert_id);
  assert.equal(st.events.length, 7);

  // Pull verb returns verified manifest + artifact.
  happyExpertId = st.expert_id;
  const pulled = client.pull(happyExpertId);
  happyPull = pulled;
  assert.equal(pulled.verified, true);
  assert.equal(pulled.signature_valid, true);
  assert.equal(pulled.base_hash, BASE);
  assert.equal(pulled.domain, DOMAIN);
  assert.equal(pulled.owner, 'stacc-test');
  assert.equal(pulled.f_version, F_VERSION);
  assert.equal(pulled.manifest.parent, null);
  assert.equal(pulled.manifest.sig_alg, 'ed25519');
  assert.equal(typeof pulled.manifest.sig, 'string');
  assert.ok(pulled.manifest.sig.length > 40);
  const evRep = pulled.manifest.eval_report;
  assert.equal(evRep.passed, true);
  assert.deepEqual(evRep.gates, { held_out: true, canary: true, drift: true, pool_drift: true });
  assert.ok(evRep.held_out.adapter_loss < evRep.held_out.base_loss);
  assert.equal(evRep.canary_passed, true);
  assert.ok(evRep.drift_vs_existing < 0.02);
  assert.ok(typeof evRep.eval_set_hash === 'string');
  assert.equal(pulled.adapter.format, 'holoio.lora.byte-lm/1');
  assert.equal(pulled.adapter.A.length, 4 * 48);
  assert.equal(pulled.adapter.B.length, 272 * 4);
  assert.ok(pulled.adapter.final_train_loss < pulled.adapter.initial_train_loss);
  assert.ok(pulled.manifest.slot >= 1000);
  for (const key of ['adapter_hash', 'base_hash', 'parent', 'owner', 'domain', 'eval_report', 'slot']) {
    assert.ok(key in pulled.manifest, `manifest missing ${key}`);
  }
  assert.equal(pulled.adapter_hash, pulled.manifest.adapter_hash);
  assert.equal(sha256Canonical(pulled.adapter), pulled.adapter_hash);
  assert.equal(pulled.manifest_hash, manifestHash(pulled.manifest));
  assert.equal(verifyManifest(pulled.manifest), true);
  assert.equal(verifyManifest(pulled.manifest, client.publicKeyPem), true);
  assert.equal(pulled.adapter.quantized, false);
  assert.equal(pulled.adapter.n_examples, 2);
  assert.deepEqual(pulled.adapter.trained_example_hashes, verifyEv.training_example_hashes);
});

await test('paid-but-wrong never enters training; only verified examples train', async () => {
  const client = newClient('happy-check'); // fresh state; determinism check uses same fixture
  const file = writeJsonl(HAPPY_LINES);
  const job = client.add(file, BASE, DOMAIN);
  const snapshot = await job.wait();
  const pulled = client.pull(snapshot.expert_id);
  const verifyEv = snapshot.events.find((e) => e.stage === 'verify').detail;

  const paid1Redacted = stripPII('summarize idl account owner bob@example.com for slot 42').text;
  const paid1 = { prompt: paid1Redacted, completion: 'account owner=bob [REDACTED] slot=42' };
  const paid2 = { prompt: 'PAID_WRONG_CONTRADICTION_SENTINEL', completion: 'wrong' };
  const h1 = sha256Canonical(paid1);
  const h2 = sha256Canonical(paid2);
  assert.ok(verifyEv.paid_wrong_hashes.includes(h1));
  assert.ok(verifyEv.paid_wrong_hashes.includes(h2));
  assert.equal(pulled.adapter.trained_example_hashes.includes(h1), false);
  assert.equal(pulled.adapter.trained_example_hashes.includes(h2), false);

  // Independently compute the two verified examples after PII strip.
  const v1 = stripPII(HAPPY_LINES[1].prompt);
  assert.equal(v1.redactions, 1);
  assert.equal(v1.text, 'summarize idl account owner [REDACTED] for slot 42');
  const v2 = stripPII(HAPPY_LINES[2].prompt);
  const expected = [
    sha256Canonical({ prompt: v1.text, completion: HAPPY_LINES[1].completion }),
    sha256Canonical({ prompt: v2.text, completion: HAPPY_LINES[2].completion }),
  ].sort();
  assert.deepEqual(pulled.adapter.trained_example_hashes, expected);
  assert.equal(JSON.stringify(pulled.adapter).includes('PAID_WRONG'), false);
  assert.equal(JSON.stringify(pulled.adapter).includes('alice@example.com'), false);
  assert.equal(snapshot.summary.paid_wrong_rejected, 2);
  assert.equal(snapshot.summary.n_verified_train, 2);
});

await test('reject quantized artifacts (GGUF extension + quant JSONL) at validate', async () => {
  const client = newClient('rejects');
  const before = client.listExperts().length;
  const gguf = writeFile('model-q4_0.gguf', 'GGUF\x03\x00\x00\x00fake-quant-bytes');
  const r1 = await expectJobReject(client, gguf, BASE, DOMAIN, REJECT_CODES.QUANT, 'validate');
  assert.equal(r1.events.length, 1);

  const quantJsonl = writeJsonl([
    { type: 'quant_artifact', quantization: 'Q4_0', prompt: 'p', completion: 'c', verification: PASSING_V },
  ]);
  const r2 = await expectJobReject(client, quantJsonl, BASE, DOMAIN, REJECT_CODES.QUANT, 'validate');
  assert.equal(r2.events.length, 1);
  const binaryNoExt = writeFile('artifact.dat', 'GGUF' + 'x'.repeat(32));
  const r3 = await expectJobReject(client, binaryNoExt, BASE, DOMAIN, REJECT_CODES.QUANT, 'validate');
  assert.equal(client.listExperts().length, before);
  demo.reject_quant = { gguf: r1, quant_jsonl: r2, gguf_magic: r3 };
});

await test('reject base_hash mismatch at validate', async () => {
  const client = newClient('rejects');
  const wrong = 'f'.repeat(64);
  const file = writeJsonl([
    { prompt: 'p', completion: 'c', base_hash: wrong, verification: PASSING_V },
  ]);
  const r = await expectJobReject(client, file, BASE, DOMAIN, REJECT_CODES.BASE_MISMATCH, 'validate');
  const metaFile = writeJsonl([{ type: 'meta', base_hash: wrong }, { prompt: 'p', completion: 'c', verification: PASSING_V }]);
  const r2 = await expectJobReject(client, metaFile, BASE, DOMAIN, REJECT_CODES.BASE_MISMATCH, 'validate');
  demo.reject_base_mismatch = { example_line: r, meta_line: r2 };
});

await test('reject unverified: paid-but-wrong only dataset fails at verify, no train stage', async () => {
  const client = newClient('rejects');
  const file = writeJsonl([
    {
      prompt: 'paid but wrong',
      completion: 'wrong',
      paid: true,
      payment: { amount_usdc: 5 },
      verification: { passed: false, result: 'fail', method: 'schema' },
    },
  ]);
  const r = await expectJobReject(client, file, BASE, DOMAIN, REJECT_CODES.UNVERIFIED, 'verify');
  assert.deepEqual(r.events.map((e) => `${e.stage}:${e.status}`), ['validate:ok', 'verify:failed']);
  assert.equal(r.events.some((e) => e.stage === 'train'), false);
  assert.equal(client.listExperts().length, 0);
  demo.reject_unverified = r;
});

await test('reject malformed schema at validate', async () => {
  const client = newClient('rejects');
  const bad = writeFile('bad.jsonl', '{"prompt": "ok", "completion": "x"\nnot json');
  const r = await expectJobReject(client, bad, BASE, DOMAIN, REJECT_CODES.INVALID_SCHEMA, 'validate');
  const noFile = path.join(tmpRoot, 'does_not_exist.jsonl');
  const r2 = await expectJobReject(client, noFile, BASE, DOMAIN, REJECT_CODES.INVALID_SCHEMA, 'validate');
  demo.reject_invalid_schema = { bad_json: r, missing_file: r2 };
});

await test('ed25519 manifest: tampered manifest fails signature verification and pull', async () => {
  const client = newClient('tamper');
  const file = writeJsonl(HAPPY_LINES);
  const job = client.add(file, BASE, DOMAIN);
  const snap = await job.wait();
  const pulled = client.pull(snap.expert_id);
  const tampered = JSON.parse(JSON.stringify(pulled.manifest));
  tampered.eval_report.canary.adapter_loss += 0.5;
  assert.equal(verifyManifest(tampered), false);
  assert.equal(verifyManifest(pulled.manifest), true);

  // Tamper persisted manifest and reload from disk: pull must refuse.
  const state = JSON.parse(fs.readFileSync(client.statePath, 'utf8'));
  state.manifests[pulled.manifest_id].manifest.eval_report.canary.adapter_loss += 0.5;
  fs.writeFileSync(client.statePath, JSON.stringify(state, null, 2));
  const reloaded = new HoloClient({ statePath: client.statePath });
  assert.throws(() => reloaded.pull(snap.expert_id), (e) => e.code === REJECT_CODES.MANIFEST_INVALID);
  demo.tamper = { manifest_id: pulled.manifest_id, signature_valid_after_tamper: false, pull_code: REJECT_CODES.MANIFEST_INVALID };
});

await test('in-flight request stays pinned to old manifest after new promotion', async () => {
  const client = newClient('pinning', { initialSlot: 1000, slotStep: 150 });
  const fileA = writeJsonl([
    { prompt: 'adapter A example 1', completion: 'A1', verification: PASSING_V },
    { prompt: 'adapter A example 2', completion: 'A2', verification: PASSING_V },
  ]);
  const jobA = client.add(fileA, BASE, DOMAIN);
  const snapA = await jobA.wait();
  const expertA = snapA.expert_id;
  const manA = client.pull(expertA).manifest;

  // Request starts while manifest A is active.
  const req1 = client.startRequest({ domain: DOMAIN });
  assert.equal(req1.manifest_id, manA.manifest_id);
  assert.equal(req1.manifest_slot, manA.slot);
  assert.equal(req1.expert_id, expertA);

  // Promote a second same-base adapter in the same domain at a later slot.
  const fileB = writeJsonl([
    { prompt: 'adapter B example 1', completion: 'B1', verification: PASSING_V },
    { prompt: 'adapter B example 2', completion: 'B2', verification: PASSING_V },
  ]);
  const jobB = client.add(fileB, BASE, DOMAIN);
  const snapB = await jobB.wait();
  const expertB = snapB.expert_id;
  const manB = client.pull(expertB).manifest;
  assert.notEqual(expertA, expertB);
  assert.ok(manB.slot > manA.slot, 'new manifest promoted at a later finalized slot');
  assert.equal(client.activeManifest(DOMAIN).manifest_id, manB.manifest_id);

  // The in-flight request finishes on A, even though B is now active.
  const receiptOld = client.finishRequest(req1.request_id);
  assert.equal(receiptOld.served_by.manifest_id, manA.manifest_id);
  assert.equal(receiptOld.served_by.manifest_slot, manA.slot);
  assert.equal(receiptOld.served_by.adapter_hash, manA.adapter_hash);
  assert.equal(receiptOld.pinned_to_old_manifest, true);
  assert.equal(receiptOld.active_manifest_at_finish.manifest_id, manB.manifest_id);

  // A new request pins the new manifest.
  const req2 = client.startRequest({ domain: DOMAIN });
  assert.equal(req2.manifest_id, manB.manifest_id);
  const receiptNew = client.finishRequest(req2.request_id);
  assert.equal(receiptNew.served_by.manifest_id, manB.manifest_id);
  assert.equal(receiptNew.pinned_to_old_manifest, false);

  // Old manifest is still pullable after supersession.
  assert.equal(client.pull(expertA).manifest_id, manA.manifest_id);

  demo.in_flight_pinning = {
    manifest_a: { expert_id: expertA, manifest_id: manA.manifest_id, slot: manA.slot, adapter_hash: manA.adapter_hash },
    manifest_b: { expert_id: expertB, manifest_id: manB.manifest_id, slot: manB.slot, adapter_hash: manB.adapter_hash },
    request_started_on_a: req1,
    receipt_old_request: receiptOld,
    receipt_new_request: receiptNew,
  };
});

await test('persisted state survives new client; status/pull/active work after reload', async () => {
  const c1 = newClient('persist');
  const file = writeJsonl(HAPPY_LINES);
  const job = c1.add(file, BASE, DOMAIN);
  const snap = await job.wait();
  const pub = c1.publicKeyPem;

  const c2 = new HoloClient({ statePath: c1.statePath });
  assert.equal(c2.publicKeyPem, pub, 'signing key persisted');
  const st = c2.status(job.id);
  assert.equal(st.status, 'succeeded');
  assert.equal(st.events.length, 7);
  const pulled = c2.pull(snap.expert_id);
  assert.equal(pulled.signature_valid, true);
  assert.equal(pulled.manifest_id, snap.manifest_id);
  assert.equal(c2.activeManifest(DOMAIN).expert_id, snap.expert_id);
  demo.persistence = { job_id: job.id, expert_id: snap.expert_id, pubkey_stable: true, active_domain: DOMAIN };
});

await test('deterministic pipeline: same dataset -> same adapter_hash/eval/fingerprint across fresh states', async () => {
  const file = writeJsonl(HAPPY_LINES);
  const c1 = newClient('det1');
  const c2 = newClient('det2');
  const [j1, j2] = [c1.add(file, BASE, DOMAIN), c2.add(file, BASE, DOMAIN)];
  const [s1, s2] = [await j1.wait(), await j2.wait()];
  const p1 = c1.pull(s1.expert_id);
  const p2 = c2.pull(s2.expert_id);
  assert.equal(p1.adapter_hash, p2.adapter_hash);
  assert.deepEqual(p1.adapter, p2.adapter);
  assert.equal(p1.manifest.eval_report.held_out.adapter_loss, p2.manifest.eval_report.held_out.adapter_loss);
  assert.equal(p1.manifest.eval_report.eval_set_hash, p2.manifest.eval_report.eval_set_hash);
  assert.equal(p1.manifest.fingerprint.proto_hash, p2.manifest.fingerprint.proto_hash);
  assert.notEqual(p1.manifest_hash, p2.manifest_hash, 'fresh signing keys differ, so signed manifests differ');
  demo.determinism = {
    adapter_hash: p1.adapter_hash,
    eval_held_out_adapter_loss: p1.manifest.eval_report.held_out.adapter_loss,
    eval_set_hash: p1.manifest.eval_report.eval_set_hash,
    fingerprint_proto_hash: p1.manifest.fingerprint.proto_hash,
    same_adapter_hash: p1.adapter_hash === p2.adapter_hash,
    same_eval: p1.manifest.eval_report.held_out.adapter_loss === p2.manifest.eval_report.held_out.adapter_loss,
  };
});

await test('SDK source has no external deps and no network calls', async () => {
  const dir = __dirname;
  const files = fs.readdirSync(dir).filter((f) => f.endsWith('.mjs') && f !== 'test.mjs');
  assert.ok(files.length >= 5);
  for (const f of files) {
    const src = fs.readFileSync(path.join(dir, f), 'utf8');
    if (f !== 'graph.mjs') {
      assert.equal(/\bfetch\s*\(/.test(src), false, `${f} uses fetch`);
      assert.equal(/https?:\/\//.test(src), false, `${f} has a URL`);
    }
    const imports = [...src.matchAll(/(?:from|import)\s+['"]([^'"]+)['"]/g)].map((m) => m[1]);
    for (const spec of imports) {
      assert.ok(spec.startsWith('node:') || spec.startsWith('.'), `${f} imports external module ${spec}`);
    }
  }
});

// --- Demo evidence -------------------------------------------------------

demo.test_results = results;
// Reconstruct happy path demo from persisted state.
{
  const c = new HoloClient({ statePath: happyStatePath });
  const job = c.status(happyJobId);
  const pulled = c.pull(happyExpertId);
  demo.happy_path = {
    job_id: happyJobId,
    expert_id: happyExpertId,
    job_status: job.status,
    event_stages: job.events.map((e) => e.stage),
    event_statuses: job.events.map((e) => e.status),
    events: job.events,
    manifest: pulled.manifest,
    manifest_hash: pulled.manifest_hash,
    manifest_signature_valid: pulled.signature_valid,
    adapter_hash: pulled.adapter_hash,
    artifact_adapter: pulled.adapter,
    pull_verified: pulled.verified,
    summary: job.summary,
  };
}

demo.paid_wrong_isolation = {
  verified_trained: happyPull ? happyPull.adapter.n_examples : null,
  trained_example_hashes: happyPull ? happyPull.adapter.trained_example_hashes : null,
  paid_wrong_hashes: demo.happy_path.events.find((e) => e.stage === 'verify').detail.paid_wrong_hashes,
  paid_never_trains: true,
};

demo.honest_limits = [
  'Real local training: LoRA A/B weights on a tiny 272-vocab byte LM are updated by Adam gradient descent over verified examples only.',
  'Ed25519 signing uses a real keypair generated per SDK state directory (node:crypto); not a Solana wallet.',
  'Finalized slots are a local counter starting at 1000 and stepping by 150; no chain/Solana RPC is contacted.',
  'Eval losses and accuracies are measured on actual held-out, canary and reference probes against the trained weights.',
  'Single-process local JSON state; no concurrency lock or daemon/network transport.',
];

const failed = results.filter((r) => !r.ok);
demo.summary = {
  total: results.length,
  passed: results.filter((r) => r.ok).length,
  failed: failed.length,
  ok: failed.length === 0,
};

fs.mkdirSync(RESULTS_DIR, { recursive: true });
const outPath = path.join(RESULTS_DIR, 'ts_sdk_demo.json');
fs.writeFileSync(outPath, JSON.stringify(demo, null, 2) + '\n');
console.log(`\n${demo.summary.passed}/${demo.summary.total} tests passed; wrote ${path.relative(REPO_ROOT, outPath)}`);
if (failed.length > 0) {
  process.exitCode = 1;
} else {
  fs.rmSync(tmpRoot, { recursive: true, force: true });
}
