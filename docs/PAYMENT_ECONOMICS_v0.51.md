# Network Token Economics — v0.51 draft

Status: revised design target. The network token is **not launched**. Buy-and-burn is **not live**. Stripe is **not live on the RPC gateway**. Existing model serving is separate from this draft payment design.

The token is referred to below as **the token** / `TOKEN`. No planned token name or branding is used here.

## 1. Principles

1. **USD is the unit of account.** Every call, credit pack, subscription, and invoice is priced in USD. Crypto assets are settlement wrappers converted at the receipt's slot/TWAP.
2. **Payment is never truth.** A paid call is demand. It never raises trust, buys routing weight, grants canonical status, or exempts an audit.
3. **Every payment carries a mandatory token buy-and-burn.** Every rail, every plan, every chain. No exemptions.
4. **The token is never required to call.** USDC, cards, stables, and other rails always work. The token is the bonded security asset and mandatory burn sink.
5. **No single payment middleman.** Use every viable x402 facilitator, settler, swap, bridge, and checkout available. Keyless preferred, multiple providers per chain, redundant, automatic fallback. No provider is exclusive.
6. **No admin cut or discretion.** No operator role picks winners, changes splits, decides trust, or redirects burn proceeds.

## 2. Actors and money flows

| Actor | Pays / bonds | Earns |
|---|---|---|
| Caller | USD price per call, prepay pack, subscription, annual/enterprise contract via any rail | Served output + signed receipt |
| Expert owner | Bond/training cost | Routed share + lineage royalties |
| Serving node | `TOKEN` bond + machine cost | Market-set serving share inside the expert/lineage slice |
| Verifier | `TOKEN` bond + audit cost | Verified-work pool, pro-rata to verified work |
| Challenger | `TOKEN` bond | Bounty beta if upheld; bond burned if frivolous |
| Anchorer / relayer / checkpoint publisher | Gas/memo cost | Vault-paid per-window relay pay |
| Verified-work vault | — | Receives 20% of net fees + launch/creator fees; pays verified work, audits, challenges, exploration |
| Burn sink | — | Receives every mandatory buy-and-burn |

## 3. Fee waterfall

For every payment:

1. **Gross price** `F` in USD.
2. If paid in the token, apply discount `d`:
   - default `d = 20%`, clamped `[0, 40%]`
   - `price_token = F * (1 - d) / TWAP_usd(TOKEN)`
   - quote is slot-stamped; stale quote refused
   - discount shrinks to 0 if 1-hour spot deviates more than 15% from 7-day TWAP
3. **Collected value** `P` in USD at receipt slot/TWAP.
4. **Settlement costs at actual cost** are deducted first:
   - Stripe processing
   - x402 facilitator fee
   - chain gas
   - bridge/swap slippage
   - FX conversion
   - **Net distributable fee** `N = P - actual settlement costs`
5. **Split `N` 20/15/50/15:**

| Slice | Default | Destination |
|---|---:|---|
| Buy-and-burn | 20% of N | Market-buy token on Solana curve/PumpSwap and burn; direct token payment burns directly |
| Verified-work vault | 15% of N | Bonded nodes and verifiers pro-rata to verified work; audits; challenges; exploration |
| Experts + lineage | 50% of N | Routed-weight split to serving experts; royalties up lineage; market-set node share |
| Operator/network treasury | 15% of N | Fixed published infrastructure/dev/support fee paid to the operator treasury wallet; not discretionary |

Default parameters: burn 20%, verified-work 15%, experts/lineage 50%, operator treasury 15%, slash bounty beta 50%, token discount `d` 20%, TWAP 7 days, per-window buy cap 1% of pool depth.

All splits are percentages of net fee `N`, not gross, so settlement costs never silently dilute the burn or expert payout. Receipts show every line.

## 4. Worked examples

| Payment | Gross F | Discount | Collected P | Settlement cost | Net N | Burn | Vault | Experts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| $0.01 call, USDC | $0.01 | $0 | $0.01 | actual, shown | N | 20% | 15% | 50% | 15% |
| $0.01 call, paid in token | $0.01 | 20% | $0.008 | actual | N | 20% | 15% | 50% | 15% |
| $49 monthly plan, card | $49.00 | $0 | $49.00 | Stripe fee | N | 20% | 15% | 50% | 15% |
| $490 annual plan | $490.00 | $0 | $490.00 | processor | N | 20% | 15% | 50% | 15% |
| $25 prepay pack | $25.00 | $0 | $25.00 | processor | N | 20% | 15% | 50% | 15% |

