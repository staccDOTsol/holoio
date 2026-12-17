# RESULT — gap_g04 (G04 Goal: every bench row reports score, USD cost/item and per correct item, tokens in/out, time to done p50/p95 for both sides)

## Proposed status
- **partial** (maximally advanced locally; not flipped to pass)
- **Live deployment by this worker: none (`live_deployed=false`).**

## Why partial (honest justification)
Local plumbing is now closed and tested, and the exact live gaps are quantified from a real live snapshot:
- Added G04 metrics derivation + two-sided `sides` schema to the live row producer
  `scripts/bench_state.py` (`make_cycle`, `publish`, `save_cycle`, plus a
  `recompute-metrics` CLI). New scored rows get `score`, `usd_per_item`,
  `usd_per_correct`, `tokens_in_per_item`, `tokens_out_per_item`, time p50/p95, and
  `sides.holoio` + `sides.other`.
- Patched local cycle writers `scripts/bench_adapter_conformance.py` and
  `scripts/bench_holoio1_cycle.py` to emit the same G04 fields / `sides`.
- Added strict validator `scripts/bench_row_metrics_validator.py` (checks consistency
  and enforces that any outside/frontier cell carries all both-sides metrics plus
  `source_url`/`source_date`/`harness_settings`; never fabricates missing live data).
- Live snapshot cycle `20261217T040000Z` (`results/g04_live_snapshot_20261217T040000Z.json`,
  exact upstream w45 live fetch, HTTP 200, sha256
  `7bcc3335ba8eb18772f845ed1421fbbffa3f3581504f245a5febdde93263bc1b`) shows:
  85 rows = 37 scored + 48 unscored (44 `harness_pending`, 4 `not_matched`:
  legalbench, longbench_v2, medqa, ruler); `outside=0`.
  As fetched, all 85 rows lack top-level `score`, `usd_per_correct`,
  `tokens_in_per_item`, `tokens_out_per_item`, `sides`; the 37 scored rows already
  have measured `passed/items`, `row_cost_usd`, `usd_per_item`, `tokens_in/out`,
  `time_p50_ms/p95_ms` with end-to-end `time_basis` and no inconsistency.
- Local recompute of derived columns (not live, no new measurements) makes 37/37
  scored HoloIO rows complete (`scored_side_plumbing_complete=true`, 8/8 required
  fields present, 0 scored row issues), but G04 still cannot pass because:
  1. producer/validator changes are local only and not deployed to lt-1 (this box
     cannot reach `rpc.holosol.xyz`/lt-1: TCP 443 and SSH 22 timed out);
  2. 48/85 live rows remain unscored with null items/cost/tokens/time;
  3. 0/85 rows have a published outside/frontier side with cited score, cost, tokens
     and time (published leaderboard/model-card measurements required; cannot be
     invented locally).

## Files changed / added
Changed:
- `scripts/bench_state.py` — derives/serializes G04 metrics + `sides` on every row; `recompute-metrics` command.
- `scripts/bench_adapter_conformance.py` — adapter rows include score, `usd_per_correct`, per-item tokens, `sides`.
- `scripts/bench_holoio1_cycle.py` — protocol/lm-eval rows include `sides`.

Added:
- `scripts/bench_row_metrics_validator.py` — G04 validator + local normalizer.
- `tests/test_bench_row_metrics.py` — 8 unit tests.
- `docs/BENCH_ROW_METRICS.md` — schema, repro commands, live gaps.
- `results/g04_live_snapshot_20261217T040000Z.json` — live snapshot input (upstream w45 exact copy).
- `results/g04_snapshot_provenance.json` — origin URL/endpoint/unix/sha256 for the snapshot.
- `results/bench_g04_validation_live_as_fetched.json` — validator on live snapshot (3/8 checks true, honest misses).
- `results/bench_g04_normalized_local_cycle.json` — local derived copy of live snapshot (`live_deployed=false`).
- `results/bench_g04_validation_normalized_local.json` — validator on local derived copy (5/8 checks true; HoloIO scored side complete; unscored/outside still false).
- `results/bench_g04_validation_index.json` — validator on `docs/bench_index.json`.
- `results/bench_g04_gap_report.json` — exact unscored/zero-correct/outside gap lists and remaining gaps.
- `docs/bench_index.json` — fetched upstream w45 local index (for comparison/validation).
- `upstream_w45/` — fetched upstream reference snapshots (`bench_gap_closure.json`, `bench_live_snapshot.json`, `bench_api.rs`, docs/results); read-only reference.

