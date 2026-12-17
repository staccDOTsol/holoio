# RESULT — gap_m07 / M07

**Item:** M07 (section 19) — HoloIO-5/6/7 finish training, fetch checkpoints, eval fresh seed, publish per rung

**Proposed status:** partial (advances reconciliation, config fixes, lifecycle tooling + tests; live H5/H6/H7 remain incomplete/unpublished). If the audit only credits finished checkpoints/evals/cards, this remains miss; it is genuinely blocked on lost historical checkpoints and GPU retraining.

## Why partial (not pass)

- Live reconciliation confirms **0/3** rungs published: no checkpoints, no eval evidence, no HF cards, not listed/served.
- Live queries (read-only, 2026-12-17 UTC):
  - `GET https://rpc.holosol.xyz/v1/models` → HTTP 200, 159 models; only `holoio-1`, `holoio-2` HoloIO entries.
  - `GET https://huggingface.co/api/models/staccs/HoloIO-{5,6,7}` with token → HTTP 404 (absent, even private); HoloIO-3/4 → 200.
  - `GET https://api.runpod.io/v2/pods` → HTTP 200, 4 pods (2 running, 2 exited), none H5/H6/H7; old pod IDs `jqa3cnepcz8p7c`, `4u58rnujjosxjx` → 404.
  - No local `holoio5/6/7*.safetensors`, no `eval_holoio5/6/7*.json`, no `hf_cards/HoloIO-{5,6,7}`.

## Files changed / added (all under cwd)