Settlement costs are explicit and never reported as $0.

## 5. Payment rails — all normalized to USD

Every rail triggers the same burn and split:

- **x402 exact** — per-call settlement; burn at settlement.
- **x402 upto** — authorize a max, meter actual usage; burn on actual; unused released.
- **Prepaid credits** — fee recognized at top-up collection; 20% burn executed at top-up; credits spent net of fee.
- **Stripe cards** — Stripe Payment Element or hosted checkout; fiat on-ramp / prepay only; never trust or routing.
- **Stripe crypto payments** — in the same payment index; same normalization and burn.
- **Wallet adapters** — any connected wallet/chain; automatic route selection.
- **Issuer stables** — any stable with working settlement; USD priced until settlement.
- **Cross-chain swaps/bridges** — Relay.link, deBridge, or compatible routes when payment asset is not already on Solana/USDC/SOL; settle into the Solana buy-and-burn.

Settlement provider index: all keyless x402 facilitators/settlers discoverable, multiple per chain, no exclusive provider. Route by health, cost, and latency; automatic fallback; provider parity checks. PayAI, ultravioletadao, holosol-native, Relay.link, deBridge, and Stripe are entries in an open index, never a silo.

## 6. Plans — PAYG, prepay, MRR, ARR

Prices are gateway/operator config; plan mechanics are fixed. Every collected payment carries the same burn/split.

1. **Pay-as-you-go (PAYG)**
   - per call via x402 exact or upto
   - no commitment
   - default for unknown or low usage

2. **Prepay credits**
   - fixed credit packs
   - fee recognized at top-up; 20% burn immediately
   - no recurring charge
   - funded by card, Stripe crypto, wallet adapter, x402, or stablecoin

3. **Monthly subscription (MRR)**
   - recurring monthly invoice collected upfront
   - 20% burn on each invoice
   - included usage credits; overage via x402
   - counts toward MRR
   - Stripe billing portal for manage/cancel

4. **Annual subscription (ARR)**
   - annual invoice collected upfront
   - counts toward ARR
   - annual discount allowed, but burn is always on collected cash
   - same 20/15/50/15 waterfall

5. **Enterprise (ARR)**
   - invoice/PO, committed use, annual or multi-year
   - each invoice payment carries mandatory burn obligation and split
   - support/SLA can be priced in the fee; never exempt from burn

6. **Other paid paths**
   - expert bounties
   - personal-lane training
   - agent-to-agent calls
   - priority lane when enabled
   - all priced in USD, payable through the same rails, same waterfall

Credits, refunds, chargebacks:
- Unused prepay credits remain a service liability; no second burn on redemption.
- Burn already executed is non-refundable.
- Refunds/chargebacks only affect unspent/unburned balances; chargebacks reduce credits and future payouts.
- Taxes/merchant-of-record handled per jurisdiction, separate from protocol fee.

## 7. Buy-and-burn engine

- **Launch venue:** Solana curve -> pump swap after migration.
- **Supply:** fixed 1B; mint authority revoked; no freeze.
- **Allocation:** zero dev buy, no team allocation, no presale; vault starts empty.
- **Creator fees:** curve and pump-swap creator fees split **90% to the work vault** (`iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD`) for buy-and-burn/crank and **10% to the operator treasury**; vault buys are capped at 1% of window pool depth; visible on-chain.
- **Every payment creates a burn obligation:**
  - receipt records obligation ID/hash and USD value
  - permissionless crank batches obligations per anchor window
  - FIFO queue never expires
  - executed buy -> burn instruction on Solana
  - receipt updated with burn tx/amount
  - no burn proof -> final settlement is not marked complete; signed answer receipt still exists with `settlement_state: pending_burn`
  - slow rails (card/Stripe/invoice/prepay) can be authorized/captured before the burn runs; the burn obligation is held against settlement and split payouts are not released until burn proof lands, so Stripe never has to settle in real time
