# R27 — Live bonded VRF committee / open challenge / fraud-slash endpoint and stake/TWAP-backed 2.9 economics

## Item and proposed status

- **Item:** R27 (SPEC_HOLOIO §2.9; priority high; baseline status `miss`)
- **Proposed status:** **partial** (honest caveat: if the criterion is strictly “all of this is live on rpc.holosol.xyz + Solana + 7-day TWAP”, the live item is **still not hit / remains miss**; `live_deployed=false`).
- **Justification:**
  - **Live read-only probes (reproducible, 2026-12-17T22:44:57Z):**
    - `GET https://rpc.holosol.xyz/holoio/v1/challenge` → **404** (also `/challenge/status`, `/stake`, `/bond`, `/twap` → 404).
    - `POST https://rpc.holosol.xyz/holoio/v1/onnx/challenge` → **200** `holoio/weight-challenge/1` (this is the weights challenge only, not an open retract/slash endpoint).
    - `GET /holoio/v1/cairns/policy` → **200**, `stake_tier.enabled=true`, `bond_asset=WIRE`, `bond_mint=CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`, `bond_min_raw=1000000000` (1,000 WIRE), `onchain_spl_check=true`, `staked_key_count=2`, `stake_source=configured_staked_keys+onchain_spl_balance` (this is a live change from stale w46 evidence that said enabled=false, but it is only configured keys + read-only SPL balance check, **not** an escrowed stake program).
    - `GET /holoio/v1/payments/index` → **200**, `bonded_supply.status=not_applicable_no_staking`, `staking_live=false`, `staking_program=null`, `bonded_wire=0.0`.
    - On-chain WIRE (Token-2022) supply `964,187,555.052721` WIRE, mint/freeze authority null; PumpSwap WIRE/SOL pool `B6Jajj4syqdCFUNLfWL5YGknzWxBn8AqA1wHRnwXHiz8`; live sampled swap fills parsed; pool history at probe is only **17.399 hours** (<7 days), so 7-day TWAP correctly reports `ready=false`, `twap_usd=null`, `fallback_to_spot=false` (never spot). No WIRE/USDC pool feed exists; live token is **WIRE**, not HOLOIO-named spec token.
    - Live SPL threshold path verified via `getTokenAccountBalance` on the live WIRE pool base vault: `703,661,456.254728 WIRE >= 1,000 WIRE` (read-only balance check, not escrow/lockup/slash).
    - Live finalized Solana slot/blockhash fetched and used as the slot-hash input for the local beacon conformance run (`slot 482777059`, blockhash hex `194bfec4f5b09ff55d612c4b1ddf660b4c10c7ecfdd35b3759126745d3caa585`).
  - **Local/deployable implementation, verified over real loopback HTTP (NOT live deployed):**
    - New `holoio/r27-challenge-service/1` HTTP service with `/holoio/v1/challenge`, `/challenge/stats`, `/challenge/<id>`, `/stake/policy`, `/stake/register`, `/stake/withdraw`, `/audit/beacon`, `/fees`, `/twap`.
    - Open challenge verifies Ed25519 receipt + challenger signatures, Merkle inclusion against receipt trace root, recomputes expected leaf from a deterministic local reference kernel, upholds mismatch → slashes node bond with exact 50% challenger bounty / 50% burn integer WIRE accounting; frivolous challenge burns challenger bond only; duplicate is idempotent no double-slash; invalid proof/signature and post-W expired challenges rejected.
    - Threshold committee VRF (t=3/n=5, any t subset produces identical output), finalized slot hash + VRF beacon seed, 2D fallback doubles `p_audit`, deterministic audit selection, verifier conflict graph (owner/co-sign/funding source) and stake-weighted assignment excluding node keys/owner conflicts.
    - WIRE/TWAP-backed §2.9.8 stake sizing + §18.4 `p_max` listing gate; during TWAP warm-up `p=null`, listing refused, challenge path open; withdrawal lockup `W+2D+anchor window = 364 slots`.
  - `live_deployed` is explicitly **false** in service metadata and evidence. No live Solana stake/slash program was deployed, no real WIRE was moved/slashed, and the endpoint is not exposed on `rpc.holosol.xyz`.

