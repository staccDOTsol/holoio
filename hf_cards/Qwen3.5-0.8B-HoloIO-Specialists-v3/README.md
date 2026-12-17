---
license: apache-2.0
base_model: Qwen/Qwen3.5-0.8B
library_name: custom
tags: [holoio, specialists, lora, qwen3.5, hfindex, seed-8402]
pipeline_tag: text-generation
---

# Qwen3.5-0.8B HoloIO Specialists v3 - 18 hfindex categories (seed 8402)

18/18 hfindex categories trained on `Qwen/Qwen3.5-0.8B` (rank 8 LoRA, alpha 16, 220 steps, train_n 260, eval_n 60, CPU 64 threads on pod). 16/18 improved; legal and dialogue-care were already 1.00 at base with no regression.

New categories: language-fix 0.80 -> 1.00, dialogue-care 1.00 -> 1.00, marketing-seo 0.80 -> 1.00.

Each `<category>/adapter.safetensors` is HoloIO MultiLoRA format with `<category>/manifest.json` (modules, hyperparameters, eval_base/after, adapter_sha256). Full summary in `specialist_v3_summary.json`.

Live serving: `qwen3.5-0.8b/language-fix`, `qwen3.5-0.8b/dialogue-care`, `qwen3.5-0.8b/marketing-seo` are served on both nodes at `https://rpc.holosol.xyz/holoio/ladder/specialist` alongside the 15 original categories (140 registry models total). Conformance: `results/specialist_v3_conformance.json` all checks true.
