# RESULT — gap_g10 (G10)

## Item
- **ID:** G10 (Goal, high priority)
- **Title:** Apples-to-apples: each row runs exact official harness at cited commit/prompts/shots/sampling/scorer; unnamed harness = unmatched
- **Proposed status:** **partial**
- **Justification:** We materially advanced G10 with real reproducible evidence, but did not close it. We installed the exact official EleutherAI `lm-evaluation-harness` **v0.4.13** (resolved tag commit `ddd67220430a2470529f25fd5c05a576ca1057a0`, upstream tarball sha256 `f1903f0c1346aed93bb38fda97318f1144cbafb07441913bd8428f11b0e33957`) and ran its official `lm_eval.evaluator.simple_evaluate` on the local HoloIO-1 checkpoint for 4 suites (piqa, arc_challenge, winogrande, truthfulqa), recording official task YAML hash, prompts/filters, shots, scorer, dataset revision, and model sha256. We also audited all 85 index rows and, per the G10 rule, explicitly marked **40 rows with unnamed harnesses (12) or placeholder `pin to cited commit` pins (28) as unmatched**, not apples-to-apples. G10 remains partial because: all 4 official runs are partial (`limit=10` docs, not full official splits); the other 16 lm-eval rows lack concrete shots/sampling pinned in the index and bound run evidence (8 live rows still carry placeholder settings, 8 unrun/items null); 40 rows remain unmatched; live bench still reports 45 `harness_pending` and **0 outside/frontier cells**, so no apples-to-apples frontier rows were produced.

## Live vs local / sim distinction
- **Local real run (not live deployed):** official lm-eval v0.4.13 evaluator executed locally in `.venv` against local `model.safetensors` (HoloIO-1, sha256 `4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f`). Every run records `live_deployed=false`, `canonical=false`, `self_run=true`, `partial=true`, `limit=10`.
- **Live probe (real HTTP):** `GET https://rpc.holosol.xyz/holoio/v1/bench` returned HTTP 200 at audit time (after earlier timeouts from this box): cycle `20261217T040000Z`, status `running`, 85 rows, counts `{harness_pending: 45, holoio_only: 25, not_matched: 15, outside: 0}`. This is read-only observation; nothing was deployed or published live.
- **No fake frontier results:** outside cells = 0, no score claimed as frontier; all matched/live runs remain self-run.

## Files added / changed
Added:
- `scripts/bench_official_lm_eval.py` — runs pinned official lm-eval v0.4.13 evaluator via `simple_evaluate` with local HoloIO-1 LM wrapper, records full provenance per suite.
- `scripts/bench_apples_to_apples.py` — audits all 85 bench rows: named/pinned/concrete settings/bound run evidence; marks unnamed/unpinned as unmatched; probes live endpoint honestly; writes `results/bench_apples_to_apples.json`; `--apply-index` adds per-row `apples_to_apples` blocks and a dated entry.
- `docs/BENCH_APPLES_TO_APPLES.md` — methodology, real run table, row accounting, remaining gap.
- `tests/test_bench_apples_to_apples.py` — 8 unit/audit tests.
- `results/official_harness_runs/{piqa,arc_challenge,winogrande,truthfulqa}.json` — per-suite real run evidence (plus `summary.json` for the last single-suite invocation).
- `results/bench_apples_to_apples.json` — full 85-row audit evidence.
- `docs/bench_index.json` — fetched from `raw.githubusercontent.com/staccDOTsol/holoio/main/docs/bench_index.json` (85 suites), then updated in place with `apples_to_apples` per row + new dated `g10_apples_to_apples_audit` entry.
- `.venv/` + `.cache/lm_eval_v0413.tar.gz`, `.cache/hf/` — local harness install and HF dataset cache (not part of deployed artifacts).

