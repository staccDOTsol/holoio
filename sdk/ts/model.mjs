// Local real LoRA training / evaluation / inference on a tiny byte language model.
// Architecture mirrors swarm/ingest.py TinyByteLM: E [272,48], W [272,48],
// LoRA adapter A [rank,48], B [272,rank], logits = h W^T + scale * (h A^T) B^T.
// Training is real Adam gradient descent; evaluation measures real held-out,
// canary and reference losses; serving decodes bytes autoregressively.
import { sha256Hex } from './canonical.mjs';

export const VOCAB_SIZE = 272;
export const D_MODEL = 48;
export const SEP = 258;
export const EOS = 257;
export const RANK = 4;
export const LORA_STEPS = 25;
export const LORA_LR = 0.004;
export const LORA_SEED = 7;
export const MODEL_FORMAT = 'holoio.lora.byte-lm/1';
export const FINGERPRINT_METHOD = 'arrow.power_iteration_ba/1';
export const EVAL_VERSION = 'lora-byte-lm-eval-ts/1';
export const DRIFT_TOLERANCE = 0.02;

export const CANARY_PROBES = [
  ['canary alpha', 'the quick brown fox jumps over the lazy dog 0123456789'],
  ['pool check beta', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz'],
  ['schema gamma', '{"a": 1, "b": [2, 3], "ok": true}'],
  ['zero delta', '\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f'],
  ['wire check', 'GET /v1/health HTTP/1.1\r\nHost: localhost\r\n\r\n'],
  ['ack packet', 'E\x00\x00(\x00\x01\x00\x00@\x06\x00\x00\x7f\x00\x00\x01'],
];

function readU32(hex, offsetBytes) {
  return parseInt(hex.slice(offsetBytes * 2, offsetBytes * 2 + 8), 16) >>> 0;
}

function makeRng(seed) {
  let state = seed >>> 0;
  const nextU32 = () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state;
  };
  const uniform = () => (nextU32() + 1) / 4294967297;
  const normal = () => {
    const u1 = uniform();
    const u2 = uniform();
    return Math.sqrt(-2.0 * Math.log(u1)) * Math.cos(2.0 * Math.PI * u2);
  };
  return { nextU32, normal };
}

export function fromBaseHash(baseHash) {
  const seed = readU32(sha256Hex(`tinybyte1:${baseHash}`), 0);
  const rng = makeRng(seed);
  const E = new Float64Array(VOCAB_SIZE * D_MODEL);
  const W = new Float64Array(VOCAB_SIZE * D_MODEL);
  for (let i = 0; i < E.length; i++) E[i] = rng.normal() * 0.25;
  for (let i = 0; i < W.length; i++) W[i] = rng.normal() * 0.12;
  return { baseHash, E, W };
}

function encodeSequence(prompt, completion) {
  const enc = new TextEncoder();
  const p = enc.encode(String(prompt));
  const c = enc.encode(String(completion));
  const toks = new Uint8Array(p.length + 1 + c.length + 1);
  toks.set(p, 0);
  toks[p.length] = SEP;
  toks.set(c, p.length + 1);
  toks[toks.length - 1] = EOS;
  return toks;
}

function hiddenStates(tokens, E) {
  const n = tokens.length;
  const m = n - 1;
  const H = new Float64Array(m * D_MODEL);
  const y = new Uint8Array(m);
  const mean = new Float64Array(D_MODEL);
  for (let j = 0; j < m; j++) {
    const tok = tokens[j];
    const base = tok * D_MODEL;
    for (let d = 0; d < D_MODEL; d++) {
      mean[d] += E[base + d];
      H[j * D_MODEL + d] = 0.5 * (mean[d] / (j + 1)) + 0.5 * E[base + d];
    }
    y[j] = tokens[j + 1];
  }
  return { H, y, m };
}

function headLogits(hOffset, H, W, A, B, scale, logits, z) {
  for (let r = 0; r < RANK; r++) {
    let s = 0;
    const aBase = r * D_MODEL;
    for (let d = 0; d < D_MODEL; d++) s += H[hOffset + d] * A[aBase + d];
    z[r] = s;
  }
  for (let v = 0; v < VOCAB_SIZE; v++) {
    let s = 0;
    const wBase = v * D_MODEL;
    for (let d = 0; d < D_MODEL; d++) s += H[hOffset + d] * W[wBase + d];
    const bBase = v * RANK;
    let lo = 0;
    for (let r = 0; r < RANK; r++) lo += z[r] * B[bBase + r];
    logits[v] = s + scale * lo;
  }
}

