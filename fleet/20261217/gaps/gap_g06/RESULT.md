# RESULT — gap_g06 (SPEC item G06)

- **Item:** G06 | Goal | priority high
- **Title:** Cadence: function-level/knowledge/math/reasoning/factuality/multilingual/commonsense every cycle; repo/agent rows per rung
- **Prior status:** miss
- **Proposed status:** **partial**
- **Live deployment by this worker:** none (`live_deployed=false`). Read-only live endpoint probes only; no live bench state/API mutation and no deployment.

## Justification

G06 is not fully closable in this worker because the live bench still has **17/29 core every-cycle rows unrun** and all **13/13 per-rung repo/agent harnesses pending**, but this worker materially advanced it with real executed evidence and a tested cadence mechanism:

1. **Cadence plan and scheduler implemented and validated against the real dated 85-row index** (`docs/bench_index.json`, fetched from `staccDOTsol/holoio@main`):
   - 85 rows / 17 capabilities; **72 `every_cycle` + 13 `per_rung`**.
   - **29 core every-cycle rows** across exactly the seven SPEC families: code_function 5, knowledge 4, math 6, reasoning 5, factuality 3, multilingual 3, commonsense 3.
   - All 13 repo/agent rows (`code_repo_agent` 6 + `tool_use_agents` 7) are `per_rung` only, none in a core every-cycle family.
   - `build_schedule()` returns 72 every-cycle rows when no new rung exists (deferring all 13 per-rung rows) and all 85 when a new rung/listed specialist is published.
2. **Fresh real live bench snapshot audited** (`/holoio/v1/bench`, cycle `20261217T040000Z`, HTTP 200, 82,197 bytes, sha256 `cc9c893c…4cdf80e`):
   - `suites_done=36`, `items_scored=56188`, `counts={holoio_only:25, harness_pending:45, not_matched:15, outside:0}`, status `running`.
   - **12/29 core every-cycle rows** have full live executed evidence (mmlu_pro, gsm8k, arc_challenge, bbh, musr, truthfulqa, global_mmlu, mgsm, mmmlu, hellaswag, piqa, winogrande).
   - **7/7 SPEC capability families now have at least one executed row** once the local function-level run below is counted (live alone was 6/7; code_function had 0).
3. **Real local function-level execution added** (not simulated): actual `lm-evaluation-harness 0.4.13` `humaneval_plus` task using the cached `evalplus/humanevalplus` dataset and local HoloIO-1 checkpoint (same model_sha `4cad7640…f5b9f` as live bench):
   - 16 items, **0 passed**, pass@1 0.0, 25.63 s, tokens_in 5637, tokens_out 74, local machine cost $0.00225388 (chi-1 0.2958 EUR/h × 1.0704 EURUSD).
   - Honest caveats: `full_suite=false` (16 of 164), local checkpoint not public endpoint, and harness is lm-eval 0.4.13's `humaneval_plus` task rather than the official `evalplus` runner named in the index.
4. **Cycle report is strict**: `results/g06_cycle_execution.json` sets `cycle_complete=false` with exact `missing_core_by_capability`; it only marks complete when all 29 core rows have full-suite executed evidence.

Why still partial: no complete executed cadence cycle. The same 17 core rows remain missing: code_function (bigcodebench, cruxeval, humaneval_plus full, livecodebench, mbpp_plus), knowledge (gpqa_diamond [gated HF dataset], hle, supergpqa), math (aime, frontiermath, hmmt, math_500, omni_math), reasoning (arc_agi2, zebra_logic), factuality (facts_grounding, simpleqa). All 13 per-rung harnesses are pending (correctly deferred this cycle because no new rung, but still uninstalled).

## Files added (all inside `/root/holoio-swarm/workers/gap_g06`)

