# RESULT — gap_m14 / M14

## Item
- **ID:** M14 (SPEC §19)
- **Title:** Bench speedrun step 4: each listed specialist then each published rung joins next cycle
- **Proposed status:** **partial**
- **Justification:** Added and tested the missing next-cycle roster mechanism (exact-kernel admission gate, listed-specialists-then-published-rungs ordering, no re-adding current-cycle models, block reasons) plus backward-compatible roster support in `bench_state.py`. Live read-only probes of `/v1/models` and `/holoio/v1/bench` show the mechanism correctly yields **0 eligible additions** today: 0/149 listed specialist entries have exact-kernel replay evidence, and the only exact-served published rung `HoloIO-1` is already in current cycle `20261217T040000Z`; `HoloIO-2` is not published and not exact. No real specialist/rung bench row can honestly be added until the prerequisite exact-kernel serving/listing work (M10/M12/M13) exists. No live bench state was mutated and no live deployment is claimed.

## Files added / changed
- **Added** `scripts/bench_next_cycle_roster.py` — live registry + bench cycle -> next-cycle roster planner, exact-evidence gate, local HoloIO-1 replay check, synthetic mechanism simulation, deterministic block reasons.
- **Changed** `scripts/bench_state.py` — optional model/model_sha/seed/roster on `start-cycle` (`BENCH_ROSTER` or roster JSON path), `set-roster` and `roster` commands, cycle fields `models`, `roster`, `roster_ids`, `roster_schema=holoio/bench_roster/1`; backward compatible.
- **Added** `tests/test_bench_next_cycle_m14.py` — 8 unit/integration tests.
- **Added** `docs/M14_NEXT_CYCLE_ROSTER.md` — design, live result, blocker, commands.
- **Added** `results/m14_next_cycle_roster.json` — live evidence from real public endpoints + real local HoloIO-1 replay.
- **Added** `results/m14_cycle_simulation.json` — `synthetic_demo=true`, `live_deployed=false` mechanism/ordering/bench_state transition evidence.
- **Added** `results/m14_run_stdout.json`, `results/m14_tests.txt` — command outputs.
- **Added** `results/m14_inputs/*` and `docs/m14_inputs/bench_index_live.json` — fetched GitHub inputs used for context (`specialist_v3_conformance.json`, `qwen4_matrix_conformance.json`, live bench index snapshot).

## Commands run
```bash
# Live roster probe + real local HoloIO-1 exact replay vs live /holoio/v1/run
/root/holoio/.venv/bin/python scripts/bench_next_cycle_roster.py \
  --verify-local-holoio1 \
  --out results/m14_next_cycle_roster.json \
  --simulate-out results/m14_cycle_simulation.json

# Tests
/root/holoio/.venv/bin/python -m unittest tests.test_bench_next_cycle_m14 -v
```
Read-only live probes also checked `/holoio/v1/bench`, `/holoio/v1/bench/cycles`, `/holoio/v1/bench/series`, `/v1/models`, and one live specialist call (no state changes).

## Test counts
- **8/8 tests passed** (`results/m14_tests.txt`, `Ran 8 tests ... OK`, rc=0).
- **Live roster plan checks:** 6/6 true (`checks.all_checks_true=true`).
- **Synthetic simulation checks:** 7/7 true (`results/m14_cycle_simulation.json`, `all_checks_true=true`).
- **Local HoloIO-1 exact replay check:** true — local `model.safetensors` (5,254,400 params) output `9484da1098f2368c...` == live `/holoio/v1/run?task=ack&src=000000070040` output, receipt header present.

## Exact evidence paths
- `results/m14_next_cycle_roster.json`
- `results/m14_cycle_simulation.json`
- `results/m14_run_stdout.json`
- `results/m14_tests.txt`
- `docs/M14_NEXT_CYCLE_ROSTER.md`
- `scripts/bench_next_cycle_roster.py`
- `scripts/bench_state.py`
- `tests/test_bench_next_cycle_m14.py`

## Live vs local/sim distinction
- **Live (read-only public endpoints):** current bench cycle `20261217T040000Z` (model HoloIO-1, 85 rows); `/v1/models` 159 listed entries (149 category/specialist entries, 2 rungs, 8 other); live registry family breakdown includes 36 Qwen3.5-0.8B specialists, 15 Qwen4-35B-A3B specialists, 7 decision lanes, 91 non-self NVIDIA lanes. Local replay vs live `/holoio/v1/run` exact match for HoloIO-1. No live bench/roster deployment was performed.
- **Local tests:** 8/8 on Cherry server using shared venv.
- **Synthetic/simulated (`synthetic_demo=true`, `live_deployed=false`):** `results/m14_cycle_simulation.json` proves ordering (specialists first then published rungs), blocking of non-exact/unpublished/current-cycle models, and `bench_state.py` roster persistence. Not claimed as live model results.

## Remaining gap
- No listed specialist has exact integer-CPU reference-kernel replay evidence; specialists are served via live ladder/Ridge chat path and are not exact-served (upstream M10/M13 gap).
- `HoloIO-2` is listed but not published (M04 partial) and not exact-kernel served (M12), so it cannot join as a published rung.
- `HoloIO-1` is exact and published, but already in the current cycle; nothing new to add yet.
- Live bench cycle state was not modified; when an exact-served specialist or new published rung exists, run the planner and attach its roster via `bench_state.py start-cycle ... <roster.json>` / `set-roster`.
