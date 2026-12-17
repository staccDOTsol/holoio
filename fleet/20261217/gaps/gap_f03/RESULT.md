# RESULT — gap_f03 / F03

## Item
**F03** (SPEC §14) — Failure fixes: exploration budget rho UCB; parasite fork margin delta; Goodhart rotating eval/slash; collusion k distinct seeded; Sybil HOLOIO stake; monoculture diversity; commons no regression.

## Proposed status
**partial** — maximally advanced with live-anchored evidence and real live audits; not pass because the production system still lacks live k-distinct verifier assignment, live enforced eval-set rotation, live HOLOIO stake (coin unminted), on-chain stake slash, and live manifest diversity/general-regression gates.

Justification:
- Live public signed endpoints inspected and verified:
  - `https://rpc.holosol.xyz/holoio/v1/cairns/policy` (hr1 Ed25519 `holo-gw` receipt verified): `sybil_resistance=holoio-stake-only`, `stake_tier.enabled=true`, `bond_asset=WIRE`, `bond_mint=CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`, `bond_min_raw=1000000000`, `onchain_spl_check=true`, `token=HOLOIO`, reason `HOLOIO coin not launched; ... live WIRE SPL balance bond check`.
  - `https://rpc.holosol.xyz/holoio/v1/cairns/state` (signed): live graph observed with **9 retract_slash trust events** (`status=retracted_slashed` tasks), `canonical=false` on all tasks, verifier pool 2 configured operator keys, assignment rule picks **one** verifier per result (k=1).
  - `https://rpc.holosol.xyz/holoio/v1/diversity` (signed): live per-pool diversity monitor with held-out snapshot sha256 `26f9ed2e...`, stop-training gate reported per pool. Not yet a manifest condition.
  - `https://rpc.holosol.xyz/holoio/v1/manifest` (signed): availability-driven, `canonical=false`; no diversity or general-regression gate present.
- Real Solana chain reads via **two independent RPC witnesses** (`api.mainnet-beta.solana.com` + `solana-rpc.publicnode.com`): exact agreement on finalized `getBlock` blockhash/blockTime/parentSlot/blockHeight for two real slots 600 apart; exact agreement on WIRE SPL Mint layout (Token-2022, 6 decimals, supply raw `964187555052721`); exact agreement on token-account balances and threshold gating.
- New live-anchored bridge (`swarm/live_fitness.py`) feeds real finalized blockhashes into `Market.set_slot_hash` and eval rotation commitments, uses live WIRE SPL balances for stake eligibility, and exercises k=2 distinct seeded assignment, collusion-ring exclusion, stale eval rejection, verify quorum and local-ledger retract slash. All 16/16 evidence checks true (`live_deployed=false`, `onchain_slash_executed=false`, `canonical=false`).
- Existing local simulation (`scripts/fitness_sim.py`) remains 20/20 checks true for rho=10% UCB, delta=1 parasite fork, Goodhart rotation, collusion seeded, Sybil, monoculture and general-regression mechanics.

## Live vs local/sim distinction
- **Live (verified over network):** signed public cairn policy/state/verifiers/diversity/manifest/anchor; live retract_slash on off-chain trust ledger; live stake_tier policy with WIRE bond asset; live diversity monitor with held-out snapshot; two-witness finalized Solana slot blockhashes; two-witness WIRE mint supply and real WIRE token account balances.
- **Local/live-anchored (not deployed):** `Market` ledger with live chain-anchored slot hashes/eval commitments and live on-chain balances as stake fixtures; k=2 verifier quorum; local-ledger slash; local canonical manifest. No production service was modified; `live_deployed=false`.
- **Local simulation:** `scripts/fitness_sim.py` mechanics (20/20); unit tests (54 tests total relevant).

