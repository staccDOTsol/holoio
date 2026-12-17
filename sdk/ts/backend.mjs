// Self-contained local ingestion backend for the TS/ESM SDK door.
// Stages: validate -> verify -> train -> eval -> fingerprint -> manifest -> serve.
// Trains a real LoRA adapter with Adam on a tiny byte LM (model.mjs), measures
// real held-out/canary/reference losses, and decodes bytes from the adapter.
// No network, no external deps. State is persisted JSON.
import fs from 'node:fs';
import path from 'node:path';
import { canonicalJson, clone, sha256Canonical, sha256Hex } from './canonical.mjs';
import { manifestHash, signManifest, signerId, verifyManifest } from './crypto.mjs';
import { generateSigningKeyPair } from './crypto.mjs';
import { HoloError, REJECT_CODES } from './errors.mjs';
import {
  D_MODEL,
  FINGERPRINT_METHOD,
  LORA_LR,
  LORA_STEPS,
  MODEL_FORMAT,
  RANK,
  VOCAB_SIZE,
  evaluateAdapter,
  fingerprintAdapter,
  fromBaseHash,
  generateCompletion,
  serializeAdapter,
  splitExamples,
  trainLora,
} from './model.mjs';

export const STAGES = Object.freeze([
  'validate',
  'verify',
  'train',
  'eval',
  'fingerprint',
  'manifest',
  'serve',
]);

export const F_VERSION = 'holoio-swarm-f-0.6';
export const MANIFEST_SCHEMA_VERSION = 1;
export const DEFAULT_SLOT = 1000;
export const DEFAULT_SLOT_STEP = 150;

const QUANT_EXT_RE = /\.(gguf|ggml|ggjt|gguf\.quant|q4_0|q4_k|q8_0|quant)$/i;
const QUANT_FORMATS = new Set(['gguf', 'ggml', 'q4_0', 'q4_k', 'q8_0', 'int4', 'int8', 'uint8']);
const ALLOWED_VERIFY_METHODS = new Set(['schema', 'schema_check', 'exact', 'reference_replay']);

export const PII_PATTERNS = [
  /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, // email
  /\b\d{10,}\b/g, // long digit runs (phone / account numbers)
];

export function stripPII(text) {
  let out = text;
  let redactions = 0;
  for (const re of PII_PATTERNS) {
    out = out.replace(re, () => {
      redactions += 1;
      return '[REDACTED]';
    });
  }
  return { text: out, redactions };
}

function reasonForUnverified(ex) {
  const v = ex.verification;
  if (!v || typeof v !== 'object') return 'missing_verification';
  if (v.passed !== true) return 'verification_not_passed';
  if (v.result !== 'pass') return 'verification_result_not_pass';
  if (v.method !== undefined && !ALLOWED_VERIFY_METHODS.has(v.method)) return 'unknown_verification_method';
  return null;
}

/**
 * An example passes verification only if the independent checker explicitly
 * returned {passed: true, result: 'pass'}. Payment is never a passing signal.
 */
export function isVerifiedExample(ex) {
  return reasonForUnverified(ex) === null;
}

export function isPaidExample(ex) {
  return (
    ex.paid === true ||
    ex.payment !== undefined ||
    (ex.verification && typeof ex.verification === 'object' && ex.verification.paid === true)
  );
}

/** Detect quantized artifacts/models from filename or parsed content. */
export function detectQuant(inputPath, parsedLines, rawText) {
  if (QUANT_EXT_RE.test(inputPath)) {
    return { detected: true, reason: `quantized_file_extension:${path.extname(inputPath)}` };
  }
  if (typeof rawText === 'string' && rawText.startsWith('GGUF')) {
    return { detected: true, reason: 'gguf_magic_bytes' };
  }
  for (const obj of parsedLines) {
    if (!obj || typeof obj !== 'object') continue;
    const type = typeof obj.type === 'string' ? obj.type.toLowerCase() : '';
    if (type === 'quant' || type === 'quant_artifact' || type === 'quantized') {
      return { detected: true, reason: `quantized_artifact_type:${type}` };
    }
    if (obj.quantized === true) return { detected: true, reason: 'quantized_flag_true' };
    if (obj.quant === true) return { detected: true, reason: 'quant_flag_true' };
    if (typeof obj.quantization === 'string' && obj.quantization.length > 0) {
      return { detected: true, reason: `quantization:${obj.quantization}` };
    }
    if (typeof obj.dtype === 'string' && QUANT_FORMATS.has(obj.dtype.toLowerCase())) {
      return { detected: true, reason: `quantized_dtype:${obj.dtype}` };
    }
    if (typeof obj.format === 'string' && /gguf|ggml/i.test(obj.format)) {
      return { detected: true, reason: `quantized_format:${obj.format}` };
    }
  }
  return { detected: false, reason: null };
}

