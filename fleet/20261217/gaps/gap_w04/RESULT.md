# gap_w04 — RESULT

Item: **W04** (section 23) — Wave2 local/sim: bench/frontier gap closure plumbing
(85-suite harness config/citation validator, 17-capability cadence plan, ladder concurrency guard)

Date: 2026-12-17 (server UTC ~23:17)
Proposed status: **partial**

Justification: Local plumbing is complete and improved (7/7 audit gaps have complete local plumbing,
all checks true, 45/45 tests OK, tamper-evident live snapshot provenance). It still honestly cannot
pass as an audit-gap closure because **0/7** audit items (G01/G02/G04/G06/G07/G10/G14) flip to pass
from local work alone: live outside/frontier rows = 0, 45 harness-pending rows, no official harness
was run here, and historical concurrent H5/H6/H7 training is unresolved. `spec_reindex` W04 remains
`partial`; `live_deployed=false`, `local_tested=true`.

## Why this is advanced beyond the prior w45 evidence

Starting state: the w45 scripts/tests/docs/results named in prior W04 evidence were absent from this
worker copy (and raw GitHub main returned 404 for them; main did have `docs/bench_index.json`,
`results/spec_v050_audit.json`, `inputs/wave2/w45/bench_gap_closure.json`). I restored the w45
artifacts into this worker cwd, re-ran them, and added real improvements:

- Added `bench_cadence.py fetch-live`: real HTTP GET of `https://rpc.holosol.xyz/holoio/v1/bench`
  with HTTP status, byte count, raw `body_sha256`, and canonical `cycle_sha256` stored in the
  snapshot wrapper; `build-index` verifies `cycle_sha256` (tampered cycle rejected) and records
  snapshot provenance in `docs/bench_index.json`.
- Refreshed live snapshot (HTTP 200, 82,197 bytes, body sha256
  `625c26a8c542c660d1d5a9452ca4052166ca9cd3ff6eaab3ff7dc6d59c42de45`, cycle
  `20261217T040000Z`): counts moved from prior w45 snapshot 44 pending/16 not_matched/35 done to
  **45 harness_pending / 15 not_matched / 25 holoio_only / 0 outside**, suites_done **36**,
  items_scored **56,188**. Cadence plan now has 85/85 rows, **40 runnable_this_cycle**, 45 pending.
- Strengthened validator from 14 to **16 checks**: all rows must have harness pin + settings; outside
  rows must also record shots. Added honest warning `PENDING_ROW_HAS_PARTIAL_RESULTS` for
  `longbench_v2` (marked harness_pending while carrying partial live items/passed/cost).
- Ladder guard: added `detect-overlap --events` CLI and real cross-process contention test
  (live child pid holds guard, parent refused, dead child stale-pid reaped, same-rung retry allowed).
- Made `bench_gap_closure.py` counts/provenance dynamic (no stale hardcoded 44/16), and updated
  `docs/BENCH_CADENCE.md` and evidence JSONs.

## Files added / changed (in cwd)

Copied/restored from w45 artifacts (then modified where noted):
- `scripts/bench_cadence.py` (modified: fetch-live, snapshot hash verification/provenance, 2 new checks, pending-partial warning)
- `scripts/ladder_guard.py` (modified: CLI `detect-overlap`)
- `scripts/bench_gap_closure.py` (modified: worker gap_w04, dynamic counts, snapshot provenance checks)
- `scripts/bench_frontier_citations.py` (offline `--index` mode)
- `scripts/train_holoio_ladder.py`, `scripts/train_holoio3_redesign.py`, `scripts/train_holoio3.py` (optional ladder guard wiring)
- `tests/test_bench_cadence.py` (modified: 26 → 32 tests)
- `tests/test_ladder_guard.py` (modified: 11 → 13 tests)
- `docs/bench_index.json` (rebuilt from fresh live snapshot, provenance attached)
- `docs/BENCH_CADENCE.md` (updated counts/commands/honest limits)
- `docs/SPEC_v050_STATUS.md`
- `results/bench_live_snapshot.json` (fresh live fetch with hashes)
- `results/bench_plumbing_report.json`, `results/bench_cadence_plan.json`,
  `results/bench_frontier_citations_local.json`, `results/bench_gap_closure.json`
- `results/spec_v050_audit.json` (fetched from GitHub main; audit statuses unchanged)
- `inputs/wave2/w45/bench_gap_closure.json` (identical copy of `results/bench_gap_closure.json`)

## Commands run (actual, final state)

