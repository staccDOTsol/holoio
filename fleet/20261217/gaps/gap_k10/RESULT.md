# RESULT — gap_k10 / K10

## Item
- **Item ID:** K10 (SPEC_HOLOIO §18.6)
- **Title:** Publish bonded supply, verified calls per window, outside payers beside price
- **Priority:** low
- **Proposed status:** **pass** (publication requirement met in the live index and reproduced in local code/tests)

### Status justification
The live public payment index now contains all four required metrics beside each other and beside price, each with an explicit schema, basis and honest state:

- `price` (`holoio/coin_price/1`): live DexScreener PumpSwap spot `2.214e-06 USD`; `twap_7d_usd=null`, `twap_status=unavailable_pair_age_lt_7d` (pair age ~61,719s). Spot is explicitly never substituted for TWAP.
- `bonded_supply` (`holoio/bonded_supply/1`): `status=not_applicable_no_staking`, `staking_live=false`, `bonded_wire=0.0`; on-chain supply measured via `solana_getTokenSupply` (`964187555.052721 WIRE`, slot 482763674) only as a denominator, `measured_from_chain=false` for bonded supply.
- `verified_calls_per_window` (`holoio/verified_calls_per_window/1`): `measured=true`, 60-second UTC windows in descending order, 120 published / 148 observed, `verified_calls_total=0` with `status=measured_no_verified_call_records`; obligations are payment demand only and never counted as verified calls; POST `/verified-calls` ingestion path exists.
- `outside_payers` (`holoio/outside_payers/1`): `status=measured`, `count=1`, `outside_obligations=1`, `outside_paid_usd=6.0`, separate operator/unattributed buckets, with published self-reported-payer caveat.
- All are duplicated inside top-level `metrics` (`holoio/coin_metrics/1`) and at top level of `/holoio/v1/payments/index` so they sit beside price in the same response.

Live probe checks: **16/16 pass**. Local loopback demo checks: **14/14 pass**. Tests: **17/17 pass** (14 new K10 tests + 3 existing payment-service tests).

Nonzero bonded supply and 7-day TWAP remain genuinely absent because staking (SPEC 2.9.8) and 7 days of pool history do not exist yet; the index reports those honestly rather than fabricating them. Those are separate implementation/warm-up conditions, not publication gaps for K10.

## Files added/changed (all in this worker cwd)
- `scripts/coin_metrics.py` (added) — bonded supply + Solana supply measurement, DexScreener spot/TWAP status, outside-payer attribution, verified-calls-per-window aggregation, combined `holoio/coin_metrics/1`.
- `scripts/payment_service.py` (updated) — `/index` publishes K10 fields at top level + `metrics`; adds `/metrics`, `/bonded-supply`, `/price`, `/outside-payers`, GET/POST `/verified-calls`; adds `payer`, `buy_tx`, `burned_raw`, `supply_before`, `supply_after` columns and burn-proof fields.
- `scripts/payment_plans.py` (added) — fetched from `staccDOTsol/holoio@main` (`swarm/payment_plans.py`) because the snapshot lacked the import dependency needed by existing `payment_service` tests.
- `scripts/probe_k10_live.py` (added) — read-only live probe for K10.
- `scripts/k10_local_demo.py` (added) — local loopback demo with temp DB and clearly labelled local fixtures.
- `tests/test_coin_metrics_k10.py` (added) — 14 K10 unit/integration tests.
- `docs/K10_COIN_METRICS.md` (added) — metric schemas, evidence, live vs local distinction, limitations.
- `results/k10_live_probe.json` (added) — 16/16 live checks + response sha256.
- `results/k10_live_index_snapshot.json` (added) — raw live response 58,991 bytes, sha256 `921245eab235eb62e3ccd9b45f43087bb19a30449ebf13d48e79060f2134003c`.
- `results/k10_local_demo.json` (added) — 14/14 local checks, `local_only=true`, `live_deployed=false`.
- `results/k10_test_run.txt` (added) — verbose 17-test run log.

## Commands run
```bash
# local tests (17 tests, all pass)
/root/holoio/.venv/bin/python -m unittest tests.test_coin_metrics_k10 tests.test_payment_service -v

# live read-only probe (16/16 checks)
/root/holoio/.venv/bin/python scripts/probe_k10_live.py

# local-only loopback demo (14/14 checks)
/root/holoio/.venv/bin/python scripts/k10_local_demo.py

# py_compile checks on new/modified Python files
python3 -m py_compile scripts/coin_metrics.py scripts/payment_service.py scripts/probe_k10_live.py scripts/k10_local_demo.py
```

## Test counts
- New K10 tests (`tests/test_coin_metrics_k10.py`): **14 passed**.
- Existing payment-service tests (`tests/test_payment_service.py`): **3 passed**.
- Combined: **17 passed, 0 failed**.
- Live probe: **16/16 checks passed**.
- Local demo: **14/14 checks passed**.

## Exact evidence paths
- `results/k10_live_probe.json`
- `results/k10_live_index_snapshot.json`
- `results/k10_local_demo.json`
- `results/k10_test_run.txt`
- `docs/K10_COIN_METRICS.md`

## Remaining gap / honest limitations
1. **Bonded supply is zero** until a staking/bond program exists (SPEC 2.9.8). Published as `not_applicable_no_staking` with measured total supply only as denominator; no fabricated bond.
2. **7-day TWAP is null** because the WIRE pair is younger than 7 days; no TWAP fabricated and spot not substituted.
3. **Verified calls total is 0** because no gateway receipts have been recorded into this ledger (POST `/verified-calls` accepts `verification_ref` + `receipt_id|receipt_hash`). Paid obligations are never counted as verified calls.
4. **Outside payer count** is measured attribution from self-reported `payer`/`rail_ref` (1 outside payer, $6.00 paid), not independent proof the buyer is a stranger; caveat is published in the payload.

## Live vs local/sim distinction
- **Live evidence:** `results/k10_live_probe.json` and `results/k10_live_index_snapshot.json` come from `GET https://rpc.holosol.xyz/holoio/v1/payments/index` at 2026-12-17T21:56:21Z and `GET .../verified-calls` (HTTP 200). The live service already served these K10 fields; **this worker did not deploy code to production** (`live_deployed=false` for these edits).
- **Local evidence:** `results/k10_local_demo.json` is a loopback `127.0.0.1` server with a temporary SQLite DB and clearly labelled local fixture obligations/verified-call; it is not a live deployment or live traffic. It did independently fetch live Solana `getTokenSupply` and DexScreener spot for the local run (`slot=482763671`, supply `964187555.052721 WIRE`).
- **Unit tests:** offline/deterministic except one existing payment-index test that calls the public index path; all assertions use mocked or live-honest payloads and do not mutate the production DB.
