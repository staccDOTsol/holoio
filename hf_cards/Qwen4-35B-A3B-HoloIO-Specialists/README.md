---
license: apache-2.0
base_model: Qwen/Qwen4-35B-A3B
library_name: peft
tags: [holoio, specialists, peft, lora, qwen4, mixture-of-experts, arrow-router, hfindex]
pipeline_tag: text-generation
---

<!-- holoio-bookend-top -->
> **HoloIO Lab - byte-native, verifiable I/O.** **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [HoloIO-3](https://huggingface.co/staccs/HoloIO-3) · [HoloIO-4](https://huggingface.co/staccs/HoloIO-4) · [Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists) · [Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e)
> **Status:** self-run exact-match eval (10 held-out items per category), canonical false, no independent verifier yet.
<!-- /holoio-bookend-top -->

# Qwen4-35B-A3B HoloIO Specialists - 15 category LoRA adapters

**15/15 category adapters improved over base** on self-run exact-match eval: 12 categories at 1.0, retrieval-embedding 0.9, coding 0.9, structured-output 0.7. Base `Qwen/Qwen4-35B-A3B` scored 0/10 on every category's held-out slice before training.

This repo contains 15 PEFT LoRA adapters (rank 8, alpha 16) for `Qwen/Qwen4-35B-A3B` (Qwen4 MoE), one per specialist category, plus manifests, serving/training code, and evidence. They are served live and routed by the HoloIO Arrow router.

## Categories and self-run eval

| Category | Base | After | Improved | Adapter sha256 |
|---|---|---|---|---|
| agent-harness | 0 | 10/10 (1.0) | yes | 626b5c875b72 |
| alignment-research | 0 | 10/10 (1.0) | yes | 7a64ef443443 |
| coding | 0 | 9/10 (0.9) | yes | 229a03ea494c |
| creative-style | 0 | 10/10 (1.0) | yes | 1b761eaa5352 |
| crypto | 0 | 10/10 (1.0) | yes | 312bedcb49e9 |
| finance | 0 | 10/10 (1.0) | yes | 655466386f86 |
| knowledge-citation | 0 | 10/10 (1.0) | yes | c9ab4f028f53 |
| language | 0 | 10/10 (1.0) | yes | cb4f15c7de20 |
| legal | 0 | 10/10 (1.0) | yes | a89ae0c5125c |
| multimodal | 0 | 10/10 (1.0) | yes | 599073ba2b5b |
| reasoning-decision | 0 | 10/10 (1.0) | yes | 7c4522ff0d7d |
| retrieval-embedding | 0 | 9/10 (0.9) | yes | 44f953fb610e |
| science-medical | 0 | 10/10 (1.0) | yes | ddc3127c2836 |
| security | 0 | 10/10 (1.0) | yes | ce5103e19d80 |
| structured-output | 0 | 7/10 (0.7) | yes | 627087d3d746 |

Each category used 200 generated training examples (seed 8401), 10 held-out eval items, 140 optimizer steps, lr 2e-4, bf16 on 2x RTX PRO 6000 Blackwell. The first 9 categories trained at batch 4; the remaining 6 trained at batch 2 to avoid a MoE backward OOM. Each category manifest records the exact batch and adapter sha256.

## Repository layout

- `<category>/adapter_model.safetensors` - PEFT LoRA adapter
- `<category>/adapter_config.json` - PEFT config (r=8, alpha=16, 14 target module patterns)
- `<category>/manifest.json` - training + eval manifest, base_samples/after_samples, adapter sha256
- `summary.json` - nested summary across all 15 categories
- `evidence/qwen4_specialists_summary.json` - flat evidence summary
- `evidence/arrow_live_eval.json` - live Arrow router eval (56/60 fresh prompts, 14 non-gated categories 4/4, legal gated)
- `scripts/train_qwen4_specialists.py`, `scripts/serve_qwen4_specialists.py` - trainer and multi-adapter server
- `docs/QWEN4_FLEET.md` - fleet notes

## Live serving (2026-12-17)

- Specialist server: `https://xcsnm6iagj9323-19123.proxy.runpod.net` (RTX PRO 6000 Blackwell MIG 2g.48gb, Unsloth FastLanguageModel 4-bit load of `unsloth/Qwen4-35B-A3B-unsloth-bnb-4bit`; plain Transformers BitsAndBytes failed on this GPU)
  - `GET /health`, `GET /models`
  - `POST /specialist` with `{"specialist": "coding", "prompt": "Write a Python function add(a,b). Answer with code only.", "max_new_tokens": 32}` -> returns `output: "def add(a, b):"`, `adapter_sha256`, eval metadata
- Registry: `https://rpc.holosol.xyz/v1/models` lists 140 models / 131 specialists (18 Qwen3.5-0.8B, 15 Qwen4-35B-A3B, 91 NVIDIA dynamic hfindex lanes, 7 Decision-8B lanes). All 15 `qwen4-35b-a3b/<category>` entries probe live.
- Conformance: `results/qwen4_matrix_conformance.json` all checks true (registry lists 15, all 15 specialists answer live, all report adapter sha256); sample outputs coding `def add(a, b):`, structured-output `{"ok":true}`, reasoning-decision `17`.
- Arrow routing: live on both ladder nodes (`/holoio/ladder/route`, Arrow+trust two-hop); Qwen4 specialist endpoints are explicit category calls. A/B Decision-8B vs Arrow evidence at `results/decision_vs_arrow_ab.json`.

## Loading with PEFT

```python
from peft import PeftModel

model = PeftModel.from_pretrained(
    base_model,
    "staccs/Qwen4-35B-A3B-HoloIO-Specialists",
    subfolder="crypto",
)
```

The `adapter_config.json` maps to `Qwen4MoeForConditionalGeneration`; 14 target module patterns include attention projections, MoE expert projections, `shared_expert_gate` and `index_qk_proj`.

## Honest limits

- 10 held-out items per category is a small self-run eval slice; the base scored 0 on these exact-match single-answer items, but that does not mean the adapters solve the category in general.
- The eval data is generated category-template data (`train_hfindex_specialists.gen_example`), not held-out human/benchmark data. After training, first-line output truncation is applied in the server, matching the eval scoring rule.
- Novel prompts outside the template style can still be verbose, malformed, or wrong. A live smoke test of a coding prompt returned a multiple-choice-looking line; finance returned a long number string on a simple-interest prompt.
- Legal is gated out of Arrow category routing on the live router, so Auto does not select the legal specialist; explicit specialist requests work.
- Self-run only: `canonical: false`, no outside verifier, no independent benchmark validation yet.

## Links

- Code + evidence: https://github.com/staccDOTsol/holoio
- Collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e
- Dataset card for the cairn coordination set: https://huggingface.co/datasets/staccs/holoio-cairns
