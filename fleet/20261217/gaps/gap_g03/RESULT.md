# RESULT — G03

## Item
- **ID:** G03
- **Section:** Goal
- **Title:** Litmus: every public benchmark run 24/7 in repeat on a Cherry box, published in real time
- **Priority:** high
- **Original status:** partial
- **Proposed status:** **partial** (code + local reproducible evidence advanced; live still partial, not closed)

## Justification
The missing mechanics behind G03's partial state are now implemented and reproducibly tested in this cwd:
shared leased queue with **real lease expiry and renewal**, **automatic repeat cycles** (`ensure-cycle`
rolls a finished cycle into the next full-index cycle, keeping both cycle records), per-result signed
publication with replay match/mismatch, **watchdog that actually restarts stale runners and logs restarts
on the bench state/API**, runner SSH/state timeouts (old code hung forever on an unreachable state host),
full-index coverage with pending harnesses kept visible as `harness_pending`, and a dependency-free local
read/SSE API matching holo-gw's bench schema.

Reproducible evidence: 6/6 local tests pass (including an actual `bench_runner.py` subprocess that claims,
publishes a signed item to a mock HoloIO endpoint, finishes the cycle, automatically repeats into a
second cycle, and publishes again).

**Why not pass:** the updated code was **not deployed** to `/opt/` (worker scope is cwd), and the live
service is still running the old v0.50 code. Live state snapshot at 2026-12-17T21:31Z shows cycle
`20261217T040000Z` still `running` (single cycle, 85 suites, 35 done, 44 pending/deferred/harness_pending)
with **5 running suites whose leases expired 3,018–28,910 s ago** and no lease expiry or restart-log fields
in the live state. The 44 harnesses are still pending. Live endpoints were unreachable during a brief
lt-1 outage (21:28–21:29Z) and recovered around 21:30Z; final probe shows `/holoio/v1/bench`,
`/holoio/v1/bench/events`, `/holoio/v1/bench/cycles` HTTP 200. Closing G03 requires deploying these
files on lt-1/chi-1, enabling the watchdog timer, and installing/running the remaining 44 harnesses over
repeat cycles.

## Files changed / added (all under `/root/holoio-swarm/workers/gap_g03`)
Modified:
- `scripts/bench_state.py` — lease expiry/renewal, `ensure-cycle` repeat rollover, publish-once + replay
  match/mismatch, `log-restart` cycle log, `harness_pending` row status/coverage, env key/lease overrides.
- `scripts/bench_runner.py` — SSH/state timeouts + retries, fixed 10-min watchdog bug, `ensure-cycle`
  startup/repeat, requeue on transient errors, local-test env overrides (`HOLOIO_ENDPOINT`,
  `BENCH_STATE_LOCAL`, `BENCH_STATE_SCRIPT`, `BENCH_PER_TASK`, `BENCH_SEED`, `BENCH_CYCLE_CHECK_S`, etc.).
- `scripts/bench_lm_eval_runner.py` — same SSH/state timeout/retry, `ensure-cycle` repeat, watchdog
  check while publishing, requeue vs permanent harness-pending classification, env overrides.

Added:
- `scripts/bench_watchdog.py` — stale-runner watchdog (default 600 s while suites wait), restart command,
  restart logged via `bench_state.py log-restart`, idle when no work waits, dry-run/interval/log-file.
- `scripts/bench_api_local.py` — dependency-free local read API + SSE fallback matching holo-gw
  `/holoio/v1/bench*` schema.
- `scripts/g03_live_probe.py` — live probe writer.
- `tests/test_bench_g03_repeat.py` — 6 unittest tests (real subprocess state + HTTP mock + local API).
- `docs/G03_REPEAT_WATCHDOG.md` — design, commands, live deployment steps, honest limits.
- `results/g03_bench_repeat_tests.json`, `results/g03_bench_repeat_tests.log` — test result artifacts.
- `results/g03_live_probe.json`, `results/g03_live_probe_run.log` — live probe after lt-1 recovery.
- `results/g03_live_state_snapshot.json` — read-only live bench state snapshot showing remaining gap.
- `RESULT.md` — this file.

