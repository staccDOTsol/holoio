# holoio.app UI/UX diffs

Scope: update `site/src` for current live truth and prep the payment/pricing surface without claiming anything unlaunched.

Global rules:
- Do not put the planned token name, symbol, or art on the site before launch. Say "network token" at most, or omit until live.
- Do not claim buy-and-burn, Stripe/card, payment plans, or paid traffic are live.
- Do not claim npm 0.2.0 is published (only PyPI/crates 0.4.0 are live).
- HoloIO-2 is served and listed, but is not exact on all protocol items; call it self-run, not a check.
- Keep one primary action per screen, live numbers first, compact disclosures, no prose walls.

## 1. `site/src/pages/Home.tsx`

### Before
- H1: `Holo`
- Body: `Run it. Specialize it.`
- Sub: `HoloIO-1 returns a receipt. You can rerun the answer. The key is on Solana.`
- CTAs: `Run` and `Specialize`
- Footnote: `A receipt is not a check.`

### After
- H1: `Holo`
- Body: `Run it. Specialize it.`
- Sub: `HoloIO-1 and HoloIO-2 return signed receipts. The key is on Solana.`
- Primary CTA: `Run` (keep single primary styling)
- Secondary: `Specialize`
- Footnote: `A receipt is not a check. Some models are self-run.`

### Why
- Two models are now served on public endpoints; one line names both without adding cards or paragraphs.

## 2. `site/src/pages/Run.tsx`

### Before
- `One machine. It serves HoloIO-1.`
- `The URL that returns a receipt is rpc.holosol.xyz/holoio/v1/run.`
- `Other paths send a clock or an HMAC only the signer can check. Ignore them.`
- `holo run` disabled badge `Not shipped`
- Text: `Not shipped. That verb is not in the published crate. Mac or AMD. The model is small. 109 requests a second on Vulkan.`
- Lists: `You get` / `You do not get`
- `The signing key is that node's memo.` / `This page does not hold a copy.` / `Two RPC witnesses have to agree, and they cannot both be the box being checked.`

### After
- H1: `Run`
- Body: `Two models. Signed receipts.`
- Endpoint block (compact, two rows, no prose):
  - `HoloIO-1  rpc.holosol.xyz/holoio/v1/run  exact-codec`
  - `HoloIO-2  rpc.holosol.xyz/holoio/v2/run  byte model · self-run`
- Line: `Only responses carrying X-Holo-Receipt verify. HMAC-only headers are not receipts.`
- Keep `holo run` command + `Not shipped` badge + `Not shipped. That verb is not in the published crate.`
- Keep `You get`: `a receipt`, `a model_sha`, `an output hash`.
- Keep `You do not get`: `paid calls`, `a listing`, `a check`.
- Keep key copy: `The signing key is the node's memo.` / `This page does not hold a copy.` / `Two RPC witnesses have to agree, and they cannot both be the box being checked.`

### New compact live probes row (optional but preferred)
- Button `HoloIO-1 probe` → copies/opens `/holoio/v1/run?task=echo&src=00`
- Button `HoloIO-2 probe` → copies/opens `/holoio/v2/run?task=echo&src=00`
- Keep them ghost/small; main action remains node command/read-only explanation.

### Why
- Removes stale "only HoloIO-1 / other paths are HMAC" copy; HoloIO-2 now returns a real signed receipt.

## 3. `site/src/pages/Receipt.tsx`

### Before
- Heading: `On a successful HoloIO-1 call`
- Fields: model, input, output, body hashes; slot; finalized; signature
- Key: `memo 4PQxcE… on Solana.` / `Read it from two RPCs. Not from this page.`
- Replay: `the swarm's run matched 320/320 mac 600/600 AMD 320/320 mac2 after one retry`
- `Not this`: `a check by someone else`, `a router trace`, `a stub or a signer-only HMAC from any other URL`

### After
- Heading: `On a successful call`
- Compact field list:
  - `model_sha`
  - `input_sha`
  - `output_sha`
  - `body`
  - `slot`
  - `signature`
- Line: `HoloIO-1: exact-codec endpoints. HoloIO-2: byte model, self-run, not exact on every protocol item.`
- Key copy unchanged.
- Replay copy:
  - `HoloIO-1: swarm replay matched 320/320 mac, 600/600 AMD, 320/320 mac2 after one retry.`
  - `HoloIO-2: outputs matched byte-for-byte on chi-1 (AMD Ryzen) and lt-1 (Intel Xeon), 3/3 probe tasks, self-run.`
- `Not this`: keep `a check by someone else`, `a router trace`, `a signer-only HMAC from any other URL`.

### Why
- Receipt page remains truthful for both served models; no claim that self-run replay is an outside check.

## 4. `site/src/pages/Status.tsx`

### Table row diffs
- `HoloIO-1 served` — unchanged: `On`, `HoloIO-1 on rpc.holosol.xyz/holoio/v1/run.`
- `Receipt on success` — unchanged: `On`, `Ed25519 on both served endpoints. Not a check.`
- `Key on Solana` — unchanged: `On`, `Two witnesses.`
- `HoloIO-2` — **change**
  - Before: Badge `On Hugging Face`; text `Not served. Not exact.`; seed table 7007/8601/9109.
  - After: Badges `On Hugging Face` + `Served`; text `Served at /holoio/v2/run. Not exact. Self-run.`; keep seed table unchanged and `None of these seeds is a check.`
- `/v1/models` — **change**
  - Before: `Not yet`
  - After: `On. Slot 482468394. Lists holoio-1 + holoio-2. Canonical false.` (or live-read slot/manifest from API; if API fails show `On. Listed models: holoio-1, holoio-2.`)
