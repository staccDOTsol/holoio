# RESULT — K06

## Item
**K06** | section 18 | priority low
**Title:** Coin never required to buy a call; phi=20% of USDC fees pays bonded verified work

## Proposed status: **partial**

Justification:
- **Live pass (verified today):** coin is never required to buy a call. Live `/holoio/v1/payments/index` exposes 7 non-token rails (`x402_exact`, `x402_upto`, `prepay_credits`, `stripe_card`, `stripe_crypto`, `wallet_adapter`, `issuer_stable`) and default live quote has no token discount. Live `/.well-known/x402.json` is `x402Version=2` with 14 `accepts[]` entries (Solana USDC/SOL, Base/Ethereum/Arbitrum/Optimism/Polygon/Avalanche/BNB/Monad/Sei/XLayer/HyperEVM USDC, USDt0, NOFLOWERS); WIRE mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump` is absent.
- **Live still failing:** live payment service (`v0.51-draft`) still reports `split_bps.verified_work=1500` (15%) while SPEC §18.2 requires phi=20%; all 726 live obligations have `verified_usd/paid_usd=0.15` and 0 use `pay_with_holoio`. Live `/holoio/v1/verified-work/status` and `/holoio/v1/twap` both return 404: no live bonded verified-work payouts and no live 7-day TWAP.
- **Local advance:** reconciled split to phi=20% (`verified_work=2000 bps`, `buy_and_burn=1500 bps`, `experts_lineage=5000`, `operator_treasury=1500`, sum 10000); implemented deterministic bonded verified-work payout accounting (pro-rata verified work units, never stake size; unbonded/unverified/holders/PoW earn 0; cold-start USDC; 7-day TWAP gate with no spot fallback); extended payment service with local verified-work tables/endpoints; added 21 tests and reproducible live+local evidence script. **Not deployed live** (`live_deployed=false`).

## Files changed / added
Fetched from `https://raw.githubusercontent.com/staccDOTsol/holoio/main/` as needed (absent locally), then edited:
- Added `swarm/__init__.py`
- Added `swarm/coin_spec.py` (vendored upstream, unchanged)
- Added `swarm/payment_plans.py` (vendored upstream; edited to `v0.52-draft`: phi=2000 bps, buy_and_burn=1500 bps, token-never-required fields)
- Added `swarm/verified_work.py` (new K06 payout/TWAP/no-token-required accounting)
- Changed `scripts/payment_service.py` (added `verified_work_items` / `verified_work_windows` / `verified_work_payouts` tables, `/verified-work/*` endpoints, `/index.verified_work`, docstring version)
- Changed `tests/test_payment_plans.py` (expectations updated to reconciled phi=20% split)
- Changed `tests/test_payment_service.py` (obligation split assertions updated: burn 7.35, verified 9.8 on $49)
- Added `tests/test_k06_verified_work.py` (21 tests)
- Added `scripts/k06_verify.py` (live probes + local math + local ephemeral-port service smoke)
- Added `docs/K06_VERIFIED_WORK.md`
- Added `results/k06/k06_evidence.json`, `k06_verify_output.json`, `tests.log`, `live_payments_index.json`, `live_payments_plans.json`, `live_payments_quote.json`, `live_payments_obligations_1000.json`, `live_x402_discovery.json`, `live_compute_rent_402.json`, `live_openapi.json`
- Regenerated `results/coin_sim.json` (26/26 checks, `all_checks=true`, local simulation only)
- Added `RESULT.md`

## Commands run
```bash
cd /root/holoio-swarm/workers/gap_k06
/root/holoio/.venv/bin/python -m unittest \
  tests.test_k06_verified_work tests.test_payment_plans \
  tests.test_payment_service tests.test_coin_spec -v \
  > results/k06/tests.log 2>&1
/root/holoio/.venv/bin/python scripts/k06_verify.py \
  > results/k06/k06_verify_output.json 2>&1
/root/holoio/.venv/bin/python scripts/coin_sim.py
# live probes embedded in scripts/k06_verify.py against https://rpc.holosol.xyz
```