## Files added / changed

New R27 files:
- `swarm/r27_live.py` — read-only live Solana/RPC + public endpoint probes, PumpSwap WIRE/SOL swap observation parser, on-chain 7-day TWAP warm-up status (no spot fallback), base58/hex blockhash normalization.
- `swarm/r27_challenge_service.py` — deployable stdlib HTTP service: WIRE raw-integer bond/slash/bounty/burn ledger, TWAP-backed stake sizing, VRF/beacon/audit assignment, conflict graph, withdrawal lockup, open challenge endpoint.
- `scripts/r27_probe_and_conformance.py` — live read-only probe + loopback HTTP conformance harness (writes evidence JSON).
- `scripts/r27_challenge_server.py` — local server CLI (`127.0.0.1:17428` default; `--live-chain` to read live swaps/slot hashes).
- `tests/test_r27_live_bond_challenge.py` — 26 unit + loopback HTTP tests.
- `docs/R27_LIVE_BOND_CHALLENGE.md` — live-status table, endpoint notes, exact remaining blockers.
- `results/r27_live_bond_challenge.json` — evidence (55/55 checks true: 36/36 local HTTP checks + 19/19 live probe observations; `live_deployed=false`).
- `inputs/r27/live_probe.json` — raw live read-only probe evidence.
- `RESULT.md` — this file.

Fetched existing upstream files that were absent in this worker snapshot (from `raw.githubusercontent.com/staccDOTsol/holoio/main/...`):
- `swarm/coin_spec.py`, `swarm/bribe_v09.py`, `swarm/bribe_router.py`, `swarm/global_hop_trace.py`, `swarm/spotcheck.py`, `swarm/router_wan.py`
- `scripts/conformance_r26_route_trace.py`
- `inputs/wave2/w43/outside_verifier.json`, `inputs/wave2/w46/coin_audit_reconciliation.json`, `inputs/wave2/w47/verifier_audit_pipeline.json`
- `docs/TOKEN_BRAND.md`, `docs/ROUTE_TRACE.md`, `docs/LIVE_GRAPH.md`
- Generated `results/bribe_sim.json` by running existing `scripts/bribe_sim.py` so existing `test_bribe_router` JSON test passes.

## Commands run

```bash
cd /root/holoio-swarm/workers/gap_r27

# New R27 unit + HTTP tests
PYTHONPATH=. /root/holoio/.venv/bin/python -m unittest tests.test_r27_live_bond_challenge -v
# -> Ran 26 tests ... OK (0.7s)

# Live read-only probe + loopback HTTP conformance (final run)
PYTHONPATH=. /root/holoio/.venv/bin/python scripts/r27_probe_and_conformance.py --max-pages 20 --sample-transactions 32
# -> local_checks_true 36/36; live_probe_observations_true 19/19; all_checks_true true; live_deployed false

# Existing related test suites (no regression; generated results/bribe_sim.json first)
PYTHONPATH=. /root/holoio/.venv/bin/python scripts/bribe_sim.py
PYTHONPATH=. /root/holoio/.venv/bin/python -m unittest tests.test_bribe_router tests.test_bribe_v09 tests.test_coin_spec -q
# -> Ran 116 tests ... OK (skipped=1)

# Syntax compile of all new R27 files
PYTHONPATH=. /root/holoio/.venv/bin/python -m py_compile swarm/r27_live.py swarm/r27_challenge_service.py scripts/r27_probe_and_conformance.py scripts/r27_challenge_server.py tests/test_r27_live_bond_challenge.py
# -> compile-ok
```

Additional read-only live probes run manually:
- `curl` GET/POST on `https://rpc.holosol.xyz/holoio/v1/challenge`, `/challenge/status`, `/stake`, `/bond`, `/twap`, `/cairns/policy`, `/payments/index`, `/onnx/challenge`.
- Solana RPC `getTokenSupply`, `getAccountInfo` (mint/pool), `getTokenAccountBalance`, `getSignaturesForAddress`, `getTransaction` (jsonParsed v0/v1), `getSlot`/`getBlock` finalized.

