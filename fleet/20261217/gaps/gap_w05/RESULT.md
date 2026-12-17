# RESULT.md — gap_w05 (W05)

## Item
- **ID:** W05
- **Section:** 23
- **Title:** Wave2 coin audit reconciliation: verify live WIRE mint/buy-and-burn on-chain, distinguish live distribution rail from SPEC §18 HOLOIO naming, record live vs simulated/missing staking/challenge/TWAP
- **Proposed status:** **partial**
- **Why partial (not pass):** The reconciliation artifact is now complete, reproducible, and freshly verified live (11/11 checks; 31 unit tests), and it advanced K04 from miss to partial and refreshed the outside-payer metric. However the underlying SPEC §18 live security pieces remain genuinely missing/unverified: no on-chain staking/bond program, no coin challenge endpoint, no fraud slash, no 7-day TWAP / §2.9.8 stake sizing, no verified-work payouts, and WIRE is not verified to be the same asset as the SPEC §18 HOLOIO naming. Those require actual on-chain/deployment work or operator decisions, not a local audit artifact. I did not deploy or fake any of them.
- **Why not miss:** Fresh public live evidence now covers WIRE mint, 2 live buy/burn transactions, live payments/policy/x402/openapi/dex, and explicitly records each live vs simulated/missing state with docs reconciled.

## Fresh live verification (2026-12-17T23:23:30Z)
- **Solana Token-2022 mint** `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump`: name `HoloWire`, symbol `WIRE`, decimals 6, supply **964,187,555.052721 WIRE** (raw `964187555052721`), mint/freeze/metadata update authorities null; initial 1B cap respected.
- **Live buy/burn log** `results/burn_crank_log.json`: 2/2 live entries (`buy_and_burn_live`, `crank_live`) verified finalized on Solana with Token-2022 `burn` instructions and exact vault balance deltas; **313,994.363690 WIRE burned** total (`117562312053` + `196432051637` raw). 2 dry-run/simulated entries remain simulated.
- **Live payments index** `https://rpc.holosol.xyz/holoio/v1/payments/index`: token status live, burn crank live, ledger 1,013 obligations, split 20/15/50/15, creator fee split 90/10 to vault `iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD`.
- **New live metrics observed:**
  - `bonded_supply.status=not_applicable_no_staking`, `staking_live=false`, `bonded_wire=0`, reason "staking absent; bonded supply is zero / not applicable".
  - `verified_calls_per_window.status=measured_no_verified_call_records`, `verified_calls_total=0`.
  - `outside_payers`: measured count **1**, `$6.00`, but explicitly self-reported operator-ledger attribution (`caveat`: not independently verified proof of a stranger; not established as x402 traffic). This supersedes the old "0 outside x402 buyers reported" note while staying honest about its limits.
  - `price`: `spot_usd=2.004e-06`, `twap_7d_usd=null`, `twap_status=unavailable_pair_age_lt_7d`, pair age ~66,425s (<7 days). No TWAP fabricated and spot not substituted.
- **Live cairns policy** `https://rpc.holosol.xyz/holoio/v1/cairns/policy`: changed since w46 — `stake_tier.enabled=true`, `staked_swarm_limits_live=true`, `bond_asset=WIRE`, `bond_min_raw=1000000000`, `onchain_spl_check=true`, 2 configured staked keys. Honest counter-evidence recorded: the two configured keys decode to Solana pubkeys `2VLrR2Wnvj1EmyARohq9UHb9qmYqcDBsVRge2bWorUjr` and `DzrfY8bQdNfNv3u6dSNvU8NUaQkPff2pbh7cdEgbJPYi`, both observed with **0 SOL / 0 WIRE**; `payments/index` still reports staking absent and bonded supply 0; no on-chain lock/bond program exists. Therefore `onchain_staking_program_verified=false` remains true, while K04 advances miss → partial.
- **OpenAPI** `https://rpc.holosol.xyz/holoio/openapi.json`: 121 paths; staking/bond paths `[]`, TWAP paths `[]`, coin challenge paths `[]`; only ONNX weight-challenge `/holoio/v1/onnx/challenge{,/verify}` exists. Probes `/holoio/v1/{stake,staking,bond,challenge,twap,verified-calls}` all HTTP 404.
- **x402 v2 discovery** `https://rpc.holosol.xyz/.well-known/x402.json`: 14 accepts, USDC/SOL/USDt0/NOFLOWERS; WIRE absent from `accepts[]`.
- **Naming:** SPEC §18 names `HOLOIO ($HOLOIO)`; live distribution/buy-and-burn rail is `HoloWire (WIRE)`. `same_asset_as_spec_holoio_verified=false`.

