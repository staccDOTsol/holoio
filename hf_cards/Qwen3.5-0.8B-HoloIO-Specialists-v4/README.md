---
license: apache-2.0
base_model: Qwen/Qwen3.5-0.8B
library_name: custom
tags: [holoio, specialists, lora, qwen3.5, hfindex, seed-8403]
pipeline_tag: text-generation
---

# Qwen3.5-0.8B HoloIO Specialists v4 - 18 hfindex categories (seed 8403)

Second 18-category specialist fleet on `Qwen/Qwen3.5-0.8B` (rank 8 LoRA, alpha 16, 220 steps, train_n 260, eval_n 60, 64 CPU threads). 16/18 improved; legal and dialogue-care already scored 1.00 at base with no regression.

18 adapters (`<category>/adapter.safetensors` + `manifest.json`) plus `specialist_v4_summary.json`.

Live variants served on both ladder nodes as `qwen3.5-0.8b/<category>@s8403` at `https://rpc.holosol.xyz/holoio/ladder/specialist`, enabling explicit category+seed A/B routing alongside the v2 and seed-8402 fleets. Conformance: `results/specialist_v4_conformance.json` all checks true (registry lists 18 variants, all 18 answer live, all report adapter sha256).
