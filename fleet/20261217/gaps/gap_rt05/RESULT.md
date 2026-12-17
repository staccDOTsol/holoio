# RT05 — Live scoped bonding-curve quote endpoint /holoio/v1/pricing computed from real paid-obligation events; live billing wiring to quote

- **Item:** RT05 (section 22)
- **Worker:** gap_rt05
- **Proposed status:** **pass**
  - **Why pass:** Independently verified live that `https://rpc.holosol.xyz/holoio/v1/pricing` is computed directly from real live paid-obligation rows at `https://rpc.holosol.xyz/holoio/v1/obligations`: using local deterministic `swarm/realtime_pricing.py` recomputation from those live rows reproduced **all 159 model quotes + the fallback quote with 0 mismatches** at two live snapshots 12s apart (temporal decay observed 156 -> 150 micro-USD with no new events). Live billing wiring was verified against the pinned deployed aichat worker patch (commit `872d2155...`, sha256 `b7f8dbe1...`): quote -> `chargeCredits=max(1,floor((effective_price_micro_usd+25)/50))` -> `HOLOSOL_BILLING.consume` -> paid-obligation POST -> `X-Holoio-Price-*` headers; pinned upstream live probe validates 5 paid calls with dynamic charge 2->3 credits and verified receipts. Independent live obligations show 100 paid `prepay_credits` model calls with whole-credit charges spanning **2..90 credits (82 calls != 2; all amounts exact credit * 50 micro-USD)**, refuting the stale flat-2-credits/reply wording. Docs `docs/LIVE_GRAPH.md` and `docs/REALTIME_PRICING.md` were reconciled to live scope rates/behavior.
  - **Why not partial:** The three original gaps (per-call charge behavior not evidenced, stale flat-vs-scoped docs, scoped wiring listed as remaining) are addressed with live public evidence + pinned deployed source/evidence validation. Honest limits remain (no new paid call executed in this worker because no funded `hs_` key/wallet; x402 fixed-price rail is separate; worker caches quote 120s), documented below.

## Files changed/added in this worker cwd

| Path | Change |
|---|---|
| `swarm/__init__.py` | Added empty package marker (`swarm/` absent from snapshot). |
| `swarm/realtime_pricing.py` | Added upstream main commit `872d2155b0a18bb9e93136f98dfed33a586d20de` baseline (sha256 `36ec8796...`) so deterministic Q32 recomputation/tests run locally. |
| `scripts/rt05_live_probe.py` | Added: live probe verifying `/holoio/v1/pricing` recomputation from live `/holoio/v1/obligations`, temporal decay, deployed worker patch wiring, pinned upstream probe validation, and independent obligation charge distribution; writes `results/rt05_live_verification.json`. |
| `tests/test_rt05_pricing_wiring.py` | Added: 8 tests for idle/scoped quote recomputation, 145-micro-USD one-event case, compounding, per-model scope isolation, decay, credit rounding edges, and recorded evidence consistency. |
| `docs/LIVE_GRAPH.md` | Fixed stale receipt `charged_credits=2`/observe-mode wording and stale scope rates 50/100/300/700 -> live 150/400/1000/2500 with ceilings; documented live quote source from `/holoio/v1/obligations`, live billing consume path, x402 fixed-rail note, and RT05 evidence path. |
| `docs/REALTIME_PRICING.md` | Expanded honest live-status section with exact live verification numbers, pinned worker wiring, and remaining x402/no-new-paid-call limits. |
| `docs/RT05_BILLING_WIRING.md` | Added: reproduction and evidence summary for RT05 live quote + billing wiring. |
| `results/rt05_live_verification.json` | Added live evidence: 49/49 checks true across two live snapshots, live obligations charge distribution, pinned upstream worker/probe validation; includes 100 compact live obligation rows. |

SHA256 (key files):
- `swarm/realtime_pricing.py` `36ec879658efe7e42db5304072dea62f3b259a14437a0a60f75062b5d71f9c9d`
- `scripts/rt05_live_probe.py` `29ba1d5eb6301031bd13bb73ff75c1d556edd271db9d6ef752f090e66be88e85`
- `tests/test_rt05_pricing_wiring.py` `6a624d4dc4df1b3844735b174ea47567438d749e4ab561f1f72f823c9d6acfd2`
- `docs/LIVE_GRAPH.md` `699e7065ce14d3d5a6183c29e2cd18de506a76d7b0812d4cef2fd455b9a919a1`
- `docs/REALTIME_PRICING.md` `16296a9f787fa3da6686e019167d7db5896def9b254ac06d3aefc668eb137abd`
- `docs/RT05_BILLING_WIRING.md` `ddb561ec8ed6f40358a5830f5c0bdc9d73db24fc400db7ff976e5db0cc816f0b`
- `results/rt05_live_verification.json` `82801c28b893a11607f2211075dec9a2fc697303d3bc04c416660f2e0a440a3f`

