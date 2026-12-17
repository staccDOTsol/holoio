// Deterministic canonical JSON + hashing helpers (no external deps).
import { createHash } from 'node:crypto';

/**
 * Canonical JSON: object keys sorted lexicographically, no whitespace.
 * Arrays keep their order. `undefined` object properties are omitted.
 * Numbers must be finite (JSON already forbids NaN/Infinity).
 */
export function canonicalJson(value) {
  if (value === null) return 'null';
  const t = typeof value;
  if (t === 'number') {
    if (!Number.isFinite(value)) throw new TypeError('canonicalJson: non-finite number');
    return JSON.stringify(value);
  }
  if (t === 'string' || t === 'boolean') return JSON.stringify(value);
  if (t === 'undefined') return 'null';
  if (Array.isArray(value)) {
    return '[' + value.map((v) => canonicalJson(v === undefined ? null : v)).join(',') + ']';
  }
  if (t === 'object') {
    const keys = Object.keys(value)
      .filter((k) => value[k] !== undefined)
      .sort();
    return '{' + keys.map((k) => JSON.stringify(k) + ':' + canonicalJson(value[k])).join(',') + '}';
  }
  throw new TypeError(`canonicalJson: unsupported type ${t}`);
}

export function sha256Hex(data) {
  return createHash('sha256').update(data).digest('hex');
}

export function sha256Canonical(value) {
  return sha256Hex(canonicalJson(value));
}

export function clone(value) {
  return JSON.parse(JSON.stringify(value));
}