```bash
# restore w45 artifacts into cwd (source local worker snapshot; raw GitHub 404 for scripts)
cp /root/holoio-swarm/workers/w45_bench_frontier_gap/scripts/... scripts/
cp /root/holoio-swarm/workers/w45_bench_frontier_gap/tests/... tests/
cp ... docs/ results/

/root/holoio/.venv/bin/python scripts/bench_cadence.py fetch-live \
  --out results/bench_live_snapshot.json
# HTTP 200; 82197 bytes; cycle 20261217T040000Z;
# counts harness_pending=45, not_matched=15, holoio_only=25, outside=0;
# suites_done=36, items_scored=56188

/root/holoio/.venv/bin/python scripts/bench_cadence.py build-index \
  --snapshot results/bench_live_snapshot.json --out docs/bench_index.json
# 85 suites, 45 pending / 15 not_matched / 25 holoio_only / 0 outside

/root/holoio/.venv/bin/python scripts/bench_cadence.py validate \
  --index docs/bench_index.json --out results/bench_plumbing_report.json
# RC=0; 16/16 checks true; error_codes=[]

/root/holoio/.venv/bin/python scripts/bench_cadence.py plan \
  --index docs/bench_index.json --out results/bench_cadence_plan.json \
  --cycle-id 20261217T040000Z
# RC=0; 7/7 plan checks true; 85/85 rows; runnable_this_cycle=40; pending=45

/root/holoio/.venv/bin/python scripts/bench_frontier_citations.py \
  --index docs/bench_index.json --out results/bench_frontier_citations_local.json
# RC=0; all_checks_true=true; warning_codes=[PENDING_ROW_HAS_PARTIAL_RESULTS, X402_COST_NOT_REPORTED]

/root/holoio/.venv/bin/python scripts/bench_gap_closure.py
# RC=0; local_plumbing_complete_count=7/7; can_pass_audit_locally_count=0/7;
# snapshot_integrity_ok=true; all inspected_files sha256 match disk

/root/holoio/.venv/bin/python -m unittest tests.test_bench_cadence tests.test_ladder_guard -v
# Ran 45 tests in 0.861s — OK (32 bench_cadence + 13 ladder_guard; 0 skipped)
```

## Test counts

- `tests.test_bench_cadence`: **32 tests OK** (citation/harness/shots, cost/timing, pending partial
  warning, snapshot sha/provenance/tamper + local HTTP fetch, 17-capability cadence, local-mode CLI).
- `tests.test_ladder_guard`: **13 tests OK** (concurrent acquire, two-thread race, real cross-process
  child contention + stale-pid reap, skip/unpublished/publish conditions, retry, historical overlap
  detector, CLI detect-overlap, H5/H6/H7 case).
- Total: **Ran 45 tests — OK**.

## Exact evidence paths

- `results/bench_live_snapshot.json` — live HTTP 200 snapshot + `body_sha256`/`cycle_sha256`
- `docs/bench_index.json` — 85 rows, 17 capabilities, source snapshot provenance
- `results/bench_plumbing_report.json` — 85 rows, 16/16 validation checks true
- `results/bench_cadence_plan.json` — 85/85 planned, 45 pending, 40 runnable, 7/7 plan checks true
- `results/bench_frontier_citations_local.json` — all checks true, outside=0
- `results/bench_gap_closure.json` and `inputs/wave2/w45/bench_gap_closure.json` — 7/7 local plumbing,
  0/7 audit items passable locally, snapshot integrity true, file sha256 manifest verified
- `docs/BENCH_CADENCE.md` — updated commands and honest limits
- `results/spec_v050_audit.json` — unchanged audit statuses for G01/G02/G04/G06/G07/G10/G14

## Remaining gap / blocker (honest)

- **G01**: no frontier comparison family run, outside cells = 0. Needs live routed-swarm vs named
  frontier run on same public items/fresh seed/scorer, with published frontier citation.
- **G02/G06/G10**: 45 live rows still `harness_pending`; official harnesses not installed/run here
  (shared venv has no lm-eval/datasets/torch; no MLX/AMD host), so no complete live cadence cycle.
- **G04/G07**: live outside=0; live endpoint still lacks per-row `x402_cost_usd` and reports
  `row_cost_usd=0.0` on `adapter_mcp_2026_07_28` (local index derives and labels machine hours from
  live probe time, preserving live snapshot 0.0); no published frontier cost/token/time cells.
- **G14**: local guard prevents future concurrent/skipped/unpublished rungs, but historical
  concurrent H5/H6/H7 training and unpublished checkpoints cannot be undone locally; live ops
  reconciliation + published rung evidence still required.

## Live vs local/sim

- **Live**: `https://rpc.holosol.xyz/holoio/v1/bench` was actually fetched over HTTPS (HTTP 200,
  82,197 bytes) and its live rows/provenance are recorded in `results/bench_live_snapshot.json`.
  `results/spec_v050_audit.json` was fetched from public GitHub main.
- **Local/sim only**: harness config builder, citation/cost validator, cadence planner, ladder guard
  and all 45 tests. No official benchmark harness was installed/run, no live deployment was made,
  no live/frontier score cells were fabricated, and `live_deployed=false`.
