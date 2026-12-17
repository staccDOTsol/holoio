# Bench contamination: 13-gram overlap publication (G12)

Live bench rows (85 rows, cycle 20261217T040000Z) now carry `overlap_13gram` and `overlap_detail` (`results/bench_contamination.json`, live `/holoio/v1/bench` shows overlap_13gram non-null on 85/85 rows).

Training sets checked:
- Specialist fleets seed 8401, 8402 and 8403 across all 18 hfindex categories: 14,040 deterministic training prompts/answers (`train_hfindex_specialists.gen_example`).
- HoloIO ladder byte-task generator sample seed 9201: 1,920 items.

Suite items checked:
- 22 scored suites checked item by item: protocol suites (11) + lm-eval suites (arc_challenge 1172, bbh 6511, global_mmlu 14042, gsm8k 1319, hellaswag 10042, mgsm 3000, mmlu_pro 12032, mmmlu 196588, musr 756, piqa 1838, truthfulqa 817, winogrande 1267) plus byte tasks.
- Variable 13-gram overlap across all checked suite items: **0 items / 0 n-grams**.
- 14 adapter conformance rows are non-text conformance checks marked `adapter_conformance_no_text_items`.
- 49 pending suites have no suite items generated yet and are marked `suite_pending_no_items_yet` with items_checked 0 (not scored).

Template constants: raw 13-byte n-gram overlap appears only inside fixed protocol output templates: bt_ext 40 items/722 ngrams, bt_hs 40 items/680 ngrams, http_req 40 items/1763 ngrams, http_resp 40 items/2561 ngrams. These fixed constants are exempted by `holoio/eval_filter.py` (only n-grams wholly inside template parts are masked; all variable bytes are strictly filtered), so the published `overlap_13gram` count is 0 variable-content overlap and `overlap_detail.raw_overlap_items` discloses the template counts.

Scripts: `scripts/bench_contamination_compute.py`, `scripts/bench_contamination_suites.py`. Evidence: `results/bench_contamination.json`.
