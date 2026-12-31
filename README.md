> **Support independent research (one-time or monthly):** [Sponsor on GitHub Sponsors](https://github.com/sponsors/staccDOTsol)

---
license: mit
tags: [holoio, byte-level, holographic, hrr, fhrr, vsa, qwenputer, in-weight-memory, tcp, udp, bittorrent, tor-v3, xmemory, agent-memory, vulkan, gguf]
library_name: custom
pipeline_tag: text-generation
---

<!-- holoio-bookend-top -->
> **HoloIO Lab — byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) — Ed25519 receipt, key pinned in Solana memo `4PQxcE6w…`, verify with [`scripts/verify_holoio1.py`](scripts/verify_holoio1.py).
> **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **Gates:** 1–5 + 7 PASS (self-run), 6 measured/dropped · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->

> **Privacy first. Abliterated first. No operator.** No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.
>
> **Qubes + Omarchy userland:** compartmented HoloIO userland, no human in the loop ever required. Bootable images: https://github.com/staccDOTsol/holoio-userland

## Downloads (torrent first, Tor mirror, GitHub fallback)

- Site: https://holoio.app/downloads
- Tor hidden service mirror: `http://inx57hht3cakte4ym427ob2d5zwswen72hjahjquthvymonzvgf6lzad.onion/`
- GitHub release: https://github.com/staccDOTsol/holoio/releases/tag/holoio-ladder-20261217
- Desktop client: `desktop/holoio_desktop.py` (macOS/Linux/Windows packages in the release)
- Sharded files and torrents: 28 release artifacts in 16 MiB shards with manifests, 56 torrents seeded on lt-1
- Details: `docs/DOWNLOADS.md`

## Live gateway update (2026-12-17)

- **158 models / 149 specialist entries** live at `https://rpc.holosol.xyz/v1/models` (availability-discovered, hr1 Ed25519 receipts)
- **Qwen4-35B-A3B 15-specialist matrix** live on pod `xcsnm6iagj9323` (Unsloth 4-bit loader, 48GB Blackwell MIG); `results/qwen4_matrix_conformance.json` all checks true
- **Qwen3.5-0.8B** free-local chat + **18 specialist categories** live on both nodes; seed 8402 fleet `language-fix`, `dialogue-care`, `marketing-seo` added (`staccs/Qwen3.5-0.8B-HoloIO-Specialists-v3`, `results/specialist_v3_conformance.json`)
- **NVIDIA Nemotron 3.5 family**: 5 live router models -> **91 dynamic hfindex lanes** + local **NVIDIA-Nemotron-3.5-Decision-8B** System One API with **7 signed decision/route lanes**; `results/nvidia_decision_conformance.json` 11/11 true
- **OpenAI Realtime full duplex** on WebSocket `/v1/realtime` and WebRTC `/v1/realtime/calls` (PCM16 audio frames, Whisper transcription, TTS deltas, signed response.done receipt); `results/realtime_conformance.json` 12/12 true
- **Arrow router** live on both ladder nodes (`/holoio/ladder/route`, Arrow+trust two-hop); Decision-8B vs Arrow A/B in `results/decision_vs_arrow_ab.json`
- Spec audit: **191/258 fully hit, 38 partial, 29 unresolved** (`docs/SPEC_v050_STATUS.md`), no fake pass markers
- Docs: `docs/QWEN4_MATRIX.md`, `docs/SPECIALIST_V3.md`, `docs/NVIDIA_FAMILY.md`, `docs/REALTIME.md`, `docs/RECEIPT_FIELDS.md`



## HoloIO Userland 9B live on AMD Strix Halo (2026-12-17)