## Commands run
```bash
cd /root/holoio-swarm/workers/gap_g03
/root/holoio/.venv/bin/python -m py_compile scripts/bench_state.py scripts/bench_runner.py \
  scripts/bench_lm_eval_runner.py scripts/bench_watchdog.py scripts/bench_api_local.py \
  scripts/g03_live_probe.py tests/test_bench_g03_repeat.py
/root/holoio/.venv/bin/python -m unittest tests.test_bench_g03_repeat -v
/root/holoio/.venv/bin/python scripts/g03_live_probe.py > results/g03_live_probe_run.log 2>&1
curl -m 12 -sS https://rpc.holosol.xyz/holoio/v1/bench
curl -m 12 -sS 'https://rpc.holosol.xyz/holoio/v1/bench/events?all=1&once=1'
ssh -i /root/.ssh/bench_lt1 ... root@84.32.151.122 python3 - < /tmp/g03_snapshot.py > results/g03_live_state_snapshot.json
```
No live deployment commands were run.

## Test counts
- `tests/test_bench_g03_repeat.py`: **6 tests run, 6 passed, 0 failures, 0 errors, 0 skipped**
  (`results/g03_bench_repeat_tests.json`; 11.72 s).
  1. `test_repeat_cycle_two_runners_and_full_coverage`
  2. `test_lease_expiry_and_heartbeat_renewal`
  3. `test_publish_once_replay_match_and_mismatch`
  4. `test_watchdog_restarts_stale_runner_and_logs_on_bench_state`
  5. `test_local_bench_api_real_time_per_result`
  6. `test_runner_process_repeats_cycle_via_real_state_and_mock_endpoint`
- Python compile check: all 7 modified/added Python files compiled OK.

## Exact evidence paths
- Tests: `results/g03_bench_repeat_tests.json`, `results/g03_bench_repeat_tests.log`
- Live probe (post-recovery): `results/g03_live_probe.json`, `results/g03_live_probe_run.log`
- Live state gap snapshot: `results/g03_live_state_snapshot.json`
  - cycle `20261217T040000Z`, status `running`, `index_suites=85`, `suites_done=35`,
    `counts={harness_pending:44, holoio_only:25, not_matched:16, outside:0}`,
    `row_status_counts={deferred:40, done:35, running:6, harness_pending:4}`,
    `expired_running_count=5` (leases expired 3,018–28,910 s),
    `lease_expiry_implemented_in_live_state=false`, `runner_restarts_field_in_live_state=false`.
  - runners: chi-1 last_heartbeat/last_item `1797541711` (21:08:31Z); lt-1 `1797543097` (21:31:37Z,
    restarted `1797542972`).
- Design/deploy doc: `docs/G03_REPEAT_WATCHDOG.md`

## Live vs local/sim distinction
- **Local/reproducible (this worker):** all code changes, 6 tests, local `bench_api_local` HTTP/SSE
  check, and the runner subprocess test using a temp `BENCH_STATE_DIR` and a mock local
  `/holoio/v1/run` endpoint. `live_deployed=false`.
- **Live (observed read-only):** lt-1 was down/unreachable from chi-1 at 21:28–21:29Z then recovered;
  final probe has public `/holoio/v1/bench`, `/events` (22 MB SSE, 55,406 item events),
  `/cycles` and `holoio.app/api/bench` HTTP 200. Live still runs old code and the old single running
  cycle with expired leases; chi-1 runners are old processes started 20:30Z.

## Remaining gap / blocker
1. Deploy updated `bench_state.py`, `bench_runner.py`, `bench_lm_eval_runner.py`, `bench_watchdog.py`
   (plus optional `bench_api_local.py`) to lt-1 and chi-1 `/opt/`, restart runner services, and add the
   watchdog systemd timer (`docs/G03_REPEAT_WATCHDOG.md`). Not done here (cwd-only scope).
2. Live cycle `20261217T040000Z` has 40 deferred suites and 4 harness_pending status rows (44 labelled
   harness_pending total); install/run those official harnesses over repeat cycles.
3. Live state currently has no lease expiry/restart-log fields; old code will keep expired leases stuck
   and chi-1's hung runner (last heartbeat 21:08:31Z) un-recovered until deployed/restarted.
4. No frontier comparison rows yet (`outside=0`), inherited from G01/G02/G06 scope; G03 itself remains
   partial.
