// Typed errors for the HoloIO TS/ESM SDK.
export class HoloError extends Error {
  /**
   * @param {string} code machine-readable rejection code
   * @param {string} stage stage that raised (validate/verify/train/eval/fingerprint/manifest/serve)
   * @param {string} message human-readable message
   * @param {object} [details]
   */
  constructor(code, stage, message, details = {}) {
    super(message);
    this.name = 'HoloError';
    this.code = code;
    this.stage = stage;
    this.details = details;
  }

  toJSON() {
    return { code: this.code, stage: this.stage, message: this.message, details: this.details };
  }
}

export const REJECT_CODES = Object.freeze({
  QUANT: 'quant_rejected',
  BASE_MISMATCH: 'base_hash_mismatch',
  UNVERIFIED: 'unverified',
  INVALID_SCHEMA: 'invalid_schema',
  OPT_IN_REQUIRED: 'opt_in_required',
  EVAL_FAILED: 'eval_failed',
  JOB_NOT_FOUND: 'job_not_found',
  EXPERT_NOT_FOUND: 'expert_not_found',
  MANIFEST_INVALID: 'manifest_invalid',
  ARTIFACT_HASH_MISMATCH: 'artifact_hash_mismatch',
  MANIFEST_NOT_SERVING: 'manifest_not_serving',
  REQUEST_NOT_FOUND: 'request_not_found',
});