- **Real hardware:** HoloIO Userland 9B (Qwen3.5-9B abliterated Q4_K_M, 6,979,975,392 bytes, sha256 `d7eb4fac...`) booted on a physical ASUS ROG Flow Z13 GZ302EA (Ryzen AI MAX+ 395, Radeon 8060S): GRUB 9B label, 9B banner, Wi-Fi association, and live HoloIO RPC turns confirmed on screen.
- **Fixes shipped:** 9B model on `HOLOIO_DATA` is bind-mounted read-only at `/models/model.gguf` inside bwrap; Wi-Fi DHCP retries after association; online self-loop goal + preserved tool results end connectivity loops; crashes stay on screen.
- **Also fixed/deployed:** `rpc.holosol.xyz` CORS preflight on registry/compute registry; Build canvas compact single-lane repair + validated deterministic fallback (0 lease charge on fallback); graph compute buy/sell seller endpoint UAT.
- **Evidence:** `results/amd_9b_model_load_fix_uat.json`, `results/amd_loop_online_fix_uat.json`, `results/rpc_cors_fix_uat.json`, `results/build_compact_fallback_uat.json`, `results/build_pinball_uat.json`; userland repo `github.com/staccDOTsol/holoio-userland`.
- **Honest limit:** real-hardware Vulkan throughput benchmark still pending; spec reindex is 234 pass / 55 partial / 22 miss / 2 blocked.

# HOLOIO-1 — all I/O is bits n bytes

**One byte-native model: learned byte weights + compiled in-weight circuits + an FHRR/VSA hologram organ + DeltaRAM. No tokenizers, no modality glue, no external protocol/crypto tools at inference.**

**100% held-out exact (276/276)** · **1,074 tok/s on AMD Radeon 8060S Vulkan** · **live Tor v3 onion HTTP 200** · **live BitTorrent swarm handshakes** · **xMemory: 2.83–4.49× throughput-equivalent vs best flat RAG at +36.1 accuracy points** (one synthetic chat, seed 42, 36 questions)

