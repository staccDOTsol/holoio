# M18 Result — gap_m18

## Item
M18 (section 19): Cherry boxes run HoloIO work on spare capacity; hourly rentals cap; generator check distinct examples published before train; stop step10k if fixed-seed under bar; keys on servers only signer+memo wallet.

## Proposed status: **partial** (substantially advanced; concrete residuals listed below)

Justification: every M18 sub-rule now has reproducible local/live evidence and code/tests, not just snapshots:
1. **Cherry spare capacity** — live audit on `holosol-lt-1` shows 35 HoloIO processes + 13 active HoloIO systemd units coexisting with free memory; live public bench endpoint shows fresh runners on both `lt-1` and `chi-1`. Limitation: `chi-1` local process audit was not reachable over SSH from `lt-1`; `fullstacc-radio` not visible in runner list.
2. **Hourly rental cap** — live Cherry API balance re-read (`638.69 EUR`), cap recomputed with the spec formula to `212.74 EUR` (reserve `425.95`, half-balance `319.35`), matching live bill-implied live-server hourly `~0.5915 EUR/hr`. Provisioner now keeps a persistent spend ledger and refuses blocks that pass cap (dry-run verified); RunPod guard fails closed until manual `RUNPOD_BALANCE_USD` is supplied, then enforces half balance. Residual: RunPod balance still not hand-entered, so live RunPod cap value unknown; no live GPU rental was provisioned/extended.
3. **Generator check before train** — full exact count over all 20,000 planned steps × 32 batch = 640,000 generated examples: **622,007 unique**, 17,993 duplicates, dup_rate `0.028114`, stream sha256 `d9cb49016d1b2dbcc532f3807e909b418db09e2a509cb4519397949f6cbcb7fb`; every accepted example passed the variable-13-gram eval filter. Trainer now invokes and verifies this preflight *before* model construction and writes a preflight record; historical v2 run's check was only a 64k sample (preserved) and its pre-train timing cannot be retroactively proven.
4. **Step-10k stop gate** — new gate consumes a real fixed-seed eval (or runs eval on a checkpoint) and stops unless the score strictly beats the previous rung (`394/436`). Tested against real under-bar eval (`step500`, 112/436 → `stop_under_bar`, marker written) and over-bar eval (`v4 seed9109`, 432/436 → `continue`). Trainer now writes a step-10k gate request and refuses to continue/blocks until a decision arrives (timeout fails closed). Residual: historical `eval_holoio3_v2_step10000_seed8008.log` is 0 bytes and no step-10k checkpoint exists, so the old run was not retroactively gated; H5/H6/H7 rung publication remains M07.
5. **Server keys** — live lt-1 audit confirms receipt signer `f731...c087` (matches docs), memo-pin wallet `331n...Mth` (matches docs; SOL dust `0.005154583`, threshold `<0.01`, no WIRE, no WSOL, no meaningful treasury), `/etc/holoio/keys` contains only expected filenames, no other keypair holds funds. Honest residual: expanded scan found an additional zero-funds Solana node identity keypair `/etc/holosol/identity.json` (0 SOL, 0 token accounts) used by disabled `holo-agave.service` — a literal exception to "only signer+memo wallet" even though it holds no funds. `chi-1` not re-audited live from this host (prior audit retained).

