---
license: apache-2.0
base_model: Qwen/Qwen3.5-0.8B
library_name: custom
tags: [holoio, specialists, lora, qwen3.5, arrow-router, hfindex]
pipeline_tag: text-generation
---

<!-- holoio-bookend-top -->
> **HoloIO Lab - byte-native, verifiable I/O.** **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [HoloIO-3](https://huggingface.co/staccs/HoloIO-3) · [HoloIO-4](https://huggingface.co/staccs/HoloIO-4) · [Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists) · [Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e)
> **Status:** self-run exact-match eval (60 held-out items per category), canonical false, no independent verifier yet.
<!-- /holoio-bookend-top -->

# Qwen3.5-0.8B HoloIO Specialists - 15 category LoRA adapters (v2)

**14/15 categories improved over base** on 60 self-run held-out items per category. Legal was unchanged at 1.0 -> 1.0 and is gated out of live Arrow routing. Weak categories are reported honestly: crypto 0.05, coding 0.567, science-medical 0.617.

Each category is a custom low-rank adapter (rank 8, alpha 16, scale 2.0, 114 target modules across 8 projection types: q/k/v/o/out/gate/up/down), stored as `adapter.safetensors` + `manifest.json`. This is HoloIO's own MultiLoRA format used by `scripts/serve_holoio_ladder.py`, not PEFT `adapter_model.safetensors` format.

## Categories and self-run eval (v2)

| Category | Base acc | After acc | Improved | Adapter sha256 |
|---|---|---|---|---|
| agent-harness | 0.750 | 1.000 (60/60) | yes | 4f74580b4657 |
| alignment-research | 0.683 | 1.000 (60/60) | yes | 235d1e69c3dd |
| coding | 0.017 | 0.567 (34/60) | yes | 6b1e294a1cdf |
| creative-style | 0.617 | 1.000 (60/60) | yes | 3d9831188c57 |
| crypto | 0.000 | 0.050 (3/60) | yes | 927c44c37dc4 |
| finance | 0.017 | 0.917 (55/60) | yes | 3046dd9fbe13 |
| knowledge-citation | 0.000 | 1.000 (60/60) | yes | 4a2a6bf517e0 |
| language | 0.433 | 1.000 (60/60) | yes | 1680a76bb4b8 |
| legal | 1.000 | 1.000 (60/60) | no | 4e3bef769679 |
| multimodal | 0.533 | 0.983 (59/60) | yes | 9c7dbbcf60cb |
| reasoning-decision | 0.433 | 1.000 (60/60) | yes | 56d360655a49 |
| retrieval-embedding | 0.517 | 0.850 (51/60) | yes | eec346a2bd92 |
| science-medical | 0.000 | 0.617 (37/60) | yes | 1eb1a359030f |
| security | 0.517 | 1.000 (60/60) | yes | 3010169baf3d |
| structured-output | 0.000 | 1.000 (60/60) | yes | 7205c2326b76 |

Training per category: 260 generated training items, 60 held-out eval items, seed 8401, 220 optimizer steps, batch 4, lr 2e-4, rank 8, alpha 16, scale 2.0. The adapter files in this repo match the v2 speedrun sha256 values recorded in `evidence/specialist_speedrun_v2.json`.

## Repository layout

- `<category>/adapter.safetensors` - custom HoloIO LoRA tensors (`<module>.a`, `<module>.b`)
- `<category>/manifest.json` - modules, hyperparameters, eval_base/after, adapter sha256
- `evidence/specialist_speedrun_v2.json` - full v2 speedrun evidence
- `scripts/train_hfindex_specialists.py`, `scripts/serve_holoio_ladder.py` - trainer and router/server

## Live serving (updated 2026-12-17)

- Registered in `https://rpc.holosol.xyz/v1/models`: 158 models / 149 specialist entries total (18 Qwen3.5-0.8B, 15 Qwen4-35B-A3B, 91 NVIDIA dynamic lanes, 7 Decision-8B lanes).
- Served on both nodes at `https://rpc.holosol.xyz/holoio/ladder/specialist`; Arrow router now live on both nodes (`/holoio/ladder/route`, Arrow+trust two-hop classifier, 16 ungated experts; dialogue-care and legal gated where base already scored 1.0).
- 18 categories live: original v2 15 plus seed 8402 `language-fix`, `dialogue-care`, `marketing-seo`. New fleet repo: `staccs/Qwen3.5-0.8B-HoloIO-Specialists-v3` (18 categories, 16/18 improved; conformance `results/specialist_v3_conformance.json` all true).
- v3 seed 8402 results: language-fix 0.80 -> 1.00, dialogue-care 1.00 -> 1.00, marketing-seo 0.80 -> 1.00; full summary in `results/specialist_v3_summary.json`.

## Honest limits

- 60 self-run held-out items per category, generated category-template data (`train_hfindex_specialists.gen_example`), not independent benchmarks.
- Weak categories: crypto 0.05 (3/60), coding 0.567 (34/60), science-medical 0.617 (37/60).
- Legal did not improve (1.0 -> 1.0) and is gated out of Arrow routing; explicit legal calls still work.
- Custom adapter format: load with HoloIO's script; PEFT `PeftModel` will not read `adapter.safetensors` directly.
- Self-run only: `canonical: false`, no outside verifier.

## Links

- Code + evidence: https://github.com/staccDOTsol/holoio
- Collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e
- Live model registry: https://rpc.holosol.xyz/v1/models