function softmaxInPlace(logits) {
  let m = -Infinity;
  for (let v = 0; v < logits.length; v++) if (logits[v] > m) m = logits[v];
  let sum = 0;
  for (let v = 0; v < logits.length; v++) {
    const e = Math.exp(logits[v] - m);
    logits[v] = e;
    sum += e;
  }
  for (let v = 0; v < logits.length; v++) logits[v] /= sum;
}

export function splitExamples(examples) {
  const exs = [...examples].sort((a, b) =>
    sha256Hex(`split:${a.prompt}\u0000${a.completion}`).localeCompare(sha256Hex(`split:${b.prompt}\u0000${b.completion}`))
  );
  if (exs.length < 2) return [exs, []];
  const train = [];
  const held = [];
  for (const ex of exs) {
    const h = sha256Hex(`${ex.prompt}\u0000${ex.completion}`);
    const bucket = parseInt(h.slice(0, 8), 16) % 5;
    (bucket === 0 ? held : train).push(ex);
  }
  if (held.length === 0) held.push(train.pop());
  if (train.length === 0) train.push(held.pop());
  return [train, held];
}

function prepare(model, examples) {
  return examples.map((ex) => {
    const toks = encodeSequence(ex.prompt, ex.completion);
    const { H, y, m } = hiddenStates(toks, model.E);
    return { H, y, m, weight: typeof ex.weight === 'number' ? ex.weight : 1.0 };
  });
}

function datasetLoss(model, adapter, examples) {
  const prepared = prepare(model, examples);
  let total = 0;
  let totalW = 0;
  const logits = new Float64Array(VOCAB_SIZE);
  const z = new Float64Array(RANK);
  const A = adapter ? adapter.A : null;
  const B = adapter ? adapter.B : null;
  const scale = adapter ? adapter.scale : 1.0;
  for (const item of prepared) {
    for (let j = 0; j < item.m; j++) {
      if (adapter) {
        headLogits(j * D_MODEL, item.H, model.W, A, B, scale, logits, z);
      } else {
        const wbase = 0;
        for (let v = 0; v < VOCAB_SIZE; v++) {
          let s = 0;
          const wb = v * D_MODEL;
          for (let d = 0; d < D_MODEL; d++) s += item.H[j * D_MODEL + d] * model.W[wb + d];
          logits[v] = s;
        }
      }
      let mx = -Infinity;
      for (let v = 0; v < VOCAB_SIZE; v++) if (logits[v] > mx) mx = logits[v];
      let sum = 0;
      for (let v = 0; v < VOCAB_SIZE; v++) sum += Math.exp(logits[v] - mx);
      const targetLogit = logits[item.y[j]] - mx;
      const loss = -(targetLogit - Math.log(sum));
      total += loss * item.weight;
      totalW += item.weight;
    }
  }
  return totalW > 0 ? total / totalW : NaN;
}