## Files added / changed
New code/tests/evidence:
- `holoio/gates.py` — pure generator-preflight acceptance + step-10k decision logic.
- `scripts/holoio3_generator_check.py` — exact full-planned-step distinct-example counter (parallel reproducible `stream_sha256`).
- `scripts/step10k_gate.py` — fixed-seed step-10k gate with `stop_under_bar` decision/marker/stop-command.
- `scripts/m18_runpod_budget_guard.py` — fail-closed manual RunPod half-balance cap guard + spend ledger.
- `scripts/m18_budget_cap_audit.py` — live Cherry API cap audit + provisioner/guard enforcement checks.
- `scripts/m18_server_key_audit.py` — live read-only server key audit (no secrets recorded).
- `scripts/m18_cherry_spare_capacity_audit.py` — live spare-capacity/process/systemd/bench-runner audit.
- `tests/test_m18_controls.py` — 11 M18 tests.
Modified:
- `scripts/train_holoio3_redesign.py` — pre-train generator check enforcement + step-10k gate request/stop path.
- `scripts/cherry_provision_ladder.py` — persistent spend ledger running total; refuses next block over cap; records estimated cost after execute.
- `results/budget_policy.json` — updated to live Cherry balance/cap + RunPod fail-closed enforcement note.
- `results/holoio3_v2_generator_check.json` — replaced 64k sample with full 640k exact count (`schema .../2`).
Added evidence/results:
- `results/m18_budget_cap_audit.json`
- `results/m18_server_key_audit_live.json`
- `results/m18_spare_capacity_audit.json`
- `results/m18_step10k_gate_underbar_check.json`, `results/m18_step10k_gate_overbar_check.json`, `results/m18_step10k_stop_marker.json`
- `results/holoio3_v2_generator_check_baseline_64000_sample.json` (preserved old sample)
Baseline files fetched from `raw.githubusercontent.com/staccDOTsol/holoio/main` because absent in worker snapshot: `swarm/ladder.py`, `configs/holoio3.json`, `docs/HOLOIO1_PUBKEY.json`, `docs/HOLOIO_MANIFEST_PIN.json`, `results/{budget_policy,cherry_budget_cairn,holoio3_v2_generator_check,server_key_audit,pod_cost_ledger,holoio3_pipeline,*.json}`.

## Commands run (key)
- `/root/holoio/.venv/bin/python scripts/m18_budget_cap_audit.py --write-policy` → rc 0, all 10 checks true; cap `212.74 EUR`, balance `638.69 EUR`.
- `/root/holoio/.venv/bin/python scripts/m18_server_key_audit.py` → rc 0; signer/wallet match; `no_funded_keypair_on_host=true`, `strict_wallet_policy_ok=false` (zero-funds `/etc/holosol/identity.json`); memo SOL `0.005154583`, no WIRE.
- `/root/holoio/.venv/bin/python scripts/m18_cherry_spare_capacity_audit.py --ssh-target root@185.8.107.229` → rc 0; 35 HoloIO procs, 13 workers, bench boxes `lt-1,chi-1` fresh; SSH to chi-1 denied (recorded).
- `python scripts/holoio3_generator_check.py --steps 20000 --batch 32 --seed 9201 --workers 8` → 640,000 examples, 622,007 unique, dup_rate 0.028114, 41.7s.
- `python scripts/step10k_gate.py --eval-json results/eval_holoio3_v2_step500_seed8008.json --execute-stop --stop-marker-file ...` → `stop_under_bar`; v4 eval → `continue`.
- `python -m unittest -v tests.test_m18_controls tests.test_holoio3_pipeline` → **18/18 OK** (11 new M18 + 7 existing pipeline).

## Test counts
- `tests.test_m18_controls`: 11 tests, 11 pass.
- `tests.test_holoio3_pipeline`: 7 tests, 7 pass.
- Total: **18 passed, 0 failed**.

## Live vs local/sim
- **Live read-only**: Cherry API GET `/teams/159427` + `/projects/221533/servers`; public bench/lanes endpoints; lt-1 local `/proc`, process/systemd/filesystem key audit; public Solana mainnet-beta RPC balance/token queries.
- **Local code/tests**: generator exact count, gate decisions on stored real eval files, provisioner/guard dry-runs/ledgers, unit tests.
- **Not done / not claimed**: no live training run, no GPU provisioned, no live deployment of changed scripts, `live_deployed=false`; no chi-1 local re-audit; no key removal from `/etc/holosol`; no RunPod balance invention.

## Remaining gap
1. Literal key policy: `/etc/holosol/identity.json` zero-funds validator node identity exists on lt-1 (not a funded wallet, but outside signer+memo paths); removing/rehoming it requires an operational change to disabled `holo-agave.service`, not done in cwd.
2. `chi-1` not live re-audited for keys/spare capacity from lt-1 (SSH unavailable); prior 18:28Z audit stands.
3. RunPod half-balance cap has enforcement code + fail-closed test, but actual balance must be entered manually (`RUNPOD_BALANCE_USD`) before any live RunPod rental.
4. Historical H5/H6/H7 rung completion/publishing (M07) remains open; M18's new preflight/gate apply to future runs.