## Live flags (from evidence)
- true: `wire_token_mint_verified`, `wire_buy_and_burn_crank_verified`, `payment_ledger_token_and_crank_live`, `x402_v2_usdc_discovery_live`, `stake_tier_configured`, `stake_tier_enabled`, `staked_swarm_limits_live`, `onchain_spl_stake_tier_check_advertised`, `weight_challenge_endpoint_present`, `outside_payers_measured`
- false: `onchain_staking_program_verified`, `configured_staked_keys_with_onchain_wire_bond_min`, `coin_challenge_endpoint_verified`, `slash_fraud_verified`, `twap_7d_verified`, `verified_work_payouts_live`, `x402_wire_rail_live`, `holoio_specific_checkout_live`, `holoio_specific_x402_settlement_live`, `outside_payers_independently_verified`, `dex_pair_age_lt_7d=true` with TWAP unavailable.

## Files changed/added (in `/root/holoio-swarm/workers/gap_w05`)
- Added `swarm/__init__.py`
- Added `swarm/coin_audit.py` — pure verification/reconciliation module (mint, burn/buy tx, burn log, policy, staked-key balances, payments metrics, x402, OpenAPI, DEX, naming, docs staleness, audit items, markdown renderer).
- Added `scripts/update_coin_audit_evidence.py` — live public fetcher (Solana RPC + `rpc.holosol.xyz` + DexScreener), writes evidence JSON + markdown, `--strict` mode.
- Added `tests/test_coin_audit.py` — 31 offline unit tests with live-shaped fixtures (positive and negative cases).
- Added/updated `results/burn_crank_log.json`, `inputs/wave2/w46/burn_crank_log.json` (live log from repo main; not fabricated).
- Regenerated `inputs/wave2/w46/coin_audit_reconciliation.json` (68,915 bytes; sha256 `eebad404871c0c8d766f038b6f2643ad42f59817333eb3b0d11fb1e5dfcf24ba`).
- Added `docs/COIN_AUDIT_RECONCILIATION.md` (generated summary).
- Updated `docs/TOKEN_BRAND.md` (live distribution rail vs design intent; bonding/challenge/slash/TWAP explicitly not verified live; WIRE vs SPEC HOLOIO naming note).
- Added from repo main + updated `docs/PAYMENT_INDEX.json` and `docs/PAYMENT_ECONOMICS_v0.51.md` (removed stale "not launched / buy-and-burn not live" claims; added live reconciliation and missing security pieces).
- Updated `scripts/spec_v050_audit.py` to load `inputs/wave2/w46/coin_audit_reconciliation.json` for baseline R19 and K01-K12; regenerated `results/spec_v050_audit.json` + `docs/SPEC_v050_STATUS.md` (258 items: 210 pass / 28 partial / 20 miss; K04 partial, K06/K07/K09/K10/K11/K12 partial, K01/K02/K03/K05/K08/R19 miss).
- Updated `spec_reindex.py` and `spec_reindex.json` W05/R27 evidence/gap text and `wave2_evidence.w46` summary/sha/live_flags.