## Files added / changed (in cwd only)
- Added `swarm/live_fitness.py` — two-witness slot beacon, live SPL stake oracle (Mint/Token-2022 decode), live-anchored eval rotation builder, hr1 receipt verification.
- Added `scripts/f03_live_fitness_evidence.py` — live evidence producer -> `results/f03_live_fitness_evidence.json`.
- Added `tests/test_f03_live_fitness.py` — 13 unit tests (injected RPC fixtures, no network).
- Added `docs/F03_LIVE_FITNESS.md` — live/local distinction and remaining gap.
- Added `results/f03_live_fitness_evidence.json` — 16/16 checks true.
- Regenerated `results/fitness_sim.json` (20/20) and `results/collapse_sim.json` (29/29; needed by existing diversity test).
- Added `docs/HOLOIO1_PUBKEY.json`, `results/diversity_external_snapshot.json`, `results/ac2_diversity_conformance.json`, `results/ca3_cairn_policy_conformance.json`, `results/ca5_verifier_flow_conformance.json`, `inputs/wave2/w47/verifier_audit_pipeline.json`, `inputs/wave2/w46/burn_crank_log.json`, and fetched the absent `swarm/` package from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/...` so tests/scripts could run.

## Commands run
```bash
cd /root/holoio-swarm/workers/gap_f03
/root/holoio/.venv/bin/python scripts/collapse_sim.py
/root/holoio/.venv/bin/python scripts/fitness_sim.py
/root/holoio/.venv/bin/python -m unittest tests.test_swarm_fitness -v
/root/holoio/.venv/bin/python -m unittest tests.test_swarm_diversity -v
/root/holoio/.venv/bin/python -m unittest tests.test_f03_live_fitness -v
/root/holoio/.venv/bin/python scripts/f03_live_fitness_evidence.py
# live probes (read-only):
curl -s https://rpc.holosol.xyz/holoio/v1/cairns/policy
curl -s https://rpc.holosol.xyz/holoio/v1/cairns/state
curl -s https://rpc.holosol.xyz/holoio/v1/diversity
curl -s https://rpc.holosol.xyz/holoio/v1/cairns/verifiers
# two-witness Solana RPC getSlot/getBlock/getAccountInfo against api.mainnet-beta.solana.com + solana-rpc.publicnode.com
```

## Test / check counts
- `tests.test_swarm_fitness`: 21 passed
- `tests.test_swarm_diversity`: 20 passed
- `tests.test_f03_live_fitness`: 13 passed
- Combined relevant unittest: **54 passed, 0 failed**
- `scripts/fitness_sim.py`: **20/20 checks true**
- `scripts/collapse_sim.py`: **29/29 checks true**
- `scripts/f03_live_fitness_evidence.py`: **16/16 checks true** (live slot 482765661 / 482765061 in final run; 3 eligible live WIRE-staked accounts; k=2 assigned; stale eval rejected; local-ledger slash recorded; `live_deployed=false`)

## Exact evidence paths
- `results/f03_live_fitness_evidence.json` (primary F03 live-anchored evidence; checks, live slots, WIRE mint/token accounts, assignment, stale-eval rejections, local slash, gaps/limitations)
- `results/fitness_sim.json` (local §14 mechanics 20/20)
- `results/collapse_sim.json` (diversity collapse monitoring 29/29)
- `docs/F03_LIVE_FITNESS.md`
- `swarm/live_fitness.py`, `scripts/f03_live_fitness_evidence.py`, `tests/test_f03_live_fitness.py`
- `docs/HOLOIO1_PUBKEY.json` (hr1 verification key), `results/diversity_external_snapshot.json` (held-out snapshot sha256 match)

## Remaining gap (exact blockers)
1. **Sybil HOLOIO stake:** HOLOIO mint does not exist (`not_minted`); live policy uses WIRE as `bond_asset` with token label HOLOIO. No live HOLOIO stake can operate until the coin is minted/launched.
2. **Collusion k distinct live:** public verifier pool is 2 configured operator keys; live assignment picks one verifier per result (`k=1`, `canonical=false` all tasks). No independent staked verifier is enrolled live. Need production `holowire_registry.py` deployment of k-distinct seeded assignment and independently staked keys (not deployed here: `live_deployed=false`).
3. **Goodhart rotating eval/slash live:** live `eval_set_hash` is poster-supplied and not slot-rotated/enforced; live retract_slash only adjusts off-chain trust counters (9 live events), no on-chain Solana stake-slash transaction. Rotation and stake slash currently live-anchored/local-ledger only.
4. **Monoculture / commons live manifest condition:** live diversity monitor operates and reports `should_train` per pool, but `/holoio/v1/manifest` is availability-only with no diversity manifest condition and no general-set regression gate; canonical is false for all entries.
5. **Outside verification:** `outside_human_verifier=false`, `canonical=false`; eligible stake fixtures are real third-party on-chain WIRE accounts read read-only, not consenting verifier keys; nobody independent has attested this evidence.
