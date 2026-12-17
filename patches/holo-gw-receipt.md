# holo-gw real signed `X-Holo-Receipt` patch (chi-1 + lt-1)

**Target source on the gateway hosts:** `/tmp/holosol-fix/crates/holo-gw/src/wares.rs`
(local reference tree: `/Users/stacc/holosol-latency/crates/holo-gw/src/wares.rs`).
**Patch file:** `patches/holo-gw-receipt.patch` (unified diff, 406 lines).
**Deployed binary path / service name:** confirm on each host (`systemctl cat holo-gw` / `ps aux | grep holo-gw`); typical install is `/usr/local/bin/holo-gw` with backup `/usr/local/bin/holo-gw.bak`.

This patch replaces the temporary `x-holo-receipt: holoio.v1.<ms>.<seq>.<hex>`
timestamp+random stub with the w20-compatible real receipt:

```
X-Holo-Receipt: hr1.<key_id>.<base64url(canonical-json(receipt))>.<base64url(HMAC-SHA256)>
```

Receipt fields (exact w20 eight-field schema):

```json
{"v":"holo/receipt/1","kind":"rpc","id":"<64 hex>","slot":<finalized int>,
 "f":"holo-f/1","body":"<sha256 exact response bytes>",
 "payment":{"method":"free"},
 "verification":{"status":"unverified","ref":null}}
```

## What changes in `wares.rs`

1. **Imports** — adds `axum::body::Body`, `http::header`, `base64::Engine`,
   `URL_SAFE_NO_PAD`, `bytes::Bytes`, `futures_util::StreamExt`,
   `hmac::{Hmac, Mac}`, `sha2::{Digest, Sha256}`, `std::sync::OnceLock`,
   `tokio::sync::Mutex`, `std::time::Instant`. All crates are already in
   `crates/holo-gw/Cargo.toml` at the workspace versions:

   - `axum = "0.8"` (workspace `0.8.9`)
   - `sha2 = "0.10"`, `hex = "0.4"`, `hmac = "0.12"`, `base64 = "0.22"`
   - `bytes = "1.10"`, `futures-util = "0.3"`, `tokio = "1.44"` (full),
     `reqwest = "0.12"` (`json`, `rustls-tls`), `serde_json = "1.0"`.

   If the `/tmp/holosol-fix` Cargo.toml is older, ensure those lines exist.

2. **New constants/helpers** in `wares.rs`:

   - `RECEIPT_HEADER = "x-holo-receipt"`, `RECEIPT_MAX_BODY_BYTES = 2 MiB`,
     `RECEIPT_MAX_HEADER_BYTES = 1024`.
   - `receipt_key_config()` reads `HOLO_RECEIPT_KEY_HEX` (fallback
     `HOLO_RECEIPT_KEY`), hex-decodes the HMAC key (min 8 bytes), reads
     `HOLO_RECEIPT_KEY_ID` (default `holo-gw`, validated
     `[A-Za-z0-9_-]{1,32}`). If missing/invalid no receipt is emitted (never
     fall back to a timestamp+random header).
   - `finalized_slot()` asynchronous cache (`OnceLock<tokio::sync::Mutex<(u64, Instant)>>`):
     returns `HOLO_RECEIPT_SLOT` if pinned for tests/offline nodes, otherwise
     POSTs `getSlot` with `{"commitment":"finalized"}` to
     `HOLO_RECEIPT_SLOT_RPC` (comma-separated URLs) or defaults
     `https://api.mainnet-beta.solana.com`,
     `https://solana-rpc.publicnode.com` with 1.5s timeout each; fresh cache
     4s, stale fallback 60s; only accepts `result > 0`.
   - `write_canonical_json()` / `canonical_json()` — sorted object keys,
     separator-tight JSON matching Python
     `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`
     (independent of `serde_json` feature flags).
   - `receipt_payment(headers, path)` — demand signal only:
     if response carries a decodable `PAYMENT-RESPONSE` (standard or URL-safe
     base64 JSON with `transaction`, optional `payer`, `credits_charged`),
     emit the w20 x402 shape
     `{"method":"x402","tx":tx,"payer":payer,"amount":"<credits>","resource":"<path>"}`
     (all fields capped to the w20 schema limits); otherwise emit
     `{"method":"free"}`. Never reads or writes verification.
   - `build_holo_receipt(key_id, key, kind, slot, path, status, body, payment)`:
     `body = hex(sha256(exact buffered response bytes))`, builds the eight-field
     receipt, canonical-serialises it, computes
     `HMAC-SHA256(key, "hr1.<key_id>.<payload_b64>")`, returns
     `hr1.<key_id>.<payload_b64>.<mac_b64>` or `None` if >1024 bytes.
   - `buffer_body_capped(body, 2 MiB)` — streams body frames through
     `Body::into_data_stream()`, accumulating up to 2 MiB; if the cap is
     exceeded or a frame errors it returns `Err(reconstructed Body)` so the
     client response is never lost/truncated.