## Commands run and results

All commands run in `/root/holoio-swarm/workers/gap_rt05` with `/root/holoio/.venv/bin/python`.

1. `python scripts/rt05_live_probe.py`
   - Exit 0, wrote `results/rt05_live_verification.json`.
   - **49/49 live/source checks true**, `checks_failed=[]`.
   - Live snapshot t1: `pricing_models=159`, `paid_obligation_events=100`, fallback price `156` micro-USD; t2 (12s later): same 100-event set, fallback decayed to `150` micro-USD; **0 model mismatches** in both snapshots (all 159 rows + fallback recomputed exactly from live obligations).
   - Live obligations: 100 `prepay_credits` model obligations, `amount_usd/paid_usd` exact whole credits * 50 micro-USD (0 mismatches), distinct charged credits `[2,3,4,7,9,11,17,19,35,41,77,80,81,82,90]`, 82 calls != 2, max 90 credits; refutes flat 2 credits.
   - Worker patch (pinned commit `872d2155...`, sha256 `b7f8dbe1...`): live pricing URL fetch, 120000ms cache, charge formula, model/fallback quote selection, `HOLOSOL_BILLING.consume(...charge.costCredits)` call sites=3, `__holoRecordPaidCall` sites=6, all 4 price headers present.
   - Upstream live probe (pinned sha256 `a5a613c0...`): 5/5 steps consistent with quote charge rule, dynamic charge credits `["2","2","2","2","3"]`; recorded anomaly: last remaining-credit delta 6 vs response charge 3.
2. `python -m unittest tests.test_realtime_pricing tests.test_rt05_pricing_wiring -v`
   - **20 tests OK** (12 baseline `tests/test_realtime_pricing.py` + 8 new RT05 tests), 0 failures/errors.
3. Additional read-only live probes during investigation:
   - Repeated `GET https://rpc.holosol.xyz/holoio/v1/pricing` confirmed intermittent partial model catalog (2 paid-event models instead of 159) when the endpoint's internal `/v1/models` fetch times out; quote math stayed consistent for returned rows (recorded limitation).
   - `GET https://rpc.holosol.xyz/holoio/v1/obligations` confirmed 100 live paid obligation rows matching pricing event count.
   - `GET https://rpc.holosol.xyz/holoio/v1/payments` confirmed payments index live (`obligations=1010`).

## Live vs local/sim distinction

- **Live verified (public read-only HTTP, no credentials):**
  - `/holoio/v1/pricing` 200 scoped quote with mode/base/floor/ceiling/scope_rates/credit_rule.
  - `/holoio/v1/obligations` 100 live paid model-call rows; exact recomputation matches all live model quotes + fallback (0 mismatches), temporal decay, event counts.
  - Live obligation amounts vary 2..90 whole credits (not flat 2) and equal credits * 50 micro-USD.
  - Pinned upstream live probe evidence `results/pricing_billing_live_probe.json` (fetched from pinned GitHub commit, sha256 verified) shows 5 paid calls with dynamic 2->3 credit charge and verified receipts.
- **Local deterministic:** `swarm/realtime_pricing.py` recomputation, 20 unit tests, charge-rule edge checks, synthetic obligation scenarios.
- **Source/static (pinned deployed patch):** `worker_patches/aichat_edge_compat_holoio_chat.js` fetched at commit `872d2155...` and sha256-verified; wiring and header exposure inspected/asserted.
- **No simulation / no fake live results:** no fake key, wallet, paid call, or deployment was created. `paid_call_executed_by_this_worker=false`; `live_deployed=false`.

## Remaining gap / honest limitations

1. No new paid aichat chat call was executed in this worker (no funded `hs_` prepaid key or x402 wallet in environment). Direct per-call response-header observation relies on the pinned upstream live probe plus live public obligation rows and the deployed worker patch; a fresh funded call from this worker would be additional confirmation.
2. The separate x402 payment challenge rail remains fixed-price ($0.0001/call) and is not quote-derived; quote-derived whole-credit `HOLOSOL_BILLING.consume` covers HoloSol prepaid-key chat paths and isolated build metering. No paid x402 settlement was attempted.
3. The deployed worker caches the quote up to 120s per isolate, so individual obligation amounts need not equal a fresh quote recomputed at the obligation's exact second; recorded live obligations are still variable whole-credit charges, not flat 2.
4. `/holoio/v1/pricing` occasionally returns only paid-event models (e.g. 2 rows instead of 159) when its internal 4s `/v1/models` fetch times out; quote math is consistent for returned rows, but catalog completeness is intermittent.
5. No code was deployed by this worker; all live findings are public read-only observations plus validation of pinned upstream artifacts.
