# M08 — Compute/budget rules (gap_m08)

- **Item:** M08 (section 19) — base conditions; Cherry cap = `min(half Cherry balance, balance - 30d live-server reserve)`; RunPod half balance; provision/train/copy/delete; kill on empty log 15m; record server id/hours/cost.
- **Proposed status:** `partial` (rules implemented + live budget/pod snapshot refreshed; full per-rung historical cost records still incomplete).
- **Live vs local:** Live read-only provider API evidence (Cherry + RunPod) plus local rule implementation, ledger/cairn/HF-field generation and 34 local tests. **No new rented GPU server was provisioned, no spend was made, no live cairn/HF push was performed. `live_deployed=false`.**

## Justification

Closed / advanced in this run:
1. **Cherry cap rule enforced with live balance:** live Cherry team 159427 balance `638.69 EUR`; live reserve servers `holosol-lt-1` (`0.2651 EUR/hr`) + `holosol-chi-1` (`0.3264 EUR/hr`) = `0.5915 EUR/hr`; 30d reserve `425.88 EUR`; half balance `319.35 EUR`; **cap = min(319.35, 638.69-425.88) = `212.81 EUR`**. Prior snapshot (`649.84 / 223.89`) was stale; both are recorded.
2. **RunPod half-balance rule now computable from live API:** prior evidence said RunPod API shows no balance; `GraphQL myself.clientBalance` returns live `92.0416 USD` ⇒ half cap `46.02 USD`. `RUNPOD_BALANCE_USD` manual override still supported. Live `/v2/billing` 31d total `306.53 USD` (2026-11-17..2026-12-18), differs from stale snapshot `137.18 USD`.
3. **Concurrency guard:** `can_provision`/ledger and `cherry_provision_ladder.py` refuse provisioning while another rented rung-build GPU server is active (ledger + live Cherry `holoio-ladder` tagged server check). Live RunPod currently has 2 running pods: 1 specialist-training GPU pod (`xcsnm6iagj9323`, `$1.39/hr`, current instance 5.01h ≈ `$6.96`) and 1 web-recovery service pod (`8b6pdgugxkfep5`, `$0.08/hr`, 5.61h ≈ `$0.45`), total `$1.47/hr`; zero active rung-build servers. Exited pods enumerated with cost `"unknown"` (never fabricated as zero).
4. **Lifecycle + 15m empty-log kill:** `swarm/compute_budget.py` implements provision → train → copy checkpoint off (requires sha256) → delete; delete before copy is refused; `scripts/runpod_reaper.py` now tracks log progress and terminates the pod when the log is empty/unreachable for 15 minutes (`IDLE_KILL_SECONDS=900`), recording server id/hours/cost. `scripts/cherry_provision_ladder.py` now tracks ledger spend/running total and refuses blocks/extensions over cap (live dry-run refusal at 400 EUR > 212.81 EUR; no plan/provision executed).
5. **Per-rung records:** `results/rung_cost_ledger.json` covers HoloIO-1..7 + specialist fleets; `results/rung_cost_cairns.json` (cairn-ready bodies, marked not posted live) and `results/rung_cost_hf_fields_m08.json` include server id / hours / cost / cost_basis and explicit `cost_record_complete=false` where evidence is missing.

Remaining honest gap (why `partial`, not `pass`):
- **Full per-rung historical cost records are not complete.** RunPod API returns `runtime=null` for exited pods and `/v2/billing` has only aggregate daily totals (no per-pod historical breakdown). Therefore:
  - HoloIO-3 pod `jqa3cnepcz8p7c` (`$0.89/hr`, created `2026-12-17T02:23:01Z`, stopped at step 2500, eval `335/436`) has hours/cost `unknown`; copy/delete timestamps and checkpoint sha256 were never recorded.
  - HoloIO-3 v2 pod `4u58rnujjosxjx` (reaper log `03:04:44Z`–`03:24:27Z`, step 11560/20000, no `reaper_done`) has hours/cost `unknown`; hourly rate and end time absent.
  - HoloIO-4 has eval results (`seed 9109`) but **no training server id/hours/cost record** in the results set.
  - HoloIO-5/6/7 have no compute records (not started).
  - Qwen4 specialist pod `ntbpoovu0bv5o9` (summary only) absent from live API: hours/cost `unknown`.
- Cairn bodies and HF card fields are generated locally but **not posted** to live cairn/HF.
- No new GPU server was provisioned in this run, so live provisioning/termination was verified by live read-only probes, dry-run refusal and unit tests only.

## Files added / changed