3. **`wares_headers_middleware`**:
   - captures request path + websocket upgrade flag before `next.run(req)`;
   - still inserts `x-holosol-arena`, `x-holosol-wares`, `x-holosol-top-ev`;
   - **skips** (no receipt, body untouched): websocket upgrades, HTTP 101,
     `text/event-stream`, `application/x-ndjson`, `application/octet-stream`,
     `application/x-bzip2`, `application/x-zstd`, `/ws`, `/x402/stream*`,
     `/stream/*`, `/internal/stream*`, `/genesis.tar*`, `/snapshot.tar*`,
     `/incremental-snapshot*`, `/snapshots/*`;
   - buffers remaining non-streaming responses up to 2 MiB;
   - if key + finalized slot are available, computes payment and signed
     receipt over the **exact response bytes**, inserts `x-holo-receipt`;
   - rebuilds `Response::from_parts(parts, Body::from(bytes))` so body bytes
     are byte-identical to what was hashed.

4. **Remove any old temporary stub** in `/tmp/holosol-fix/.../wares.rs` that
   emits `holoio.v1.<ms>.<seq>.<hex>` (search for `holoio.v1`,
   `X-Holo-Receipt`, `x-holo-receipt`). If the host tree already contains a
   prior `build_holo_receipt`/`finalized_slot` (e.g. the Ed25519 variant that
   emits extra `sig_alg`/`ts` fields), delete/rename it first to avoid
   duplicate symbols and to keep the strict w20 eight-field schema.

## Apply / build / test

```bash
# on chi-1 and lt-1 (or locally in /tmp/holosol-fix)
ssh root@holosol-chi-1 'cd /tmp/holosol-fix && cp -a crates/holo-gw/src/wares.rs crates/holo-gw/src/wares.rs.bak.$(date +%s)'
scp patches/holo-gw-receipt.patch root@holosol-chi-1:/tmp/holosol-fix/holo-gw-receipt.patch
ssh root@holosol-chi-1 'cd /tmp/holosol-fix && git apply --check holo-gw-receipt.patch && git apply holo-gw-receipt.patch'
# if any temp/Ed25519 block was hand-added, edit wares.rs manually using the
# exact code in patches/holo-gw-receipt.patch and grep for leftover "holoio.v1"

ssh root@holosol-chi-1 'cd /tmp/holosol-fix && cargo test -p holo-gw wares::tests::wares_middleware -- --nocapture && cargo build --release -p holo-gw'
```

Quick local smoke test with a pinned slot (no RPC dependency):

```bash
HOLO_RECEIPT_SLOT=350000123 \
HOLO_RECEIPT_KEY_HEX=$(python3 -c 'import secrets;print(secrets.token_hex(32))') \
HOLO_RECEIPT_KEY_ID=holo-gw \
cargo run --release -p holo-gw -- --bind 127.0.0.1:18080
# expected: x-holo-receipt: hr1.holo-gw.<b64 payload>.<b64 mac>, <=1024 bytes
```

## Runtime environment on chi-1 / lt-1

Set in the systemd unit / env file used to launch holo-gw (keep secret out of
world-readable files; `chmod 600` env file):

```ini
Environment=HOLO_RECEIPT_KEY_ID=holo-gw
Environment=HOLO_RECEIPT_KEY_HEX=<64 lowercase hex chars = 32-byte HMAC key>
# optional overrides:
# Environment=HOLO_RECEIPT_SLOT_RPC=https://api.mainnet-beta.solana.com,https://solana-rpc.publicnode.com
# Environment=HOLO_RECEIPT_SLOT=350000123   # only for isolated tests; do not pin stale slot in production
```

Then `systemctl daemon-reload && systemctl restart holo-gw` (or whatever unit
name is confirmed on the host).

## Verify after deploy

```bash
curl -sS -D- -o /tmp/gw_body https://rpc.holosol.xyz/ | grep -i x-holo-receipt
# decode + MAC check with the same key:
HOLO_RECEIPT_KEY_HEX=<key> /Users/stacc/holoio/.venv/bin/python \
  /Users/stacc/holoio-swarm/workers/w41_real_receipt/scripts/verify_real_receipt.py
```

## Rollback

```bash
# on each host:
ssh root@holosol-chi-1 'cd /tmp/holosol-fix && cp crates/holo-gw/src/wares.rs.bak.<ts> crates/holo-gw/src/wares.rs && cargo build --release -p holo-gw'
ssh root@holosol-chi-1 'cp /usr/local/bin/holo-gw.bak /usr/local/bin/holo-gw && systemctl restart holo-gw'
# or: git checkout -- crates/holo-gw/src/wares.rs && rebuild && restart
```

Removing the `HOLO_RECEIPT_KEY_HEX` env var alone also disables receipt
emission (the patched middleware omits the header rather than emitting a stub).

## Honest limits

- `kind` is always `"rpc"` for holo-gw (it is the RPC gateway); aichat Worker
  emits `"inference"`.
- `verification` is always `{"status":"unverified","ref":null}` at serve time.
  Independent verifiers may later attach a ref via the codec helper; this
  middleware never claims verification.
- `payment` is a coarse demand signal from `PAYMENT-RESPONSE`/free; it never
  feeds trust or training (separate field).
- A body over 2 MiB, SSE/NDJSON, websocket, or archive stream gets **no**
  receipt header (never a false/partial commitment).
- This patch was not compiled inside the remote `/tmp/holosol-fix` tree in this
  worker (live servers are out of scope); the HMAC/canonical-JSON helper was
  compiled and cross-checked against the Python codec locally. Run the
  `cargo test`/`cargo build` steps above before restarting the live service.