export class LocalBackend {
  constructor({ statePath, owner = 'local-dev', initialSlot = DEFAULT_SLOT, slotStep = DEFAULT_SLOT_STEP }) {
    if (!statePath) throw new Error('LocalBackend requires statePath');
    this.statePath = path.resolve(statePath);
    this.stateDir = path.dirname(this.statePath);
    this.artifactsDir = path.join(this.stateDir, 'artifacts');
    this.owner = owner;
    this.slotStep = slotStep;
    fs.mkdirSync(this.artifactsDir, { recursive: true });
    this._load(initialSlot);
  }

  _initialState(initialSlot) {
    const keys = generateSigningKeyPair();
    return {
      version: 1,
      keys,
      owner: this.owner,
      next_job: 1,
      next_expert: 1,
      next_slot: initialSlot,
      next_request: 1,
      jobs: {},
      experts: {},
      manifests: {},
      active: {},
      requests: {},
    };
  }

  _load(initialSlot) {
    if (fs.existsSync(this.statePath)) {
      const parsed = JSON.parse(fs.readFileSync(this.statePath, 'utf8'));
      if (!parsed.keys || !parsed.keys.publicKey || !parsed.keys.privateKey) {
        throw new Error(`corrupt SDK state at ${this.statePath}: missing signing keys`);
      }
      this.state = parsed;
    } else {
      this.state = this._initialState(initialSlot);
      this._save();
    }
  }

  _save() {
    fs.mkdirSync(this.stateDir, { recursive: true });
    const tmp = this.statePath + '.tmp';
    fs.writeFileSync(tmp, JSON.stringify(this.state, null, 2) + '\n');
    fs.renameSync(tmp, this.statePath);
  }

  get publicKeyPem() {
    return this.state.keys.publicKey;
  }

  createJob({ inputPath, base, domain, owner = this.owner }) {
    const id = `job_${String(this.state.next_job).padStart(4, '0')}`;
    this.state.next_job += 1;
    const job = {
      id,
      status: 'queued',
      stage: null,
      input_path: path.resolve(inputPath),
      base_hash: base,
      domain,
      owner,
      parent: null,
      events: [],
      expert_id: null,
      manifest_id: null,
      error: null,
      summary: {},
      _next_event_seq: 1,
    };
    this.state.jobs[id] = job;
    this._save();
    return clone(job);
  }

  status(jobId) {
    const job = this.state.jobs[jobId];
    if (!job) throw new HoloError(REJECT_CODES.JOB_NOT_FOUND, 'status', `unknown job: ${jobId}`);
    const out = clone(job);
    delete out._next_event_seq;
    return out;
  }

  listJobs() {
    return Object.keys(this.state.jobs).sort().map((id) => this.status(id));
  }

  listExperts() {
    return Object.keys(this.state.experts)
      .sort()
      .map((id) => clone(this.state.experts[id]));
  }

  _pushEvent(job, stage, status, detail = {}, error = null) {
    const ev = {
      job_id: job.id,
      seq: job._next_event_seq++,
      stage,
      status,
      detail,
      ...(error ? { error } : {}),
    };
    job.events.push(ev);
    job.stage = stage;
    this._save();
    return ev;
  }

  _fail(job, err) {
    job.status = 'failed';
    job.error = err.toJSON ? err.toJSON() : { code: 'internal', stage: job.stage, message: String(err) };
    this._save();
    return job;
  }

