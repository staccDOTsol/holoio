# RESULT — gap_m18 (SPEC M18)

**Item:** M18 | section 19 | priority high
**Title:** Cherry boxes run HoloIO work on spare capacity; hourly rentals cap; generator check distinct examples published before train; stop step10k if fixed-seed under bar; keys on servers only signer+memo wallet
**Proposed status:** **partial** (meaningful real advancement; cannot honestly close)

## Justification

Implemented and tested the missing enforcement code and refreshed live read-only evidence:

1. **Generator preflight + enforcement (real full enumeration):**
   - Added `holoio/generator_gate.py` + `scripts/m18_generator_check.py`.
   - Enumerated **every** deterministic draw for the planned HoloIO-3 v2 run (20,000 steps x 32):
     645,028 raw offers, 5,028 filtered by `EvalOverlapFilter`, **640,000 accepted**,
     **622,007 unique accepted** (2.8114% duplicate rate), **0 accepted eval overlaps**;
     full report `results/m18_generator_preflight_holoio3_v2.json` (gate ok).
   - `scripts/train_holoio3_redesign.py` now runs/verifies this preflight and writes the artifact
     BEFORE creating the model/optimizer, and refuses to train on gate failure or plan-hash mismatch.
   - Historical baseline remains a gap: old `results/holoio3_v2_generator_check.json` sampled 64k
     and showed 23.4% 13-gram overlap with seed 8008, and the new preflight was computed after the
     existing v2 train already occurred; cannot retroactively claim pre-train publication for it.

2. **Step-10k fixed-seed stop gate (implemented + tested, historical result missing):**
   - Added `decide_step10k_gate` + `scripts/m18_step10k_gate.py` (strictly stops when fixed-seed
     `ok < 394/436`; continues at `ok >= 394`).
   - Trainer now saves a dedicated `results/holoio3_v2_step10000.safetensors` at step 10,000.
   - `scripts/runpod_reaper.py` now, at step >= 10000, copies the step-10k checkpoint off the GPU
     server and runs fixed-seed 8008 eval **locally** (GPU server trains only), then terminates the
     pod if under bar; also kills empty log after 15 minutes; records RunPod cap if balance supplied.
   - Verified gate logic on actual earlier evals: step500 = 112/436 -> `stop`, step2500 = 335/436
     -> `stop`. Actual historical step-10000 eval JSON is absent and its published log is 0 bytes;
     old `runpod_reaper.log` shows training continued past 10,000 to 11,560. Gate not yet exercised
     on a live H5/H6/H7 run.

3. **Budget / rental cap:**
   - Added RunPod half-balance helpers (`runpod_budget_cap`, `enforce_runpod_budget`) in
     `swarm/ladder.py`: unknown balance now refuses (`runpod_balance_unknown_enter_by_hand`); with
     balance B cap = B/2.
   - Added spend ledger persistence (`load_spend_ledger`, `record_spend`); updated
     `scripts/cherry_provision_ladder.py` to use/persist cumulative Cherry GPU spend and refuse
     over-cap provisioning.
   - Live Cherry read-only audit: balance **637.75 EUR** (stale prior 649.84), reserve 425.95,
     cap = **211.80 EUR** (was 223.89); 4 active servers (3 hourly, 1 monthly), 0 GPU-named servers.
     Live dry-runs: over-cap 12h at 1 EUR/h from 210 spent -> **exit 3 blocked_budget**;
     allowed 1h at 0.9 EUR -> exit 0 `dry_run_ready`; no POST/no ledger written.
   - RunPod balance still unknown (no key on chi-1, API exposes no balance); prior evidence is
     31-day spend $137.18, no balance field.

4. **Server key scope (fresh live read-only audit of chi-1 + ssh lt-1):**
   - Both hosts: exactly the allowed receipt signer `holoio1_ed25519.json` (`holo-gw`, pubkey
     matches pin) + memo-pin wallet `hooked.json` (`331nEBz...`, matches both pins), both 0600 root
     in 0700 dir; no `/etc/holio`, no `/root/.config/solana`, **no other wallet keypairs** found.
     Non-wallet secrets present: HMAC receipt keys, HF token, API env names (no values recorded).
   - **Honest strict-rule failure:** memo wallet holds **0.005068043 SOL** dust (5,068,043 lamports
     at slot 482771020 on two public RPC witnesses), so literal "a keypair holding funds stays off
     every server" is not met (`strict_funded_wallet_off_server_rule_ok=false`). Not moved (would
     be a live wallet transaction).

