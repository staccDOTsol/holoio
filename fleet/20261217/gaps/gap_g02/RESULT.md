# RESULT — gap_g02 (SPEC item G02)

**Item:** G02 — Every good public benchmark capability row in bench index is run (whole index every cycle, not sample)
**Prior status:** partial (live bench: 85 rows, 44 harness_pending, 25 holoio_only, 16 not_matched, 0 outside, suites_done=35)
**Proposed status:** **partial** (meaningful real advancement, cannot honestly close)
**Priority:** high

## Justification

- Every one of the 85 index rows is now accounted for in a single machine-readable cycle audit; no row is sampled out.
- Two previously `harness_pending` official lm-evaluation-harness rows were **actually run full-suite** locally on chi-1 with the real `lm-evaluation-harness 0.4.13` and the real HoloIO-1 checkpoint:
  - `math_500` (`minerva_math500`): 500/500 items, 0 passed, exact_match 0.0.
  - `ifeval` (`ifeval`): 541/541 items, 40 passed, prompt_level_strict_acc 0.073937.
- The other two pending lm-eval rows were attempted and honestly recorded as blocked: `gpqa_diamond` (dataset `Idavidrein/gpqa` is gated and no HF token exists) and `supergpqa` (lm-eval 0.4.13 has no matching task).
- Found and documented a live labeling bug: 4 of the 16 live `not_matched` rows (`legalbench`, `longbench_v2`, `medqa`, `ruler`) have `items=null` and were never run in the snapshot, so the live gap is actually 48 unrun rows before local runs (44 `harness_pending` + 4 unrun mislabeled `not_matched`).
- After local full runs: **39/85 rows have run evidence** (37 live-scored + 2 local full) and **46/85 remain unrun**. Therefore G02 cannot be marked pass.

## Files added / changed (all inside `/root/holoio-swarm/workers/gap_g02`)

Added:
- `scripts/bench_official_lm_eval_local.py` — real local official lm-eval executor (HoloIO-1 local checkpoint, per-item JSONL + summary; `--limit` marks `full_suite=false`; no simulation).
- `scripts/bench_g02_full_index_cycle.py` — 85-row whole-index audit/aggregator with per-row evidence and pending reasons.
- `tests/test_g02_full_index.py` — 8 tests (85 unique rows scheduled; snapshot counts; evidence-only `ran` rule; full-suite item counts 500/541 and pass counts 0/40; blocked rows honest; no fake live_deployed claims).
- `docs/G02_FULL_INDEX_CADENCE.md` — evidence write-up, counts, re-run commands, blocker.
- `docs/bench_index.json` — fetched from https://raw.githubusercontent.com/staccDOTsol/holoio/main/docs/bench_index.json (85-suite dated index).
- `results/bench_live_snapshot.json` — live `/holoio/v1/bench` snapshot (82,070 bytes, cycle `20261217T040000Z`, fetched 2026-12-17T20:28:53Z).
- `results/g02_full_index_cycle.json` — full 85-row audit.
- `results/g02_local_runs/math_500.summary.json`, `math_500.items.jsonl` (500 lines)
- `results/g02_local_runs/ifeval.summary.json`, `ifeval.items.jsonl` (541 lines)
- `results/g02_local_runs/gpqa_diamond.summary.json` (honest error), `supergpqa.summary.json` (honest error)
- `.pydeps/` — local `pip --target` dependencies needed by ifeval/math tasks (`langdetect`, `immutabledict`, `sympy`, `math_verify`, `antlr4-python3-runtime==4.11`); system python3 already had lm_eval/torch/datasets/transformers.

Modified: none of the pre-existing scripts/tests (no live system files touched).

## Commands run (real outputs)

