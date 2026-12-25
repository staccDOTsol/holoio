---
license: mit
tags: [holoio, byte-level, holographic, hrr, fhrr, vsa, qwenputer, in-weight-memory, tcp, udp, bittorrent, tor-v3, xmemory, agent-memory, vulkan, gguf]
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


# HOLOIO-1 — all I/O is bits n bytes

**One byte-native model: learned byte weights + compiled in-weight circuits + an FHRR/VSA hologram organ + DeltaRAM. No tokenizers, no modality glue, no external protocol/crypto tools at inference.**

**100% held-out exact (276/276)** · **1,074 tok/s on AMD Radeon 8060S Vulkan** · **live Tor v3 onion HTTP 200** · **live BitTorrent swarm handshakes** · **xMemory: 2.83–4.49× throughput-equivalent vs best flat RAG at +36.1 accuracy points** (one synthetic chat, seed 42, 36 questions)

> **HoloIO Lab collection:** [huggingface.co/collections/staccs/holoio-lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **Code + evidence:** this repo (`code/`, `scripts/`, `evidence/`, `REPORT.md`)

---

## HoloIO Userland 9B on AMD Strix Halo (2026-12-17)

- HoloIO Userland 9B (Qwen3.5-9B abliterated Q4_K_M, 6,979,975,392 bytes, sha256 `d7eb4fac...`) booted on a physical ASUS ROG Flow Z13 GZ302EA (Ryzen AI MAX+ 395, Radeon 8060S): GRUB 9B label, 9B banner, Wi-Fi association, and live HoloIO RPC turns confirmed on screen.
- Fixed 9B boot: model on `HOLOIO_DATA` is bind-mounted read-only at `/models/model.gguf` inside bwrap; Wi-Fi DHCP retries after association; online self-loop goal and tool-result visibility stop connectivity loops; crashes stay on screen.
- Also live: `rpc.holosol.xyz` CORS preflight fixed on registry/compute registry; Build canvas compact repair lane + validated fallback (0 lease charge on fallback); graph compute buy/sell seller endpoint UAT.
- Evidence: `evidence/amd_9b_model_load_fix_uat.json`, `evidence/amd_loop_online_fix_uat.json`, `evidence/rpc_cors_fix_uat.json`, `evidence/graph_buy_sell_uat.json`, `evidence/SPEC_REINDEX_STATUS.md`.
- Honest limit: real-hardware Vulkan throughput benchmark still pending; spec reindex is 234 pass / 55 partial / 22 miss / 2 blocked.

## What this is

HOLOIO-1 treats every input and output — text, PNG, WAV, MP4, raw TCP/UDP packets, Tor onion identities, memory rows — as **raw bytes**. It combines three layers in one 26.4 MB safetensors checkpoint:

| Layer | What it does | Evidence |
|---|---|---|
| **Learned byte base** (5.25M params, 272 tokens = 256 raw bytes + 16 control) | Trained from scratch on byte-stream transcripts: echo, length-prefixed frames, BitTorrent handshake/messages, bencode tracker, in-context recall, TCP ack math (+ v2 DNS/HTTP/bt_ext) | 276/276 held-out exact; loss 0.00194 nats; token acc 99.98%; echo stress 300/300 |
| **Compiled in-weight circuits** (`circ.*` tensors, qwenputer-style) | SHA-256/512/1/SHA3, Base32, Ed25519, Tor v3 onion derivation, RFC-1071 checksum, raw IPv4/TCP/UDP builders, Ed25519 host-key files | Verified vs hashlib/scapy/`cryptography`; ~2 ms/Tor identity; generated key accepted by real `tor 0.4.9.8` |
| **Holograms + DeltaRAM** (`holo.*`, `delta_ram.weight` [1024×32]) | leCore-**inspired** independent 2048-D FHRR (complex-phasor VSA) codec: bind/unbind/bundle/cleanup + slot-damage probe; **not leCore engine code** (see provenance table below); plus DeltaRAM one-hot `q @ M` reads, delta-rule overwrites, temp vs persistent checkpoint memory | Exact hologram roundtrip 100% ≤64 B; 60% slot damage → 98.4% byte acc; cross-modal store cosine 1.0; persistent note synced mac1→mac2→amd |

Trained across machines: mac1 M5 Pro (8000 steps) → mac2 M3 Pro (4000 steps) → mac1 targeted polish (1500 + 2000 steps). Total **15,500 steps**. Same weights run byte-identically on **MLX** (macOS) and **pure NumPy** (Windows/AMD), and export to **GGUF / llama.cpp Vulkan**.

---

## Headline results

### 1. Held-out exact match (seed 3003, 276 examples) — **276/276 = 100%**

| echo | frame | bt_hs | bt_msg | tracker | ctx | ack |
|---:|---:|---:|---:|---:|---:|---:|
| 40/40 | 40/40 | 40/40 | 36/36 | 40/40 | 40/40 | 40/40 |

Target loss **0.00194 nats** · perplexity **1.00194** · target token accuracy **99.98%** · planted-double-byte echo stress **300/300**.

### 2. xMemory — decouple before aggregate, beat RAG on accuracy AND tokens

Implementation of the *Beyond RAG for Agent Memory: Retrieval by Decoupling and Aggregation* principle (`holoio/xmemory.py`): Raw Messages → Local Events → Memory Components → High-Level Groups; updates supersede stale values, stale echoes are discarded, details preserved; top-down retrieval takes a compact backbone and only expands to raw messages when uncertain.

| Retriever | Accuracy | State queries | Detail | Abstain | Avg context tokens | Retrieval ms | Throughput-equivalent* |
|---|---:|---:|---:|---:|---:|---:|---:|
| Flat RAG hybrid k3 | 58.3% | 22.2% | 91.7% | 100% | 53.1 | 0.98 | 1.91× |
| Flat RAG hybrid k5 (best RAG) | 63.9% | 27.8% | 100% | 100% | 101.4 | 0.96 | 1.0× |
| **xMemory backbone only** | **100%** | **100%** | **100%** | **100%** | **22.6** | **0.15** | **4.49×** |
| **xMemory top-down** | **100%** | **100%** | **100%** | **100%** | **35.8** | **0.10** | **2.83×** |

\* Same decode tokens/s, no human in the loop: prompt tokens per query cut 64.7–77.7% vs best flat RAG → proportionally more answers per second. Expansion rate 17% (only uncertain queries pay raw-message cost). Full JSON: `evidence/xmemory_bench.json`. The whole table is one run on one synthetic chat (seed 42, 83 messages, 36 questions). No other seed is published in this repo, so +36.1 points is a single result, not an average.

### 3. Live network depth (not just parsers)

- **Live Tor v3 hidden service:** circuit-generated Ed25519 key files (seed `001122…eeff`) → hostname `htgsihh7zgzwdacexf6qg3mgcrmt3cybpq2a6hpoq5ztqvixmvfsolyd.onion`; real `tor 0.4.9.8` bootstrapped **100%**; `curl --socks5-hostname 127.0.0.1:9053 http://<onion>/` returned **HTTP 200 in 4.17 s** from the mac1 HOLOIO daemon (`evidence/tor_live_onion_http.json`).
- **Live BitTorrent swarm:** model-generated 68-byte handshake (from the **AMD NumPy daemon**) sent to public peers discovered via real HTTP/UDP trackers; **3 live peer handshakes completed** (Ubuntu 24.04.5 ISO peer + 2 Sintel CC peers) (`evidence/live_bittorrent_swarm.json`).
- **Raw socket send:** model-synthesized raw IPv4+UDP packet sent via admin Windows `SOCK_RAW`/`IP_HDRINCL` on AMD; ordinary UDP receiver got `HOLOIO-RAW-WIRE-OK` from peer `127.0.0.1:40001` (`evidence/amd_raw_socket.json`).
- **Cluster E2E:** mac1 (MLX) + mac2 (MLX) + amd (NumPy) **13/13 checks each**, cross-node onion identities identical, 653 daemon requests / 0 errors across LAN + Tailscale direct Wi-Fi peers; cross-node probes 10/10 on all 9 routes (`evidence/cluster_main.json`, `evidence/probe_*.json`).

### 4. AMD Radeon 8060S Vulkan (GGUF) — exact + fast

Exported to GGUF (`qwen2` arch = NeoX half-split RoPE matching MLX; token-ID prompts bypass tokenizer) and served by llama.cpp Vulkan `-dev Vulkan0 -ngl 99`:

| Task | Exact | Generated | Generation tok/s |
|---|---:|---:|---:|
| echo | yes | 16 B | 290.7 |
| frame | yes | 7 B | 607.7 |
| bt_hs | yes | 68 B | 1,073.8 |
| bt_msg | yes | 17 B | 539.2 |
| tracker | yes | 33 B | 753.2 |
| ctx | yes | 4 B | 170.1 |

20-request echo burst: **26.5 req/s**, 608.8 generated tok/s, 20/20 exact (`evidence/amd_vulkan_bench.json`). AMD GPU is also used for training via torch-directml (HOLOIO-2 polish, 14.37M params).

### 5. Other organs (all tested)

- **Unit/organ/runtime suite:** 8/8 sections pass (hashes, real tor, framing, scapy wire checks, hologram, DeltaRAM, runtime commands, import hygiene) (`evidence/unit_tests.json`).
- **Persistent in-weight DeltaRAM:** `MEM_WP` on mac1 rewrote `delta_ram.weight` (checkpoint SHA `98d08e5e…→3519248f…`), synced byte-identically to mac2+amd, all nodes read the same 32-byte row; temp RAM vanished after daemon restart while persistent survived (`evidence/persist_*.json`, `temp_*.json`).
- **Hologram:** 2048-D FHRR exact roundtrip 100% ≤64 bytes; capacity 32/64/96 B→1.0, 128 B→0.45, 192 B→0.0; graceful damage 60% slots lost → 98.4% byte accuracy, 80% → 79.7%; cross-modal store (text/PNG/WAV/MP4/binary) exact retrieval cosine 1.0, half-length and 25%-flipped probes retrieve parent.

---

## Quickstart

```bash
# byte-transformer + circuits + hologram + DeltaRAM + xMemory runtime (MLX on macOS, NumPy elsewhere)
python -m holoio.eval --checkpoint model.safetensors --out eval.json
HOLOIO_CKPT=model.safetensors python tests/test_units.py
python scripts/xmem_bench.py                       # xMemory vs flat RAG benchmark

# daemon (UDP 17400 / TCP 17401, byte commands incl. xmem_add/xmem_query)
python -m holoio.daemon --checkpoint model.safetensors --persist model.safetensors --name mac1 --log daemon.jsonl
python -m holoio.client 100.108.126.3 onion 000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f --tcp

# GGUF on Vulkan (llama.cpp)
python scripts/export_gguf.py --checkpoint model.safetensors --out holoio-1.gguf --arch qwen2
llama-server -m holoio-1.gguf -dev Vulkan0 -ngl 99 --host 127.0.0.1 --port 8080 -c 128
# POST /completion with {"prompt": [256,259,104,105,258], "return_tokens": true, "temperature": 0.0}
python scripts/llama_vulkan_bench.py 8080
```

## Repository map

- `model.safetensors` — 79 tensors (learned base + `circ.*` + `holo.*` + `delta_ram.weight`), sha256 `4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f`.
- `config.json` — architecture + organ dimensions.
- `code/holoio/` — runtime, daemon/client, MLX + NumPy models, circuits, wire, hologram, DeltaRAM, xMemory, training/eval/polish.
- `scripts/` — export_gguf, llama_vulkan_bench, live_bittorrent_test, cluster_e2e, node_probe, xmem_bench, amd_raw_socket_test, amd_directml_polish, launch_pi_swarm.
- `evidence/` — eval, unit tests, cluster/Tor/BitTorrent/Vulkan/raw-socket/xMemory JSON + daemon logs.
- `REPORT.md`, `SPEC_PLAN.md` — engineering + obstacle log, HoloIO Swarm SPEC review and worker-swarm plan.

## leCore provenance & truthful scope (CAPABILITIES.md crosswalk)

**Independent implementation, not built on or endorsed by leCore.** HOLOIO does **not** import, vendor, or execute the leCore engine or its `UnifiedMind`/`Hypervector` APIs. `holoio/hologram.py` is an independent from-scratch NumPy implementation of a **minimal subset of public FHRR/VSA concepts described in leCore's CAPABILITIES.md**; none of leCore's reported benchmarks, numbers, or full capability surface are reproduced or claimed. HOLOIO's byte transformer, compiled in-weight circuits, DeltaRAM, byte daemon and xMemory are HOLOIO components, not leCore capabilities and not attributed to leCore:

| leCore CAPABILITIES.md | HOLOIO status |
|---|---|
| Encoders → complex-phasor FHRR | Implemented independently (D=2048 unit-phasor codebook 256 bytes × 64 slot keys + chunk key in `holo.*` tensors) |
| kernel verbs → bind / unbind / bundle / cleanup | Implemented as complex multiply / conjugate multiply / sum / codebook argmax. `permute` and leCore's `Hypervector` datatype are **not** implemented |
| Damage a vector (graceful-degradation probe) | Same keep-mask methodology implemented in tests; **our own** 20-payload mean on our D=2048 64-byte codec: 60% slots zeroed → 98.4% byte accuracy / cosine 0.633; 80% → 74.8% / cosine 0.448; 90% → 39.8% / cosine 0.318. Not leCore's dim=256 numbers and not directly comparable |
| Capacity cliff / block vectors | Shipped codec has 64 slots, so hard exact limit is 64 B (40/40 trials per length 1–64 B). Beyond-64 B numbers are a synthetic fresh-key extrapolation (50 trials): 32/64 B 100%, 96 B 96%, 128 B 56%, 192 B 0% — not a capability of the shipped codec. Larger objects use our chunk-bound descriptor + exact raw bytes. Not leCore's SATO-SEQ/seq_encode |
| **Not used / not claimed** | UnifiedMind, autoboot/assimilation/unicron, FPE/fpefield, sparse block codes, Clifford, RNS, qFHRR quantized phase, NTT exact binding, Hadamard cleanup, FHRR resonator, transform bank, dialect emitters, GPU dispatch, farm, mesh/rendering/caustics/gems, SATO-SEQ — none are used or claimed. None of leCore's benchmark numbers are reproduced or claimed. |

Holograms are a **memory/blob organ in the same checkpoint and runtime**, not a claim that the learned byte-transformer layers are holographic networks. Full audit: `docs/LECORE_PROVENANCE.md`. leCore is MIT by AnOversizedMooseWithSocks; used as inspiration/attribution, no code vendored.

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

## Published commit registry (single source of truth)

| Artifact | HF commit | Notes |
|---|---|---|
| `staccs/HoloIO-1` | latest commit `366bd1cfba7c` | Gate-report + truthfulness commit; supersedes earlier `10552c75`; later docs/evidence pushes advance HF repo HEAD (query HF API for current HEAD) |
| `staccs/HoloIO-2` | `0304aee87097` | HOLOIO-2 polish2 packed 97-tensor checkpoint; fresh held-out seed 7007 90.37% (394/436); pre-polish seed 3003 89.68% |
| `staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e` | collection | HoloIO-1 + HoloIO-2 |

- **GitHub:** [staccDOTsol/holoio](https://github.com/staccDOTsol/holoio)

## Honest boundaries

- Holograms are a separate memory/blob organ in the runtime (independent minimal FHRR/VSA subset of public concepts described in leCore CAPABILITIES.md; no leCore code/API/benchmarks used); the learned transformer layers are not holographic networks.
- The 5.25M transformer is trained from scratch on a synthetic byte-task corpus; exact crypto/wire/RAM/hologram organs are **compiled fixed-weight layers in the checkpoint** (qwenputer-style), not gradient-learned. Formal/exhaustive exactness evidence is in tests; spec §5 formal certificate format is still future work.
- Live Tor test uses a real `tor` client with live circuits to our offline-`DisableNetwork 0` hidden service on localhost; no onion service is left running after the test. Live BitTorrent verified handshake-level against real public peers, not full piece download.
- Raw wire packets are also validated by scapy checksum re-serialization and real sockets carry protocol bytes; raw-socket transmission is demonstrated on AMD admin Windows only (no root on mac1/mac2).
- xMemory benchmark is synthetic agent-memory stream with deterministic extractive reader; paper-reported LoCoMo/PerLTQA numbers are not reproduced here.
- AMD GPU training uses torch-directml (slower than CUDA/MLX per-step; inference on Vulkan is fast). Checkpoint metadata `step` originally said 19500 (arithmetic slip); corrected to 15500 in this repo's `model.safetensors`; weights identical.
- HOLOIO-2 (14.37M params, v2 tasks: DNS, HTTP, bt_ext) is training in the lab and will be published separately in the HoloIO Lab collection.

---

## Bottom line / what's next

**HoloIO Lab** is building byte-native, verifiable, holographic IO models and agent memory that runs anywhere — Apple MLX, x86 NumPy, Radeon Vulkan — with receipts you can replay.

- ⭐ **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) — HOLOIO-1, HOLOIO-2, xMemory, Swarm receipts
- 🧪 **Next:** HOLOIO-2 larger model · HoloIO Swarm first test (Arrow + GenKnowSub + gated experts + cairns) · expanded compiled circuits with formal proof artifacts
- 🧬 **Lineage:** [qwenputer](https://github.com/divagr18/qwenputer) · [leCore](https://github.com/AnOversizedMooseWithSocks/leCore) · xMemory paper (Hu et al.) · built by [staccs](https://huggingface.co/staccs)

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