export function trainLora(model, examples) {
  const seed = readU32(sha256Hex('lora-seed:' + model.baseHash + ':' + LORA_SEED), 0);
  const rng = makeRng(seed);
  const A = new Float64Array(RANK * D_MODEL);
  const B = new Float64Array(VOCAB_SIZE * RANK);
  for (let i = 0; i < A.length; i++) A[i] = rng.normal() * 0.02;
  const scale = RANK / RANK;
  const prepared = prepare(model, examples);
  const totalW = prepared.reduce((acc, item) => acc + item.weight * item.m, 0) || 1;
  const initialLoss = datasetLoss(model, { A, B, scale }, examples);

  const mA = new Float64Array(A.length);
  const vA = new Float64Array(A.length);
  const mB = new Float64Array(B.length);
  const vB = new Float64Array(B.length);
  const beta1 = 0.9;
  const beta2 = 0.999;
  const eps = 1e-8;

  for (let step = 1; step <= LORA_STEPS; step++) {
    const gA = new Float64Array(A.length);
    const gB = new Float64Array(B.length);
    const logits = new Float64Array(VOCAB_SIZE);
    const probs = new Float64Array(VOCAB_SIZE);
    const z = new Float64Array(RANK);
    const dl = new Float64Array(VOCAB_SIZE);
    for (const item of prepared) {
      for (let j = 0; j < item.m; j++) {
        const hOff = j * D_MODEL;
        headLogits(hOff, item.H, model.W, A, B, scale, logits, z);
        for (let v = 0; v < VOCAB_SIZE; v++) probs[v] = logits[v];
        softmaxInPlace(probs);
        const wNorm = (item.weight / totalW) * 1.0;
        for (let v = 0; v < VOCAB_SIZE; v++) probs[v] *= wNorm;
        probs[item.y[j]] -= wNorm;
        dl.set(probs);
        // gB[v][r] += scale * dl[v] * z[r]
        for (let v = 0; v < VOCAB_SIZE; v++) {
          const dv = dl[v];
          if (dv === 0) continue;
          const bb = v * RANK;
          for (let r = 0; r < RANK; r++) gB[bb + r] += scale * dv * z[r];
        }
        // dz[r] = scale * sum_v dl[v] * B[v][r]
        for (let r = 0; r < RANK; r++) {
          let s = 0;
          for (let v = 0; v < VOCAB_SIZE; v++) s += dl[v] * B[v * RANK + r];
          const dz = scale * s;
          const ab = r * D_MODEL;
          for (let d = 0; d < D_MODEL; d++) gA[ab + d] += dz * item.H[hOff + d];
        }
      }
    }
    const b1c = 1 - Math.pow(beta1, step);
    const b2c = 1 - Math.pow(beta2, step);
    for (let i = 0; i < A.length; i++) {
      mA[i] = beta1 * mA[i] + (1 - beta1) * gA[i];
      vA[i] = beta2 * vA[i] + (1 - beta2) * gA[i] * gA[i];
      A[i] -= LORA_LR * ((mA[i] / b1c) / (Math.sqrt(vA[i] / b2c) + eps));
    }
    for (let i = 0; i < B.length; i++) {
      mB[i] = beta1 * mB[i] + (1 - beta1) * gB[i];
      vB[i] = beta2 * vB[i] + (1 - beta2) * gB[i] * gB[i];
      B[i] -= LORA_LR * ((mB[i] / b1c) / (Math.sqrt(vB[i] / b2c) + eps));
    }
  }
  const finalLoss = datasetLoss(model, { A, B, scale }, examples);
  return { A, B, alpha: RANK, scale, initialLoss, finalLoss };
}

function round8(x) {
  return Number(x.toFixed(8));
}

export function serializeAdapter(trained) {
  return {
    A: Array.from(trained.A, round8),
    B: Array.from(trained.B, round8),
    alpha: trained.alpha,
  };
}

export function makeAdapter(artifact) {
  return {
    A: Float64Array.from(artifact.A),
    B: Float64Array.from(artifact.B),
    alpha: artifact.alpha,
    scale: artifact.alpha / RANK,
  };
}

export function tokenAccuracy(model, adapter, examples) {
  let correct = 0;
  let total = 0;
  const logits = new Float64Array(VOCAB_SIZE);
  const z = new Float64Array(RANK);
  for (const item of prepare(model, examples)) {
    for (let j = 0; j < item.m; j++) {
      if (adapter) headLogits(j * D_MODEL, item.H, model.W, adapter.A, adapter.B, adapter.scale, logits, z);
      else {
        for (let v = 0; v < VOCAB_SIZE; v++) {
          let s = 0;
          const wb = v * D_MODEL;
          for (let d = 0; d < D_MODEL; d++) s += item.H[j * D_MODEL + d] * model.W[wb + d];
          logits[v] = s;
        }
      }
      let best = 0;
      for (let v = 1; v < VOCAB_SIZE; v++) if (logits[v] > logits[best]) best = v;
      if (best === item.y[j]) correct += 1;
      total += 1;
    }
  }
  return total > 0 ? Number((correct / total).toFixed(6)) : null;
}

export function referenceProbes(baseHash) {
  const hex = sha256Hex(`refprobes:${baseHash}`);
  const seed = parseInt(hex.slice(0, 8), 16) >>> 0;
  const rng = makeRng(seed);
  const alphabet = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,:;{}[]()"\'-_/\\\n\t';
  const out = [];
  for (let i = 0; i < 5; i++) {
    const pLen = 8 + Math.floor(((rng.nextU32() >>> 0) / 4294967296) * 12);
    const cLen = 20 + Math.floor(((rng.nextU32() >>> 0) / 4294967296) * 24);
    let p = '';
    let c = '';
    for (let k = 0; k < pLen; k++) p += alphabet[rng.nextU32() % alphabet.length];
    for (let k = 0; k < cLen; k++) c += alphabet[rng.nextU32() % alphabet.length];
    out.push({ prompt: `reference ${i}: ${p}`, completion: c });
  }
  return out;
}