```bash
# live snapshot (captured to /tmp/bench_live.json at 2026-12-17T20:28:53Z, copied to results/)
curl -sS --max-time 30 https://rpc.holosol.xyz/holoio/v1/bench -o /tmp/bench_live.json
# (later attempts at 21:22–21:24 UTC timed out: TCP 84.32.151.122:443 and :22 blocked from chi-1)
timeout 15 ssh -S /tmp/bench_ctl root@84.32.151.122 ...   # rc=124 timeout

# local missing deps for official lm-eval tasks (into cwd only)
pip3 install --target .pydeps langdetect sympy math_verify 'antlr4-python3-runtime==4.11' immutabledict

# REAL full-suite official harness runs (no limit)
OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2 PYTHONPATH=$PWD/.pydeps \
  python3 scripts/bench_official_lm_eval_local.py --suite math_500 --out-dir results/g02_local_runs
# rc=0; completed; 500 items; passed=0; exact_match=0.0; elapsed=93.35s; SHA 6d205aa4...

OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2 PYTHONPATH=$PWD/.pydeps \
  python3 scripts/bench_official_lm_eval_local.py --suite ifeval --out-dir results/g02_local_runs
# rc=0; completed; 541 items; passed=40; prompt_level_strict_acc=0.073937; elapsed=72.41s; SHA dd641691...

PYTHONPATH=$PWD/.pydeps python3 scripts/bench_official_lm_eval_local.py --suite gpqa_diamond --out-dir results/g02_local_runs
# rc=1; DatasetNotFoundError: Dataset 'Idavidrein/gpqa' is a gated dataset on the Hub

PYTHONPATH=$PWD/.pydeps python3 scripts/bench_official_lm_eval_local.py --suite supergpqa --out-dir results/g02_local_runs
# rc=2; no lm-eval task mapped for supergpqa

/root/holoio/.venv/bin/python scripts/bench_g02_full_index_cycle.py
# rc=0; wrote results/g02_full_index_cycle.json

/root/holoio/.venv/bin/python -m unittest tests.test_g02_full_index -v
# Ran 8 tests in 0.009s — OK
```

## Counts (honest)

- Index rows scheduled/accounted: **85/85**
- Live snapshot: **37 live-scored** (25 holoio_only + 12 not_matched with items>0), **44 harness_pending**, **16 not_matched** (of which **4 unrun with items=null**), **0 outside**.
- Local official harness full-suite completions: **2** (`math_500` 500 items 0/500; `ifeval` 541 items 40/541 strict = 0.073937).
- Local official harness attempts blocked: **2** (`gpqa_diamond` gated dataset; `supergpqa` no lm-eval task).
- Total rows with run evidence (`ran`): **39/85**
- Total unrun: **46/85** (40 no installed official harness, 4 mislabeled-not-matched-unrun, 1 gated dataset, 1 no lm-eval task)
- Tests: **8/8 OK** (`tests/test_g02_full_index.py`)

## Exact evidence paths

- `results/g02_full_index_cycle.json` (85 rows, per-row live/local status + pending_reason)
- `results/g02_local_runs/math_500.summary.json` and `.items.jsonl`
- `results/g02_local_runs/ifeval.summary.json` and `.items.jsonl`
- `results/g02_local_runs/gpqa_diamond.summary.json`
- `results/g02_local_runs/supergpqa.summary.json`
- `results/bench_live_snapshot.json`
- `docs/bench_index.json`
- `docs/G02_FULL_INDEX_CADENCE.md`
- `scripts/bench_official_lm_eval_local.py`, `scripts/bench_g02_full_index_cycle.py`, `tests/test_g02_full_index.py`

## Live vs local / sim distinction

- **Live snapshot only:** `results/bench_live_snapshot.json` (cycle `20261217T040000Z`, fetched 20:28:53Z; `status=running`, `index_suites=85`, `suites_done=35`, counts 44/25/16/0).
- **Local (self-run, not live deployed):** the two full official lm-eval runs (`math_500`, `ifeval`) executed on chi-1 with `/opt/holoio-bench/models/HoloIO-1/model.safetensors` (sha256 `4cad7640…5b9f`). Every summary records `self_run=true`, `canonical=false`, `live_deployed=false`.
- **No simulation/fabrication:** no result rows were created for unrun suites; blocked attempts record errors and 0 items.
- **Not live published:** from ~21:08 UTC chi-1 could not reach lt-1/`rpc.holosol.xyz` (TCP 22/443 timeouts); live bench state files live on lt-1 and were not modified. Live runner services on chi-1 were seen stuck on ssh state calls / mid-suite (`longbench_v2`).

## Remaining gap / exact blockers

1. 40 pending rows still need their official harnesses installed and an executor wired into the live runners (current live runner code only claims `lm_eval` and `protocol` kinds; no runner claims own-repo/Docker/multimodal/Epoch/over-refusal harnesses).
2. 4 rows mislabeled `not_matched` with `items=null` need the live runner fixed to mark in-progress/not-run rows as pending and to actually finish them.
3. `gpqa_diamond` needs HF authentication/token for gated `Idavidrein/gpqa` (or an approved official dataset mirror).
4. `supergpqa` needs a custom official SuperGPQA task/runner (not in lm-evaluation-harness 0.4.13).
5. Live `/holoio/v1/bench` publication of the two completed local suites is blocked on lt-1 reachability; once reachable, results can be pushed via `bench_state.py publish`/`finish-suite` after review.