- `scripts/g06_cadence_cycle.py` — cadence plan validator, per-rung scheduler, real lm-eval local runner (safe offline env), live-snapshot evidence merger, strict completeness reporter.
- `tests/test_g06_cadence.py` — 11 tests for 85/17/72/13/29 split, 7 families, per-rung gating, live snapshot identity/counts, real local run evidence, and no fake live/canonical claims.
- `docs/G06_CADENCE.md` — cadence rule, plan/schedule, live evidence, local run, blockers, repro commands.
- `docs/bench_index.json` — fetched upstream 85-suite dated index (562,619 bytes).
- `results/g06_live_bench_snapshot.json` — real live `/holoio/v1/bench` snapshot (HTTP 200, sha256 above).
- `results/g06_live_snapshot_provenance.json` — endpoint, HTTP 200, bytes, sha256, cycle id, counts.
- `results/g06_cadence_plan.json` — validated 85-row plan and both schedules.
- `results/g06_local_runs/humaneval_plus.summary.json` — real run summary.
- `results/g06_local_runs/humaneval_plus.items.jsonl` — 16 real per-item records (sha256 `813a2cd2…25dd3`).
- `results/g06_cycle_execution.json` — merged cycle evidence matrix with `cycle_complete=false` and exact missing rows.
- `results/g06_cadence_tests.json` and `results/g06_cadence_tests.log` — 11/11 tests OK.
- `RESULT.md` — this file.

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_g06
curl -sS --max-time 30 https://raw.githubusercontent.com/staccDOTsol/holoio/main/docs/bench_index.json -o docs/bench_index.json
curl -sS --max-time 30 https://rpc.holosol.xyz/holoio/v1/bench -o results/g06_live_bench_snapshot.json
# HTTP 200, 82197 bytes, sha256 cc9c893c412fd13a910bc0b845f64bf7ca00fbc79b6b351c715dca5d34cdf80e
HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_ALLOW_CODE_EVAL=1 \
  OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2 \
  python3 scripts/g06_cadence_cycle.py --suites humaneval_plus --limit 16 \
  --out-dir results/g06_local_runs --report results/g06_cycle_execution.json
# rc=0; suite humaneval_plus status=executed items=16 passed=0 elapsed_s=25.63
/root/holoio/.venv/bin/python scripts/g06_cadence_cycle.py \
  --report results/g06_cycle_execution.json --plan-out results/g06_cadence_plan.json
# cycle_complete=false; core_full_executed=12/29; families_with_executed_row=7/7
/root/holoio/.venv/bin/python -m unittest tests.test_g06_cadence -v
# Ran 11 tests in 0.005s — OK
```

## Counts (honest)

- Index rows: 85 (17 capabilities), every-cycle 72, per-rung 13, core every-cycle 29.
- Live snapshot cycle `20261217T040000Z`: suites_done 36, counts holoio_only 25 / harness_pending 45 / not_matched 15 / outside 0; items_scored 56188.
- Core every-cycle full executed: **12/29 live**; any executed evidence **13/29** (humaneval_plus is a 16-item partial sample, not full).
- Core capability families with executed evidence: **7/7** (code_function only via the local partial sample; full code_function remains 0/5).
- Per-rung rows: 13/13 correctly deferred in this cycle; 0/13 executed (all harness_pending).
- Local official-harness run: 16 items, 0 passed, pass@1 0.0, 25.63 s, $0.00225388 local cost.
- Tests: **11/11 OK** (`results/g06_cadence_tests.json`).

## Exact evidence paths

- `results/g06_cycle_execution.json`
- `results/g06_cadence_plan.json`
- `results/g06_live_bench_snapshot.json` (`results/g06_live_snapshot_provenance.json`)
- `results/g06_local_runs/humaneval_plus.summary.json`
- `results/g06_local_runs/humaneval_plus.items.jsonl`
- `results/g06_cadence_tests.json`, `results/g06_cadence_tests.log`
- `docs/G06_CADENCE.md`, `docs/bench_index.json`

## Remaining gap / blockers

- 17/29 core every-cycle rows still lack full-suite executed evidence (list in `results/g06_cycle_execution.json` → `missing_core_by_capability`).
- Official harnesses for code_function (evalplus/bigcodebench/cruxeval/livecodebench), gated/absent datasets (gpqa_diamond, supergpqa, HLE, AIME/HMMT/Omni-MATH/FrontierMath, ARC-AGI-2/ZebraLogic, SimpleQA/FACTS) need installation/data/API access and full-suite runs.
- 13 per-rung repo/agent rows are correctly gated by cadence but their harnesses are still uninstalled/pending.
- Results were not published into the live bench cycle state (no live deployment/mutation by this worker); closing G06 requires running the missing official harnesses and publishing them to the live bench so a complete cadence cycle finishes.

## Live vs local/sim distinction

- **Live (read-only):** `results/g06_live_bench_snapshot.json` from `https://rpc.holosol.xyz/holoio/v1/bench`; 12/29 core rows and 25 protocol rows are real live bench results in cycle `20261217T040000Z`.
- **Local real execution:** `results/g06_local_runs/humaneval_plus.*` — real lm-eval 0.4.13 run on local HoloIO-1 checkpoint, partial 16/164 items, local machine wall-clock, not public endpoint.
- **Local validation/scheduling:** plan validator, scheduler, merge report and 11 unit tests; no simulation of benchmark scores or live state.
