# K02 — Verify: verifiers bond coin to be VRF-assigned audits live

## Proposed status: **partial**

Justification:

- Live evidence collected today (2026-12-17T21:50Z) shows **partial live progress** since the
  baseline audit: `/holoio/v1/cairns/policy` is now signed and reports
  `stake_tier.enabled=true`, `bond_asset=WIRE`, `bond_mint=CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`,
  `bond_min_raw=1000000000`, `onchain_spl_check=true`, and `staked_keys` equals the two-key
  configured `verifier_pool`; the live assigned verifier is accepted and moves trust.
- However the two core K02 clauses are still **not** met live:
  1. **No verifier is actually coin-bonded.** Both configured verifier keys
     (`161e6572…`, `c11e8146…`) have **0 WIRE** (canonical Token-2022 ATA absent on two
     Solana RPC witnesses) and **0 SOL** on-chain. They are treated as `staked` solely via
     `stake_source=configured_staked_keys+onchain_spl_balance` allowlist configuration.
  2. **No VRF-assigned audit selection.** Live assignment is
     `f_assign=sha256('holoio/f-assign/1|slot|task|result_hash') mod len(eligible_pool)`,
     a deterministic hash of result-submission fields known at submit time, not a VRF over
     a later finalized slot hash after anchoring (SPEC §2.9.3/§2.9.7). No VRF/beacon fields
     are present and OpenAPI has no live VRF/stake/bond/TWAP/slash endpoint.
- Also only two first-party configured verifier keys exist (`docs/CA5_VERIFIERS.json`,
  `stake_status: pending_coin_launch`); no outside/non-operator bonded verifier.
- Therefore `live_requirement_met=false`; proposed status is **partial** (live stake-tier
  interface + verifier pool binding + deterministic assignment exist, but coin bond and
  VRF-assigned audits do not). Not pass.

## Files added / changed (all in cwd)

- `scripts/k02_verify_staked_vrf_live.py` — reproducible live verifier (signed policy/verifiers,
  WIRE mint + verifier ATA/SOL reads on two Solana RPCs, OpenAPI check, one live
  claim→result→assigned-verify→fresh-retract flow, honest `live_requirement_met` calculation).
- `tests/test_k02_verifier_bond_vrf.py` — 13 unit/evidence tests (base58/PDA ATA vector,
  configured verifier seed mapping, f_assign recomputation, VRF classifier, mint/token parsers,
  live evidence assertions).
- `results/k02_verifier_bond_vrf_live.json` — live evidence (18/18 factual checks true,
  `live_requirement_met=false`).
- `results/k02_unit_tests.txt` — unittest output (13 tests OK).
- `docs/K02_VERIFIER_BOND_VRF.md` — findings, what is live, exact remaining blocker, repro.
- Fetched from GitHub main because absent in worker cwd:
  `swarm/__init__.py`, `swarm/holo_cairn.py`, `docs/HOLOIO1_PUBKEY.json`,
  `docs/CA5_VERIFIERS.json`, `docs/CA5_VERIFIER_FLOW.md`.
- `RESULT.md` — this file.

No files outside cwd were modified. Live server config changed between baseline and our probe
(another worker enabled the WIRE interim stake tier at ~21:47Z); we did not deploy or edit it.

## Commands run

```bash
# live endpoint probes
curl -sS https://rpc.holosol.xyz/holoio/v1/cairns/policy
curl -sS https://rpc.holosol.xyz/holoio/v1/cairns/verifiers
curl -sS https://rpc.holosol.xyz/holoio/v1/cairns/state
curl -sS https://rpc.holosol.xyz/holoio/openapi.json

# Solana mainnet on-chain checks (two witnesses: api.mainnet-beta + solana-rpc.publicnode)
#   getAccountInfo(WIRE mint), getTokenAccountsByOwner(verifier, WIRE),
#   getAccountInfo(derived Token-2022 ATA), getBalance(verifier)

# final live verification
/root/holoio/.venv/bin/python scripts/k02_verify_staked_vrf_live.py
# -> 18/18 factual checks true, live_requirement_met=false

# local tests
/root/holoio/.venv/bin/python -m unittest tests.test_k02_verifier_bond_vrf -v
# -> 13 tests OK (also saved to results/k02_unit_tests.txt)
```