  /**
   * Run the pipeline. Calls onEvent(ev) for each stage event. Resolves with a
   * job snapshot on success; throws HoloError on rejection (job is persisted failed).
   */
  async runJob(jobId, { onEvent = () => {} } = {}) {
    const job = this.state.jobs[jobId];
    if (!job) throw new HoloError(REJECT_CODES.JOB_NOT_FOUND, 'run', `unknown job: ${jobId}`);
    job.status = 'running';
    this._save();

    const emit = (stage, status, detail, error = null) => {
      const ev = this._pushEvent(job, stage, status, detail, error);
      onEvent(clone(ev));
    };
    const yieldTurn = () => new Promise((r) => setImmediate(r));

    let ctx;
    try {
      // 1. validate
      await yieldTurn();
      try {
        ctx = this._stageValidate(job);
        emit('validate', 'ok', ctx.validateDetail);
      } catch (e) {
        const err = e instanceof HoloError ? e : new HoloError('invalid_schema', 'validate', String(e));
        emit('validate', 'failed', err.details || {}, err.toJSON());
        this._fail(job, err);
        throw err;
      }

      // 2. verify
      await yieldTurn();
      try {
        const verification = this._stageVerify(job, ctx);
        ctx.verified = verification.verified;
        ctx.verifyDetail = verification.detail;
        emit('verify', 'ok', ctx.verifyDetail);
      } catch (e) {
        const err = e instanceof HoloError ? e : new HoloError(REJECT_CODES.UNVERIFIED, 'verify', String(e));
        emit('verify', 'failed', err.details || {}, err.toJSON());
        this._fail(job, err);
        throw err;
      }

      // 3. train
      await yieldTurn();
      try {
        ctx.adapter = this._stageTrain(job, ctx);
        emit('train', 'ok', {
          adapter_hash: ctx.adapter_hash,
          artifact_uri: ctx.artifact_uri,
          n_examples: ctx.adapter.n_examples,
          n_train: ctx.adapter.n_train,
          n_held_out: ctx.adapter.n_held_out,
          trained_example_hashes: ctx.adapter.trained_example_hashes,
          excluded_paid_wrong_hashes: ctx.verifyDetail.paid_wrong_hashes,
          backprop_used: true,
          initial_train_loss: ctx.adapter.initial_train_loss,
          final_train_loss: ctx.adapter.final_train_loss,
          method: 'lora_adam',
        });
      } catch (e) {
        const err = e instanceof HoloError ? e : new HoloError('train_failed', 'train', String(e));
        emit('train', 'failed', err.details || {}, err.toJSON());
        this._fail(job, err);
        throw err;
      }

      // 4. eval
      await yieldTurn();
      try {
        ctx.eval_report = this._stageEval(job, ctx);
        emit('eval', 'ok', ctx.eval_report);
      } catch (e) {
        const err = e instanceof HoloError ? e : new HoloError(REJECT_CODES.EVAL_FAILED, 'eval', String(e));
        emit('eval', 'failed', err.details || {}, err.toJSON());
        this._fail(job, err);
        throw err;
      }

      // 5. fingerprint
      await yieldTurn();
      try {
        ctx.fingerprint = this._stageFingerprint(job, ctx);
        emit('fingerprint', 'ok', {
          method: ctx.fingerprint.method,
          dim: ctx.fingerprint.dim,
          proto_hash: ctx.fingerprint.proto_hash,
        });
      } catch (e) {
        const err = e instanceof HoloError ? e : new HoloError('fingerprint_failed', 'fingerprint', String(e));
        emit('fingerprint', 'failed', err.details || {}, err.toJSON());
        this._fail(job, err);
        throw err;
      }

      // 6. manifest
      await yieldTurn();
      try {
        ctx.manifest = this._stageManifest(job, ctx);
        emit('manifest', 'ok', {
          manifest_id: ctx.manifest_id,
          expert_id: ctx.expert_id,
          slot: ctx.manifest.slot,
          adapter_hash: ctx.manifest.adapter_hash,
          base_hash: ctx.manifest.base_hash,
          manifest_hash: manifestHash(ctx.manifest),
          sig_alg: ctx.manifest.sig_alg,
          signer: ctx.manifest.signer,
        });
      } catch (e) {
        const err = e instanceof HoloError ? e : new HoloError('manifest_failed', 'manifest', String(e));
        emit('manifest', 'failed', err.details || {}, err.toJSON());
        this._fail(job, err);
        throw err;
      }

      // 7. serve (local finalized-slot promotion; new requests use it, in-flight stay pinned)
      await yieldTurn();
      try {
        const priorActive = this.state.active[job.domain] || null;
        const inFlight = Object.values(this.state.requests)
          .filter((r) => r.state === 'open' && r.domain === job.domain)
          .map((r) => r.request_id);
        ctx.expert.status = 'served';
        this.state.active[job.domain] = ctx.expert_id;
        job.status = 'succeeded';
        job.expert_id = ctx.expert_id;
        job.manifest_id = ctx.manifest_id;
        job.summary = {
          adapter_hash: ctx.adapter_hash,
          n_verified_train: ctx.adapter.n_examples,
          paid_wrong_rejected: ctx.verifyDetail.paid_wrong_dropped,
          eval_accuracy: ctx.eval_report.held_out_accuracy,
          eval_passed: ctx.eval_report.passed,
          slot: ctx.manifest.slot,
        };
        emit('serve', 'ok', {
          expert_id: ctx.expert_id,
          manifest_id: ctx.manifest_id,
          slot: ctx.manifest.slot,
          active_for_domain: job.domain,
          previous_active_expert: priorActive,
          in_flight_pinned_requests: inFlight,
        });
        this._save();
        return this.status(job.id);
      } catch (e) {
        const err = e instanceof HoloError ? e : new HoloError('serve_failed', 'serve', String(e));
        emit('serve', 'failed', err.details || {}, err.toJSON());
        this._fail(job, err);
        throw err;
      }
    } catch (e) {
      // Already persisted + emitted as failed above.
      throw e;
    }
  }