> **HoloIO Lab collection:** [huggingface.co/collections/staccs/holoio-lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **Code + evidence:** this repo (`code/`, `scripts/`, `evidence/`, `REPORT.md`)

---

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

- `model.safetensors` — 79 tensors (learned base + `circ.*` + `holo.*` + `delta_ram.weight`), sha256 `4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f` (published on Hugging Face `staccs/HoloIO-1` and as GitHub release asset `holoio1.safetensors`; not tracked in git).
- `config.json` — architecture + organ dimensions.
- `code/holoio/` — runtime, daemon/client, MLX + NumPy models, circuits, wire, hologram, DeltaRAM, xMemory, training/eval/polish.
- `scripts/` — export_gguf, llama_vulkan_bench, live_bittorrent_test, cluster_e2e, node_probe, xmem_bench, amd_raw_socket_test, amd_directml_polish, launch_pi_swarm.
- `evidence/` — eval, unit tests, cluster/Tor/BitTorrent/Vulkan/raw-socket/xMemory JSON + daemon logs.
- `REPORT.md`, `SPEC_PLAN.md` — engineering + obstacle log, HoloIO Swarm SPEC review and worker-swarm plan.

### Artifact formats and tensor types

- `results/holoio-1.gguf` (also GitHub release asset [`holoio-1.gguf`](https://github.com/staccDOTsol/holoio/releases/tag/holoio-ladder-20261217), sha256 `99cae97238822f16b4b9fb52e8394b795d114a711bef427567949662a7f416f5`): GGUF v3, `general.architecture=qwen2`, `general.file_type=0`. All 57 tensors are **F32**, 5,254,400 elements, 21,027,904 B (`scripts/export_gguf.py` casts every weight to `float32`).
- [`staccs/HoloIO-1`](https://huggingface.co/staccs/HoloIO-1) `model.safetensors` (also release asset `holoio1.safetensors`, 26,417,386 B, sha256 `4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f`): 79 tensors total: 64 **F32** (57 learned transformer weight tensors totaling 5,254,400 elements plus 7 `holo.*` and `delta_ram.weight` buffers), 7 **U8**, 5 **U32**, and 3 **U64** (the 15 non-F32 tensors are non-weight `circ.*` constant buffers).
- [`staccs/HoloIO-1-ONNX`](https://huggingface.co/staccs/HoloIO-1-ONNX) `model.onnx` (also release asset `holoio1.onnx`, opset 18, 21,037,954 B, sha256 `07a36868556863d959b53fb8d505f470beb14143fc7539dbc1d2c46d4be76308`): 157 initializers total: 75 **FLOAT (F32)** (all 57 learned weight tensors totaling 5,254,400 elements plus 18 F32 scalar/RoPE constants totaling 49 elements) and 82 **INT64** (85 shape/axis/slice index constants); `ids` input INT64, logits output FLOAT (F32). Companion [`holoio1_challenge.onnx`](https://huggingface.co/staccs/HoloIO-1-ONNX/blob/main/holoio1_challenge.onnx) (21,319,572 B, sha256 `a360f456c66e6d38fa5c0b4e7674cba044a4601907c5f027d7b5f8fef6c4c3b4`): 164 initializers: 80 **FLOAT (F32)** (5,324,595 elements) and 84 **INT64** (87 elements).
- Other HoloIO safetensors checkpoints named in this README: [`staccs/HoloIO-2`](https://huggingface.co/staccs/HoloIO-2) `model.safetensors` (release asset `holoio2.safetensors`, 62,886,874 B, sha256 `a25e76defa24ef5ab4e678c726c262b7fcf8f97a281f52bc1fe0baa123434890`) has 97 tensors (82 **F32**, plus 15 non-weight `circ.*` buffers: 7 **U8**, 5 **U32**, 3 **U64**); [`staccs/HoloIO-3`](https://huggingface.co/staccs/HoloIO-3) `model.safetensors` (release asset `holoio3_v4.safetensors`, 192,425,256 B, sha256 `7bdf916fbbdf7239f69984ffdf8255eb815d9884a6ae07311b2ea0bff164523c`) has 111 tensors, all **F32**; [`staccs/HoloIO-4`](https://huggingface.co/staccs/HoloIO-4) `model.safetensors` (release asset `holoio4.safetensors`, 575,317,984 B, sha256 `abe0c2e2a644eef5ecd81eba7807ab8b6928e8fed208561d14f09de1914602a2`) has 147 tensors, all **F32**.
- **No quantized HoloIO build is published.** No Q4, Q8, F16, BF16, or other quantized HoloIO-1/2/3/4 file exists in this repository, in the GitHub releases, or on Hugging Face under `staccs/HoloIO-*`. Quantized GGUF references in the userland sections and `inputs/userland/e2e_q4_0_v0.2.0.json` (`Qwen3.5-9B abliterated Q4_K_M`, `HoloIO Qwen3.5-0.8B abliterated v3 Q4_0`) are separate Qwen3.5 userland LLMs, not quantized HoloIO byte-native checkpoints.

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
- HOLOIO-2 (14.37M params, v2 tasks: DNS, HTTP, bt_ext) is published: [huggingface.co/staccs/HoloIO-2](https://huggingface.co/staccs/HoloIO-2) in the HoloIO Lab collection.
- **HoloIO-4:** lineage: rung 4 after HoloIO-3, corpus v2, data seed 9301; benchmark: 428/436 (98.17%) on fresh held-out seed 9109 (`results/eval_holoio4_seed9109.json`), below HoloIO-3 v4 (432/436 = 99.08% on seed 9109); license: MIT per `hf_cards/HoloIO-4/README.md` (no root `LICENSE` file in repo); context window: 176 tokens (`configs/holoio4.json` `max_len`, 143,825,760 params, 16 layers, dim 864, 12 heads, ff 2304); purpose: ~150M-target byte-native protocol I/O transformer rung after HoloIO-3; publish rule status: has not met its publish rule (scored below HoloIO-3 v4 on seed 9109, `canonical: false`, no outside verifier, not promoted as a published base).

---

## Bottom line / what's next

**HoloIO Lab** is building byte-native, verifiable, holographic IO models and agent memory that runs anywhere — Apple MLX, x86 NumPy, Radeon Vulkan — with receipts you can replay.

- ⭐ **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) — HOLOIO-1, HOLOIO-2, xMemory, Swarm receipts
- 🧪 **Next:** HOLOIO-2 larger model · HoloIO Swarm first test (Arrow + GenKnowSub + gated experts + cairns) · expanded compiled circuits with formal proof artifacts
- 🧬 **Lineage:** [qwenputer](https://github.com/divagr18/qwenputer) · [leCore](https://github.com/AnOversizedMooseWithSocks/leCore) · xMemory paper (Hu et al.) · built by [staccs](https://huggingface.co/staccs)

*MIT. Experimental research software — verify everything, trust nothing you can't replay.*

## Consolidated evidence (w8, 2026-12-17): live network, xMemory, AMD Vulkan, clean checkpoint

Every value below is read directly from the JSON files in `results/` and the `model.safetensors` header (verified by `python -m holoio.docs_evidence --out results/docs_evidence.json`); nothing is copied on trust. Evidence paths are relative to this bundle.

### Live Tor v3 onion HTTP fetch
- Real `tor 0.4.9.8` bootstrapped **100%** with a hidden service on port 80 → `127.0.0.1:17401` (mac1 HOLOIO daemon).
- Circuit-generated hostname: `htgsihh7zgzwdacexf6qg3mgcrmt3cybpq2a6hpoq5ztqvixmvfsolyd.onion` (seed `001122…eeff`).
- `curl --socks5-hostname 127.0.0.1:9053 http://<onion>/` returned **HTTP 200 in 4.17 s** (`time_total_s: 4.169657`), live circuit, response from mac1 daemon (`step: 15500`, MLX, 5,254,400 params): `{"holoio":"onion-http-greeting","message":"bits n bytes over tor v3"}`.
- Separate offline identity test: AMD NumPy daemon identity accepted by real `tor` (`DisableNetwork` identity check): same hostname, `accepted_by_real_tor: true`, `node_ms: 81.82`.
- Evidence: `results/e2e/tor_live_onion_http.json`, `results/e2e/tor_remote.json`.

### Live BitTorrent swarm handshakes
- Model-generated 68-byte handshake from the **AMD NumPy daemon** (`CMD_BT_HS`) sent to public peers discovered through real HTTP/UDP trackers.
- **3 live peer handshakes completed** out of 25 peers tried: Ubuntu 24.04.5 ISO peer `185.125.190.59:6950` (connect 116.8 ms) + 2 Sintel peers `79.127.147.31:57289` (253.1 ms) and `198.167.203.119:16881` (160.0 ms).
- Each successful handshake: 68 bytes, `handshake_ok: true`, `infohash_echo_ok: true`; `all_model_handshakes_valid: true`; model also sent `interested` (`0000000102`).
- Honest scope: handshake-level only; following peer-wire reads timed out, no piece download was attempted or claimed.
- Evidence: `results/e2e/live_bittorrent_swarm.json`.

### AMD raw socket test
- 46-byte raw IPv4+UDP packet with payload `HOLOIO-RAW-WIRE-OK` built from circuits, sent via admin Windows `SOCK_RAW`/`IP_HDRINCL` on AMD.
- Ordinary UDP receiver observed `HOLOIO-RAW-WIRE-OK` from peer `127.0.0.1:40001` (`success: true`, `len: 46`, `sent_bytes: 46`). Two attempts were made (`127.0.0.1`, `192.168.2.10`); the loopback attempt is the one received.
- Evidence: `results/e2e/amd_raw_socket.json`.

### xMemory benchmark
- Synthetic agent-memory stream: 83 messages, 2,745 tokens; 36 queries (18 state, 12 detail, 6 abstention); ingest 51.07 ms, persistence reload identical.
- **xMemory 100% accuracy vs 63.9% best flat RAG** (`flat_rag_hybrid_k5`, exact JSON 63.89%; +36.11 points). State queries **100% vs 27.8%** (best RAG exact 27.78%).
- Avg context tokens: **35.8** top-down / 22.6 backbone-only vs **101.4** best flat RAG (‑64.69% / ‑77.71% token reduction).
- Throughput-equivalent at same decode tokens/s: **2.83×** top-down, **4.49×** backbone-only. Expansion rate 16.67%; retrieval 0.095 ms top-down / 0.147 ms backbone vs 0.96 ms best RAG.
- Honest scope: synthetic stream with deterministic extractive reader; paper-reported LoCoMo/PerLTQA numbers are not reproduced. One run with seed 42 (`scripts/xmem_bench.py`); every copy of the JSON in this repo is that run, so +36.11 points is a single result, not an average over seeds.
- Evidence: `results/xmemory_bench.json`.

### AMD Vulkan GGUF exact inference
- GGUF `qwen2` arch served by llama.cpp Vulkan on AMD Radeon 8060S: **6/6 tasks exact**, generation **170.1–1,073.8 tok/s**.
- Per task: echo 16 B @ 290.7 tok/s; frame 7 B @ 607.7; bt_hs 68 B @ 1,073.8; bt_msg 17 B @ 539.2; tracker 33 B @ 753.2; ctx 4 B @ 170.1 (all `exact_match: true`).
- 20-request echo burst: 20/20 ok in 0.756 s = **26.47 req/s** (≈26.5), 608.8 generated tok/s (`all_exact: true`).
- Evidence: `results/e2e/amd_vulkan_bench.json`.

### Clean checkpoint step 15500
- Published clean checkpoint `model.safetensors` sha256 `4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f`, 79 tensors, 26.4 MB, metadata `step: "15500"`, `format: "holoio-1"` (8000 + 4000 + 1500 + 2000 steps).
- `results/eval_final.json` was produced on a pre-clean checkpoint whose metadata still records historical `step: "19500"` (arithmetic slip, weights unchanged); clean checkpoint and live onion daemon both report `15500`. Held-out 276/276 exact, loss 0.00194 nats; unit suite 8/8 sections; cluster E2E mac1/mac2/amd 13/13 each with consistent cross-node onion (`results/e2e/cluster_main.json`).

### Evidence verification check
- `python -m holoio.docs_evidence --out results/docs_evidence.json` verifies all numbers above against their JSON files + checkpoint header and checks this README/REPORT/`docs/SPEC_REVIEW.md` carry the required evidence terms; `python -m unittest tests.test_docs_evidence -v` runs the same assertions.
- Spec critique and first-test/build-order definition of done: [`docs/SPEC_REVIEW.md`](docs/SPEC_REVIEW.md).

<!-- holoio-bookend-bottom -->
---
### HoloIO Lab — verify everything, trust nothing you can't replay
- **Live call:** `curl -sD- "https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040"` → hr1 Ed25519 receipt (`model_sha`, `input_sha`, `output_sha`, finalized `slot`, `f`, `body` hash)
- **Verify locally:** `python scripts/verify_holoio1.py --task ack --src 000000070040 --checkpoint model.safetensors` (checks pinned key from Solana memo via holosol + independent RPC, reruns HoloIO-1, compares output sha)
- **Models:** HoloIO-1 5.25M exact codec/byte model · HoloIO-2 14.37M fresh seed 7007 **394/436 = 90.37%** (not exact; original seed 3003 391/436 = 89.68%)
- **Truth:** Gates 1–5 + 7 PASS self-run, Gate 6 measured/dropped; `/v1/models` is slot-pinned `listed: true, canonical: false` signed hash list; no outside verifier yet; coin not minted.
- **Links:** [GitHub](https://github.com/staccDOTsol/holoio) · [Collection](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [endpoint brief](docs/HOLOIO1_ENDPOINT.md) · [marketing collateral](docs/MARKETING_COLLATERAL.md)
*MIT. Experimental research software — verify everything, trust nothing you can't replay.*
<!-- /holoio-bookend-bottom -->