Added:
- `swarm/compute_budget.py` — budget caps, spend refusal, concurrency guard, lifecycle, 15m idle kill, provider reconciliation, cairn/HF fields, atomic ledger.
- `scripts/compute_budget_m08.py` — `live-probe`, `build-ledger`, `audit`, `decide` CLI.
- `tests/test_compute_budget_m08.py` — 27 new tests.
- `results/budget_policy_m08.json` — live Cherry + RunPod budget snapshot (secrets redacted).
- `results/rung_cost_ledger.json` — per-rung / specialist / live-pod cost ledger.
- `results/rung_cost_cairns.json` — cairn-ready cost bodies (not posted).
- `results/rung_cost_hf_fields_m08.json` — HF-card cost field/table data.
- `results/m08_compute_budget_audit.json` — 18 checks, 17 true, 1 honest false (`full_per_rung_historical_cost_records`).
- `results/budget_gate_live_examples.json` — allowed/blocked decisions from live snapshot balances.
- `results/cherry_provisioner_live_no_plan.json` — live dry-run (exit 2, no GPU plan in live team plans, gate ok).
- `results/cherry_provisioner_blocked_over_cap.json` — live dry-run cap refusal (exit 3, 400 EUR > 212.81 EUR cap).
- `results/m08_tests.log` — full test output.

Modified:
- `scripts/cherry_provision_ladder.py` — live reserve-rate derivation, ledger running spend, concurrency/live-tagged-server guard, cap gate, ledger record on (gated) provision.
- `scripts/runpod_reaper.py` — 15-minute empty-log kill, heartbeat tracking, copy/delete lifecycle and server id/hours/cost record.

Baseline files copied from `github.com/staccDOTsol/holoio` main commit `ca295e52250845383768495af6436a5114ab0012` so the worker is self-contained: `swarm/__init__.py`, `swarm/ladder.py`, `configs/holoio3.json`, `configs/holoio4.json`, and results evidence (`budget_policy.json`, `cherry_budget_cairn.json`, `pod_cost_ledger.json`, `runpod_reaper.log`, `holoio3_pipeline.json`, `holoio3_runpod_log.json`, `holoio3_runpod_train.jsonl`, `runpod_serving_pre_h4.json`, `runpod_post_eval.log`, train/eval logs, `qwen4_specialists_summary.json`, specialist speedrun results, `hf_cards_published.json`).

## Commands run

```bash
/root/holoio/.venv/bin/python -m unittest tests.test_compute_budget_m08 tests.test_holoio3_pipeline -v
/root/holoio/.venv/bin/python scripts/compute_budget_m08.py live-probe
/root/holoio/.venv/bin/python scripts/compute_budget_m08.py build-ledger
/root/holoio/.venv/bin/python scripts/compute_budget_m08.py audit
/root/holoio/.venv/bin/python scripts/cherry_provision_ladder.py
/root/holoio/.venv/bin/python scripts/cherry_provision_ladder.py --plan demonstration-not-real --hours 400 --hourly-eur 1.0
```

## Test counts / results

- `tests/test_compute_budget_m08.py`: **27/27 passed** (Cherry cap formula/refusals, RunPod half cap/unknown blocked, concurrency guard, budget running-total gate, lifecycle ordering, 15m idle-kill boundary 899s/900s, heartbeat reset, unknown exited-pod cost, running-pod uptime estimate, cairn/HF fields, atomic ledger).
- `tests/test_holoio3_pipeline.py`: **7/7 passed** (existing baseline).
- Total: **34/34 passed**, `results/m08_tests.log`.
- Audit: **17/18 checks true**; only false is the known remaining gap `full_per_rung_historical_cost_records`.

## Evidence paths

- `results/budget_policy_m08.json` (live Cherry balance/cap `638.69 / 212.81 EUR`; RunPod balance/half-cap `92.0416 / 46.02 USD`; 2 running pods `$1.47/hr`, 2 exited cost unknown; 31d billing `$306.53`)
- `results/rung_cost_ledger.json` (7 rungs, 4 rented server records, 3 unknown-cost records, known numeric cost only `$6.96` current-instance estimate)
- `results/rung_cost_cairns.json`
- `results/rung_cost_hf_fields_m08.json`
- `results/m08_compute_budget_audit.json`
- `results/budget_gate_live_examples.json`
- `results/cherry_provisioner_live_no_plan.json`
- `results/cherry_provisioner_blocked_over_cap.json`
- `results/m08_tests.log`
- baseline evidence: `results/budget_policy.json`, `results/cherry_budget_cairn.json`, `results/pod_cost_ledger.json`, `results/runpod_reaper.log`, `results/holoio3_pipeline.json`
