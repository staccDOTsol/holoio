# RESULT — gap_cn6 (CN6 disputes)

## Item
- **ID:** CN6 (SPEC section 13, priority med)
- **Title:** Disputes: anyone reruns inside W and posts retract; k other staked verifiers side -> slash bad verifiers, expert drops next manifest; after W final
- **Proposed status:** **partial** (maximally advanced locally; live bonded endpoint still absent)
- **Justification:** I built and verified a complete bonded CN6 dispute engine + real local HTTP service with signed Ed25519 `holo/cairn/1` cairns, stake bonds, `W=150` window, `k=2` other staked verifier quorum, slash, `beta=0.5` bounty/burn, manifest revoke, and late-retract rejection. 33/33 local HTTP conformance checks and 11/11 new unit tests pass, and existing consensus/fitness suites pass (46 tests + 25/25 and 20/20 sims). However I did not deploy anything to `rpc.holosol.xyz` (work limited to cwd; live service is outside cwd). A live probe confirms the public relay has no bonded dispute endpoint, `stake_tier.enabled=false` (HOLOIO coin not launched), an un-staked single retract 500 slots after the result is accepted as slashed with zero verifier quorum, and no `W` finality. Therefore CN6 cannot honestly be marked pass; the exact remaining blocker is live deployment + enabled stake bond + k=2 staked independent verifiers.

## Files changed/added (all in cwd unless noted)
New authored files:
- `swarm/dispute.py` — CN6 dispute engine over signed `holo/cairn/1`, stake bonds, W/k quorum, slash/bounty/burn, manifest revoke/finality.
- `scripts/cn6_dispute_service.py` — local HTTP service (`/holoio/v1/disputes/*`) with real Ed25519 verification and optional state persistence.
- `scripts/conformance_cn6_dispute.py` — local HTTP conformance run writing `results/cn6_dispute_conformance.json`.
- `scripts/conformance_cn6_live.py` — live public endpoint gap probe writing `results/cn6_live_gap_probe.json`.
- `tests/test_cn6_dispute.py` — 11 unit/HTTP tests.
- `docs/CN6_DISPUTES.md` — protocol, commands, evidence, live gap/blocker, integration path.
- `RESULT.md` — this report.