  _stageValidate(job) {
    const inputPath = job.input_path;
    if (!fs.existsSync(inputPath) || !fs.statSync(inputPath).isFile()) {
      throw new HoloError(REJECT_CODES.INVALID_SCHEMA, 'validate', `input not found: ${inputPath}`);
    }
    const buf = fs.readFileSync(inputPath);
    if (buf.length === 0) {
      throw new HoloError(REJECT_CODES.INVALID_SCHEMA, 'validate', 'empty input');
    }
    if (buf.length > 8 * 1024 * 1024) {
      throw new HoloError(REJECT_CODES.INVALID_SCHEMA, 'validate', 'input exceeds 8 MiB limit');
    }
    const raw = buf.toString('utf8');
    const inputSha = sha256Hex(buf);

    // Parse lines first so content-based quant detection can run.
    const lines = raw.split(/\r?\n/).map((l) => l.trim()).filter((l) => l.length > 0);
    const parsed = [];
    let parseError = null;
    for (let i = 0; i < lines.length; i++) {
      try {
        const obj = JSON.parse(lines[i]);
        if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
          parseError = `line ${i + 1}: not a JSON object`;
          break;
        }
        parsed.push({ line: i + 1, obj });
      } catch (e) {
        // Binary/GGUF files are checked before reporting a parse error.
        parseError = `line ${i + 1}: invalid JSON (${e.message})`;
        break;
      }
    }

    const quant = detectQuant(inputPath, parsed.map((p) => p.obj), raw);
    if (quant.detected) {
      throw new HoloError(
        REJECT_CODES.QUANT,
        'validate',
        `quantized artifacts are rejected: ${quant.reason}`,
        { reason: quant.reason, input_sha256: inputSha }
      );
    }
    if (parseError) {
      throw new HoloError(REJECT_CODES.INVALID_SCHEMA, 'validate', parseError, { input_sha256: inputSha });
    }
    if (parsed.length === 0) {
      throw new HoloError(REJECT_CODES.INVALID_SCHEMA, 'validate', 'no JSONL examples found');
    }

    let examplesIn = 0;
    let duplicatesRemoved = 0;
    let piiRedactions = 0;
    let droppedNotOptedIn = 0;
    let metaLines = 0;
    const seen = new Set();
    const examples = [];

    for (const { line, obj } of parsed) {
      if (obj.type === 'meta' || obj.type === 'metadata') {
        metaLines += 1;
        const declared = obj.base_hash ?? obj.base ?? null;
        if (declared !== null && declared !== job.base_hash) {
          throw new HoloError(
            REJECT_CODES.BASE_MISMATCH,
            'validate',
            `base_hash mismatch: artifact declares ${declared}, requested ${job.base_hash}`,
            { declared, requested: job.base_hash, line }
          );
        }
        continue;
      }
      examplesIn += 1;
      const declaredBase = obj.base_hash ?? obj.base ?? null;
      if (declaredBase !== null && declaredBase !== job.base_hash) {
        throw new HoloError(
          REJECT_CODES.BASE_MISMATCH,
          'validate',
          `base_hash mismatch on line ${line}: example declares ${declaredBase}, requested ${job.base_hash}`,
          { declared: declaredBase, requested: job.base_hash, line }
        );
      }
      if (typeof obj.prompt !== 'string' || typeof obj.completion !== 'string' || obj.prompt.length === 0) {
        throw new HoloError(
          REJECT_CODES.INVALID_SCHEMA,
          'validate',
          `line ${line}: prompt and completion must be non-empty strings`,
          { line }
        );
      }
      if (obj.opt_in === false || obj.optIn === false) {
        droppedNotOptedIn += 1;
        continue;
      }
      const p = stripPII(obj.prompt);
      const c = stripPII(obj.completion);
      piiRedactions += p.redactions + c.redactions;

      // Keep verification/payment metadata; never copy unknown raw fields into training.
      const example = {
        prompt: p.text,
        completion: c.text,
        opt_in: true,
        verification: obj.verification,
        paid: obj.paid === true,
        payment: obj.payment,
      };
      const key = example.prompt + '\u0000' + example.completion;
      if (seen.has(key)) {
        duplicatesRemoved += 1;
        continue;
      }
      seen.add(key);
      examples.push(example);
    }

