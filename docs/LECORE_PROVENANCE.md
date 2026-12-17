<!-- holoio-bookend-top -->
> **HoloIO Lab — byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) — Ed25519 receipt, key pinned in Solana memo `4PQxcE6w…`, verify with [`scripts/verify_holoio1.py`](scripts/verify_holoio1.py).
> **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **Gates:** 1–5 + 7 PASS (self-run), 6 measured/dropped · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->

# leCore provenance & truthfulness audit (CAPABILITIES.md crosswalk)

Source of truth checked: [leCore `CAPABILITIES.md`](https://github.com/AnOversizedMooseWithSocks/leCore/blob/main/CAPABILITIES.md) (local copy cloned 2026-12-17) and `holoio/hologram.py` / `tests/test_units.py::test_hologram`.

## What HOLOIO actually implements (and where)

| leCore CAPABILITIES.md entry | HOLOIO implementation | Fidelity / caveat |
|---|---|---|
| **Encoders — complex-phasor FHRR (fhrr)** | `holoio/hologram.py`: random unit-phasor codebook `B[256, 2048]`, slot keys `P[64, 2048]`, chunk key `Q[2048]`, stored as `holo.*` tensors in the checkpoint | Independent NumPy implementation, **does not import `lecore` or `UnifiedMind`**. Same FHRR algebra: bind = elementwise complex multiply (phase addition), unbind = multiply by conjugate, bundle = sum, similarity = normalized real inner product. |
| **kernel verbs — bind / unbind / bundle / cleanup** | `encode_exact` (bundle of P_i ⊛ B[byte_i]), `decode_exact` (unbind by conj(P_i) then codebook argmax cleanup), `descriptor` (chunk-bound bundle), `HoloStore` cosine cleanup | bind/unbind/bundle/cleanup implemented. **`permute` is not exposed**, and there is no leCore `Hypervector` datatype/tag/encoder metadata class. Cleanup is brute-force argmax over 256 codebook rows (leCore also has faster Hadamard-cleanup capabilities we did not implement). |
| **Damage a vector (graceful-degradation probe)** | `tests/test_units.py::test_hologram`: zeroes random fractions of the 2048 complex slots with a keep-mask and reports decoded byte accuracy | Same keep-mask probe methodology as leCore's `damage_mask`; **our own implementation and measurements on our 64-byte D=2048 codec (20 random payloads, mean)**: byte accuracy 100% at 0–20% loss, 99.92% at 40%, 98.44% at 60%, 74.84% at 80%, 39.84% at 90%; cosine similarity 1.0, 0.949, 0.896, 0.774, 0.633, 0.448, 0.318 respectively. These are NOT leCore's dim=256 cosine figures (leCore reports cos 0.89 at 20% loss, 0.80 at 40%, 0.54 at 80%) and are not comparable across codecs/metrics. |
| **Capacity cliff / block vectors** | Shipped codec has `HOLO_SLOTS=64`, so its hard exact limit is 64 bytes; `test_hologram` tested 40 trials at each length 1/8/16/32/48/64 B → 40/40 each. The beyond-64 B curve is a **synthetic extrapolation** using fresh random keys per trial (50 trials): 32/64 B 100%, 96 B 96% (48/50), 128 B 56% (28/50), 192 B 0%; it is NOT a capability of the shipped 64-slot codec. Larger objects use our own chunk-bound descriptors (`HOLO_CHUNK=64`) + exact raw byte store; raw bytes remain the source of truth. | Conceptually aligned with leCore's documented capacity cliffs (its SATO-SEQ notes block vectors past the ~dim/8 cliff), but our slot codec/chunk scheme is our own, not leCore's `seq_encode`/`seq_decode`/SATO-SEQ; the 96/128 B numbers above are empirical small-sample rates, not proofs. |
| Holograms in the model | `holo.*` tensors loaded by the runtime; `HOLO_RT` command does exact small-payload round-trip (≤64 B); `HoloStore` does byte-descriptor retrieval on 7 test objects (text/PNG/WAV/MP4/binary + 2 variants): exact cosine 1.0, half-length probe and 25%-byte-flip probe retrieve parent with cosine ~0.70–0.77 | **Honest scope:** this is byte-level descriptor similarity on a tiny store, NOT semantic cross-modal understanding; holograms are a separate memory/blob organ in the same checkpoint/runtime, not a claim that the learned byte-transformer layers are holographic networks. |

## leCore CAPABILITIES.md capabilities explicitly NOT used / NOT claimed

- `UnifiedMind`, `Hypervector` datatype, `autoboot`, assimilation (`unicron`, Marchenko–Pastur assimilation), in-model fact install.
- Encoders: scalar/fractional-power (`fpefield`), sparse block codes (`sbc`), Clifford, RNS, circular encoder, wave-state, phasor quantized `qFHRR`.
- Exact binding (`ntt_bind`/NTT), Hadamard codebook cleanup, FHRR lattice resonator, `transform_bank`, `Compute` fusion, dialect emitters (WGSL/C/JS/Zig), GPU kernel dispatch, `farm` distributed compute.
- Holographic rendering/physics/gem/caustic/fog/reprojection, mesh/mesh skinning, SATO-SEQ mesh serialization, image analysis.
- We do not claim leCore's benchmark numbers (e.g., 1.000 LongMemEval, 97× speed claim, damage curves at dim=256, Hadamard 219×) — none were reproduced here.

## Attribution / license

leCore is MIT-licensed (AnOversizedMooseWithSocks). HOLOIO's FHRR/VSA hologram organ is an independent from-scratch implementation inspired by leCore's public concepts and CAPABILITIES.md; no leCore code is vendored into `holoio/`. Lineage link is attribution/inspiration, not a dependency or endorsement.

## What cannot be inferred / not leCore capabilities

- HOLOIO's learned byte transformer, compiled in-weight circuits (SHA/Ed25519/Tor/wire), DeltaRAM, byte daemon, xMemory, GGUF/Vulkan, live Tor/BitTorrent proofs are **HOLOIO components**, NOT capabilities of leCore and NOT attributed to leCore.
- Our cross-modal store test covers 7 small objects; it does not demonstrate leCore-scale memory/retrieval or leCore's reported LongMemEval/benchmark results.
- No leCore code is imported, vendored, or executed in tests or runtime; our provenance comparison is documentation only.

## Check command

```bash
PYTHONPATH=. /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_units -v   # test_hologram section
```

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
