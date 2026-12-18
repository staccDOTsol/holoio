---
license: mit
tags: [holoio, byte-level, byte-native, holographic, hrr, fhrr, vsa, qwenputer, in-weight-memory, dns, http, bittorrent, xmemory, directml, amd]
library_name: custom
pipeline_tag: text-generation
---

[![FullStacc Radio — Night Shift 24/7. Listen live.](https://fullstacc.fun/hero.svg)](https://fullstacc.fun)

▶ **[Listen live — FullStacc Radio 24/7](https://fullstacc.fun)** · [Embed the player](https://fullstacc.fun/embed) · [Stream URL](https://fullstacc.fun/stream)

---


<!-- holoio-bookend-top -->
> **HoloIO Lab — byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) — Ed25519 receipt, key pinned in Solana memo `4PQxcE6w…`, verify with [`scripts/verify_holoio1.py`](scripts/verify_holoio1.py).
> **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [HoloIO-3](https://huggingface.co/staccs/HoloIO-3) · [HoloIO-4](https://huggingface.co/staccs/HoloIO-4) · [Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists) · [Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **Gates:** 1–5 + 7 PASS (self-run), 6 measured/dropped · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->


# HOLOIO-2 — 14.37M byte-native I/O model (polish2)

**Fresh held-out seed 7007: 394/436 = 90.37% exact** · 14,371,200 params · corpus v2 (ack, bt_ext, bt_hs, bt_msg, ctx, dns_q, echo, frame, http_req, http_resp, tracker) · **not exact** (weak families remain)

Byte-native transformer (8 layers, dim 384, 6 heads, ff 1024, max_len 176, 272-token vocab: 256 raw bytes + 16 control) packed with in-weight circuits (`circ.*`), FHRR/VSA hologram tensors (`holo.*`) and DeltaRAM (`delta_ram.weight`) in one safetensors checkpoint.

## HoloIO Userland 9B on AMD Strix Halo (2026-12-17)

- HoloIO Userland 9B (Qwen3.5-9B abliterated Q4_K_M, 6,979,975,392 bytes, sha256 `d7eb4fac...`) booted on a physical ASUS ROG Flow Z13 GZ302EA (Ryzen AI MAX+ 395, Radeon 8060S): GRUB 9B label, 9B banner, Wi-Fi association, and live HoloIO RPC turns confirmed on screen.
- Fixed 9B boot: model on `HOLOIO_DATA` is bind-mounted read-only at `/models/model.gguf` inside bwrap; Wi-Fi DHCP retries after association; online self-loop goal and tool-result visibility stop connectivity loops; crashes stay on screen.
- Also live: `rpc.holosol.xyz` CORS preflight fixed on registry/compute registry; Build canvas compact repair lane + validated fallback (0 lease charge on fallback); graph compute buy/sell seller endpoint UAT.
- Evidence: `evidence/amd_9b_model_load_fix_uat.json`, `evidence/amd_loop_online_fix_uat.json`, `evidence/rpc_cors_fix_uat.json`, `evidence/graph_buy_sell_uat.json`, `evidence/SPEC_REINDEX_STATUS.md`.
- Honest limit: real-hardware Vulkan throughput benchmark still pending; spec reindex is 234 pass / 55 partial / 22 miss / 2 blocked.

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

- **Gate 1 = PASS (Ed25519, key read from Solana pin memo via two RPC witnesses):** `https://rpc.holosol.xyz/holoio/v1/run?task=<task>&src=<hex>` returns `hr1.holo-gw.<b64 canonical JSON>.<b64 ed25519 sig>` with `sig_alg:"ed25519"`, `model_sha` (HoloIO-1 `4cad7640…`), `input_sha`, `output_sha`, `slot` (finalized), `ts`, `f:"holo-f/1"`, `body` sha256, `payment:null`, `verification:{status:"unverified",ref:null}`. Public key `f73172f0…c087` pinned in **Solana memo tx `4PQxcE6wfFTqwBiMgYLAiAXUNybx9SR5YgHz8u3wRM5cnYjW2oicpWgWVfB5Est2mj3PMsoxtjL4gVViYPARzdNk`**; `scripts/verify_holoio1.py` reads key+model_sha from that memo via **holosol + one independent RPC** (agree on tx slot/memo, block time, finalized slot window; tolerance 16 slots for head lag), reruns HoloIO-1 locally (`pin_memo_key_both_rpc=ok local_model_replay=exact`). Error calls get no receipt.
- **Gate 2 = PASS (SPEC v0.22 §12):** signed canonical `holo/cairn/1` cairns over holo-gw `/cairn/v1` + HF dataset `staccs/holoio-cairns`; two independent anchorers wrote Solana memo roots (`2pGm9S…`, `5PqCEH…`); same pure-f manifest from either leaf list and union (`results/any_transport_cairns.json`).
- **Gates 3-4 = PASS.**
- **Gate 5 = PASS as slot-pinned gating against a signed hash list (NOT canonical):** `/v1/models` serves manifest sha256 `1506e0ed…` slot `482428532` f `holo-f/1` pinned in Solana memo `2XQFMZ7b…`; `holoio-1` is `listed: true`, `canonical: false`; rule says signed hash list until f can assign verifiers; excludes `holoio-2` and aichat Qwen; stale slot 409; signed Ed25519 receipt; dual-RPC verified (`results/live_manifest_gating.json` all true).
- **Gate 6 = MEASURED_DROPPED.**
- **Gate 7 = PASS (unparked hfindex intake):** `swarm/hfindex_intake.py` + `tests/test_hfindex_intake.py` (5/5 OK) + `scripts/hfindex_intake_demo.py` → `results/hfindex_sim.json` `all_checks: true`: live HF index query, Arrow fingerprint from real local LoRA adapters (`domain_a`/`domain_b`, 42 pairs each, matches direct SVD), accepts 2 real adapters with signed `holo/cairn/1` claim cairns posted to holo-gw `/cairn/v1`, rejects real quantized `Qwen3.5-9B-Ablit-Qwencoin-GGUF` and base-hash mismatch, transport rejects tampered claim. Honest scope: no expert trained/activated or marked canonical; trust needs f-assigned verifier.
- `results/rebuild_gates.json`: **Gates 1-5 + 7 PASS (6 PASS gates), Gate 6 MEASURED_DROPPED; `pass_count: 6`** (step 6 is measured/dropped, not a PASS gate).
- **SPEC v0.28 folded:** one GPU start rule; base excludes outside-party items; budget enforced by provisioner with live-server reserve; Cherry GPU build machine only, auto-pushes HF/GitHub after eval/replay check; step 4 simulation does not unlock audits; launch honesty rewritten.
- **HoloIO-3 (~48.1M / ~50M target rung, SPEC §19):** config `configs/holoio3.json` (dim 576, 12 layers, 9 heads, ff 1536, 48,103,488 params), fresh eval seed 8008, training started on AMD GPU via torch-directml (`scripts/train_holoio3.py`, GPU trains only); eval/replay pipeline requires identical bytes on apple_metal + amd_vulkan with timeout-retry rule; Cherry API team plans returned no GPU plan -> local Mac+AMD path per v0.29; budget cap €223.89 recorded in cairn `4c784031af12…`.
- **HoloIO-2 seed 8008 baseline (same seed as HoloIO-3):** **394/436 = 90.37%** (`results/eval_holoio2_seed8008.json`; ack 40/40, bt_ext 40/40, bt_hs 40/40, bt_msg 36/36, echo 40/40, frame 39/40, http_req 39/40, http_resp 39/40, tracker 40/40, ctx 16/40, dns_q 25/40). HoloIO-3 must beat 90.37% on seed 8008 to publish.
- **First AMD specialist claim (SPEC v0.31):** base `Qwen/Qwen3.5-0.8B` (fits AMD; 1,838 specialized), weakest hfindex family `knowledge-citation` (count 2), seed 8101, signed `holo/cairn/1` claim hash `5bd90bbcd8d947b23ac16d52b9091ba5fe019f055f816674a9170365c8a19dce` posted to holo-gw `/cairn/v1` (`results/specialist_claims.json`). `/new` counts crawls not new repos; bases ranked by `/bases` specialized counts/created/downloads.
- **hfindex public proxy live:** `https://rpc.holosol.xyz/hfindex/` (GET/HEAD only, POST 405, no receipt, `/bases`+`/counts` 60s cache, raw 8787 bound 127.0.0.1; `deploy/holo-gw/hfindex_proxy.rs`, `docs/HFINDEX_PROXY.md`, `results/hfindex_proxy_probe.json`).
- **Seed sets verified distinct (Dec 17):** seed7007 sha256 `8acde1f1…`, seed8008 sha256 `7ed7f35b…`; **860 items differ, only 1 item overlaps** (`results/seed8008_vs_seed7007.json`). Equal 394/436 score is a coincidence, not duplicate eval data.
- **HoloIO-3 step-2500 checkpoint scored on seed 8008: 335/436 = 76.83%** (ctx 8/40, dns_q 16/40, ack 4/40; train loss ~0.03 at step 2600 shows memorization). Under HoloIO-2 baseline 394/436=90.37% → **RunPod pod terminated**; run needs more/harder/held-out-clean data, not more steps (`results/eval_holoio3_step2500_seed8008.json`, `results/holoio3_pipeline.json`).
- **Specialist claim withdrawn:** picking `knowledge-citation` by hfindex low coverage (2 repos) was wrong measure; spec requires lowest base **score** on public benchmark families. Qwen3.5-0.8B training failed dependency import (`transformers 5.27.1` / `peft 0.22` lazy import `ModuleNotFoundError: BloomPreTrainedModel`), no adapter saved. Added `benchmarks/public_exact_v1.jsonl` + `scripts/select_specialist_family.py` (requires measured base scores on >=2 families, picks lowest accuracy; evidence `results/base_family_selection.json` status blocked_no_base_scores).
- **HOLOIO-2 polish2:** fresh seed 7007 **394/436 = 90.37%** headline (byte loss 0.00775 nats, ppl 1.00778, token acc 99.673%); seed 3003 re-eval **391/436 = 89.68%**; not exact (ctx 19/40, dns_q 20/40, echo 39/40 seed7007).

## Provenance & scope

- Independent implementation; no leCore code/API/benchmark claims. Hologram organ is an independent minimal FHRR/VSA subset; see `docs/LECORE_PROVENANCE.md`.
- Not exact: ctx 19/40 and dns_q 20/40 are honest weak families; model is a research artifact, no live gateway inference wiring claimed.
- Initial HOLOIO-2 release commit `e2f5edbf0d82`; polish2 republish commit `0304aee87097`.
- GitHub: https://github.com/staccDOTsol/holoio · Collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e

*MIT. Experimental research software — verify everything, trust nothing you can't replay.*

<!-- holoio-bookend-bottom -->
---
### HoloIO Lab — verify everything, trust nothing you can't replay
- **Live call:** `curl -sD- "https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040"` → hr1 Ed25519 receipt (`model_sha`, `input_sha`, `output_sha`, finalized `slot`, `f`, `body` hash)
- **Verify locally:** `python scripts/verify_holoio1.py --task ack --src 000000070040 --checkpoint model.safetensors` (checks pinned key from Solana memo via holosol + independent RPC, reruns HoloIO-1, compares output sha)
- **Models:** HoloIO-1 5.25M exact codec/byte model · HoloIO-2 14.37M fresh seed 7007 **394/436 = 90.37%** (not exact; original seed 3003 391/436 = 89.68%)
- **Truth:** Gates 1–5 + 7 PASS self-run, Gate 6 measured/dropped; `/v1/models` is slot-pinned `listed: true, canonical: false` signed hash list; no outside verifier yet; coin not minted.
- **Links:** [GitHub](https://github.com/staccDOTsol/holoio) · [Collection](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [HoloIO-3](https://huggingface.co/staccs/HoloIO-3) · [HoloIO-4](https://huggingface.co/staccs/HoloIO-4) · [Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists) · [Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists) · [endpoint brief](docs/HOLOIO1_ENDPOINT.md) · [marketing collateral](docs/MARKETING_COLLATERAL.md)
*MIT. Experimental research software — verify everything, trust nothing you can't replay.*
<!-- /holoio-bookend-bottom -->
