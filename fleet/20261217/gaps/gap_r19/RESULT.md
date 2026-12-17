# RESULT — gap_r19

## Item
- **id:** R19
- **spec section:** 2.9.8 (with 18.4)
- **title:** Stake sizing live: fee_ref 7-day median, kickback_cap=50*fee_ref, stake valued at 7-day TWAP, refusals if below floor
- **previous status:** miss (v0.50 baseline)
- **proposed status:** **partial**

## Justification for proposed status (partial)
A complete, tested, dependency-free implementation of the §2.9.8/§18.4
sizing/refusal rules now exists locally (`swarm/stake_sizing.py`), including
real on-chain PumpSwap pool decoding, real on-chain swap extraction, 7-day
TWAP computation with warm-up refusal (never falls back to spot), 7-day
anchored median `fee_ref`, `kickback_cap = 50 * fee_ref`, stake floor
`kickback_cap / p_audit * 2 * slots`, below-floor refusals, and a local
reference HTTP surface for `/holoio/v1/twap` and `/holoio/v1/stake/sizing`.

Real read-only live evidence (`results/r19_live_probe.json`, slot 482742217,
2026-12-17T20:38:25Z) proves the live system currently **refuses correctly**:

- WIRE Token-2022 mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump` is live
  (decimals 6, supply 964187555.052721, all authorities null).
- Main PumpSwap pool `B6Jajj4syqdCFUNLfWL5YGknzWxBn8AqA1wHRnwXHiz8` is WIRE/SOL
  (reserves 708,213,622.189523 WIRE / 8.021766135 SOL at probe; spot
  1.132676e-8 SOL/WIRE). All 4 live pairs quote SOL; **no WIRE/USDC pool**.
- On-chain pool age ~15.7h (oldest observed tx `2026-12-17T04:55:16Z` via a
  30-page/30,000-signature truncated scan; corroborated by DexScreener pair
  creation `04:47:42Z` and Jupiter token creation `04:36:03Z`, both
  informational). 7-day TWAP is therefore **undefined** per §18.4 warm-up:
  live report `valid=false`, `reason="pool_age_lt_7d"`,
  `warmup_remaining_seconds=548,210.2`, `twap_usd_per_coin=null`, spot only
  echoed as informational.
- 12 real swap observations were extracted from 14 scanned live transactions
  with exact pre/post vault balances; provisional available-history TWAP over
  234.8s = 1.181106e-8 SOL/WIRE (labeled provisional, **not** used for sizing).
- Live `/holoio/v1/cairns` (200 posts) contain **zero** fee/payment fields;
  strict anchored report is `fee_ref_usd=null`
  (`no_anchored_receipts_in_7d_window`), and even assuming all 200 posts
  anchored there are 194 in-window posts with 0 fee fields
  (`no_fee_fields_in_anchored_receipts`).
- Live `/holoio/v1/pricing` (all effective prices 100 micro-USD) is a spot
  quote, explicitly not used as `fee_ref`.
- Live `/holoio/v1/twap` and `/holoio/v1/stake/sizing` return **404**;
  `/openapi.json` has 44 paths, 0 matching twap/stake/wire/coin.
- Live decision on live inputs: `domain_listed=false`, `node_routable=false`,
  refusals `["missing_fee_ref", "twap_invalid:pool_age_lt_7d",
  "missing_staked_amount"]`; 8 live blockers recorded.
- Live cairn policy still has `stake_tier.enabled=false` with stale reason
  "HOLOIO coin not launched" (though WIRE mint is live), and no on-chain stake
  program/registry exists to read `staked_coin`.

It cannot be `pass` because (a) the endpoints are not live-deployed (404), (b)
the spec-mandated 7-day TWAP does not yet exist (pool created 2026-12-17, warm-up
complete ~2026-12-24 04:47Z at earliest), (c) no HOLOIO/WIRE-USDC pool exists
(only WIRE/SOL), (d) live anchored receipts carry no per-call fee, and (e) no
live stake program exists. It is not `blocked` because the full local
implementation, tests, reference service, and reproducible live probe are in
place; `partial` honestly reflects maximally advanced local + live read-only
evidence.

## Files changed / added (all inside cwd `/root/holoio-swarm/workers/gap_r19`)
- `swarm/__init__.py` (new)
- `swarm/stake_sizing.py` (new, 1,345 lines: fee_ref median, kickback_cap,
  stake floor, TWAP warm-up refusal, audit-rate clamp, Solana RPC +
  PumpSwap pool reader, swap observation extraction)
- `scripts/r19_stake_sizing_sim.py` (new)
- `scripts/probe_r19_stake_sizing_live.py` (new, read-only live probe)
- `scripts/r19_stake_sizing_service.py` (new, local reference HTTP service)
- `tests/test_stake_sizing_r19.py` (new, 57 tests)
- `tests/fixtures/r19_pump_pool_account.json` (captured live pump_amm pool account)
- `tests/fixtures/r19_pumpswap_swap_tx.json` (captured live PumpSwap swap tx, trimmed fields)
- `tests/fixtures/r19_wire_mint_account.json` (captured live WIRE mint account)
- `docs/R19_STAKE_SIZING.md` (new)
- `results/r19_live_probe.json` (live read-only evidence)
- `results/r19_local_service_probe.json` (local service evidence)
- `results/r19_stake_sizing_sim.json` (local simulation evidence)
- `results/r19_tests.log` (unittest -v output)
- `RESULT.md` (this file)

## Commands run
```bash
/root/holoio/.venv/bin/python -m unittest tests.test_stake_sizing_r19 -v > results/r19_tests.log 2>&1
/root/holoio/.venv/bin/python scripts/r19_stake_sizing_sim.py
/root/holoio/.venv/bin/python scripts/probe_r19_stake_sizing_live.py
/root/holoio/.venv/bin/python scripts/r19_stake_sizing_service.py --host 127.0.0.1 --port 18919
# curl localhost health/twap/sizing; process then killed (no persistent listener)
```

## Test counts
- Unit tests: **57/57 passed** (`tests.test_stake_sizing_r19`, 0.041s, exit 0;
  log `results/r19_tests.log`, 57 lines ending `... ok`).
- Local scenario simulation: **24/24 checks true**, `all_checks_true=true`
  (`results/r19_stake_sizing_sim.json`).
- Live probe: succeeded read-only: 65 RPC requests, 14 retries, 30 signature
  pages / 30,000 signatures, 14 txs scanned, 12 swap observations, 0 tx fetch
  failures; live APIs 200 for cairns/pricing/openapi, 404 for twap/stake
  endpoints (`results/r19_live_probe.json`).
- Local service smoke: 2 routes 200 (`/holoio/v1/twap`, `/holoio/v1/stake/sizing`)
  plus `/health` 200 (`results/r19_local_service_probe.json`).

## Exact evidence paths
- Live read-only probe: `/root/holoio-swarm/workers/gap_r19/results/r19_live_probe.json`
- Local service probe: `/root/holoio-swarm/workers/gap_r19/results/r19_local_service_probe.json`
- Local simulation: `/root/holoio-swarm/workers/gap_r19/results/r19_stake_sizing_sim.json`
- Unit test log: `/root/holoio-swarm/workers/gap_r19/results/r19_tests.log`
- Docs: `/root/holoio-swarm/workers/gap_r19/docs/R19_STAKE_SIZING.md`
- Module: `/root/holoio-swarm/workers/gap_r19/swarm/stake_sizing.py`
- Tests: `/root/holoio-swarm/workers/gap_r19/tests/test_stake_sizing_r19.py`
- Live-derived fixtures: `/root/holoio-swarm/workers/gap_r19/tests/fixtures/`

## Remaining gap (exact)
1. **Not live-deployed**: `rpc.holosol.xyz/holoio/v1/twap` and
   `/holoio/v1/stake/sizing` return 404; `/openapi.json` has 0 matching paths.
   The local reference service is not deployed (no credentials/authorization in
   this worker; also instructed to work only in cwd).
2. **7-day TWAP warm-up (time gate)**: pool created 2026-12-17 ~04:47Z; at
   probe ~15.7h history, ~548,210s (~6.34 days) remaining. Spec §18.4 forbids
   spot fallback. Earliest plausible valid 7-day TWAP: ~2026-12-24 04:47Z,
   requiring full 7-day on-chain history (probe scan was truncated at 30 pages;
   an unbounded/indexed on-chain history reader or archive is needed).
3. **No coin/USDC pool**: live token is WIRE (not HOLOIO) and all 4 live pools
   quote SOL; no WIRE/USDC pool exists. Spec requires 7-day TWAP of on-chain
   HOLOIO/USDC pool with no external oracle; WIRE/SOL cannot be used as USD
   without a defined on-chain SOL/USDC hop or a new WIRE/USDC pool.
4. **fee_ref unavailable live**: live anchored cairn posts have no per-call fee
   or per-post anchor proof; median over 7 days of anchored receipts cannot be
   computed until receipts/cairns carry fee + anchor proof.
5. **No live stake program/registry**: live cairn state `stake_tier.enabled=false`
   (stale "HOLOIO coin not launched" reason) and no on-chain stake source to
   read `staked_coin`; real below-floor node refusal can only be demonstrated
   locally/simulation until a stake program exists.

## Live vs local/sim distinction (explicit)
- **Live read-only:** `results/r19_live_probe.json` — real Solana mainnet
  (`api.mainnet-beta.solana.com`, `solana-rpc.publicnode.com`) and live
  `rpc.holosol.xyz` API GETs at slot 482742217. No writes, no transactions, no
  deployments. Includes 12 real on-chain swap observations and the refusal
  decision; `live_deployed=false` refers to our implementation/endpoints, not
  the chain reads.
- **Local reference service:** `results/r19_local_service_probe.json` —
  ephemeral server on `127.0.0.1:18919` reading live chain/API data, killed
  after smoke test; headers/body say `live_deployed=false`,
  `local_reference=true`.
- **Local simulation:** `results/r19_stake_sizing_sim.json` — deterministic
  scenario matrix, no live data; `local_simulation=true`, `live_deployed=false`.
- **Unit tests:** `tests/test_stake_sizing_r19.py` — local, using captured
  live fixtures for parsing; 57/57 pass.
- Nothing in this worker claims `live_deployed=true`.