Development note: the script was run three times while fixing two issues (first publicnode
403 on indexed `getTokenAccountsByOwner`, then a finalized-slot parsing fallback); each run
posted one live claim/result/verify/retract flow, all ending `retracted_slashed` with trust
restored. The final evidence JSON is from the last run
(generated 2026-12-17T21:50:35Z; final task hash
`608600de1a789f3c…`; slots 482762093/482762094).

## Test / check counts

- Local unit/evidence tests: **13 passed, 0 failed** (`results/k02_unit_tests.txt`).
- Live factual checks: **18/18 true** (`results/k02_verifier_bond_vrf_live.json`).
- Live requirement met: **false** (0/2 verifier keys hold min WIRE bond; assignment is not
  VRF-over-later-slot).

## Exact evidence paths

- `results/k02_verifier_bond_vrf_live.json`
  - `checks.*` 18 true
  - `live_requirement_met: false`
  - `details.k02_requirement_breakdown` (stake interface enabled true; on-chain WIRE bond false;
    VRF assignment false; outside verifier false)
  - `metrics.verifier_wire_balance_raw` both keys `0`; `metrics.verifier_ata_exists_by_key` both
    `false`; `metrics.verifier_sol_lamports` `0` on both RPCs
  - `details.live_flow.posts` shows worker posts `rate_tier=anonymous`, assigned verifier verify
    `rate_tier=staked` despite 0 WIRE, verify moves trust, fresh-challenger retract restores it
  - `details.solana_mint_by_rpc` two-witness WIRE mint agreement (Token-2022, 6 decimals,
    supply `964187555052721`, authorities null)
  - `details.openapi.coin_vrf_stake_bond_twap_slash_paths: []`
- `results/k02_unit_tests.txt`
- `docs/K02_VERIFIER_BOND_VRF.md`

## Remaining gap / exact blocker

1. Live verifier coin bond: both configured verifier keys have 0 WIRE / 0 SOL; live staked
   status is a configured allowlist (`stake_source=configured_staked_keys+onchain_spl_balance`).
   A verifier must hold an on-chain bond meeting the stake floor (WIRE interim or launched
   HOLOIO, sized via 7-day TWAP and `p_audit` per §2.9.8) and assignment must require it.
2. Live VRF-assigned audits: assignment is `f_assign=sha256('holoio/f-assign/1|slot|task|result_hash')`
   computed from submitted result fields, not a VRF over a later finalized slot hash after
   anchoring (§2.9.3/§2.9.7 threshold committee VRF 3/5 or documented fallback).
3. No outside/non-operator verifier key exists; only the two first-party configured keys.
4. No live VRF/stake/bond/TWAP/slash endpoint in OpenAPI; verify/retract are symbolic trust
   events, not on-chain bond slashes.

## Live vs local/sim distinction

- **Live (real network, verified by this worker)**: signed `rpc.holosol.xyz` policy/verifiers/
  state responses; Solana mainnet WIRE mint and verifier ATA/SOL reads through two RPC
  witnesses; one real live cairn flow (claim→result→assigned verify→fresh retract) against
  `https://rpc.holosol.xyz/holoio/v1/cairns` with valid `hr1` receipts.
- **Local only**: helper unit tests, base58/PDA vector (cross-checked against live WIRE vault),
  synthetic VRF-positive classifier test, and offline parsing assertions.
- **Not done by this worker**: no server deployment/change; `live_deployed=false` for this
  worker. The live stake tier config was enabled by another concurrent worker (`gap_k04`).
