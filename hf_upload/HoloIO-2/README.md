---
license: mit
tags: [holoio, byte-level, byte-native, holographic, hrr, fhrr, vsa, qwenputer, in-weight-memory, dns, http, bittorrent, xmemory, directml, amd]
library_name: custom
pipeline_tag: text-generation
---

# HOLOIO-2 — 14.37M byte-native I/O model (polish2)

**Fresh held-out seed 7007: 394/436 = 90.37% exact** · 14,371,200 params · corpus v2 (ack, bt_ext, bt_hs, bt_msg, ctx, dns_q, echo, frame, http_req, http_resp, tracker) · **not exact** (weak families remain)

Byte-native transformer (8 layers, dim 384, 6 heads, ff 1024, max_len 176, 272-token vocab: 256 raw bytes + 16 control) packed with in-weight circuits (`circ.*`), FHRR/VSA hologram tensors (`holo.*`) and DeltaRAM (`delta_ram.weight`) in one safetensors checkpoint.

## Fresh held-out result (seed 7007, per_task=40)

| Task | Exact | Notes |
|---|---:|---|
| ack | 40/40 | TCP ack math |
| bt_ext | 40/40 | BitTorrent extension handshake |
| bt_hs | 40/40 | 68-byte handshake |
| bt_msg | 36/36 | peer wire framing |
| ctx | 19/40 | 47.5%, key/value recall weak |
| dns_q | 20/40 | 50%, label-length off-by-one |
| echo | 39/40 | 97.5%, one dropped byte |
| frame | 40/40 | length-prefixed copy |
| http_req | 40/40 | HTTP/1.0 request |
| http_resp | 40/40 | HTTP/1.0 response + body |
| tracker | 40/40 | bencode tracker |
| **Overall** | **394/436 = 90.37%** | byte loss 0.00775 nats, ppl 1.00778, target token acc 99.673% |

Evidence: `evidence/eval_holoio2_seed7007.json` (fresh seed headline). Pre-polish initial release seed 3003 was 391/436 = 89.68% (pre-polish2 baseline; polish2 seed 3003 is reported separately when available).

## Training

- Phase 1: mac1 M5 Pro, 8000 steps, corpus v2, data_seed 1101.
- AMD Radeon 8060S DirectML polish1: 2000 steps, lr 8e-5 (`holoio2_amd_polish.safetensors`).
- AMD Radeon 8060S DirectML polish2: 1500 steps, lr 5e-5 (targeted dns_q/ctx/frame/http_resp/bt mix; source sha256 `2eec6990de84b5e872f138ac6f01965952fe2f5fa9eb4c9312fde2c3dac4eb7b`).
- Total optimizer steps: 11,500. Packed 97 tensors (75 model weights + 22 circuit/holo/DeltaRAM extras preserved from the pack).

## Checkpoint

- `model.safetensors` — 97 tensors, 62,886,874 bytes, sha256 `a25e76defa24ef5ab4e678c726c262b7fcf8f97a281f52bc1fe0baa123434890`.
- `config.json` — architecture + organ dims + checkpoint sha.

## Rebuild gate & public-deployment honesty (corrected 2026-12-17)

- **HoloIO-1 endpoint live on holo-gw:** `https://rpc.holosol.xyz/holoio/v1/run?task=<task>&src=<hex>` with public key endpoint `https://rpc.holosol.xyz/holoio/v1/pubkey`.
- **Ed25519 signatures (publicly verifiable — no shared secret):** header `hr1.holo-gw.<base64url(canonical JSON)>.<base64url(ed25519 signature)>`. Published public key: `f73172f01e65e259429d7c1044731d9e7202f1f2365b71175dd14a5b401cc087` (`docs/HOLOIO1_PUBKEY.json`, `/holoio/v1/pubkey`); private seed only in the box env. Receipt carries `sig_alg:"ed25519"`, `model_sha:"4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f"` (HoloIO-1 checkpoint), `input_sha`, `output_sha`, `slot` (finalized Solana slot), `f:"holo-f/1"`, `body` (sha256 of response bytes), `payment:null`, `verification:{status:"unverified",ref:null}`.
- **Public replay script:** `scripts/verify_holoio1.py` fetches the endpoint + pubkey, verifies the Ed25519 signature, checks canonical JSON/body/model/input/output hashes, then reruns HoloIO-1 locally (NumPy backend) and compares output sha: `OK task=ack slot=... local_model_replay=exact`.
- **Gate 1 = PASS** (`results/rebuild_gates.json`): named HoloIO-1 endpoint Ed25519 receipt with model_sha/input_sha/output_sha/slot/f/body, reference-kernel replay exact for ack/echo/frame/dns_q. aichat `/v1/models` receipt is HMAC-SHA256 (out of scope for §15.1) and not counted toward replay.
- **SPEC v0.22 Gate 2 re-run pending:** qwencoin graph cut; cairns are signed JSON `holo/cairn/1` on any transport with two independent anchorers and finalized Solana memos. `results/any_transport_cairns.json` is missing, so Gate 2 is BLOCKED and Steps 3-4 are BLOCKED by gated order.
- **Gate 5 = BLOCKED:** `/v1/models` is not gated on `manifest(slot)`; `results/live_manifest_gating.json` evidence is missing.
- **Gate 6 = MEASURED_DROPPED:** w24 cost measurement dropped the `expert_hash` header rule (not a PASS gate).
- `results/rebuild_gates.json`: **pass_count: 1** (Gate 1 PASS; Gate 2-5 BLOCKED; Gate 6 MEASURED_DROPPED; Gate 7 BLOCKED). Do not cite "6 PASS".
- **HOLOIO-2 polish2:** headline fresh held-out seed 7007 **394/436 = 90.37%** (byte loss 0.00775 nats, ppl 1.00778, target token acc 99.673%); pre-polish seed 3003 baseline 89.68% (391/436); not exact: ctx 19/40, dns_q 20/40, echo 39/40.

## Provenance & scope

- Independent implementation; no leCore code/API/benchmark claims. Hologram organ is an independent minimal FHRR/VSA subset; see `docs/LECORE_PROVENANCE.md`.
- Not exact: ctx 19/40 and dns_q 20/40 are honest weak families; model is a research artifact, no live gateway inference wiring claimed.
- Initial HOLOIO-2 release commit `e2f5edbf0d82`; polish2 republish commit `c1442e5b6a7d`.
- GitHub: https://github.com/staccDOTsol/holoio · Collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e

*MIT. Experimental research software — verify everything, trust nothing you can't replay.*