## Commands run
```bash
/root/holoio/.venv/bin/python -m py_compile scripts/bench_state.py scripts/bench_adapter_conformance.py scripts/bench_holoio1_cycle.py scripts/bench_row_metrics_validator.py
/root/holoio/.venv/bin/python scripts/bench_row_metrics_validator.py --snapshot results/g04_live_snapshot_20261217T040000Z.json --out results/bench_g04_validation_live_as_fetched.json --normalize-out results/bench_g04_normalized_local_cycle.json
/root/holoio/.venv/bin/python scripts/bench_row_metrics_validator.py --snapshot results/bench_g04_normalized_local_cycle.json --out results/bench_g04_validation_normalized_local.json
/root/holoio/.venv/bin/python scripts/bench_row_metrics_validator.py --snapshot docs/bench_index.json --out results/bench_g04_validation_index.json
/root/holoio/.venv/bin/python -m unittest tests.test_bench_row_metrics -v
```
Network probes attempted from this worker:
```bash
curl -sS -m 15 https://rpc.holosol.xyz/holoio/v1/bench   # timed out (000)
timeout 8 bash -c 'cat < /dev/null > /dev/tcp/84.32.151.122/443'  # timed out (tcp443_fail)
timeout 10 ssh -o BatchMode=yes -o ConnectTimeout=5 root@84.32.151.122 ... # timed out (ssh_fail)
```
External fetches succeeded: raw.githubusercontent.com (holoio main `inputs/wave2/w45/*`, `docs/bench_index.json`), holoio.app/bench 200 (SPA shell only; no bench API there), aichat.fyi 404 for /bench.

## Test / check counts
- Unit tests: **8/8 OK** (`tests.test_bench_row_metrics`).
- Validator as-fetched live snapshot: **3/8 checks true** (`all_rows_have_metric_keys=false`,
  `scored_rows_have_all_required_metrics=false`, `unscored_rows_not_fabricated=true`,
  `time_basis_end_to_end_where_timed=true`, `no_negative_or_nonfinite_metrics=true`,
  `no_unscored_rows=false`, `outside_rows_present_with_both_sides_metrics_and_citations=false`,
  `all_rows_have_both_sides_metrics_complete=false`). Counts: 85 rows, 37 scored,
  48 unscored (44 harness_pending + 4 not_matched), 0 outside, 3 zero-correct rows
  (`bbh`, `ctx`, `mmlu_pro`), 1 zero-cost row (`adapter_mcp_2026_07_28`), 4 zero-token rows.
- Validator local normalized copy: **5/8 checks true**, `scored_side_plumbing_complete=true`,
  37/37 scored HoloIO rows complete with all G04 metrics; false checks are the real
  remaining gaps (`no_unscored_rows`, outside both-sides, complete every-row both-sides).
- Validator on `docs/bench_index.json`: **3/8 checks true**; 85 rows, 37 scored, 48 unscored,
  0 outside; missing only `score` and `sides` top-level keys (it already had derived
  `usd_per_correct` for 34/37, null for the 3 zero-correct rows).

## Exact evidence paths
- `results/g04_live_snapshot_20261217T040000Z.json`
- `results/g04_snapshot_provenance.json`
- `results/bench_g04_validation_live_as_fetched.json`
- `results/bench_g04_normalized_local_cycle.json`
- `results/bench_g04_validation_normalized_local.json`
- `results/bench_g04_validation_index.json`
- `results/bench_g04_gap_report.json`
- `docs/BENCH_ROW_METRICS.md`
- `scripts/bench_row_metrics_validator.py`
- `tests/test_bench_row_metrics.py`

## Remaining gap
- Deploy patched `scripts/bench_state.py` (and producer scripts) to lt-1 and run
  `bench_state.py recompute-metrics` (or let next publish cycle update rows), then
  verify live `/holoio/v1/bench` returns top-level score/usd_per_correct/tokens per
  item/`sides` for scored rows. Not done here: no network path to lt-1.
- Run official harnesses for the 48 unscored rows (44 harness_pending + 4 not_matched)
  so every row has measured items/cost/tokens/time.
- Populate cited published outside/frontier cells with all both-sides metrics and
  exact harness/settings citations for rows where a matching published frontier number
  exists; `outside=0` remains the hard external gap for "both sides".

## Live vs local/sim distinction
- **Live evidence (from upstream w45 live fetch, not this worker's own probe):**
  cycle `20261217T040000Z` snapshot at `results/g04_live_snapshot_20261217T040000Z.json`
  (endpoint `https://rpc.holosol.xyz/holoio/v1/bench`, HTTP 200, fetched_unix
  `1797537965`). This worker could not reach the endpoint (timeouts) and performed no
  live deployment.
- **Local code changes (not deployed):** `bench_state.py`, `bench_adapter_conformance.py`,
  `bench_holoio1_cycle.py`, validator, tests, docs.
- **Local recompute (not live measurements, no fake data):** normalized cycle derived
  only from existing measured fields; `live_deployed=false`.
- **Simulation:** none used as live evidence; all numbers above come from the live
  snapshot or unit-test fixtures.