    if (examples.length === 0) {
      throw new HoloError(
        REJECT_CODES.INVALID_SCHEMA,
        'validate',
        'no usable opted-in examples after validate',
        { examples_in: examplesIn, dropped_not_opted_in: droppedNotOptedIn }
      );
    }

    return {
      inputSha,
      inputPath,
      examples,
      validateDetail: {
        input_sha256: inputSha,
        lines_parsed: parsed.length,
        meta_lines: metaLines,
        examples_in: examplesIn,
        examples_valid: examples.length,
        duplicates_removed: duplicatesRemoved,
        pii_redactions: piiRedactions,
        dropped_not_opted_in: droppedNotOptedIn,
        schema: 'holoio-swarm-jsonl/1',
      },
    };
  }

  _stageVerify(job, ctx) {
    const verified = [];
    const paidWrong = [];
    const unverifiedDropped = [];
    const reasonCounts = {};

    for (const ex of ctx.examples) {
      const reason = reasonForUnverified(ex);
      const hash = sha256Canonical({ prompt: ex.prompt, completion: ex.completion });
      if (reason === null) {
        verified.push({ ...ex, example_hash: hash });
        continue;
      }
      reasonCounts[reason] = (reasonCounts[reason] || 0) + 1;
      if (isPaidExample(ex)) {
        // Paid-but-wrong (or paid-without-passing-verification) NEVER passes.
        paidWrong.push({ example_hash: hash, reason });
      } else {
        unverifiedDropped.push({ example_hash: hash, reason });
      }
    }

    if (verified.length === 0) {
      throw new HoloError(
        REJECT_CODES.UNVERIFIED,
        'verify',
        'no examples with passing independent verification',
        {
          examples_in: ctx.examples.length,
          unverified_dropped: unverifiedDropped.length,
          paid_wrong_dropped: paidWrong.length,
          reasons: reasonCounts,
        }
      );
    }

    // Defensive invariant: training set is built ONLY from verified examples.
    for (const ex of verified) {
      if (!isVerifiedExample(ex)) throw new HoloError('internal', 'verify', 'verified set invariant violated');
    }

    return {
      verified,
      paidWrong,
      unverifiedDropped,
      detail: {
        verified: verified.length,
        training_example_hashes: verified.map((e) => e.example_hash).sort(),
        unverified_dropped: unverifiedDropped.length,
        unverified_hashes: unverifiedDropped.map((e) => e.example_hash).sort(),
        paid_wrong_dropped: paidWrong.length,
        paid_wrong_hashes: paidWrong.map((e) => e.example_hash).sort(),
        reasons: reasonCounts,
        paid_never_trains: true,
      },
    };
  }

  _stageTrain(job, ctx) {
    const verified = [...ctx.verified].sort((a, b) => a.example_hash.localeCompare(b.example_hash));
    const datasetHash = sha256Canonical(
      verified.map((e) => ({ prompt: e.prompt, completion: e.completion }))
    );
    const [trainEx, heldEx] = splitExamples(verified);
    const model = fromBaseHash(job.base_hash);
    const trained = trainLora(model, trainEx);
    const weights = serializeAdapter(trained);
    const exampleIds = verified.map((e) => e.example_hash).sort();
    const adapter = {
      format: MODEL_FORMAT,
      type: 'lora',
      model: 'tiny-byte-lm/1',
      rank: RANK,
      d_model: D_MODEL,
      vocab_size: VOCAB_SIZE,
      alpha: trained.alpha,
      base_hash: job.base_hash,
      domain: job.domain,
      dataset_hash: datasetHash,
      n_examples: verified.length,
      n_train: trainEx.length,
      n_held_out: heldEx.length,
      trained_example_hashes: exampleIds,
      train_example_hashes: trainEx.map((e) => e.example_hash).sort(),
      held_out_example_hashes: heldEx.map((e) => e.example_hash).sort(),
      A: weights.A,
      B: weights.B,
      train_steps: LORA_STEPS,
      train_lr: LORA_LR,
      initial_train_loss: Number(trained.initialLoss.toFixed(6)),
      final_train_loss: Number(trained.finalLoss.toFixed(6)),
      quantized: false,
    };
    const adapterHash = sha256Canonical(adapter);
    const artifactUri = `artifacts/${adapterHash}.json`;
    const artifactPath = path.join(this.stateDir, artifactUri);
    fs.mkdirSync(path.dirname(artifactPath), { recursive: true });
    fs.writeFileSync(artifactPath, canonicalJson(adapter) + '\n');

    job.summary.adapter_hash = adapterHash;
    job.summary.initial_train_loss = adapter.initial_train_loss;
    job.summary.final_train_loss = adapter.final_train_loss;
    ctx.adapter = adapter;
    ctx.adapter_hash = adapterHash;
    ctx.artifact_uri = artifactUri;
    ctx.train_examples = trainEx;
    ctx.held_out_examples = heldEx;
    return adapter;
  }

  _stageEval(job, ctx) {
    const existing = [];
    for (const exId of Object.keys(this.state.experts).sort()) {
      const e = this.state.experts[exId];
      if (e.base_hash !== job.base_hash) continue;
      const entry = this.state.manifests[e.manifest_id];
      let artifact = null;
      try {
        if (entry && entry.manifest?.artifact_uri) {
          const p = path.join(this.stateDir, entry.manifest.artifact_uri);
          if (fs.existsSync(p)) artifact = JSON.parse(fs.readFileSync(p, 'utf8'));
        }
      } catch {
        artifact = null;
      }
      existing.push({
        expert_id: e.expert_id,
        artifact,
        evalReport: entry?.manifest?.eval_report || null,
      });
    }
    let parentEval = null;
    if (job.parent) {
      const entry = job.parent in this.state.manifests ? this.state.manifests[job.parent] : null;
      parentEval = entry?.manifest?.eval_report || null;
    }
    const examples = ctx.verified.map((e) => ({ prompt: e.prompt, completion: e.completion }));
    const report = evaluateAdapter({
      baseHash: job.base_hash,
      artifact: ctx.adapter,
      examples,
      parentEval,
      existing,
    });
    ctx.eval_report = report;
    if (!report.passed) {
      throw new HoloError(REJECT_CODES.EVAL_FAILED, 'eval', 'eval bar or drift check failed', report);
    }
    return report;
  }

  _stageFingerprint(job, ctx) {
    const fp = fingerprintAdapter(ctx.adapter, job.base_hash);
    ctx.fingerprint = fp;
    return fp;
  }

  _stageManifest(job, ctx) {
    const slot = this.state.next_slot;
    this.state.next_slot += this.slotStep;
    const expertSeq = this.state.next_expert;
    this.state.next_expert += 1;
    const expertId = `exp_${String(expertSeq).padStart(4, '0')}_${ctx.adapter_hash.slice(0, 8)}`;
    const manifestId = `man_${expertId}_slot${slot}`;
    const parent = job.parent ?? null;

    const unsigned = {
      schema: 'holoio-swarm-manifest/1',
      version: MANIFEST_SCHEMA_VERSION,
      f_version: F_VERSION,
      expert_id: expertId,
      manifest_id: manifestId,
      adapter_hash: ctx.adapter_hash,
      base_hash: job.base_hash,
      parent,
      owner: job.owner,
      domain: job.domain,
      eval_report: ctx.eval_report,
      fingerprint: {
        method: ctx.fingerprint.method,
        dim: ctx.fingerprint.dim,
        proto_hash: ctx.fingerprint.proto_hash,
        prototype: ctx.fingerprint.prototype,
      },
      slot,
      artifact_uri: ctx.artifact_uri,
      job_id: job.id,
      pubkey: this.state.keys.publicKey,
    };
    const signed = signManifest(unsigned, this.state.keys.privateKey);
    // Self-check before persisting.
    if (!verifyManifest(signed, this.state.keys.publicKey)) {
      throw new HoloError('internal', 'manifest', 'manifest signature self-check failed');
    }

    const expert = {
      expert_id: expertId,
      manifest_id: manifestId,
      domain: job.domain,
      base_hash: job.base_hash,
      parent,
      owner: job.owner,
      status: 'manifested',
      slot,
      adapter_hash: ctx.adapter_hash,
      created_by_job: job.id,
    };
    this.state.experts[expertId] = expert;
    this.state.manifests[manifestId] = {
      manifest_id: manifestId,
      expert_id: expertId,
      manifest: signed,
    };
    job.manifest_id = manifestId;
    job.expert_id = expertId;
    ctx.expert = expert;
    ctx.expert_id = expertId;
    ctx.manifest_id = manifestId;
    return signed;
  }

  pull(expertId) {
    const expert = this.state.experts[expertId];
    if (!expert) {
      throw new HoloError(REJECT_CODES.EXPERT_NOT_FOUND, 'pull', `unknown expert: ${expertId}`);
    }
    if (expert.status !== 'served') {
      throw new HoloError(
        REJECT_CODES.MANIFEST_NOT_SERVING,
        'pull',
        `expert ${expertId} is not serving (status=${expert.status})`
      );
    }
    const entry = this.state.manifests[expert.manifest_id];
    if (!entry) {
      throw new HoloError(REJECT_CODES.MANIFEST_INVALID, 'pull', `manifest missing for ${expertId}`);
    }
    const manifest = entry.manifest;
    const sigOk = verifyManifest(manifest, this.state.keys.publicKey);
    if (!sigOk) {
      throw new HoloError(
        REJECT_CODES.MANIFEST_INVALID,
        'pull',
        `manifest signature invalid for ${expertId}`,
        { manifest_id: expert.manifest_id }
      );
    }
    const mh = manifestHash(manifest);
    const artifactPath = path.join(this.stateDir, manifest.artifact_uri);
    if (!fs.existsSync(artifactPath)) {
      throw new HoloError(
        REJECT_CODES.ARTIFACT_HASH_MISMATCH,
        'pull',
        `artifact missing: ${manifest.artifact_uri}`
      );
    }
    let adapter;
    try {
      adapter = JSON.parse(fs.readFileSync(artifactPath, 'utf8'));
    } catch (e) {
      throw new HoloError(REJECT_CODES.ARTIFACT_HASH_MISMATCH, 'pull', `artifact unreadable: ${e.message}`);
    }
    const computed = sha256Canonical(adapter);
    if (computed !== manifest.adapter_hash) {
      throw new HoloError(
        REJECT_CODES.ARTIFACT_HASH_MISMATCH,
        'pull',
        `artifact hash mismatch: expected ${manifest.adapter_hash}, got ${computed}`
      );
    }
    return {
      expert_id: expertId,
      manifest_id: expert.manifest_id,
      manifest,
      manifest_hash: mh,
      signature_valid: true,
      verified: true,
      adapter_hash: computed,
      base_hash: manifest.base_hash,
      parent: manifest.parent,
      owner: manifest.owner,
      domain: manifest.domain,
      slot: manifest.slot,
      f_version: manifest.f_version,
      artifact_uri: manifest.artifact_uri,
      adapter,
    };
  }

  activeManifest(domain) {
    const expertId = this.state.active[domain];
    if (!expertId) return null;
    const expert = this.state.experts[expertId];
    const entry = this.state.manifests[expert.manifest_id];
    return {
      domain,
      expert_id: expertId,
      manifest_id: expert.manifest_id,
      slot: entry.manifest.slot,
      adapter_hash: entry.manifest.adapter_hash,
      manifest_hash: manifestHash(entry.manifest),
      f_version: entry.manifest.f_version,
    };
  }

  /**
   * Start a request: pins the manifest active at start. Later promotions of a
   * new manifest for the same domain do not move this request.
   */
  startRequest({ domain, expert_id = null, prompt = '' } = {}) {
    let expert;
    if (expert_id) {
      expert = this.state.experts[expert_id];
      if (!expert) throw new HoloError(REJECT_CODES.EXPERT_NOT_FOUND, 'serve', `unknown expert: ${expert_id}`);
      if (expert.status !== 'served') {
        throw new HoloError(REJECT_CODES.MANIFEST_NOT_SERVING, 'serve', `expert ${expert_id} is not serving`);
      }
      if (domain && expert.domain !== domain) {
        throw new HoloError('domain_mismatch', 'serve', `expert ${expert_id} is not in domain ${domain}`);
      }
    } else {
      if (!domain) throw new HoloError('invalid_schema', 'serve', 'startRequest requires domain or expert_id');
      const activeId = this.state.active[domain];
      if (!activeId) {
        throw new HoloError(REJECT_CODES.MANIFEST_NOT_SERVING, 'serve', `no active manifest for domain ${domain}`);
      }
      expert = this.state.experts[activeId];
    }
    const entry = this.state.manifests[expert.manifest_id];
    const manifest = entry.manifest;
    const artifactPath = path.join(this.stateDir, manifest.artifact_uri);
    if (!fs.existsSync(artifactPath)) {
      throw new HoloError(REJECT_CODES.ARTIFACT_HASH_MISMATCH, 'serve', 'pinned expert artifact missing');
    }
    const artifact = JSON.parse(fs.readFileSync(artifactPath, 'utf8'));
    if (sha256Canonical(artifact) !== manifest.adapter_hash) {
      throw new HoloError(REJECT_CODES.ARTIFACT_HASH_MISMATCH, 'serve', 'pinned artifact hash mismatch');
    }
    // Real inference happens now, on the manifest pinned at request start.
    const output = generateCompletion(manifest.base_hash, artifact, prompt);
    const reqId = `req_${String(this.state.next_request).padStart(4, '0')}`;
    this.state.next_request += 1;
    const req = {
      request_id: reqId,
      state: 'open',
      domain: expert.domain,
      expert_id: expert.expert_id,
      manifest_id: expert.manifest_id,
      manifest_hash: manifestHash(manifest),
      manifest_slot: manifest.slot,
      adapter_hash: manifest.adapter_hash,
      base_hash: manifest.base_hash,
      f_version: manifest.f_version,
      pinned_at_start: true,
      output,
      output_hash: null,
      _pending_output_hash: sha256Hex(output),
    };
    this.state.requests[reqId] = req;
    this._save();
    const out = clone(req);
    delete out._pending_output_hash;
    return out;
  }

  /** Finish a request on the manifest it started on (even if active changed). */
  finishRequest(requestId) {
    const req = this.state.requests[requestId];
    if (!req) throw new HoloError(REJECT_CODES.REQUEST_NOT_FOUND, 'serve', `unknown request: ${requestId}`);
    const entry = this.state.manifests[req.manifest_id];
    if (!entry || manifestHash(entry.manifest) !== req.manifest_hash) {
      throw new HoloError(
        REJECT_CODES.MANIFEST_INVALID,
        'serve',
        `pinned manifest ${req.manifest_id} missing or mutated`
      );
    }
    const manifest = entry.manifest;
    if (!verifyManifest(manifest, this.state.keys.publicKey)) {
      throw new HoloError(REJECT_CODES.MANIFEST_INVALID, 'serve', 'pinned manifest signature invalid');
    }
    const activeId = this.state.active[req.domain] || null;
    const active = activeId ? this.state.experts[activeId] : null;
    req.state = 'completed';
    req.output_hash = req._pending_output_hash || sha256Hex(req.output || '');
    delete req._pending_output_hash;
    const receipt = {
      request_id: req.request_id,
      state: 'completed',
      domain: req.domain,
      output: req.output,
      output_hash: req.output_hash,
      served_by: {
        expert_id: req.expert_id,
        manifest_id: req.manifest_id,
        manifest_hash: req.manifest_hash,
        manifest_slot: req.manifest_slot,
        adapter_hash: manifest.adapter_hash,
        base_hash: manifest.base_hash,
        f_version: manifest.f_version,
      },
      active_manifest_at_finish: active
        ? {
            expert_id: active.expert_id,
            manifest_id: active.manifest_id,
            slot: this.state.manifests[active.manifest_id].manifest.slot,
          }
        : null,
      pinned_to_old_manifest: Boolean(active && active.manifest_id !== req.manifest_id),
    };
    this._save();
    return receipt;
  }

  requestStatus(requestId) {
    const req = this.state.requests[requestId];
    if (!req) throw new HoloError(REJECT_CODES.REQUEST_NOT_FOUND, 'serve', `unknown request: ${requestId}`);
    return clone(req);
  }
}