- **Direct token payments:** burn slice sent directly to burn instruction; no swap.
- **Settlement states:** `authorized -> paid -> burn_pending -> burned -> finalized`. Signed answer receipt is issued at service time; payment/settlement receipt becomes final only after burn proof. Card/Stripe payouts settle on Stripe's normal schedule; x402 crypto settles same window.
- **Cross-chain:** Relay.link/deBridge/issuer path settles into SOL/USDC, then buys and burns on Solana; one visible Solana burn per obligation.
- **Price impact guard:** max 1% of pool depth per window; queue drains automatically.
- **No operator key control:** route and burn destination protocol-fixed/PDA where possible; cranks permissionless; gaps visible.

## 8. Token role and security loop

- **Bonds:** serving nodes bond token; verifiers bond to receive audits; challengers bond; eval-set contributors bond.
- **Slashing:** every slash burns `1 - beta` of bond; `beta` goes to challenger/verifier.
- **Vault payouts:** pays verified routed work, upheld audits/challenges, exploration budget, relayers, and checkpoint publishers; payout rate configurable (e.g. vault / 210,240 windows).
- **Discount:** 20% default for paying in token via 7-day TWAP; slot-stamped; manipulation guard; discount may never reduce mandatory burn if configured on list price.
- **No holding yield:** only bonded verified work earns. Holding does nothing. Token cannot buy trust, routing weight, canonical status, or audit exemption.
- **Audit/bond sizing:** `p = kickback_cap / bond_value`, clamped `[1%, 10%]`; if `p` exceeds 10%, domain stops listing new experts until bonds recover. No 7-day TWAP -> no domain lists; spot price never used.
- **Cold start:** token not launched; launch only after replayable receipts live. Day one token is a tape; bonds/audits activate only with outside verifiers and TWAP.

## 9. Receipts and accounting

Every receipt/invoice records:

- rail, chain, asset
- provider/facilitator/bridge used
- plan and billing period (if MRR/ARR)
- gross USD, discount, settlement cost, collected USD, net fee
- burn USD, token amount, burn tx/instruction
- verified-work USD
- expert and lineage USD
- TWAP/slot of quote
- verification status: `unverified` until an independent verify cairn exists

Public metrics to publish:
- gross paid USD by rail and plan
- settlement costs
- net fees
- burn USD, token burned, burn tx count
- vault balance and runway
- expert/lineage payouts
- MRR and ARR
- bonded supply
- verified-work payouts
- outside verified paid calls
- burn vs circulating supply

## 10. UI/UX requirements

One payment drawer, fast, preselected, one primary CTA:

- **Preselect best plan** from live usage: PAYG if low/unknown; Prepay if cap wanted; Monthly if steady; Annual if heavy; Enterprise if invoice/PO.
- **Plan cards:** PAYG, Prepay, Monthly, Annual, Enterprise; show live price, included credits, real savings; no fake numbers.
- **Billing toggle:** Monthly/Annual with savings badge; Enterprise "Contact".
- **Rails row:** connected wallet detected + chain/asset chips; card and Stripe crypto visible; expandable "all payment options"; auto-route via best healthy settler/bridge; no per-chain provider picker wall.
- **One primary button:** "Pay $X", "Start Monthly", "Subscribe Annual", or "Contact Enterprise".
- **Compact disclosure beside CTA:** "20% of net fee buys and burns the token. 15% funds verified-work pool. 50% experts/lineage. 15% operator treasury. Payment never changes verification or trust. Receipt + burn tx on settlement."
- **Quote info:** asset, chain, provider, amount, fees, expiry; stale quote forces refresh.
- **Live status steps:** Submitted -> Settling via X -> Buying/burning -> Active -> receipt and burn tx link.
- **Credit balance pill** top-right; auto-topup optional; billing portal link for recurring plans.
- **Errors:** insufficient funds, bridge delay, burn queued, expired quote; one retry CTA each.
- **Receipt drawer:** plan, period, rail, splits, burn proof, verification `unverified`.
- **Accessibility/mobile:** 44px targets, numeric hierarchy first, no prose walls, no hidden fees.

## 11. Hard constraints and non-claims

- Payment never equals verification, trust, routing weight, or canonical status.
- Every rail and plan has the mandatory burn slice.
- No exclusive payment provider; keyless, redundant settlement providers.
- Token not launched; buy-and-burn and Stripe/card rails not live yet.
- Existing live serving endpoints are separate from this draft payment economics.
