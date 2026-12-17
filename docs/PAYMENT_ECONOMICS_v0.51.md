# HoloIO Economics — v0.51 draft

Status: revised design target. $HOLOIO is **not launched**, buy-and-burn is **not live**, Stripe is **not live on holosol**. Current live serving: HoloIO-1 and HoloIO-2 on holo-gw (chi-1 + lt-1).

## 1. Principles

1. **USD is the unit of account.** Every call, credit pack, subscription, and invoice is priced in USD. Other assets are settlement wrappers converted at the receipt's slot/TWAP.
2. **Payment is never truth.** A paid call is demand. It never increases trust, buys routing weight, grants canonical status, or exempts an audit.
3. **Every payment carries a mandatory $HOLOIO buy-and-burn.** All rails, all plans, all chains. No rail or plan is exempt.
4. **Token is not required to call.** USDC/cards/stables always work. The token is the bonded security asset and the mandatory burn sink.
5. **No single payment middleman.** We use every viable x402 facilitator/settler/swap/bridge we can find, keyless preferred, multiple per chain, redundant, automatic fallback. PayAI is one option, never exclusive.
6. **No admin cut.** No operator discretion over splits, routing, trust, or burn destination.

## 2. Actors and flows

| Actor | Pays | Earns |
|---|---|---|
| Caller | USD price per call, credit pack, subscription, or annual contract via any rail | Served work + signed receipt |
| Expert owner | Bond, training cost | Routed-weight share + lineage royalties |
| Serving node | HOLOIO bond, machine cost | Serving share (market-set within expert/lineage slice) |
| Verifier | HOLOIO bond, audit cost | Verified-work pool share, pro-rata to verified work |
| Challenger | HOLOIO bond | Bounty β if upheld; bond burned if frivolous |
| Anchorer / relayer / checkpoint publisher | Gas/memo cost | Vault-paid per-window relay pay |
| Protocol | — | Mandatory buy-and-burn (deflation) |
| Verified-work vault | — | Receives 20% of net fees + creator fees; pays verified work/audits/challenges/exploration |

## 3. Fee waterfall

For any payment:

1. **Gross collection** = listed USD price `F`, less any $HOLOIO discount `d` if paid in $HOLOIO → actually collected `P` (USD value at TWAP/slot).
2. **Settlement costs at actual cost** are deducted first: Stripe processing, x402 facilitator fee, chain gas, bridge/swap slippage, FX conversion. Receipt shows gross, costs, and net fee `N`.
3. **Net distributable fee `N` splits 20 / 20 / 60:**

| Slice | Default | Destination |
|---|---:|---|
| Buy-and-burn `b` | **20% of N** | Buy $HOLOIO on pump.fun curve/PumpSwap and burn; direct $HOLOIO payment burns directly |
| Verified-work vault `φ` | **20% of N** | Bonded nodes/verifiers pro-rata to **verified** work, plus audits/challenges/exploration |
| Experts + lineage | **60% of N** | Routed-weight split to serving experts, royalties up lineage, market-set node share |

Parameters: `b=20%`, `φ=20%`, `β=50%` slash bounty, `d=20%` default HOLOIO discount (clamp `[0,40%]`), 7-day TWAP, pump depth cap 1%/window.

If paid in $HOLOIO, discount reduces `P`; levy is computed on collected `P`. Alternative parameter: compute `b` on list price `F` so discount never shrinks burn — one switch, default above uses actual collected.

### Worked examples

| Event | Collected P | Settlement cost | N | Burn | Vault | Experts |
|---|---:|---:|---:|---:|---:|---:|
| $0.01 x402 call in USDC | $0.01 | actual (shown) | N | 20% | 20% | 60% |
| $0.01 call, paid in $HOLOIO | $0.008 | actual | N | 20% | 20% | 60% |
| $49 Pro monthly, card | $49.00 | Stripe fee | rest | 20% | 20% | 60% |
| $490 annual, card/crypto | $490.00 | processor | rest | 20% | 20% | 60% |
| $25 prepay pack | $25.00 | processor | rest | 20% | 20% | 60% |

Exact dollar cents are always receipted; no rounding ambiguity left unstated.

## 4. Payment rails (all normalized to USD)

| Rail | Settlement | Burn timing |
|---|---|---|
| x402 exact | Any healthy keyless facilitator | Per call settlement |
| x402 `upto` | Any healthy keyless facilitator; authorize max, settle actual | On actual metered usage |
| Prepay credits | Internal ledger funded by any rail | At top-up collection |
| Stripe card | Stripe Payment Element / hosted checkout | At payment collection |
| Stripe crypto | Stripe crypto payments in same index | At payment collection |
| Wallet adapter | Any connected wallet/chain; auto-route via best settler | At payment collection |
| Issuer stable | Any working issuer stable; price in USD until settlement | At payment collection |
| Cross-chain conversion | Relay.link / deBridge or compatible swap/bridge when asset not on Solana/USDC/SOL | At settlement into Solana buy-burn |