## Test counts
- **78 tests, 78 OK, 0 failures, 0 errors, 0 skipped** (`results/k06/tests.log`):
  - `tests.test_k06_verified_work`: 21
  - `tests.test_payment_plans`: 6
  - `tests.test_payment_service`: 3
  - `tests.test_coin_spec`: 48
- `scripts/coin_sim.py`: 26/26 checks passed, `all_checks=true` (local sim)
- `scripts/k06_verify.py`: `local_all_checks=true`; local service smoke checks all true (status 200, phi=$20 on $100 fee, pro-rata units not stake, unbonded excluded, cold-start USDC, TWAP warm-up blocks coin payout, persisted ledger, local index phi=2000, token_required=false)
- Live checks in `results/k06/k06_evidence.json`:
  - `live_coin_never_required_evidence=true`
  - `live_phi_20_reconciled=false` (live 1500 bps)
  - `live_bonded_verified_work_payouts_live=false` (404)
  - `live_7d_twap_live=false` (404)
  - `live_obligations_operator_stacc_refs=724`, `live_obligations_non_stacc_refs=2` of 726 returned

## Exact evidence paths
- `results/k06/k06_evidence.json` — all live/local checks, raw probe metadata, summary, blockers
- `results/k06/k06_verify_output.json` — script stdout
- `results/k06/tests.log` — full unittest log (78 OK)
- `results/k06/live_payments_index.json` — live payment index (v0.51-draft, split 20/15/50/15)
- `results/k06/live_payments_plans.json` — live plans/rails/split
- `results/k06/live_payments_quote.json` — live $1 x402_exact quote (discount 0, verified 0.15)
- `results/k06/live_payments_obligations_1000.json` — 726 live obligations (all verified share 0.15, 0 pay_with_holoio)
- `results/k06/live_x402_discovery.json` — live x402 v2 accepts[] (14 entries, USDC/SOL/stable, no WIRE)
- `results/k06/live_compute_rent_402.json` — live x402 compute 402 response
- `results/k06/live_openapi.json` — live openapi paths snapshot
- `docs/K06_VERIFIED_WORK.md` — full write-up
- `results/coin_sim.json` — 26/26 local coin spec checks

## Remaining gap
1. **Live split mismatch:** live service still v0.51 with `verified_work=1500 bps` (15%). Local `v0.52-draft` has phi=2000 bps but is not deployed to `/opt/holoio-payments`; live verification requires deploying and restarting `holoio-payment-service.service`, then re-running `scripts/k06_verify.py`.
2. **No live bonded verified-work payouts:** live `/holoio/v1/verified-work/*` returns 404; local SQLite ledger/endpoints exist only in cwd.
3. **No live 7-day TWAP:** live `/holoio/v1/twap` returns 404; cannot exist until 7 days of real WIRE pool trades/observations are collected. Local gating enforces warm-up and never spot fallback. Time/market blocked.
4. **No live outside verifier/bonded work and 0 outside x402 buyers:** external adoption; live index exposes 724/726 obligations tagged `operator=stacc` and 2 non-tagged top-up refs; cannot be fabricated locally.
5. **Spec tension to settle separately:** §18.2 phi to bonded verified work vs §18.3 vault buybacks from phi while vault below runway; local code implements cold-start USDC to bonded verified work and TWAP-gated coin payout.

## Live vs local/sim distinction
- **Live verified via public endpoints:** non-token payment rails, x402 v2 accepts (USDC/SOL/stable, no WIRE), default no-token quote, live WIRE token catalog, live obligation ledger (726 rows, 15% verified share, 0 token payments). Raw responses saved under `results/k06/live_*.json`.
- **Local only (NOT live_deployed):** `swarm/payment_plans.py` v0.52 phi=20% reconciliation, `swarm/verified_work.py` bonded pro-rata payout + 7-day TWAP warm-up gating, `scripts/payment_service.py` verified-work endpoints, local ephemeral-port HTTP service smoke test, unit tests and `scripts/coin_sim.py`. No files under `/opt/holoio-payments`, `/var/lib/holoio-payments`, or systemd services were modified; no live deployment was performed or claimed.
