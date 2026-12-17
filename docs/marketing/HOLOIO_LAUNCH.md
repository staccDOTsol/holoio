# HOLOIO launch pack — DRAFT — DO NOT POST

> **Status: DRAFT — DO NOT POST.** Nothing in this file has been posted, scheduled, or sent anywhere. Publish only after `w41_real_receipt` ships, the live probe passes, Gate 5 has evidence, and a human signs off. This pack exists so the truthful version is ready — not so a fake version goes out early.

## Truth board (read this before touching any draft)

| Item | Honest status today |
|---|---|
| `X-Holo-Receipt` header | Present on both gateways, but the value is a temporary `holoio.v1.<ms>.<seq>.<hex>` timestamp + random stub. **Header present only.** |
| Signed three-field receipt | **Pending `w41_real_receipt`.** The stub is not a signed three-field (payment / verification / slot) receipt, has no slot/manifest/f version/seed/trace root, and is not verifiable or replayable. |
| Gate 1 | **HEADER_ONLY** — not passed as a verifiable receipt. |
| Gate 5 | **BLOCKED** — the header does not gate `/v1/models` on a manifest. |
| Gate 6 | **MEASURED_DROPPED** — measured, dropped; not a pass gate. |
| `$HOLOIO` coin | **Not launched, not minted. No CA exists. CA: TBD.** Launch (§18.5) waits on a real signed receipt, not coin workers. |
| HOLOIO-2 polish2 | Fresh seed 7007 result is **not final or published yet**. No post-polish2 metrics quoted here. |
| Audits / outside verifier | No external audit; no fraud-proof claim; no outside verifier yet. |
| Verified paid calls | Zero verified paid calls evidenced. No paid-call number is claimed. |

Evidence for every row is mapped in [`CLAIMS.md`](CLAIMS.md); the lint in `scripts/verify_marketing_claims.py` blocks overclaims.

## Launch plan (gated, no posting before the gate)

1. **Phase 0 — now: truth only.** Keep this pack as DRAFT — DO NOT POST. No X posts, no pump.fun page, no CA, no DMs with a ticker. Run `python scripts/verify_marketing_claims.py` until `all_checks` is true.
2. **Phase 1 — real receipt (owner: `w41_real_receipt`).** Ship a signed three-field receipt (payment, verification, slot) on holo-gw and the aichat Worker. Independent live probe must parse the signed receipt, check payment/verification separation, finalized slot, `f` version, body hash, and replay. Until that probe is green: say **header present only**, **signed receipt pending w41**.
3. **Phase 2 — Gate 5 evidence.** Prove `/v1/models` is gated on `manifest(slot)` (stale slot rejected, manifest hash pinned). Only then can Gate 1 be reassessed with a signed replayable probe; Gate 5 stays BLOCKED until this evidence exists.
4. **Phase 3 — coin prep only after the receipt gate.** Devnet test for bond / slash / burn / bounty / vault payouts first (§18.5). No CA is generated, announced, or pasted into the pump.fun template until the real signed receipt is deployed and the devnet test passes.
5. **Phase 4 — publish green.** Remove the DRAFT marker only when Phases 1–3 checks are merged and a human approves. One primary CTA: follow the official account for the receipt update; zero urgency, no fake countdown, no ticker tease.
6. **After launch, report one honest metric first:** calls from strangers that are paid and independently verified, with evidence. Until then that number is zero/unmeasured, not a story.

## Ready-to-post X thread — DRAFT — DO NOT POST

> **DRAFT — DO NOT POST.** Do not schedule, do not paste into X, do not turn into a reply bot. Publish only after the current status changes and this file's lint is green.

**Tweet 1**
gm degens. Building HoloIO: byte-native models plus receipts you can actually check. Honest status today: both gateways emit an `X-Holo-Receipt` header, but the value is a temporary timestamp+random stub. Header present only. Not a signed receipt. Not verifiable. Not replayable. Hold the hype.

**Tweet 2**
What a real receipt needs: three separate fields — payment (demand signal), verification (independent check), slot (finalized Solana slot) — plus f version, manifest, seed and trace root. Our gateways do not emit that yet. Signed three-field receipt is pending `w41_real_receipt`. Nothing to verify today.

**Tweet 3**
Gates, no cap: Gate 1 = HEADER_ONLY (not passed as a verifiable receipt). Gate 5 = BLOCKED (header does not gate `/v1/models` on a manifest). Gate 6 = MEASURED_DROPPED (not PASS). No all-green claim. We will update when the probe is green.

**Tweet 4**
Coin check: `$HOLOIO` is NOT minted. NOT launched. No CA exists. CA: TBD. If someone DMs you a HOLOIO CA today, it is fake. Launch waits on a real signed receipt, not coin workers.

**Tweet 5**
What's real today: HoloIO-1, a 5.25M byte-native model, plus the repo docs and evidence. What's not: signed receipts; manifest-gated `/v1/models`; no external audit; no outside verifier; zero verified paid calls. We will say the boring truth.

**Tweet 6**
HOLOIO-2 polish2 fresh seed 7007 result is not final or published yet. No post-polish2 metrics quoted. If you see a score from us before we publish it, it is not ours.