export function evaluateAdapter({ baseHash, artifact, examples, parentEval = null, existing = [] }) {
  const model = fromBaseHash(baseHash);
  const adapter = makeAdapter(artifact);
  const [trainEx, heldEx] = splitExamples(examples);

  const gates = {};
  let heldReport;
  let heldAccuracy = null;
  if (heldEx.length > 0) {
    const baseLoss = datasetLoss(model, null, heldEx);
    const adapterLoss = datasetLoss(model, adapter, heldEx);
    const rel = baseLoss > 0 ? (adapterLoss - baseLoss) / baseLoss : 0;
    const improved = adapterLoss < baseLoss;
    heldReport = {
      n: heldEx.length,
      base_loss: Number(baseLoss.toFixed(6)),
      adapter_loss: Number(adapterLoss.toFixed(6)),
      delta_loss: Number((adapterLoss - baseLoss).toFixed(6)),
      relative_change: Number(rel.toFixed(6)),
      improved,
      passed: improved,
      accuracy: tokenAccuracy(model, adapter, heldEx),
      base_accuracy: tokenAccuracy(model, null, heldEx),
    };
    heldAccuracy = heldReport.accuracy;
    gates.held_out = improved;
  } else {
    heldReport = { skipped: true, reason: 'single verified example: no held-out split' };
    gates.held_out = true;
  }

  const canaries = CANARY_PROBES.map(([prompt, completion]) => ({ prompt, completion }));
  const baseC = datasetLoss(model, null, canaries);
  const adapterC = datasetLoss(model, adapter, canaries);
  const canaryDrift = Math.abs((adapterC - baseC) / baseC);
  const canaryPass = Number.isFinite(canaryDrift) && canaryDrift < DRIFT_TOLERANCE;
  gates.canary = canaryPass;

  const refs = referenceProbes(baseHash);
  const baseR = datasetLoss(model, null, refs);
  const adapterR = datasetLoss(model, adapter, refs);
  const refDrift = Math.abs((adapterR - baseR) / baseR);
  const refPass = Number.isFinite(refDrift) && refDrift < DRIFT_TOLERANCE;
  gates.drift = refPass;

  let poolDrift = 0;
  const checked = [];
  for (const ex of existing) {
    if (!ex.artifact) continue;
    const exAdapter = makeAdapter(ex.artifact);
    const rerun = datasetLoss(model, exAdapter, refs);
    const stored = Number(ex.evalReport?.reference?.adapter_loss);
    const d = Number.isFinite(stored) && stored !== 0 ? Math.abs((rerun - stored) / stored) : Math.abs(rerun);
    poolDrift = Math.max(poolDrift, d);
    checked.push({ expert_id: ex.expert_id, drift: Number(d.toFixed(6)) });
  }
  poolDrift = Number(poolDrift.toFixed(6));
  const poolPass = poolDrift < DRIFT_TOLERANCE;
  gates.pool_drift = poolPass;

  let baseline = null;
  if (parentEval) {
    const parentAcc = parentEval.held_out_accuracy ?? null;
    baseline = {
      parent_held_out_accuracy: parentAcc,
      delta:
        typeof heldAccuracy === 'number' && typeof parentAcc === 'number'
          ? Number((heldAccuracy - parentAcc).toFixed(6))
          : null,
    };
  }
  const evalIds = (heldEx.length > 0 ? heldEx : [...examples].sort())
    .map((e) => sha256Hex(`${e.prompt}\u0000${e.completion}`))
    .sort();
  const passed = Object.values(gates).every(Boolean);
  return {
    eval_version: EVAL_VERSION,
    eval_set_hash: sha256Hex(JSON.stringify({ held_out: evalIds, canary_probes: CANARY_PROBES })),
    n_eval_examples: heldEx.length > 0 ? heldEx.length : examples.length,
    held_out_accuracy: heldAccuracy,
    held_out: heldReport,
    canary_accuracy: tokenAccuracy(model, adapter, canaries),
    canary_passed: canaryPass,
    canary: {
      n: canaries.length,
      base_loss: Number(baseC.toFixed(6)),
      adapter_loss: Number(adapterC.toFixed(6)),
      abs_drift: Number(canaryDrift.toFixed(6)),
      passed: canaryPass,
    },
    reference: {
      n: refs.length,
      base_loss: Number(baseR.toFixed(6)),
      adapter_loss: Number(adapterR.toFixed(6)),
      abs_drift: Number(refDrift.toFixed(6)),
      passed: refPass,
    },
    drift_vs_existing: poolDrift,
    drift_tolerance: DRIFT_TOLERANCE,
    drift_checked_experts: checked,
    baseline,
    gates,
    passed,
  };
}

