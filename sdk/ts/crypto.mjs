// Mock ed25519 manifest signing using Node's built-in crypto (no network, no deps).
// NOTE: this is a *mock* manifest authority: the keypair is local to the SDK state
// directory. It proves the signature/serialization path, not real Solana wallet custody.
import {
  createPrivateKey,
  createPublicKey,
  generateKeyPairSync,
  sign as cryptoSign,
  verify as cryptoVerify,
} from 'node:crypto';
import { canonicalJson, sha256Hex } from './canonical.mjs';

export function generateSigningKeyPair() {
  const { publicKey, privateKey } = generateKeyPairSync('ed25519');
  return {
    publicKey: publicKey.export({ type: 'spki', format: 'pem' }),
    privateKey: privateKey.export({ type: 'pkcs8', format: 'pem' }),
  };
}

export function signerId(publicKeyPem) {
  return 'ed25519:' + sha256Hex(publicKeyPem).slice(0, 24);
}

/** The signed body is the manifest without its `sig` field. */
export function unsignedManifest(manifest) {
  const body = { ...manifest };
  delete body.sig;
  return body;
}

export function manifestHash(manifest) {
  return sha256Hex(canonicalJson(unsignedManifest(manifest)));
}

/**
 * Sign a manifest object with an ed25519 private key (PEM).
 * Returns a new object with `sig_alg`, `signer` and base64 `sig` fields.
 */
export function signManifest(manifest, privateKeyPem) {
  const body = unsignedManifest(manifest);
  delete body.sig_alg;
  delete body.signer;
  body.sig_alg = 'ed25519-mock';
  const pub = createPublicKey(createPrivateKey(privateKeyPem));
  body.signer = signerId(pub.export({ type: 'spki', format: 'pem' }));
  const msg = Buffer.from(canonicalJson(body), 'utf8');
  const sig = cryptoSign(null, msg, createPrivateKey(privateKeyPem)).toString('base64');
  return { ...body, sig };
}

/**
 * Verify a signed manifest. Uses the manifest's embedded pubkey by default, or a
 * pinned public key when supplied (pin the key you trust, not the manifest's own).
 */
export function verifyManifest(manifest, pinnedPublicKeyPem = null) {
  if (!manifest || typeof manifest !== 'object' || typeof manifest.sig !== 'string') return false;
  if (manifest.sig_alg !== 'ed25519-mock') return false;
  const pubPem = pinnedPublicKeyPem || manifest.pubkey;
  if (typeof pubPem !== 'string') return false;
  try {
    const body = unsignedManifest(manifest);
    const msg = Buffer.from(canonicalJson(body), 'utf8');
    const sig = Buffer.from(manifest.sig, 'base64');
    const ok = cryptoVerify(null, msg, createPublicKey(pubPem), sig);
    if (!ok) return false;
    if (pinnedPublicKeyPem && manifest.pubkey !== pinnedPublicKeyPem) return false;
    return signerId(pubPem) === manifest.signer;
  } catch {
    return false;
  }
}