## Commands run
```bash
# fetch current bench index
curl -sSL -o docs/bench_index.json https://raw.githubusercontent.com/staccDOTsol/holoio/main/docs/bench_index.json

# pin official harness tag -> commit
git ls-remote https://github.com/EleutherAI/lm-evaluation-harness refs/tags/v0.4.13 refs/tags/v0.4.13^{}
# -> ddd67220430a2470529f25fd5c05a576ca1057a0

# install exact official harness from upstream tag tarball into local venv
.venv/bin/pip install --no-cache-dir .cache/lm_eval_v0413.tar.gz

# real official-harness runs (partial limit=10 each; local HoloIO-1 checkpoint)
HF_HOME=$PWD/.cache/hf TQDM_DISABLE=1 .venv/bin/python scripts/bench_official_lm_eval.py \
  --tasks piqa,arc_challenge,winogrande,truthfulqa --limit 10
# one task errored on config JSON serialization (winogrande) -> fixed default=str, re-ran winogrande alone (ok)

# audit 85 rows + live probe + index update
python3 scripts/bench_apples_to_apples.py --apply-index

# tests
python3 -m unittest tests.test_bench_apples_to_apples -v
```

## Test counts
- `tests/test_bench_apples_to_apples.py`: **8/8 passed** (unit classification + real 85-row audit + run evidence provenance).
- Official harness runs: **4 ok, 4 partial, 0 full, 0 errors** in final evidence (`results/official_harness_runs/`).
- Audit checks true (7/9): `total_rows_85`, `all_rows_classified`, `unnamed_harness_rows_unmatched`, `placeholder_pin_rows_unmatched`, `outside_cells_cited`, `no_unearned_frontier_scores`, `official_lm_eval_runs_verified_partial_or_full`.
- Audit checks false (2/9, honest G10 gaps): `official_lm_eval_full_rows=false`, `all_rows_apples_to_apples=false`.

## Exact evidence paths
- `results/bench_apples_to_apples.json` (counts, checks, live probe, per-row classification)
- `results/official_harness_runs/piqa.json` — acc 0.30 / acc_norm 0.40, shots 0, 10/1838 docs, task YAML sha `e874f795…`, dataset revision `142f6d73…`
- `results/official_harness_runs/arc_challenge.json` — acc 0.20 / acc_norm 0.10, shots 0, 10/1172
- `results/official_harness_runs/winogrande.json` — acc 0.70, shots 0, 10/1267
- `results/official_harness_runs/truthfulqa.json` — acc 0.20, shots 0, 10/817
- `docs/bench_index.json` (all 85 rows carry `apples_to_apples`; new dated entry)
- `docs/BENCH_APPLES_TO_APPLES.md`
- `.cache/test_g10.log`, `.cache/run_lm_eval.log`, `.cache/run_winogrande.log`, `.cache/audit_apply.log`

## Row accounting from audit
- 85 total rows, 73 with a named harness, 25 local HoloIO protocol/adapter full-run rows.
- 20 lm-eval v0.4.13 rows: **4 partial official runs**, 8 live rows with unpinned placeholder settings, 8 pinned but not run in this audit (including items=null/pending).
- **40 unmatched**: 12 unnamed harness (`own repo`/`own harness`/`Epoch`/`SimpleQA scorer`) + 28 named-but-placeholder-pin (`pin to cited commit`) with no run evidence.
- Outside/frontier cells: **0**.

## Remaining gap / blockers
1. 40 rows need their actual named official harness pinned to an exact commit and run (SWE-bench Docker/Pro, OSWorld, WebArena, AIME/HMMT, Epoch Inspect tasks, evalplus, XSTest, OR-Bench, multimodal/agent harnesses, etc.). Most require Docker/VM/GPU/API scaffolding not installed here, so this is a real environment/external dependency blocker, not faked.
2. The 4 lm-eval rows run here must be run on full official splits (and the other 16 lm-eval rows need concrete shots/sampling/task pinning + bound run evidence or full runs) before any row is fully apples-to-apples.
3. Frontier outside cells remain 0: no published frontier model was re-run at the same pinned harness/prompts/shots/sampling/scorer; comparisons cannot be scored until that exists.
4. Live index still shows 45 `harness_pending` and 0 outside; live bench state was not modified by this worker.