**Tweet 7**
No token needed to call. No presale. No dev buy. Next milestone: `w41_real_receipt` merged, signed three-field receipt probe green, replay passes. Follow for the receipt, not the ticker. DRAFT — DO NOT POST.

## pump.fun launch post template — DRAFT — DO NOT POST (CA: TBD)

> **DRAFT — DO NOT POST. TEMPLATE ONLY.** Coin status: not launched, not minted. No CA exists. Do not paste an address, open a pump.fun page, or publish this until the launch gate is green and a verified mint transaction exists.

```
CA: TBD

$HOLOIO — bond/work token for HoloIO, planned on Solana pump.fun.
Status: NOT LAUNCHED. NOT MINTED. No CA exists yet.

Launch gate: real signed three-field receipt from w41_real_receipt (pending) with replay probe green + manifest-gated /v1/models evidence, plus devnet bond/slash/burn/bounty/vault test first.

What it is for (design): stake to serve, verify, and challenge; slashes burn, with a challenger bounty; fees route to verified work. Token never required to buy a call.

No presale. No dev buy. No team allocation. No promise of returns.
Experimental research software. No external audit. Verify everything; trust nothing you cannot replay.
```

## Pinned FAQ

**Q: Coin status?** A: `$HOLOIO` is not launched and not minted. No CA exists. CA: TBD. Any CA posted before the official announcement is fake.

**Q: Receipt status today?** A: Both gateways emit an `X-Holo-Receipt` header, but the value is a temporary `holoio.v1.<ms>.<seq>.<hex>` timestamp+random stub. Header present only. Not a signed three-field receipt, no slot/manifest/f version/seed/trace root, not verifiable, not replayable.

**Q: When does the real receipt ship?** A: `w41_real_receipt` is building the signed three-field receipt (payment, verification, slot) for holo-gw and the aichat Worker. No ETA promise. Nothing gets posted until its live probe passes.

**Q: Gates status?** A: Gate 1 = HEADER_ONLY (not passed as a verifiable receipt). Gate 5 = BLOCKED (header does not gate `/v1/models` on a manifest). Gate 6 = MEASURED_DROPPED (not PASS). No all-green claim.

**Q: Gate 6 status?** A: Gate 6 = MEASURED_DROPPED (measured, dropped; not a pass gate).

**Q: Token needed to call?** A: No. Design: the token is never required to buy a call.

**Q: Audit status?** A: No external audit. No fraud-proof claim. No outside verifier yet.

**Q: Paid-call status?** A: Zero verified paid calls evidenced. We do not claim a paid-call number.

**Q: HOLOIO-2 status?** A: The polish2 fresh seed 7007 result is not final or published yet. No post-polish2 metrics are quoted.

**Q: Why no CA yet?** A: Launch (§18.5) waits on a real signed receipt, not coin workers. No CA exists until mint.

**Q: Manifest gating status?** A: Gate 5 = BLOCKED. The temporary header does not gate `/v1/models` on a manifest.

**Q: Wen?** A: When `w41_real_receipt` probe is green and the evidence is merged. Follow only official links; ignore anyone selling a CA early.

## Reply hooks

Use these only after the draft is approved and published. Keep answers boring and true.

- **wen CA?** → No CA yet. Not launched, not minted. CA: TBD. Launch waits on a real signed receipt (`w41_real_receipt`). Anyone sending a CA now is early-faking it.
- **receipt status?** → Header present only: temporary `holoio.v1.<ms>.<seq>.<hex>` timestamp+random stub. Not signed, not verifiable, not replayable. Signed three-field receipt pending `w41_real_receipt`.
- **all gates green?** → No. Gate 1 = HEADER_ONLY, Gate 5 = BLOCKED, Gate 6 = MEASURED_DROPPED. No all-green claim.
- **audit status?** → No external audit; no fraud-proof claim. Don't trust, replay.
- **paid-call count?** → Zero verified paid calls evidenced. No number claimed yet.
- **HOLOIO-2 score?** → polish2 fresh-seed result not final or published; no metric quoted.
- **token needed to call?** → No. Token never required to buy a call.
- **pump.fun status?** → Not launched. No CA exists. CA: TBD.
- **manifest gating status?** → Gate 5 = BLOCKED. Header does not gate `/v1/models` on a manifest.
- **fraud status?** → No fraud-proof claim; no external audit. Verify what is in the repo.

## Pre-post checklist (all must be true before the DRAFT marker is removed)

- [ ] `w41_real_receipt` merged and live probe green on both gateways: signed three-field receipt, finalized slot, body hash, replay.
- [ ] Gate 5 evidence merged: `/v1/models` gated on `manifest(slot)`.
- [ ] Coin: devnet bond/slash/burn/bounty/vault test passes; mint transaction verified before any CA replaces TBD.
- [ ] `python scripts/verify_marketing_claims.py` -> `all_checks: true`; `python -m unittest tests.test_marketing_claims -v` green.
- [ ] Human signoff. No metrics without evidence. No posting before this checklist is complete.

## Official links (same as repo docs)

- Repo: https://github.com/staccDOTsol/holoio
- HF collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e
- HoloIO-1: https://huggingface.co/staccs/HoloIO-1
- HoloIO-2: https://huggingface.co/staccs/HoloIO-2