- Added `configs/holoio3.json`, `configs/holoio4.json`, `configs/holoio5.json`, `configs/holoio6.json`, `configs/holoio7.json` (from repo main snapshot; 5/6/7 fixed).
  - Fixed H5 previous_rung mislabel (was HoloIO-4 with HoloIO-3's 432/436; now HoloIO-4 428/436=0.9817, publish_bar HoloIO-3 v4 432/436=0.9908).
  - Fixed H6/H7 rung ids `holoio6/7` → `holoio-6/7`.
  - New fresh seeds replacing reused 9109: H5=10403, H6=10501, H7=10601 with `used_seeds_forbidden`.
  - Set `previous_rung_published=false`, `comparison_requires_previous_reeval_on_fresh_seed=true`.
- Added `swarm/__init__.py`, `swarm/ladder.py` (from main, extended):
  - `publish_ok` no longer crashes on null previous baseline; adds same-fresh-seed previous-reeval check and previous-rung-published check; returns reasons.
  - Added `validate_rung_config`, `rung_publish_requirements`.
- Added `scripts/rung_finish.py`: `status`, `validate`, `fetch`, `eval`, `publish-check`, `card` (read-only live probes; no HF/GitHub push; refuses missing evidence).
- Fixed `scripts/torch_eval_fast.py`: non-byte control token prediction now ends item as miss instead of raising `ValueError: byte must be in range(0, 256)`.
- Fixed `scripts/train_holoio_ladder.py`: derives rung id, save/log paths, eval_seed_required, baseline and eval-seed filter from the selected config (so H5/6/7 use their own fresh seeds 10403/10501/10601 rather than HoloIO-4 defaults/9109).
- Added `tests/test_rung_finish.py` (12 tests) and kept `tests/test_holoio3_pipeline.py` (7 tests).
- Added `docs/RUNG_LIFECYCLE.md`.
- Evidence added under `results/`:
  - `results/holoio5_6_7_reconciliation.json` (live HF/RunPod/rpc + local scan)
  - `results/rung_config_validation.json`
  - `results/rung_fetch_holoio-{5,6,7}.json` (checkpoint_unavailable, exit 3)
  - `results/rung_eval_holoio-{5,6,7}.json` (blocked_no_checkpoint, exit 3)
  - `results/rung_publish_check_holoio-{5,6,7}.json` (blocked_no_eval_evidence, exit 3)
  - `results/rung_card_holoio-{5,6,7}.json` (blocked_no_eval_evidence, exit 3)
  - `results/m07_unit_tests.log`
  - `results/demo_rung/*` synthetic tiny `holoio-99` end-to-end demo (fetch ok, eval fresh seed 424242, publish-check blocked, card marked SYNTHETIC DEMO — local/sim only, not a rung result)

## Commands run

```
/root/holoio/.venv/bin/python scripts/rung_finish.py validate
/root/holoio/.venv/bin/python scripts/rung_finish.py status
for r in holoio-5 holoio-6 holoio-7:
  scripts/rung_finish.py fetch --rung $r --source auto        # exit 3 checkpoint_unavailable
  scripts/rung_finish.py eval --rung $r                       # exit 3 blocked_no_checkpoint
  scripts/rung_finish.py publish-check --rung $r              # exit 3 blocked_no_eval_evidence
  scripts/rung_finish.py card --rung $r                       # exit 3 blocked_no_eval_evidence
# synthetic local demo (system python has torch; shared venv lacks torch):
/root/holoio/.venv/bin/python scripts/rung_finish.py fetch --rung holoio-99 --config results/demo_rung/config.json --source local --file results/demo_rung/holoio99.safetensors --out results/demo_rung/fetched.safetensors --evidence results/demo_rung/fetch.json
/root/holoio/.venv/bin/python scripts/rung_finish.py eval --rung holoio-99 --config results/demo_rung/config.json --checkpoint results/demo_rung/fetched.safetensors --seed 424242 --per-task 2 --out results/demo_rung/eval_holoio99_seed424242.json --evidence results/demo_rung/eval.json --python /usr/bin/python3 --timeout 180
/root/holoio/.venv/bin/python scripts/rung_finish.py publish-check --rung holoio-99 --config results/demo_rung/config.json --eval results/demo_rung/eval_holoio99_seed424242.json --out results/demo_rung/publish_check.json
/root/holoio/.venv/bin/python scripts/rung_finish.py card --rung holoio-99 --config results/demo_rung/config.json --eval results/demo_rung/eval_holoio99_seed424242.json --checkpoint results/demo_rung/fetched.safetensors --out-dir results/demo_rung/hf_cards --repo HoloIO-99-DEMO --demo --out results/demo_rung/card.json
/root/holoio/.venv/bin/python -m unittest tests.test_rung_finish tests.test_holoio3_pipeline
```

## Test counts

- `tests.test_rung_finish` + `tests.test_holoio3_pipeline`: **19 tests, 19 OK** (`results/m07_unit_tests.log`). Shared venv used; torch-free tests.
- Param count validation: H5 430,671,744; H6 1,075,999,680; H7 1,239,784,320 — all match `expected_params` (3/3).
- Config structural validation: 5/5 configs valid; H5/H6/H7 `start_allowed=false` due ladder order (H4 unpublished / previous unpublished).
- Live H5/H6/H7 completion count: **0/3** checkpoints, **0/3** fresh-seed evals, **0/3** cards, **0/3** served/published.

## Remaining gap

1. Real H5/H6/H7 training/checkpoints are unrecoverable: historical RunPod pods/pods logs are gone; HF repos 404; no local checkpoint. Need real GPU retraining (or recovered checkpoint) with recorded server id/hours/cost.
2. Ladder order must be repaired first: HoloIO-4 428/436 < HoloIO-3 v4 432/436, so SPEC 19 says fix/retry HoloIO-4 before H5. H6/H7 remain blocked until H5/H6 publish.
3. After checkpoint: run fresh-seed eval (new seeds 10403/10501/10601) on same seed as re-evaluated previous bar; then exact replay on apple_metal + amd_vulkan, live `/holoio/v1/run` receipt + `/v1/models` slot, Solana two-witness pin, HF+Github push.
4. No RunPod balance is exposed by API and no pod was launched/spent by this worker.

## Live vs local/sim distinction

- **Live/read-only:** rpc `/v1/models`, HF API model lookups, RunPod `/v2/pods`; results in `results/holoio5_6_7_reconciliation.json` and `results/rung_fetch_holoio-*.json`.
- **Local validation/tooling:** config fixes, `swarm/ladder.py`, `scripts/rung_finish.py`, `tests/test_rung_finish.py`, `results/rung_config_validation.json`.
- **Local/synthetic (not a rung result):** `results/demo_rung/*` uses a random 38k-param `holoio-99` checkpoint; explicitly `synthetic_demo=true`, not H5/H6/H7, canonical=false.
- **Live deployment:** none; `live_deployed=false`. No HF/GitHub push, no checkpoint claimed, no training claimed.