Settlement provider index: all keyless x402 facilitators per chain we can discover; redundancy; health/cost/latency routing; automatic fallback; parity checks across providers. PayAI, ultravioletadao, holosol-native, Relay.link, deBridge, Stripe are entries in an open index — not exclusive.

## 5. Plans

Prices are gateway/operator config; catalog defines billing mechanics. All plans pay the same burn/vault/experts split on every collected payment.

- **Pay-as-you-go (PAYG):** x402 exact or `upto`, per call, no commitment. Default for low/unknown usage.
- **Prepay credits:** fixed packs; fee recognized at top-up; 20% buy-burn immediately; credits spent net of fee; no recurring charge; card/crypto/wallet funded.
- **Pro monthly (MRR):** recurring monthly subscription; invoice collected upfront; 20% buy-burn on each invoice; included usage credits; overage via x402; counts as MRR. Stripe billing portal for manage/cancel.
- **Annual (ARR):** annual upfront subscription; invoice collected upfront; counts as ARR; discount relative to monthly allowed but burn always on collected cash.
- **Enterprise (ARR):** invoice/PO/committed use; annual or multi-year; support; each invoice collection carries burn obligation and split; no exemptions.
- **Expert bounties / personal-lane training / agent-to-agent calls:** priced in USD, paid in any rail, same waterfall.

## 6. Buy-and-burn engine

- **Launch rail:** pump.fun → PumpSwap on Solana. Fixed 1B supply, mint authority revoked, no freeze, zero dev buy, no team allocation, no presale. Vault starts empty.
- **Creator fees:** pump.fun/PumpSwap creator fees routed to vault (PDA if supported; else public crank every window). Vault buys $HOLOIO into vault or burns per configured policy; visible on-chain.
- **Every payment obligation:** receipt records `burn_obligation` hash + USD value at collection. Public crank buys $HOLOIO and burns; receipt updated with burn tx/instruction. No finalized settlement without burn proof.
- **Direct $HOLOIO payment:** burn slice sent directly to burn instruction; no swap.
- **Batching:** obligations batched per anchor window; cap 1% of pool depth per window; FIFO queue never expires; public cranks; gaps visible on-chain.
- **Cross-chain:** Relay.link/deBridge/issuer path settles to SOL/USDC on Solana, then buy-and-burn. Single visible Solana burn tx per obligation.

## 7. $HOLOIO token role and security

- **Bonds:** serving nodes bond $HOLOIO; verifiers bond to be assigned audits; challengers bond; eval-set contributors bond; stake floor sized by `kickback_cap/page` at 7-day TWAP.
- **Slashing:** every slash burns `1 − β` of bond; β paid to challenger/verifier. Cheating reduces supply.
- **Vault payouts:** vault balance paid per window to verified routed work, upheld audits/challenges, exploration budget ρ, relayers/checkpoint publishers; payout rate configurable (e.g., vault balance ÷ 210,240 windows).
- **Discount:** paying in $HOLOIO gets `d=20%` default discount; `price_holoio = price_usd × (1−d) ÷ TWAP_usd(HOLOIO)`, slot-stamped, stale refused; shrinks when 1h spot deviates >15% from 7-day TWAP.
- **No yield for holding:** only bonded verified work earns. Token is not a routing/trust purchase.
- **Cold start:** coin not launched; until launched and 7-day TWAP exists, bonds/audit rates don't activate domains; day-one is tape + HoloIO-1 replay only.

## 8. Accounting and receipts

Every receipt/invoice records: rail, chain, asset, provider/facilitator, gross USD, discount, settlement cost, collected USD, net fee, burn USD + $HOLOIO amount + burn tx, verified-work USD, expert/lineage USD, plan/period, TWAP slot, verification status (`unverified` until verify cairn).

Public metrics: gross paid USD by rail/plan, net fees, burn USD/HOLOIO/tx, vault runway, expert and lineage payouts, MRR/ARR, bonded supply, verified-work payouts, outside verified paid calls, burn vs circulating supply.

Refunds/chargebacks: burn already executed is non-refundable; refunds/chargebacks only from unspent/unburned balances; unpaid chargebacks reduce credits and future payouts. Unused prepay credits remain service liability, no second burn at redemption.

## 9. UI/UX needs

One payment drawer: preselected recommended plan from live usage; plan cards PAYG / Prepay / Monthly / Annual / Enterprise with real live prices; primary CTA "Pay / Start / Subscribe"; wallet adapter detection + compact chain/asset chips; expandable all rails including card/Stripe crypto; visible burn/split disclosure directly beside CTA; quote expiry; live status steps (submitted → settling via provider → buying/burning → active) with burn tx link; receipt drawer; credit balance pill; manage billing portal link. No prose walls, no hidden fees, one obvious CTA per screen.
