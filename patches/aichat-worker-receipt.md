# aichat-edge-compat Worker real `X-Holo-Receipt` patch

**Target:** deployed Cloudflare Worker `aichat-edge-compat` (`worker.js` bundle
that serves `https://aichat.fyi/v1/models` and the `/v1/*` edge wrapper).
**Patch file:** `patches/aichat-worker-receipt.patch` (unified diff against the
worker.js bundle; 169 lines).  Locally the bundle was inspected at
`/tmp/aichat-edge-compat.js` (multipart wrapper around `worker.js`) and the
bundled source helper comments point at `src/worker-directory.js` /
`src/...`; apply to whichever `worker.js` is deployed for the worker name
`aichat-edge-compat`.

This replaces the temporary `x-holo-receipt: holoio.v1.<ms>.<seq>.<hex>`
timestamp+random stub (and/or the earlier partial hr1 variant) with the real
w20-compatible HMAC-SHA256 receipt built with WebCrypto:

```
X-Holo-Receipt: hr1.<key_id>.<base64url(canonical-json(receipt))>.<base64url(HMAC-SHA256)>
```

```json
{"v":"holo/receipt/1","kind":"inference","id":"<64 hex>","slot":<finalized int>,
 "f":"holo-f/1","body":"<sha256 exact response bytes>",
 "payment":{"method":"free"},
 "verification":{"status":"unverified","ref":null}}
```

## What changes in the Worker wrapper

The patch rewrites the helper block immediately before
`var worker_default = {` and the `fetch(request, env, ctx)` wrapper method
(`__holoInner` and all existing routes are unchanged):

1. `__holoB64u(bytes)` — base64url without padding.
2. `__holoHex(bytes)` — lowercase hex encoder.
3. `__holoCanonical(value)` — recursive sorted-key, separator-tight JSON
   (`JSON.stringify` of keys/primitives, arrays in order); exactly matches the
   Python w20 canonical JSON (`allow_nan` not an issue for receipt fields).
4. `__holoReceiptKey(env)` — reads **`env.HOLO_RECEIPT_KEY`** (primary secret;
   also accepts legacy `env.HOLO_RECEIPT_KEY_HEX`). Accepts 64-char hex or
   base64/base64url key material, min 8 bytes; returns `Uint8Array` or null.
5. `__holoFinalizedSlot(env)` — `env.HOLO_RECEIPT_SLOT` override for tests;
   otherwise caches `getSlot` `{"commitment":"finalized"}` for 4s (60s stale
   fallback) against `env.HOLO_RECEIPT_SLOT_RPC` (comma-separated URLs) or
   defaults `https://api.mainnet-beta.solana.com`,
   `https://solana-rpc.publicnode.com`, each with 1.5s `AbortSignal.timeout`.
6. `__holoPayment(headers, path)` — decodes a `payment-response` header
   (standard/url-safe base64 JSON) into the w20 x402 shape
   `{"method":"x402","tx","payer","amount","resource"}` when valid, else
   `{"method":"free"}`. Demand signal only; never touches verification.
7. `__holoReceiptHeader(env, request, status, bodyBytes, headers)`:
   - derives `kind`: `rpc` for `/rpc` or `/evm/...`, else `inference`;
   - `body = hex(SHA-256(exact final response bytes))` via
     `crypto.subtle.digest("SHA-256", ...)`;
   - `slot` from `__holoFinalizedSlot(env)` (must be positive integer);
   - unique 64-hex `id = hex(SHA-256(body|slot|Date.now()|Math.random()))`;
   - canonical payload -> base64url -> `hr1.<key_id>.<payload>`;
   - `key_id = env.HOLO_RECEIPT_KEY_ID || "aichat-edge"` validated
     `[A-Za-z0-9_-]{1,32}`;
   - WebCrypto HMAC-SHA256:
     `crypto.subtle.importKey("raw", key, {name:"HMAC",hash:"SHA-256"}, false, ["sign"])`
     + `crypto.subtle.sign("HMAC", ck, TextEncoder().encode(signingInput))`;
   - returns `None` if key/slot missing or header >1024 bytes (never emits a
     fake/temporary header).