- `Bench` — dynamic; keep live bench text.
- `Second verifier` — `Not yet`
- `Audits` — `Not yet`
- `Retrain` — `Not yet`
- `Listing and paid traffic` — keep `Not yet`; add subline `Payment index draft; checkout not live.`
- `Coin` — keep `Not yet`; do not name token; no launch claim.
- `aichat.fyi` — keep separate-model row; update only if migration actually ships: `Separate gateway. Qwen model. Not HoloIO.` until worker migration is live.

### Add a compact "Payments" row directly under `Listing and paid traffic`
- Label: `Payments`
- Value: Badge `Draft`; text `Index at /holoio/v1/payments. Checkout not live. No token launch.`

### Why
- The site must reflect live HoloIO-2 serving and manifest slot while keeping unlaunched payment economics clearly off.

## 5. `site/src/components/SiteHeader.tsx` / `SiteFooter.tsx`

### Diff
- Do **not** add an active Pricing nav item yet; pricing/payment pages are not live.
- When payment service is live, add `Pricing` only if it is a real live page with live quotes; otherwise keep it out of primary nav and put a single footer link `Payments — not live` only if needed.
- Keep current nav: `Run`, `Specialize`, `Receipt`, `Status`, `Bench`.

### Why
- Avoid dead pages and choice overload; no planned token branding in chrome.

## 6. New `/pricing` page — build only when `/holoio/v1/payments` is public

### Route
- `site/src/App.tsx`: add `<Route path="/pricing" element={<PricingPage />} />` only after endpoint is live; header nav optional then.
- Prerender route and meta title `Pricing — Holo`.

### Layout (fast, one CTA)
1. H1: `Pay per use or prepay.`
2. One-line truth: `20% of net fees buys and burns the network token. 15% funds verified work. 50% experts/lineage. 15% operator treasury. Payment never changes verification or trust.`
3. Billing toggle: `Monthly` / `Annual` (default preselect Monthly; annual shows real savings badge only when config provides it).
4. Plan cards, compact:
   - `Pay as you go` — `Per call` — `x402 exact or upto`
   - `Prepay` — `Pack` — `No recurring charge`
   - `Pro` — `Monthly` — live price + included credits
   - `Annual` — `Yearly` — live price + savings vs monthly
   - `Enterprise` — `Contact` — invoice/PO
5. Primary CTA on recommended card only: `Pay`, `Start monthly`, `Subscribe annual`, or `Contact`.
6. Payment rails row: wallet adapter chips (detected first), Card / Stripe, Stripe crypto, x402, prepay balance. Expandable `All ways to pay` only if >4 rails.
7. Compact disclosure directly beside CTA:
   - `Asset, chain, fee, total, quote expiry.`
   - `Burn proof pending until executed; final settlement only after burn tx.`
   - `Payment never equals verification or trust.`
8. Live status strip: `Payment received → Burn queued → Burned / finalized` with tx link when available.
9. Credit balance pill top-right if prepay; manage billing portal link for recurring plans.

### Data source
- Fetch `/holoio/v1/payments` (index), `/holoio/v1/payment-plans`, `/holoio/v1/quote?plan_id=&rail_id=&amount_usd=`.
- Never hardcode fake prices or "burned" states; render `pending_burn` honestly.
- If endpoint fails: show `Payments are not live yet.` and no payment controls.

### Copy rules for `/pricing`
- No planned token name/symbol/art.
- Say `network token` only in disclosure; never promise price, yield, or buy-and-burn timing beyond `pending burn -> finalized after burn proof`.
- Stripe/card is `fiat on-ramp / prepaid credits`, not trust or routing.
- x402 upto: `authorized max, charged actual`.
- No "buy token to use the API" wording; card/stables/x402 always accepted.

## 7. Payment drawer component (`site/src/components/PaymentDrawer.tsx`) — future/live only

- Opens from pricing/usage paywall; default plan preselected from current usage; default rail is connected wallet if detected else Card.
- One primary button: `Pay $X` / `Subscribe $Y/mo` / `Start prepay`.
- Compact details above CTA: plan, period, amount, asset/chain, provider route, quote expiry.
- Expandable rail list includes: x402 exact, x402 upto, prepay credits, card/Stripe, Stripe crypto, wallet adapters, issuer stables; cross-chain route shown as `via Relay / deBridge` when used.
- Disclose directly beside action: `20% buy-and-burn · 15% verified work · 50% experts/lineage · 15% operator treasury. Payment never affects trust.`
- Status after submit: `Submitted → Settling via provider → Burn queued → Finalized`, burn tx link only when present.
- Errors: insufficient funds, quote expired, bridge delay, burn queued; single retry CTA each.
- Mobile: 44px touch targets, sticky CTA, no prose walls.

## 8. UAT / copy assertions to sync

Update `site/scripts/uat.mjs` expectations when applying:
- Home expects `HoloIO-1 and HoloIO-2` line.
- Run expects both endpoint paths and `Not shipped` for `holo run`.
- Status expects HoloIO-2 `Served`, `/v1/models` `On`, `Payments` `Draft`, `Coin` `Not yet`.
- Receipt expects `On a successful call` and both replay lines.
- Pricing/payment tests only run when `/pricing` exists; otherwise keep no dead links.

## 9. Not to put on site

- Token name, ticker, planned branding, token art, or contract address (not launched).
- `buy-and-burn is live`, `Stripe live`, `paid traffic live`, `card checkout live`.
- `npm install holoio-sdk-ts` claiming real 0.2.0 until npm publish succeeds (0.1.0 remains published; 0.2.0 pending OTP).
- `HoloIO-2 exact` or `canonical` claims.
