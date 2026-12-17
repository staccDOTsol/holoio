# Stranger-verifiable hr1 Ed25519 receipts (L10)

All served answer paths on `aichat.fyi` and `rpc.holosol.xyz` now emit `X-Holo-Receipt` headers in the uniform `hr1.<kid>.<base64url(payload)>.<base64url(ed25519_sig)>` format. A stranger can verify every receipt with a pinned public key; no shared HMAC secret is required.

## Keys (pinned in repo and served live)

- **aichat-edge** (`aichat.fyi`):
  - live: `https://aichat.fyi/.well-known/holoio-pubkey.json`
  - pinned: `docs/AICHAT_EDGE_PUBKEY.json`
  - key_id: `aichat-edge`, alg: `ed25519`
  - public key: `18f78fdf2a4e86382cf25cac5803e929018bd7e2f4548a1a624a71d7e24ca9e1`
  - private key: Cloudflare secret `HOLOIO_ED25519_PKCS8_HEX` on worker `aichat-edge-compat` (not in repo); local copy `~/.config/holoio/aichat_edge_ed25519.json` (`0600`)
- **holo-gw** (`rpc.holosol.xyz`):
  - live: `https://rpc.holosol.xyz/holoio/v1/pubkey`
  - pinned: `docs/HOLOIO1_PUBKEY.json`
  - key_id: `holo-gw`, alg: `ed25519`
  - public key: `f73172f01e65e259429d7c1044731d9e7202f1f2365b71175dd14a5b401cc087`

## Receipt shape

`X-Holo-Receipt: hr1.<kid>.<b64u(JSON payload)>.<b64u(Ed25519 sig)>`

Signature input is ASCII bytes `hr1.<kid>.<b64u(JSON payload)>`. The payload `body` field is the hex SHA-256 of the exact HTTP response bytes, so the receipt binds the answer body. `slot` is a finalized Solana slot.

- **aichat.fyi edge payload** includes `adapter: "aichat-edge"`, `sig_alg: "ed25519"`, `f_version: "holo-f/1"`, `slot`, `ts`, `body`.
- **holo-gw payload** includes `adapter` (resolved model/specialist), `sig_alg: "ed25519"`, `f_version: "holo-f/1"`, `manifest_slot`, `model_sha`, `input_sha`, `output_sha`, `seed`, `trace_root`, `slot`. `trace_root = sha256(canonical_json({f, input_sha, manifest_slot, model_sha, output_sha, seed, slot}))`.

## Verified live paths

`results/l10_stranger_receipts_conformance.json` — 10/10 checks true via `scripts/conformance_l10_receipts.py`:

| Path | Receipt key | Notes |
|---|---|---|
| `https://aichat.fyi/v1/chat/completions` JSON | `aichat-edge` Ed25519 | body hash + sig verified |
| `https://aichat.fyi/v1/chat/completions` SSE | `aichat-edge` Ed25519 | receipt over exact SSE bytes |
| `https://rpc.holosol.xyz/v1/chat/completions` JSON | `holo-gw` Ed25519 | `manifest_slot`, `seed`, `trace_root` recompute |
| `https://rpc.holosol.xyz/v1/chat/completions` SSE | `holo-gw` Ed25519 | receipt over exact SSE bytes |
| `https://rpc.holosol.xyz/holoio/v1/decision/route` | `holo-gw` Ed25519 | decision role receipt |
| `https://rpc.holosol.xyz/holoio/ladder/specialist` | `holo-gw` Ed25519 | `adapter=qwen3.5-0.8b/coding@s8403`, `model_sha` equals response `adapter_sha256` |
| `https://rpc.holosol.xyz/holoio/local-chat/v1/chat/completions` | `holo-gw` Ed25519 | `adapter=Qwen/Qwen3.5-0.8B` |
| `https://rpc.holosol.xyz/holoio/local-chat-abliterated/v1/chat/completions` | `holo-gw` Ed25519 | `adapter=Qwen/Qwen3.5-0.8B-abliteration-v3` |

Note: HoloIO-1 at `/holoio/v1/run` is excluded from L10 per spec and covered by L08. Image endpoints (`/v1/images/generations` and `/v1/images/edits` on aichat.fyi and rpc) also emit Ed25519 receipts; see `docs/IMAGES.md`.

## Changes shipped

- `worker_patches/aichat_edge_compat_holoio_chat.js`: replaced HMAC receipt helper with Ed25519 signing using `HOLOIO_ED25519_PKCS8_HEX`; added `GET /.well-known/holoio-pubkey.json`; deployed via `worker_patches/deploy_aichat_worker.py` (worker `aichat-edge-compat`).
- `scripts/serve_holoio_ladder.py`: signs 200 responses on `/specialist`, `/run`, and `/route` with holo-gw Ed25519 receipts via `holoio_openai_adapter.make_receipt_header`; background slot/catalog refresh; deployed on lt-1 and chi-1.
- `scripts/holoio_local_chat_server.py`: signs 200 chat responses with holo-gw Ed25519 receipts; background slot/catalog refresh; deployed on lt-1 (base + abliterated) and chi-1 (base).
- `/opt/holoio-decision/holoio_openai_adapter.py` refreshed on both nodes with the `adapter` receipt field used by decision, ladder and local-chat servers.

## Verify yourself

```bash
cd ~/holoio
.venv/bin/python scripts/conformance_l10_receipts.py
```

The script fetches live public keys, checks they match the pinned keys in `docs/`, makes live requests to each path, and verifies signature, exact body SHA-256, finalized slot, and (for holo-gw) `trace_root` recomputation.