8. `worker_default.fetch` wrapper:
   - passes through websocket upgrades/webSocket responses, HTTP 101, SSE
     (`text/event-stream`) and NDJSON (`application/x-ndjson`) untouched;
   - reads the final response `ArrayBuffer` (after any body mutation, so the
     commitment is over exact bytes returned to the client);
   - deletes any upstream/temporary `X-Holo-Receipt` first;
   - if body <= 2 MiB, computes and sets the real signed header (catch block
     deletes the header rather than emitting an unsigned value);
   - **CORS expose:** always ensures `Access-Control-Expose-Headers` contains
     `X-Holo-Receipt` (appends to existing list or sets it).
   - returns `new Response(buf, {status, statusText, headers:h})` so response
     bytes are unchanged.

## Apply / build / deploy

```bash
# 1. back up the deployed bundle/source and apply patch (or paste the new block from the patch)
cp worker.js worker.js.bak.$(date +%s)
patch -p1 < /Users/stacc/holoio-swarm/workers/w41_real_receipt/patches/aichat-worker-receipt.patch
# If the deployed wrapper still contains the old timestamp+random block:
grep -n 'holoio.v1\|X-Holo-Receipt' worker.js
# Replace that block with the helper + fetch wrapper from the patch. Keep __holoInner unchanged.
node --check worker.js

# 2. set Worker secrets (wrangler prompts; value is 64 lowercase hex chars = 32-byte key)
npx wrangler secret put HOLO_RECEIPT_KEY --name aichat-edge-compat
npx wrangler secret put HOLO_RECEIPT_KEY_ID --name aichat-edge-compat   # value: aichat-edge
# optional plain vars in wrangler.jsonc / dashboard:
#   HOLO_RECEIPT_SLOT_RPC = "https://api.mainnet-beta.solana.com,https://solana-rpc.publicnode.com"
#   HOLO_RECEIPT_SLOT     = "<slot>"   # tests only, do not pin in prod

# 3. deploy and record version id for rollback
npx wrangler deploy --name aichat-edge-compat worker.js
# or: npx wrangler versions upload --name aichat-edge-compat worker.js
```

## Verify after deploy

```bash
curl -sS -D- -o /tmp/aichat_models.json https://aichat.fyi/v1/models | grep -iE 'x-holo-receipt|access-control-expose-headers'
# should be hr1.aichat-edge.<payload>.<mac>, <=1024 bytes, and X-Holo-Receipt listed in expose headers.
# decode + MAC + replay probe (configure HOLO_RECEIPT_KEY with the same key secret):
HOLO_RECEIPT_KEY_HEX=<hex> HOLO_RECEIPT_KEY_ID=aichat-edge \
  /Users/stacc/holoio/.venv/bin/python \
  /Users/stacc/holoio-swarm/workers/w41_real_receipt/scripts/verify_real_receipt.py
```

Useful one-off decode (without key) to confirm canonical schema:

```bash
/Users/stacc/holoio/.venv/bin/python - <<'PY'
import sys, urllib.request
sys.path.insert(0, '/Users/stacc/holoio-swarm/workers/w41_real_receipt')
from swarm.real_receipt import inspect_header
with urllib.request.urlopen(urllib.request.Request('https://aichat.fyi/v1/models', headers={'Cache-Control':'no-cache'}), timeout=15) as r:
    print(inspect_header(r.headers['X-Holo-Receipt']))
PY
```

## Rollback

```bash
# fastest: redeploy the backup bundle
cp worker.js.bak.<ts> worker.js
npx wrangler deploy --name aichat-edge-compat worker.js
# or roll back via wrangler versions to the version id recorded from the deploy
npx wrangler rollback --name aichat-edge-compat --version-id <previous-version-id>
# or dashboard: Workers -> aichat-edge-compat -> Deployments -> Rollback
```

Removing the `HOLO_RECEIPT_KEY` secret also disables receipt emission: the
patched wrapper deletes the header instead of emitting an unsigned stub.

## Caveats / honest limits

- `/v1/models` currently contains per-call dynamic fields (e.g. `created` and
  availability/worker counts), so two calls do not return byte-identical
  bodies even though each receipt's `body` matches the exact bytes served on
  that response.  The receipt commits the exact response bytes (correct), but a
  strict byte-for-byte replay of `/v1/models` will mismatch unless those
  dynamic fields are frozen or replay is checked on a deterministic endpoint
  (`/holoio/v1/run?task=ack&src=...` or an RPC body).  This patch does not
  change existing API body semantics.
- `payment` is `{"method":"free"}` unless an upstream `payment-response` header
  decodes; payment never affects verification/trust.
- This Worker patch was syntax-checked with `node --check` and its HMAC +
  canonical JSON output was decoded and MAC-verified with `swarm/real_receipt.py`
  locally.  Deployment to Cloudflare/live was **not** run from this worker.