## Test counts

- R27 new tests: **26/26 passed** (`tests/test_r27_live_bond_challenge.py`).
- R27 evidence checks: **55/55 true** — **36/36** local loopback HTTP conformance checks + **19/19** live read-only observation checks.
- Existing related suites: **116 tests passed** (1 skipped) after generating `results/bribe_sim.json`.
- Live endpoint/deployment: **not live** — no live challenge/slash endpoint, no on-chain stake/bond/lockup/slash program, no 7-day TWAP.

## Exact evidence paths

- `results/r27_live_bond_challenge.json` (sha256 `565dbe0d9fcc9d4a96349c0f4e13b5e8bcda45a7c680c4c961db01fd8ca4dafd`)
- `inputs/r27/live_probe.json` (sha256 `f240de036d6987fc6228ed06f7769f2ac761eac728b871dd0bd900d5fd87ac10`)
- `docs/R27_LIVE_BOND_CHALLENGE.md`
- `tests/test_r27_live_bond_challenge.py`
- `swarm/r27_live.py`, `swarm/r27_challenge_service.py`
- `scripts/r27_probe_and_conformance.py`, `scripts/r27_challenge_server.py`

## Live vs local/sim distinction

- **Live read-only verified:** public endpoint statuses (challenge/stake/bond/twap 404; weight challenge POST 200; policy 200 with stake tier enabled + WIRE mint/SPL check; payments index 200 with `staking_live=false`); on-chain WIRE Token-2022 supply/mint; PumpSwap WIRE/SOL pool and 12 parsed swap observations; 17.399h history < 7d → TWAP warm-up; live finalized slot blockhash; live SPL token balance threshold check.
- **Local only (`live_deployed=false`, `mode=local_harness`, `canonical=false`):** HTTP challenge/stake/beacon/withdraw service on 127.0.0.1 loopback; bond ledger entries (`onchain_lock=false`, `simulated_bond=true` unless a live read-only SPL balance check was supplied); node slashing/bounty/burn ledger accounting; deterministic local reference trace kernel `holoio-local-reference-kernel-r27-v1`; deterministic local Ed25519 keys (no outside verifier); beacon committee shares are local deterministic CommitteeVRF shares; synthetic TWAP-ready economics example (explicitly marked synthetic, not live).
- **Not done / not claimed:** no Solana transaction signed/sent, no WIRE escrowed or burned on-chain, no live `/holoio/v1/challenge` on rpc.holosol.xyz, no live VRF-assigned staked outside verifier committee, no live 7-day TWAP, no WIRE/USDC pool feed, no HOLOIO-named token.

## Remaining gap / blockers

1. **Deploy endpoint publicly on lt-1 / rpc.holosol.xyz** behind Caddy (and only then flip `live_deployed` after a stranger-verified live challenge/slash run); currently 404 live.
2. **Deploy on-chain stake/bond program** (escrow, lockup cooldown, slash/burn/bounty transfers) for WIRE or HOLOIO; live policy is configured keys + read-only SPL balance check, `/payments/index` still says `staking_live=false`.
3. **Wait for / index 7 days of on-chain pool trades** and wire a full production swap index (current live history is ~17.4h; bounded sample is not a production TWAP indexer); no WIRE/USDC pool exists so USD TWAP remains undefined until the §18.4 feed exists.
4. **Token naming mismatch:** live rail is HoloWire **WIRE** (`CafNJD...`), not the HOLOIO-named token in SPEC §18; operator must reconcile branding/spec or launch HOLOIO.
5. **Real pinned reference replay kernel:** replace `holoio-local-reference-kernel-r27-v1` with the actual pinned HoloIO reference replay before real challenges.
6. **Outside staked verifier committee:** all local keys are deterministic first-party keys; no outside human/third-party staked committee exists (separate B07 blocker).
