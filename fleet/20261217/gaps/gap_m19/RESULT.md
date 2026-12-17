# RESULT — gap_m19 (M19)

- **Item:** M19 — Whole bench index every cycle, all suites started in parallel across chi-1/lt-1/fullstacc-radio; missing harness still row (harness pending); other side HoloIO only for protocol rows/unmatched otherwise.
- **Proposed status:** **partial**
- **Justification:** Local M19 code, plan, tests and reproducible evidence are complete: all 85 index rows are queued/listed every cycle, 44 missing-harness rows are explicitly `harness_pending` and never dropped, all three runner boxes (`chi-1`, `lt-1`, `fullstacc-radio`) register/claim through the shared state machine, and the other-side field is normalized to `HoloIO only` for 25 protocol rows / `Unmatched` for 60 non-protocol rows (outside scores preserved). The live public bench still shows `status=running`, 45 harness-pending rows, only `lt-1`+`chi-1` runners registered (no `fullstacc-radio`), all 85 rows with `other_side="unmatched"`, outside=0. No live deployment was performed from this worker cwd, so the item is not live-complete.

## Files added/changed

Added:
- `docs/bench_index.json` — fetched from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/docs/bench_index.json`; sha256 `9a901e9c9749ff958f0239bdc306cb632c3957ebd22516993cf51d6382b28ad1` (85 suites, 17 capabilities, 4 install groups).
- `scripts/bench_cadence.py` — M19 index validator, whole-index 3-box cadence plan, local state-machine simulation, read-only live probe.
- `scripts/bench_whole_index_runner.py` — runner supporting any box identity (including `fullstacc-radio`), protocol/lm-eval dispatch, and harness-pending row retention for missing/unsupported suites.
- `tests/test_bench_m19.py` — 8 unittest cases.
- `docs/BENCH_CADENCE.md` — M19 design, reproduce commands, live-vs-local notes.
- Evidence:
  - `results/bench_m19_cadence_plan.json`
  - `results/bench_m19_local_simulation.json`
  - `results/bench_m19_live_probe.json`
  - `results/bench_m19_live_bench_snapshot.json`
  - `results/bench_m19_tests.txt`
  - `results/bench_m19_tests.json`

Changed (local scripts only):
- `scripts/bench_state.py` — whole-index queue covers all 85 suites; harness-pending rows created terminal as `harness_pending`; tracks `required_runners` / `missing_runners`; `other_side_for` enforces `HoloIO only` vs `Unmatched`; cycle finishes when every index row is terminal (`done` or `harness_pending`); env overrides `BENCH_KEYFILE`, `BENCH_STATE_DIR`, `BENCH_INDEX`, `BENCH_REQUIRED_RUNNERS`.
- `scripts/bench_runner.py`, `scripts/bench_lm_eval_runner.py` — env-configurable box/state transport (`BENCH_BOX`, `BENCH_STATE_LOCAL`, `BENCH_STATE_SCRIPT`, `BENCH_STATE_HOST`, `BENCH_STATE_SSH_KEY`) so they are not hardcoded to chi-1/lt-1.

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_m19
/root/holoio/.venv/bin/python -m py_compile scripts/bench_state.py scripts/bench_cadence.py scripts/bench_runner.py scripts/bench_lm_eval_runner.py scripts/bench_whole_index_runner.py tests/test_bench_m19.py
/root/holoio/.venv/bin/python scripts/bench_cadence.py validate-index     # 18/18 checks true
/root/holoio/.venv/bin/python scripts/bench_cadence.py plan               # 12/12 checks true, writes results/bench_m19_cadence_plan.json
/root/holoio/.venv/bin/python scripts/bench_cadence.py simulate           # 19/19 checks true, writes results/bench_m19_local_simulation.json
/root/holoio/.venv/bin/python scripts/bench_cadence.py probe-live         # read-only GET, writes results/bench_m19_live_probe.json
/root/holoio/.venv/bin/python -m unittest tests.test_bench_m19 -v         # 8/8 tests OK
```

## Test counts

- Unit tests: **8 run, 8 passed, 0 failed** (`results/bench_m19_tests.txt`, summary `results/bench_m19_tests.json`).
- Index validation checks: 18/18 true.
- Cadence plan checks: 12/12 true.
- Local 3-runner simulation checks: 19/19 true.
- Live probe M19 checks: 7/13 true; 6 live gaps recorded honestly (`other_side_protocol_rows_holoio_only`, `other_side_non_protocol_rows_unmatched`, `all_three_runner_boxes_visible`, `fullstacc_radio_runner_visible`, `cycle_finished`, `outside_rows_present`).

## Exact evidence

Local plan (`results/bench_m19_cadence_plan.json`):
- counts: `suites=85, listed_every_cycle=85, scheduled_this_cycle=85, harness_pending=44, protocol_holoio_only=25, unmatched=60, runnable=41`
- per-runner shard: `chi-1` 29 suites (14 runnable), `lt-1` 28 (14 runnable), `fullstacc-radio` 28 (13 runnable)
- `other_side_counts = {"HoloIO only": 25, "Unmatched": 60, "outside": 0}`
- install tiers: `lm_eval 20 (4 pending)`, `own_repo 29 (29 pending)`, `docker_agent 11 (11 pending)`, `protocol 25 (0 pending)`

Local simulation (`results/bench_m19_local_simulation.json`):
- `simulation=true, live_deployed=false, items_scored=0` (no scores fabricated)
- cycle finished with `rows=85, index_suites=85, suites_done=41`, counts `holoio_only=25, harness_pending=44, not_matched=16, outside=0`
- all three boxes registered and claimed unique suites; no duplicate claims; missing runners empty.

Live probe (`results/bench_m19_live_probe.json`, raw `results/bench_m19_live_bench_snapshot.json`):
- `cycle_id=20261217T040000Z`, `status=running`, `index_suites=85`, `rows=85`, `suites_done=36`, `items_scored=56188`
- counts: `harness_pending=45, holoio_only=25, not_matched=15, outside=0`
- runners: `["lt-1", "chi-1"]`; `missing_required_runners=["fullstacc-radio"]`
- `other_side_counts={"unmatched":85}`; 25 protocol rows do have `label=holoio_only`; all 44 index pending suites remain present in live rows (no pending row dropped).

## Remaining gap

- Live scheduler/state on lt-1 has not been redeployed from this worker cwd (working rule: only edit cwd), so live still omits `fullstacc-radio`, keeps `other_side=unmatched` on all rows, and has no whole-index finished cycle.
- 45 live harness-pending rows remain: 4 lm-eval suites pending/partial in live plus all 29 own-repo and 11 Docker-agent harnesses not installed/run at their cited pins.
- `outside=0`: no cited frontier/outside score cells yet (upstream G01/G09/G10 work, not manufactured here).
- To close live: deploy patched `bench_state.py` + `bench_whole_index_runner.py` to lt-1, install/start a runner with identity `fullstacc-radio`, install tier (a)/(b)/(c) harnesses, and complete a whole-index cycle.

## Live vs local/sim distinction

- **Live:** only read-only GET probes of `https://rpc.holosol.xyz/holoio/v1/bench`; no live mutation, no live deployment, `live_deployed=false`.
- **Local:** code edits, dated index copy, planner/validator, unittest results.
- **Simulation:** isolated temp `BENCH_STATE_DIR` state-machine run proving queue/lease/3-runner/pending-row/other-side behavior; synthetic scheduling only, zero scores/items produced.
