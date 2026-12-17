---
license: mit
tags: [holoio, byte-level, byte-native, transformer, ladder, rung, holoio-3, protocol, safetensors]
library_name: custom
pipeline_tag: text-generation
---

<!-- holoio-bookend-top -->
> **HoloIO Lab - byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) - HoloIO-1 Ed25519 receipt, key pinned in Solana memo `4PQxcE6w...`.
> **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [HoloIO-3](https://huggingface.co/staccs/HoloIO-3) · [HoloIO-4](https://huggingface.co/staccs/HoloIO-4) · [Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists) · [Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->

# HOLOIO-3 - 48,103,488 byte-native I/O model (final 20000)

**Fresh held-out seed 9109: 432/436 = 99.08% exact** · 48,103,488 params · corpus v2 · **self-run, canonical false, no outside verifier**

Byte-native transformer (12 layers, dim 576, 9 heads, ff 1536, max_len 176, 272-token vocab) trained on fresh data every step (`fresh-data-harder-mix-v2`, data_seed 9201). Checkpoint format is `holoio-1` safetensors.

## Fresh held-out result (seed 9109, eval backend `torch-cpu`)

| Task | Exact |
|---|---|
| ack | 39/40 (97.50%) |
| bt_ext | 40/40 (100.00%) |
| bt_hs | 40/40 (100.00%) |
| bt_msg | 36/36 (100.00%) |
| ctx | 38/40 (95.00%) |
| dns_q | 40/40 (100.00%) |
| echo | 39/40 (97.50%) |
| frame | 40/40 (100.00%) |
| http_req | 40/40 (100.00%) |
| http_resp | 40/40 (100.00%) |
| tracker | 40/40 (100.00%) |
| **Overall** | **432/436 = 99.08%** |

Baseline recorded in eval meta: HoloIO-2 on same seed 9109 (390/436). Eval elapsed: 421.9 s.

## Training

- Final optimizer step: 20000
- Redesign / data: `fresh-data-harder-mix-v2`, data_seed 9201
- Overlap scope: variable bytes strict 13-gram clean; fixed protocol template constants exempt for byte-exact coverage
- Eval seed set filtered clean: 3003,7007,8008,8501,8601,9109
- Eval seed: 9109

## Checkpoint

- `model.safetensors` - 192425256 bytes, sha256 `7bdf916fbbdf7239f69984ffdf8255eb815d9884a6ae07311b2ea0bff164523c`
- `config.json` - architecture + config from eval meta
- `evidence/eval_holoio3_v4_seed9109.json` - self-run eval JSON

## Relation to the ladder

- HoloIO-3 v4 is the first rung to clear the HoloIO-2 seed-9109 baseline of 390/436 = 89.45%: 432/436 = 99.08% (+42 items).
- HoloIO-4 (143.8M params, next ~150M rung) was trained after this and measured 428/436 = 98.17% on the same seed, 4 items below HoloIO-3 v4; HoloIO-3 v4 remains the rung that cleared the fresh-seed bar.
- It is not exact: misses were ack 1/40, ctx 2/40 and echo 1/40.

## Honest limits

- All numbers here are self-run by the HoloIO project (chi-1, torch CPU reference) and have not been independently verified.
- `canonical: false` in the live registry; no outside verifier exists yet.
- HoloIO-1 remains the live receipt endpoint (`rpc.holosol.xyz/holoio/v1/run`); HoloIO-3 and HoloIO-4 are ladder checkpoints with self-run eval evidence.
- This card reports the measured result even where a larger rung scored lower than a smaller one.

## Links

- Code + evidence: https://github.com/staccDOTsol/holoio
- Collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e
- Live model registry: https://rpc.holosol.xyz/v1/models