5. **Spare capacity (live snapshot):**
   - `holosol-chi-1` and `holosol-lt-1` both have `holoio-bench-runner.service` and
     `holoio-lm-eval-runner.service` active alongside live services (`holo-gw.service`,
     validator/EVM/registry); 17 HoloIO bench/eval/serving processes observed; chi-1 load 47.9/16
     CPUs (bench-heavy), lt-1 4.89/16. No services modified. No quota/cgroup proof of live-service
     priority and no fullstacc-radio HoloIO-process evidence.

6. **H5/H6/H7:** still incomplete (no final checkpoints/evals/cards); hard external/compute blocker.

Therefore **partial**, not pass.

## Files added / changed (all inside cwd)

Added:
- `holoio/generator_gate.py` — full generator preflight + gate + step-10k decision logic
- `scripts/m18_generator_check.py` — CLI full enumerated preflight, publishes report
- `scripts/m18_step10k_gate.py` — fixed-seed stop/continue gate CLI
- `scripts/m18_key_scope_audit.py` — read-only local/ssh key-scope + pin + Solana balance audit
- `scripts/m18_runtime_budget_audit.py` — live Cherry budget/inventory + spare-capacity snapshot
- `tests/test_m18_compliance.py` — 24 tests
- `docs/M18_COMPLIANCE.md` — evidence write-up, repro commands, blockers
- `results/m18_generator_preflight_holoio3_v2.json`
- `results/m18_step10k_gate_step500_actual.json`, `results/m18_step10k_gate_step2500_actual.json`, `results/m18_step10k_gate_evidence.json`
- `results/m18_key_scope_audit.json`
- `results/m18_runtime_budget_live.json`, `results/m18_spare_capacity_live.json`
- `results/m18_cherry_provisioner_blocked_dryrun.json`, `results/m18_cherry_provisioner_allowed_dryrun.json`
- `results/m18_unit_tests.txt`, `results/m18_existing_tests.txt`, `results/m18_summary.json`
- `RESULT.md`, `docs/M18_COMPLIANCE.md`

Modified:
- `scripts/train_holoio3_redesign.py` — preflight before model creation, shared mix constant, step-10000 checkpoint
- `scripts/runpod_reaper.py` — lazy key read, step-10k local-eval gate/early stop, 15-min empty-log kill, RunPod cap record
- `scripts/cherry_provision_ladder.py` — persisted spend ledger, over-cap refusal, ledger write only on provision

Fetched dependencies/evidence from GitHub main because absent in worker snapshot:
- `swarm/__init__.py`, `swarm/ladder.py`, `swarm/contamination.py`, `configs/holoio3.json`,
  `docs/HOLOIO1_PUBKEY.json`, `docs/HOLOIO_MANIFEST_PIN.json`
- baseline result files copied into `results/`: `budget_policy.json`, `cherry_budget_cairn.json`,
  `holoio3_v2_generator_check.json`, `holoio3_v2_eval_filter_check.json`, `server_key_audit.json`,
  `pod_cost_ledger.json`, `eval_holoio3_v2_step500_seed8008.json`,
  `eval_holoio3_step2500_seed8008.json`, `eval_holoio3_v4_seed9109.json`, `runpod_reaper.log`,
  `runpod_post_eval.log`, `holoio3_pipeline.json`, `holoio3_runpod_log.json`,
  `holoio3_runpod_train.jsonl`, `eval_holoio3_v2_step10000_seed8008.log` (0 bytes)

No files outside cwd were modified (live server audits read-only via local + ssh stdin).

## Commands run (real)

