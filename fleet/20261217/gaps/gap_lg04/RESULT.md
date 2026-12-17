# RESULT — LG04 (Payments and burn)

## Item
- ID: LG04 (section 22)
- Proposed status: **partial** (maximally advanced; no fake live claims)
- Live deployment by this worker: **none** (`live_deployed=false`)

## Why partial
Closed/advanced with fresh reproducible live evidence:
- Live payments index is real and matches the full obligation ledger: 726
  obligations (711 `paid_pending_burn`, 15 `finalized`), rails
  `prepay_credits=724`, `x402_upto=2`, `pending_burn_usd=0.14447`,
  `burned_verified_usd=1.40026`.
- Top-up obligations are recorded live: 2 `x402_upto` top-ups (`$1` Base `e41d...`,
  `$6` Solana `61urQQ...`), both finalized and burn-verified.
- Same-site `aichat.fyi` top-up routes verified live read-only: Stripe claim proxy,
  6/6 EVM chains `x402 upto` with Permit2 (`Base, Ethereum, Optimism, Polygon,
  Arbitrum, BNB`), Solana direct USDC exact prepare + blockhash + claim route.
  Safe validation endpoints were probed without creating sessions/payments.
- 2/2 live buy/burn pairs verified on-chain via Solana RPC: burn txs contain
  `Instruction: Burn`, vault WIRE balance drops to 0, buy txs delivered the exact
  WIRE burned. Total 313,994.363690 WIRE (117,562.312053 + 196,432.051637). The
  15 finalized obligations ($1.40026 burn_usd) map to the 196,432.051637 WIRE burn
  batch; `burned_raw` is repeated per row and must not be summed 15x.
- Fixed stale local docs (`docs/LIVE_GRAPH.md` no longer says pending 0 and carries
  current ledger + proof numbers), added reproducible audit script/tests, and
  patched a real live bug locally in `site/worker/index.mjs` where
  `holoio.app/api/holoio/earnings` truncated obligations to the default 100-row page
  (live showed 100 / $0.00321 / $0 burned vs full 726 / $0.14447 / $1.40026).

Still open (honest gaps):
- WIRE mint `CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump` is absent from every
  probed live x402 `accepts[]` (aichat discovery/topup prepare, holosol RPC
  discovery, compute/rent); remains gated off pending outside verifier bonding.
- 0 outside x402 buyers; existing obligations are operator/self/backfilled.
- Live `holoio.app/api/holoio/earnings` truncation and stale live `live_status`
  text are only fixed locally / documented, not deployed.
- Payment buy/burn is a mandatory 20% fee burn, not fraud-proof slash; slash loop
  not live.
- No real-money paid settlement was executed by this audit.

## Files added / changed
- Added `scripts/lg04_payments_burn_audit.py` — read-only live audit + on-chain
  verification + docs consistency checks.
- Added `tests/test_lg04_payments_burn_audit.py` — 7 unit tests for audit helpers
  and recorded live fixtures.
- Added `results/lg04_live_audit.json` — machine-readable live audit result.
- Added `results/lg04_live/*` — raw public endpoint snapshots + on-chain summary
  (`payments_index.json`, `obligations_limit1000.json`, `earnings.json`,
  `x402_aichat.json`, `x402_rpc.json`, `compute_rent_402.json`, `topup_chains.json`,
  `topup_prepare_*.json`, `solana_blockhash.json`, `onchain_verification.json`,
  etc.).
- Changed `docs/LIVE_GRAPH.md` — payments/burn section corrected to live snapshot,
  stale `pending 0` removed, x402/top-up/earnings/gap caveats documented.
- Added `docs/LG04_PAYMENTS_BURN_AUDIT.md` — detailed audit write-up and repro.
- Added `site/worker/index.mjs` (fetched from upstream, locally patched) — earnings
  fetches `/holoio/v1/obligations?limit=1000` and uses index ledger totals; adds
  `rows_fetched`/`attribution_truncated`. **Not deployed live.**
- Added `swarm/__init__.py`, `swarm/payment_plans.py` (fetched upstream unchanged)
  so existing payment-plan/service tests can run in this worker cwd.
- Added `RESULT.md`.

## Commands run
```bash
/root/holoio/.venv/bin/python scripts/lg04_payments_burn_audit.py
/root/holoio/.venv/bin/python -m unittest -v \
  tests.test_payment_plans tests.test_payment_service tests.test_lg04_payments_burn_audit
/opt/node-v24.11.1-linux-x64/bin/node --check site/worker/index.mjs
```

## Test / check counts
- Live audit: **29/34 checks true** (`results/lg04_live_audit.json`). The 5 open
  checks are the expected/probed gaps: aichat discovery lacks upto-permit2 (topup
  prepare has 6/6), compute/rent lacks upto-permit2, live earnings mismatch, and
  WIRE absent from live accepts (2 overlapping checks).
- Unit tests: **16/16 OK** (6 `test_payment_plans`, 3 `test_payment_service`,
  7 `test_lg04_payments_burn_audit`).
- Node syntax check: OK.
- On-chain: **2/2** live buy/burn pairs verified; burn batch 196,432.051637 WIRE
  matches 15 finalized obligations totaling $1.40026; crank total
  313,994.363690 WIRE; live supply 964,187,555.052721 WIRE.
- Top-up prepare: **6/6** EVM chains `upto` + Permit2; Solana exact direct USDC
  prepare/blockhash/claim validation all 200/400 as expected.

## Evidence paths
- `results/lg04_live_audit.json`
- `results/lg04_live/`
- `docs/LG04_PAYMENTS_BURN_AUDIT.md`
- `docs/LIVE_GRAPH.md`
- `scripts/lg04_payments_burn_audit.py`
- `tests/test_lg04_payments_burn_audit.py`
- `site/worker/index.mjs`

## Live vs local/sim distinction
- **Live and verified by public read-only probes / Solana RPC**: payment index,
  obligations ledger, 2 top-up obligations, aichat top-up prepare/chains/claim
  validation routes, Stripe claim route validation, 2 buy/burn pairs, WIRE supply.
- **Local only / not deployed**: docs/LIVE_GRAPH update, site worker earnings fix,
  audit script/tests, all added evidence files. No live deployment is claimed.
- **Simulation only**: none used as live evidence; all live claims came from public
  endpoints or Solana mainnet RPC.