## Commands run
```bash
/root/holoio/.venv/bin/python scripts/update_coin_audit_evidence.py --strict
/root/holoio/.venv/bin/python -m unittest discover -s tests -p 'test_coin_audit.py' -v
/root/holoio/.venv/bin/python scripts/spec_v050_audit.py
python3 -m py_compile scripts/spec_v050_audit.py swarm/coin_audit.py scripts/update_coin_audit_evidence.py tests/test_coin_audit.py
```
Also probed live public endpoints with curl/Python: Solana RPC (`solana-rpc.publicnode.com`, `api.mainnet-beta.solana.com`), `rpc.holosol.xyz/holoio/v1/{payments/index,payments/health,cairns/policy,cairns/verifiers}`, `rpc.holosol.xyz/holoio/openapi.json`, `rpc.holosol.xyz/.well-known/x402.json`, `api.dexscreener.com/latest/dex/tokens/CafNJD...`, plus 404 probes for stake/staking/bond/challenge/twap/verified-calls.

## Test counts
- `tests/test_coin_audit.py`: **31/31 tests OK** (0 failures, 0 skipped; offline fixtures only; no network in unit tests).
- Live reconciliation script checks: **11/11 checks true**, `all_checks_true=true`.
- Baseline audit run: 258 items, **210 pass / 28 partial / 20 miss** (strict hit 81.4%).

## Exact evidence paths
- `inputs/wave2/w46/coin_audit_reconciliation.json` (fresh live evidence, sha256 `eebad404871c0c8d766f038b6f2643ad42f59817333eb3b0d11fb1e5dfcf24ba`)
- `inputs/wave2/w46/burn_crank_log.json` (sha256 `6e42f9ce686cb6844ae247b27a3ecb7ef81e6912d7d183588527db0e44aa4e5e`)
- `results/burn_crank_log.json`
- `docs/COIN_AUDIT_RECONCILIATION.md`
- `docs/TOKEN_BRAND.md`, `docs/PAYMENT_INDEX.json`, `docs/PAYMENT_ECONOMICS_v0.51.md`
- `results/spec_v050_audit.json`, `docs/SPEC_v050_STATUS.md`
- `spec_reindex.py`, `spec_reindex.json`

## Live vs local/simulated distinction
- **Live (verified now via public endpoints/on-chain):** WIRE Token-2022 mint/authorities/supply; 2/2 live buy/burn transaction pairs and 313,994.363690 WIRE burned; live payments index token/crank/ledger; USDC x402 v2 discovery; cairns policy `stake_tier.enabled=true` with 2 configured keys + optional SPL balance check (configured keys hold 0 WIRE); payments metrics for bonded supply (0), verified calls (0), outside payers (1 self-reported attribution), price/TWAP status.
- **Local/simulated only:** offline `swarm/coin_spec.py` / `swarm/x402_holoio.py` design math and simulations; 2 dry-run entries in `burn_crank_log.json`; the 31 unit tests use captured live-shaped fixtures and do not hit network; `scripts/update_coin_audit_evidence.py` is the live fetcher and made real live GET/RPC reads.
- **Missing / unverified live:** on-chain staking/bond program and serve bond floor; coin challenge endpoint; fraud slash/burn; 7-day TWAP and §2.9.8 stake sizing; verified-work payouts; WIRE-as-SPEC-HOLOIO same-asset proof; HoloIO-specific checkout/paid traffic/x402 settlement; independent outside buyer verification.

## Remaining gap / exact blocker
To move W05 to pass, the operator must ship and expose live on-chain security pieces (stake/bond program with serve/verify/challenge bonds, coin challenge endpoint, fraud slash-and-burn, verified-work payouts), wait until the WIRE pool has ≥7 days of trade history for a real 7-day TWAP and §2.9.8 stake sizing, and publish a signed/on-chain naming artifact resolving whether WIRE is the SPEC §18 HOLOIO asset. Until then this worker reports **partial** with all live/missing/simulated status recorded honestly.
