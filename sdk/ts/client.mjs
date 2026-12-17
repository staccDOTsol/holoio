// Public HoloClient + JobHandle surface (mirrors CLI verbs add/status/pull).
import path from 'node:path';
import { EventEmitter } from 'node:events';
import { LocalBackend, STAGES } from './backend.mjs';
import { HoloError, REJECT_CODES } from './errors.mjs';
import { clone } from './canonical.mjs';

/**
 * Job handle returned by HoloClient.add().
 * Emits 'stage' for each ordered stage event, then 'done' or 'failed'.
 * `handle.events` holds the ordered event list. `await handle.wait()` resolves
 * with the final job snapshot or rejects with the HoloError that failed the job.
 */
export class JobHandle extends EventEmitter {
  constructor(client, jobId) {
    super();
    this.client = client;
    this.jobId = jobId;
    this.id = jobId;
    this.events = [];
    this.finished = false;
    this._snapshot = null;
    this._error = null;
    this._resolve = null;
    this._reject = null;
    this._promise = new Promise((resolve, reject) => {
      this._resolve = resolve;
      this._reject = reject;
    });
    // Prevent unhandledRejection if callers only listen for events.
    this._promise.catch(() => {});
  }

  _emitEvent(ev) {
    const copy = clone(ev);
    this.events.push(copy);
    this.emit('stage', copy);
  }

  _finish(err, snapshot) {
    if (this.finished) return;
    this.finished = true;
    this._snapshot = snapshot;
    this._error = err || null;
    if (err) {
      this.emit('failed', { error: err, events: this.events });
      this._reject(err);
    } else {
      this.emit('done', snapshot);
      this._resolve(snapshot);
    }
  }

  /** Resolves with final job snapshot (or rejects with HoloError). */
  wait() {
    return this._promise;
  }

  /** Fresh persisted status snapshot for this job. */
  status() {
    return this.client.status(this.jobId);
  }

  /** Stage names in canonical order (helper for assertions/UX). */
  static get STAGES() {
    return STAGES;
  }
}

function normalizeAddArgs(baseOrOpts, domainArg) {
  if (baseOrOpts && typeof baseOrOpts === 'object') {
    return { base: baseOrOpts.base, domain: baseOrOpts.domain, owner: baseOrOpts.owner };
  }
  return { base: baseOrOpts, domain: domainArg, owner: undefined };
}

export class HoloClient {
  /**
   * @param {object|string} [opts] options object or state path string.
   *   statePath  persisted JSON state (default: ./.holo_sdk_ts/state.json)
   *   owner      manifest owner label (default: 'local-dev')
   *   initialSlot local finalized slot to start from (default 1000)
   *   slotStep   slot increment per promotion (default 150, matches W=150)
   */
  constructor(opts = {}) {
    const o = typeof opts === 'string' ? { statePath: opts } : opts;
    this.statePath = path.resolve(o.statePath || path.join(process.cwd(), '.holo_sdk_ts', 'state.json'));
    this.owner = o.owner || 'local-dev';
    this.backend = new LocalBackend({
      statePath: this.statePath,
      owner: this.owner,
      initialSlot: o.initialSlot ?? 1000,
      slotStep: o.slotStep ?? 150,
    });
  }

  get publicKeyPem() {
    return this.backend.publicKeyPem;
  }

  get stateDir() {
    return this.backend.stateDir;
  }

  /**
   * Submit an artifact/dataset for ingestion.
   * Usage: client.add(path, baseHash, domain) OR client.add(path, {base, domain})
   * @returns {JobHandle}
   */
  add(inputPath, baseOrOpts, domainArg) {
    if (typeof inputPath !== 'string' || inputPath.length === 0) {
      throw new HoloError(REJECT_CODES.INVALID_SCHEMA, 'validate', 'add(path, base, domain): path required');
    }
    const { base, domain, owner } = normalizeAddArgs(baseOrOpts, domainArg);
    if (typeof base !== 'string' || base.length === 0) {
      throw new HoloError(REJECT_CODES.INVALID_SCHEMA, 'validate', 'add(path, base, domain): base hash required');
    }
    if (typeof domain !== 'string' || domain.length === 0) {
      throw new HoloError(REJECT_CODES.INVALID_SCHEMA, 'validate', 'add(path, base, domain): domain required');
    }
    const job = this.backend.createJob({
      inputPath,
      base,
      domain,
      owner: owner || this.owner,
    });
    const handle = new JobHandle(this, job.id);
    queueMicrotask(() => {
      this.backend
        .runJob(job.id, { onEvent: (ev) => handle._emitEvent(ev) })
        .then((snapshot) => handle._finish(null, snapshot))
        .catch((err) => {
          let snapshot = null;
          try {
            snapshot = this.status(job.id);
          } catch {
            /* ignore */
          }
          handle._finish(err, snapshot);
        });
    });
    return handle;
  }

  /** Convenience: add + await job.wait(); rejects with HoloError on failure. */
  async addAndWait(inputPath, baseOrOpts, domainArg) {
    const job = this.add(inputPath, baseOrOpts, domainArg);
    await job.wait();
    return job;
  }

  /** CLI verb: status <job_id>. Returns persisted job snapshot. */
  status(jobId) {
    return this.backend.status(jobId);
  }

  /** CLI verb: pull <expert_id>. Returns verified manifest + adapter artifact. */
  pull(expertId) {
    return this.backend.pull(expertId);
  }

  listJobs() {
    return this.backend.listJobs();
  }

  listExperts() {
    return this.backend.listExperts();
  }

  activeManifest(domain) {
    return this.backend.activeManifest(domain);
  }

  /** Pin a new request to the manifest active now. */
  startRequest(opts) {
    return this.backend.startRequest(opts);
  }

  /** Complete a request on its pinned manifest; reports if a newer one is active. */
  finishRequest(requestId) {
    return this.backend.finishRequest(requestId);
  }

  requestStatus(requestId) {
    return this.backend.requestStatus(requestId);
  }
}

export { STAGES };
