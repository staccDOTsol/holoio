---
license: mit
tags: [holoio, byte-level, byte-native, transformer, ladder, rung, holoio-4, protocol, safetensors]
library_name: custom
pipeline_tag: text-generation
---

<!-- holoio-bookend-top -->
> **HoloIO Lab - byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) - HoloIO-1 Ed25519 receipt, key pinned in Solana memo `4PQxcE6w...`.
> **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [HoloIO-3](https://huggingface.co/staccs/HoloIO-3) · [HoloIO-4](https://huggingface.co/staccs/HoloIO-4) · [Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists) · [Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->

# HOLOIO-4 - 143,825,760 byte-native I/O model (final 20000)

**Fresh held-out seed 9109: 428/436 = 98.17% exact** · 143,825,760 params · corpus v2 · **self-run, canonical false, no outside verifier**

Byte-native transformer (16 layers, dim 864, 12 heads, ff 2304, max_len 176, 272-token vocab) trained on fresh data every step (`fresh-data-harder-mix-v3-prefetch`, data_seed 9301). Checkpoint format is `holoio-1` safetensors.

## Fresh held-out result (seed 9109, eval backend `torch-cpu`)

| Task | Exact |
|---|---|
| ack | 40/40 (100.00%) |
| bt_ext | 40/40 (100.00%) |
| bt_hs | 40/40 (100.00%) |
| bt_msg | 35/36 (97.22%) |
| ctx | 40/40 (100.00%) |
| dns_q | 36/40 (90.00%) |
| echo | 39/40 (97.50%) |
| frame | 40/40 (100.00%) |
| http_req | 39/40 (97.50%) |
| http_resp | 39/40 (97.50%) |
| tracker | 40/40 (100.00%) |
| **Overall** | **428/436 = 98.17%** |

Baseline recorded in eval meta: HoloIO-3 v4 pending on same seed 9109. Eval elapsed: 1051.5 s.

## Training

- Final optimizer step: 20000
- Redesign / data: `fresh-data-harder-mix-v3-prefetch`, data_seed 9301
- Overlap scope: variable bytes strict 13-gram clean; fixed protocol template constants exempt for byte-exact coverage
- Eval seed set filtered clean: 3003,7007,8008,8501,8601,9109
- Eval seed: 9109

## Checkpoint

- `model.safetensors` - 575317984 bytes, sha256 `abe0c2e2a644eef5ecd81eba7807ab8b6928e8fed208561d14f09de1914602a2`
- `config.json` - architecture + config from eval meta
- `evidence/eval_holoio4_seed9109.json` - self-run eval JSON

## Config and ladder status

- Params: 143,825,760 from `configs/holoio4.json`: vocab 272, dim 864, 16 layers, 12 heads, ff 2304, max_len 176. The ladder targets about 3x per rung (5.25M, 14.37M, 48.1M, ~150M, ~500M), so ~150M is the next rung after HoloIO-3.
- Seed 9109 result: 428/436 = 98.17%, below HoloIO-3 v4 (432/436 = 99.08%) on the same seed by 4 items. It does not clear the publish requirement that a fresh seed result beats the previous rung.
- Misses: bt_msg 1/36, dns_q 4/40, echo 1/40, http_req 1/40, http_resp 1/40.
- Status: configured and measured rung; not promoted as a published base above HoloIO-3 v4.

## Honest limits

- All numbers here are self-run by the HoloIO project (chi-1, torch CPU reference) and have not been independently verified.
- `canonical: false` in the live registry; no outside verifier exists yet.
- HoloIO-1 remains the live receipt endpoint (`rpc.holosol.xyz/holoio/v1/run`); HoloIO-3 and HoloIO-4 are ladder checkpoints with self-run eval evidence.
- This card reports the measured result even where a larger rung scored lower than a smaller one.

## Links

- Code + evidence: https://github.com/staccDOTsol/holoio
- Collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e
- Live model registry: https://rpc.holosol.xyz/v1/models
