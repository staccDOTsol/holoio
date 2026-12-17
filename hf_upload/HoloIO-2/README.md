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

- **Gate 1 = PASS (Ed25519, pinned public key):** `https://rpc.holosol.xyz/holoio/v1/run?task=<task>&src=<hex>` returns `hr1.holo-gw.<b64 canonical JSON>.<b64 ed25519 sig>` with `sig_alg:"ed25519"`, `model_sha` (HoloIO-1 `4cad7640…`), `input_sha`, `output_sha`, `slot` (finalized Solana slot), `ts` (unix ms), `f:"holo-f/1"`, `body` sha256, `payment:null`, `verification:{status:"unverified",ref:null}`. Public key `f73172f01e65e259429d7c1044731d9e7202f1f2365b71175dd14a5b401cc087` is pinned in **Solana memo tx `cFWUFxVibegGu2MM27kWNuikf9AbfxGLVKEqMWLuDTQWTFxZsauXUDZPKSZ22XAresqXizgJX6YMxEk9t2UGEkJ`**, `docs/HOLOIO1_PUBKEY.json`, GitHub, and this card; `scripts/verify_holoio1.py` checks against the pinned key (not `/pubkey`), verifies slot finalized/close via Solana RPC, reruns HoloIO-1 locally (NumPy backend) and compares output sha. Live run: `OK ... pinned_key=ok local_model_replay=exact`. Error calls (400) get **no** signed receipt.
- **Gate 2 = PASS (SPEC v0.22 §12):** signed canonical `holo/cairn/1` JSON cairns posted over **holo-gw `/cairn/v1`** and **HF dataset `staccs/holoio-cairns`**; two independent anchorers (Solana keypairs player-1/player-2) wrote Merkle roots to Solana memos (`2pGm9Sj…`, `5PqCEHPz…`) and published leaf lists at HF content addresses; pure f gives the same manifest from either anchorer leaf list and the deduped union. Evidence: `results/any_transport_cairns.json`.
- **Gates 3-4 = PASS** (`results/rebuild_gates.json`), **Gate 5 = BLOCKED** (no manifest-gated `/v1/models`/`results/live_manifest_gating.json`), **Gate 6 = MEASURED_DROPPED**, **Gate 7 = BLOCKED**. **pass_count: 4** (Steps 1-4 PASS; no "6 PASS").
- **HOLOIO-2 polish2:** headline fresh held-out seed 7007 **394/436 = 90.37%** (byte loss 0.00775 nats, ppl 1.00778, target token acc 99.673%); pre-polish seed 3003 baseline 89.68% (391/436); not exact: ctx 19/40, dns_q 20/40, echo 39/40.

## Provenance & scope

- Independent implementation; no leCore code/API/benchmark claims. Hologram organ is an independent minimal FHRR/VSA subset; see `docs/LECORE_PROVENANCE.md`.
- Not exact: ctx 19/40 and dns_q 20/40 are honest weak families; model is a research artifact, no live gateway inference wiring claimed.
- Initial HOLOIO-2 release commit `e2f5edbf0d82`; polish2 republish commit `c1442e5b6a7d`.
- GitHub: https://github.com/staccDOTsol/holoio · Collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e

*MIT. Experimental research software — verify everything, trust nothing you can't replay.*