Dependencies fetched from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/` because absent in this worker copy:
- `swarm/*.py` (all swarm modules, incl. `holo_cairn.py`, `consensus.py`, `fitness.py`, `bribe_v09.py`, test deps).
- `docs/HOLOIO1_PUBKEY.json`, `docs/CA5_VERIFIER_FLOW.md`, `docs/CAIRN_POLICY.md`.
- `results/bribe_sim.json`, `results/ca5_verifier_flow_conformance.json`, `results/cn5_nondeterminism_conformance.json`, `results/live_spotcheck_audits.json`, `results/weight_challenge_conformance.json`.

Regenerated evidence:
- `results/cn6_dispute_conformance.json` (33/33 true)
- `results/cn6_live_gap_probe.json` (12/12 probe checks true, live gap confirmed)
- `results/consensus_sim.json` (25/25 assertions)
- `results/fitness_sim.json` (20/20 checks)

## Commands run
```bash
cd /root/holoio-swarm/workers/gap_cn6
/root/holoio/.venv/bin/python -m unittest tests.test_swarm_consensus tests.test_swarm_fitness -v
/root/holoio/.venv/bin/python -m unittest tests.test_bribe_v09 tests.test_bribe_router
/root/holoio/.venv/bin/python -m unittest tests.test_cn6_dispute -v
/root/holoio/.venv/bin/python scripts/conformance_cn6_dispute.py
/root/holoio/.venv/bin/python scripts/conformance_cn6_live.py
/root/holoio/.venv/bin/python scripts/consensus_sim.py
/root/holoio/.venv/bin/python scripts/fitness_sim.py
```
(`scripts/bribe_sim.py` full default run was started but timed out at 240s in this worker; the fetched `results/bribe_sim.json` from public main was used as reference, and no bribe_sim result was faked. The existing bribe unit suites `test_bribe_v09` + `test_bribe_router` pass 68/68.)

## Test/evidence counts
- `tests.test_swarm_consensus` + `tests.test_swarm_fitness`: **46/46 tests OK**.
- `tests.test_bribe_v09` + `tests.test_bribe_router`: **68/68 tests OK**.
- `tests.test_cn6_dispute`: **11/11 tests OK** (engine + local HTTP round trip).
- `scripts/conformance_cn6_dispute.py`: **33/33 checks true**, 48 local HTTP requests, 12 bonds, 3 results, 14 retracts evaluated; `live_network_used=false`, `local_http_used=true`, `live_deployed=false`, `canonical=false`.
- `scripts/conformance_cn6_live.py`: **12/12 probe checks true**; `live_network_used=true`, `live_deployed=false`, `live_bonded_challenge_endpoint=false`.
- `scripts/consensus_sim.py`: **25/25 assertions true**.
- `scripts/fitness_sim.py`: **20/20 checks true**.

## Exact evidence paths
- `results/cn6_dispute_conformance.json` — local HTTP scenarios: anyone posts retract inside W; 1 supporter insufficient; k=2 other staked supporters upheld; bad verifier stakes slashed; 50% bounty to first challenger, 50% burned; expert dropped/revoked from manifest; extra support after uphold rejected; honest result final after W with no slash; late retract after W rejected; tolerance/eval mismatch no conflict; monotonic slots; deterministic manifest.
- `results/cn6_live_gap_probe.json` — public live OpenAPI/policy/verifiers/state plus one signed live test flow (`claim` -> `result` -> single unstaked retract 500 slots after result): all posts HTTP 200 with valid `hr1` receipts, task becomes `retracted_slashed`/`slashed=true` with `verifier_count=0`; no stake/bond/bounty/burn amount fields; `stake_tier.enabled=false`.
- `results/consensus_sim.json` — existing local §13 simulation incl. retract within W + k=2 slash/drop and after-W finality.
- `results/fitness_sim.json` — existing local verifier-slash/Goodhart simulation.
- `docs/CN6_DISPUTES.md` — protocol/commands/limitations.
- `tests/test_cn6_dispute.py`, `scripts/cn6_dispute_service.py`, `scripts/conformance_cn6_dispute.py`, `scripts/conformance_cn6_live.py`.

## Live vs local/sim distinction
- **Local (real HTTP + real Ed25519 crypto, not live public):** `scripts/cn6_dispute_service.py` bound to 127.0.0.1; full dispute lifecycle verified by `results/cn6_dispute_conformance.json` (33/33). `live_deployed=false`.
- **Local simulation (existing repo code):** `results/consensus_sim.json` (25/25) and `results/fitness_sim.json` (20/20) are offline simulations.
- **Live public observation (read + one non-destructive signed test task):** `results/cn6_live_gap_probe.json` probes `https://rpc.holosol.xyz`; it observed the live relay accepts signed claim/result/retract, but proves the live relay lacks a bonded dispute endpoint, has stake tier disabled, and immediately marks a single unstaked late retract as slashed without k-quorum or W finality. It does **not** claim a live bonded slash was performed.

## Remaining gap / blocker
- No live bonded challenge/slash endpoint is deployed. The live route `/holoio/v1/cairns*` is served by `holowire_registry.py` on lt-1 (`127.0.0.1:17423`) and has no `/holoio/v1/disputes/*` integration in Caddy/live service; modifying that is outside this worker cwd.
- HOLOIO stake/coin tier is disabled (`stake_tier.enabled=false`, coin not launched), so there is no live on-chain bonded stake ledger to slash.
- Live canonical still requires k=2 distinct staked verifier keys independent of Stacc/first-party keys; live verifier pool is 2 first-party pending keys with `canonical=false`.
- Local service uses explicit `/advance` slots; production must bind W and retract ordering to finalized Solana slots/anchor memos.