```bash
/root/holoio/.venv/bin/python scripts/m18_generator_check.py --progress \
  --out results/m18_generator_preflight_holoio3_v2.json          # rc=0; 35.8s
/root/holoio/.venv/bin/python scripts/m18_step10k_gate.py \
  --eval-json results/eval_holoio3_v2_step500_seed8008.json \
  --out results/m18_step10k_gate_step500_actual.json             # rc=3 stop, 112/436
/root/holoio/.venv/bin/python scripts/m18_step10k_gate.py \
  --eval-json results/eval_holoio3_step2500_seed8008.json \
  --out results/m18_step10k_gate_step2500_actual.json            # rc=3 stop, 335/436
/root/holoio/.venv/bin/python scripts/m18_key_scope_audit.py     # live read-only chi-1 + ssh lt-1
/root/holoio/.venv/bin/python scripts/m18_runtime_budget_audit.py # live Cherry API + chi-1/lt-1
/root/holoio/.venv/bin/python scripts/cherry_provision_ladder.py --plan dry-run-probe \
  --hours 12 --hourly-eur 1.0 --current-spend-eur 210 \
  --ledger results/m18_cherry_spend_ledger_dryrun.json           # rc=3 blocked_budget
/root/holoio/.venv/bin/python scripts/cherry_provision_ladder.py --plan dry-run-probe \
  --hours 1 --hourly-eur 0.9 --ledger results/m18_cherry_spend_ledger_dryrun.json # rc=0 dry_run_ready
/root/holoio/.venv/bin/python -m unittest tests.test_m18_compliance -v
/root/holoio/.venv/bin/python -m unittest tests.test_holoio3_pipeline tests.test_contamination -v
```

## Test counts

- New M18 tests: **24 passed, 0 failed** (`results/m18_unit_tests.txt`).
- Existing regression tests run: **9 passed, 0 failed** (`results/m18_existing_tests.txt`:
  `test_holoio3_pipeline` 7 + `test_contamination` 2).
- Total unit tests: **33 passed**.

## Exact evidence paths

- `results/m18_generator_preflight_holoio3_v2.json` — full 640,000-example enumeration, counts, gate ok, plan sha
- `results/m18_step10k_gate_evidence.json` — actual step-10k evidence missing (0-byte log) + gate decisions on actual step500/2500 evals
- `results/m18_step10k_gate_step500_actual.json`, `results/m18_step10k_gate_step2500_actual.json`
- `results/m18_key_scope_audit.json` — 2 servers, per-server checks all true, memo wallet dust 0.005068043 SOL, strict funded rule false
- `results/m18_runtime_budget_live.json` — live balance 637.75 EUR, cap 211.80 EUR, 4 servers, 0 GPU-named
- `results/m18_spare_capacity_live.json` — both hosts bench+lm-eval runners active beside live services
- `results/m18_cherry_provisioner_blocked_dryrun.json`, `results/m18_cherry_provisioner_allowed_dryrun.json`
- `results/m18_summary.json`, `results/m18_unit_tests.txt`, `results/m18_existing_tests.txt`
- `docs/M18_COMPLIANCE.md`
- Baseline fetched evidence in `results/`: `holoio3_v2_generator_check.json`, `holoio3_v2_eval_filter_check.json`, `budget_policy.json`, `cherry_budget_cairn.json`, `server_key_audit.json`, `pod_cost_ledger.json`, `runpod_reaper.log`, `eval_holoio3_v2_step10000_seed8008.log` (0 bytes)

## Remaining gap / exact blockers

1. **H5/H6/H7 incomplete** — no final checkpoints/evals/published cards; requires GPU rental runs (external compute).
2. **Historical compliance gaps:** old HoloIO-3 v2 pretraining generator check had 23.4% 13-gram overlap and was not published before train; no historical step-10k eval result exists (0-byte log), and training continued past 10k. New gates fix future runs only.
3. **RunPod cap not operational:** balance unknown (API exposes no balance); provisioning refuses until a human supplies `RUNPOD_BALANCE_USD`.
4. **Memo-pin wallet holds 0.005068043 SOL dust on both servers** — literal "funds off server" rule not met; moving it is a live wallet transaction not performed.
5. **Spare-capacity priority not proven** by cgroups/quotas; chi-1 observed heavily loaded; fullstacc-radio not audited for HoloIO processes.
6. Key audit wallet scan bounded (depth<=5, cache/ledger dirs pruned), not exhaustive.

## Live vs local / sim distinction

- **Live read-only (real external state, verified by this worker):** Cherry API GET balance/teams/servers/plans; ssh read-only key-scope audit on lt-1 + local chi-1; public Solana RPC `getBalance` on two witnesses; systemd/process/load snapshots on chi-1/lt-1; Solana balance. No server files/services/keys modified; no live deployment claimed (`live_deployed=false` for new code).
- **Local computation/self-run:** full deterministic generator enumeration (640k draws); gate decisions on fetched actual eval JSONs; 33 unit tests; Cherry provisioner dry-runs (no POST, no server created). No historical step-10k run/eval was possible (artifact absent).
- **No fabricated results:** actual step-10k evidence is explicitly recorded as missing; tests use injected/mock hooks only for code-path unit tests, never as live evidence.