export function fingerprintAdapter(artifact, baseHash) {
  const adapter = makeAdapter(artifact);
  const M = new Float64Array(VOCAB_SIZE * D_MODEL); // scale * B @ A
  for (let v = 0; v < VOCAB_SIZE; v++) {
    for (let d = 0; d < D_MODEL; d++) {
      let s = 0;
      for (let r = 0; r < RANK; r++) s += adapter.B[v * RANK + r] * adapter.A[r * D_MODEL + d];
      M[v * D_MODEL + d] = adapter.scale * s;
    }
  }
  // M^T M [D, D]
  const G = new Float64Array(D_MODEL * D_MODEL);
  for (let i = 0; i < D_MODEL; i++) {
    for (let j = 0; j < D_MODEL; j++) {
      let s = 0;
      for (let v = 0; v < VOCAB_SIZE; v++) s += M[v * D_MODEL + i] * M[v * D_MODEL + j];
      G[i * D_MODEL + j] = s;
    }
  }
  let vec = new Float64Array(D_MODEL).fill(1 / Math.sqrt(D_MODEL));
  for (let it = 0; it < 64; it++) {
    const w = new Float64Array(D_MODEL);
    for (let i = 0; i < D_MODEL; i++) {
      let s = 0;
      for (let j = 0; j < D_MODEL; j++) s += G[i * D_MODEL + j] * vec[j];
      w[i] = s;
    }
    let norm = 0;
    for (let i = 0; i < D_MODEL; i++) norm += w[i] * w[i];
    norm = Math.sqrt(norm);
    if (norm < 1e-15) break;
    for (let i = 0; i < D_MODEL; i++) vec[i] = w[i] / norm;
  }
  if (vec[0] < 0) for (let i = 0; i < D_MODEL; i++) vec[i] = -vec[i];
  const prototype = Array.from(vec, round8);
  let frob = 0;
  for (let i = 0; i < M.length; i++) frob += M[i] * M[i];
  return {
    method: FINGERPRINT_METHOD,
    base_hash: baseHash,
    adapter_hash: sha256Hex(JSON.stringify(artifact)),
    prototype,
    prototype_hash: sha256Hex(JSON.stringify(prototype)),
    dim: D_MODEL,
    update_frobenius: Number(Math.sqrt(frob).toFixed(6)),
  };
}

export function generateCompletion(baseHash, artifact, prompt, maxNew = 64) {
  const model = fromBaseHash(baseHash);
  const adapter = makeAdapter(artifact);
  const enc = new TextEncoder();
  const tokens = [...enc.encode(String(prompt)), SEP];
  const out = [];
  const logits = new Float64Array(VOCAB_SIZE);
  const z = new Float64Array(RANK);
  const h = new Float64Array(D_MODEL);
  for (let step = 0; step < maxNew; step++) {
    const mean = new Float64Array(D_MODEL);
    for (const tok of tokens) {
      const base = tok * D_MODEL;
      for (let d = 0; d < D_MODEL; d++) mean[d] += model.E[base + d];
    }
    const lastBase = tokens[tokens.length - 1] * D_MODEL;
    for (let d = 0; d < D_MODEL; d++) {
      h[d] = 0.5 * (mean[d] / tokens.length) + 0.5 * model.E[lastBase + d];
    }
    // headLogits accepts an offset into an H flat array; compute manually
    for (let r = 0; r < RANK; r++) {
      let s = 0;
      const ab = r * D_MODEL;
      for (let d = 0; d < D_MODEL; d++) s += h[d] * adapter.A[ab + d];
      z[r] = s;
    }
    for (let v = 0; v < VOCAB_SIZE; v++) {
      let s = 0;
      const wb = v * D_MODEL;
      for (let d = 0; d < D_MODEL; d++) s += h[d] * model.W[wb + d];
      const bb = v * RANK;
      let lo = 0;
      for (let r = 0; r < RANK; r++) lo += z[r] * adapter.B[bb + r];
      logits[v] = s + adapter.scale * lo;
    }
    let best = 0;
    for (let v = 1; v < VOCAB_SIZE; v++) if (logits[v] > logits[best]) best = v;
    if (best === EOS || best === SEP) break;
    if (best < 256) out.push(best);
    tokens.push(best);
  }
  return Buffer.from(out).toString('utf8');
}
