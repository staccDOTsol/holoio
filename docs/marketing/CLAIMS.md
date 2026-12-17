# HOLOIO marketing claims ledger — evidence or not yet

Rule: every public claim maps to an evidence file or is marked **not yet**. `scripts/verify_marketing_claims.py` parses this table, checks every cited path exists, checks key evidence content, and runs the claims lint over `HOLOIO_LAUNCH.md` and this file.

Current truth snapshot: temporary `X-Holo-Receipt` header present only; signed three-field receipt pending `w41_real_receipt`; Gate 1 = HEADER_ONLY; Gate 5 = BLOCKED; Gate 6 = MEASURED_DROPPED; `$HOLOIO` coin not launched and not minted, no CA; HOLOIO-2 polish2 fresh seed 7007 result not final or published.

| ID | Claim | Status | Evidence |
|---|---|---|---|
| header_present_only | Both gateways emit an `X-Holo-Receipt` header, but the value is a temporary `holoio.v1.<ms>.<seq>.<hex>` timestamp+random stub; header present only | true | `SPEC_PLAN.md` §15 truth correction; `REPORT.md` Public gateway honesty (2026-12-17 correction) |
| receipt_stub_not_signed | The temporary header is not a signed three-field receipt; it has no slot, manifest, f version, seed, or trace root; not verifiable, not replayable | true | `SPEC_PLAN.md` §15 truth correction; `REPORT.md` Public gateway honesty (2026-12-17 correction) |
| signed_receipt_pending_w41 | A signed three-field receipt (payment, verification, slot) is pending `w41_real_receipt` and is not deployed | not yet | not yet (w41_real_receipt in progress; no passing live probe in this worker) |
| gate1_header_only | Gate 1 = HEADER_ONLY, not passed as a verifiable receipt | true | `SPEC_PLAN.md` §15 truth correction; `REPORT.md` Public gateway honesty (2026-12-17 correction) |
| gate5_blocked | Gate 5 = BLOCKED; the header does not gate `/v1/models` on a manifest | true | `SPEC_PLAN.md` §15 truth correction; `REPORT.md` Public gateway honesty (2026-12-17 correction) |
| gate6_measured_dropped | Gate 6 = MEASURED_DROPPED, not a pass gate | true | `SPEC_PLAN.md` §15 truth correction; `REPORT.md` Public gateway honesty (2026-12-17 correction) |
| coin_not_launched | `$HOLOIO` coin is not launched, not minted, and no CA exists; CA: TBD | true | `SPEC_PLAN.md` §15 (§18.5 note and truth correction) |
| coin_launch_waits_signed_receipt | Coin launch (§18.5) waits on a real signed receipt, not coin workers | true | `SPEC_PLAN.md` §15; `STEER_NUDGE.md` gated-order rule |
| holoio2_polish2_pending | HOLOIO-2 polish2 fresh seed 7007 result is not final or published; no post-polish2 metrics are quoted | pending | `SPEC_PLAN.md` §1 status (polish2 must rescore on fresh held-out before republish) |
| holoio1_5_25m | HoloIO-1 is a 5.25M-parameter byte-native model | true | `results/eval_final.json` (params 5254400) |
| no_external_audit | No external audit; no audit-pass claim | true | `SPEC_PLAN.md` §17 truth correction (audits do not run with only operator keys) |
| no_fraud_proof_claim | No fraud-proof claim and no claim that fraud is impossible | true | `SPEC_PLAN.md` §17 truth correction |
| no_outside_verifier | No outside verifier yet; day-one receipts are operator-signed and not independent replays | true | `SPEC_PLAN.md` §17 truth correction |
| verified_paid_calls_none | Zero verified paid calls evidenced; no paid-call number is claimed | not yet | not yet (no paid-call evidence file in this worker) |
| token_not_required | Token is never required to buy a call (design) | true (design) | `SPEC_PLAN.md` §15 (§18.2) |

## Forbidden claim families (enforced by lint)

These are rejected on any marketing line unless clearly negated or marked pending/not yet:

- Receipt overclaim: calling the receipt active, stranger-checkable, or replayable while the signed receipt is still undeployed.
- Gate overclaim: all-gates-green, saying the manifest gating gate cleared, or counting the dropped measurement gate as a pass; the header gate stays header-only.
- Coin status: claiming a live mint or publishing a CA; CA stays TBD.
- Invented metrics: any user, paid-call, performance, percentage, latency, throughput, or eval score without an evidence file; post-polish2 HOLOIO-2 scores are absent.
- Audit / fraud: audit-pass or fraud-impossible language.
- Paid-call counts: any affirmative count of paid or verified calls without evidence.

## Evidence notes

- `SPEC_PLAN.md` §15 carries the 2026-12-17 truth correction: stub header is timestamp+random, Gate 1 = HEADER_ONLY, Gate 5 = BLOCKED, Gate 6 = MEASURED_DROPPED, `w41_real_receipt` builds the signed receipt, coin not minted.
- `REPORT.md` "Public gateway honesty (2026-12-17 correction)" states the same stub-header truth; it also notes stale root docs were not yet fully cleaned, so marketing cites the correction block, not the stale header lines.
- Rows marked **not yet** have no evidence file by design; do not turn them into public claims until an evidence file exists and passes the verifier.
- Nothing in this ledger is a posting instruction. All draft copy is `DRAFT — DO NOT POST`.
