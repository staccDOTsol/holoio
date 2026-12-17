# Specialist fleet v4 (seed 8403) and live @s8403 variants

18 hfindex-category adapters trained on Qwen/Qwen3.5-0.8B with seed 8403 (220 steps, train_n 260, eval_n 60, 64 CPU threads). 16/18 improved; legal and dialogue-care were already 1.00 at base. Summary: results/specialist_v4_summary.json. HF repo: staccs/Qwen3.5-0.8B-HoloIO-Specialists-v4.

Serving: holoio-local-ladder scans duplicate hfindex categories as `<category>@s<seed>` variants, excludes variants from Arrow experts and the two-hop training loop, and serves all 18 variants on both nodes alongside base/v3 specialists. Registry now lists 158 models / 149 specialists including 18 qwen3.5-0.8b/<category>@s8403 entries. Evidence: results/specialist_v4_conformance.json all_checks_true (registry_has_18_variants, all_18_variants_answer_live, all_18_report_adapter_sha).
