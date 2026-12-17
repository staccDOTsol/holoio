# Specialist fleet v3: 18 hfindex categories, seed 8402

Trained on pod xcsnm6iagj9323 CPU (64 threads) against `Qwen/Qwen3.5-0.8B` using `scripts/train_hfindex_specialists.py`, 220 steps, batch 4, rank 8 LoRA, train_n 260, eval_n 60, fresh seed 8402. Added deterministic generators for the remaining hfindex categories `language-fix`, `dialogue-care`, `marketing-seo` so CATEGORIES now covers all 18 hfindex categories observed on Qwen4 counts.

Result: 18/18 categories trained, 16/18 improved (legal and dialogue-care already scored 1.0 at base; no regression). New categories: language-fix 0.80 -> 1.00, dialogue-care 1.00 -> 1.00, marketing-seo 0.80 -> 1.00. Full per-category eval and adapter sha256 are in `results/specialist_v3_summary.json`.

Uploaded all 18 adapter folders + manifests + summary to Hugging Face model repo `staccs/Qwen3.5-0.8B-HoloIO-Specialists-v3`.

Live serving: the three new categories were deployed to `/opt/holoio-bench/specialists/qwen3.5-0.8b/` on both lt-1 and chi-1, `holoio-local-ladder` restarted. `/v1/models` now lists 140 models with 18 `qwen3.5-0.8b/<category>` specialists, including `qwen3.5-0.8b/language-fix`, `qwen3.5-0.8b/dialogue-care`, `qwen3.5-0.8b/marketing-seo`. Live examples: language-fix returns `receive`, dialogue-care returns `CARE-tired`, marketing-seo returns `cipher-builders`.

Evidence: `results/specialist_v3_conformance.json` all_checks_true: registry_has_18_qwen35_specialists, new_categories_listed, new_specialists_answer_live, new_specialists_report_adapter_sha, training_covered_18_categories. Training summary committed at `results/specialist_v3_summary.json`.
