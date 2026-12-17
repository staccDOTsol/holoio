#!/usr/bin/env python
"""SPEC §18.7 + §18.8 HOLOIO x402 rail / agent economy simulation.

Offline only: no remote gateway, live service, or minted token is touched.
Writes results/x402_holoio_sim.json with all_checks true when every check passes.

Usage:  python scripts/x402_holoio_sim.py [--out results/x402_holoio_sim.json]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.x402_holoio import (  # noqa: E402
    ALLOWED_USES,
    BETA,
    BURN_ADDRESS,
    BURN_SHARE,
    DEFAULT_DISCOUNT,
    DISCOUNT_MAX,
    DISCOUNT_MIN,
    FORBIDDEN_USES,
    HOLOIO_MINT_DEVNET_TEST,
    PHI,
    SCHEMA_ACCEPTS,
    USDC_MINT,
    VAULT_ADDRESS,
    VAULT_SHARE,
    AgentVoucherBook,
    ChallengeBook,
    EvalBondBook,
    ExpertBountyBook,
    ForbiddenUseError,
    ReceiptLedger,
    RouteLockError,
    VaultLedger,
    accept_payment,
    agent_pay_x402,
    assert_use_allowed,
    build_accepts,
    build_quote,
    compute_discount,
    evaluate_use,
    get_accept,
    make_leak_proof,
    patch_proposal,
    priority_lane_order,
    purchase_use,
    quote_is_fresh,
    settle_payment,
)

SLOT = 21_000_000
PRICE = 0.10
TWAP = 0.01
PAY_TO = "Holosol111111111111111111111111111111111111"
MANIFEST = ["exp-a", "exp-b", "exp-c"]


def r(x, n=8):
    return round(float(x), n)


def accepts_at(slot=SLOT, price=PRICE, twap=TWAP, spot=TWAP, **kw):
    return build_accepts(
        price,
        slot=slot,
        twap_usd=twap,
        spot_usd=spot,
        resource="/v1/call",
        pay_to=PAY_TO,
        holoio_mint=HOLOIO_MINT_DEVNET_TEST,
        holoio_mint_status="devnet_test",
        sol_price_usd=150.0,
        **kw,
    )


# --------------------------------------------------------------------------- #
# checks
# --------------------------------------------------------------------------- #
def check_accepts_usdc_always_present():
    payload = accepts_at()
    names = [e["extra"]["name"] for e in payload["accepts"]]
    usdc = get_accept(payload, "USDC")
    holoio = get_accept(payload, "HOLOIO")
    no_holoio = accepts_at(include_holoio=False)
    raised = False
    try:
        build_accepts(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=TWAP, include_usdc=False)
    except ValueError:
        raised = True
    ok = (
        payload["schema"] == SCHEMA_ACCEPTS
        and names == ["USDC", "HOLOIO", "SOL"]
        and payload["usdcAlwaysPresent"]
        and payload["usdcFirst"]
        and usdc["asset"] == USDC_MINT
        and usdc["amountAtomic"] == 100_000
        and holoio["amountAtomic"] == 8_000_000
        and holoio["asset"] == HOLOIO_MINT_DEVNET_TEST
        and [e["extra"]["name"] for e in no_holoio["accepts"]] == ["USDC", "SOL"]
        and get_accept(no_holoio, "HOLOIO") is None
        and raised
    )
    return ok, {
        "assets": names,
        "usdcAmountAtomic": usdc["amountAtomic"],
        "holoioAmountAtomic": holoio["amountAtomic"],
        "holoioQuoteSlot": holoio["quoteSlot"],
        "holoioSplit": holoio["split"],
        "launchGateOffAssets": [e["extra"]["name"] for e in no_holoio["accepts"]],
        "includeUsdcFalseRaised": raised,
    }


def check_price_formula():
    q = build_quote(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=TWAP)
    formula = PRICE * (1 - DEFAULT_DISCOUNT) / TWAP
    ok = (
        abs(q["price_holoio"] - formula) < 1e-12
        and q["amount_holoio_units"] == int(round(formula * 1_000_000))
        and q["slot"] == SLOT
        and q["conversion_basis"] == "twap_7d"
    )
    return ok, {
        "priceUsd": PRICE,
        "discount": q["discount"],
        "twapUsd": q["twap_usd"],
        "priceHoloioFormula": r(formula, 12),
        "quotePriceHoloio": q["price_holoio"],
        "amountHoloioUnits": q["amount_holoio_units"],
        "slot": q["slot"],
    }


def check_discount_clamps():
    default = build_quote(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=TWAP)["discount"]
    hi = build_quote(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=TWAP, discount=0.90)["discount"]
    lo = build_quote(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=TWAP, discount=-0.25)["discount"]
    ok = default == 0.20 and hi == DISCOUNT_MAX and lo == DISCOUNT_MIN and hi == 0.40 and lo == 0.0
    return ok, {"default": default, "clampHigh": hi, "clampLow": lo,
                "bounds": [DISCOUNT_MIN, DISCOUNT_MAX]}


def check_manipulation_guard():
    rows = []
    for dev in (0.10, 0.15, 0.20, 0.25, 0.30, 0.50):
        d = compute_discount(0.20, 1.0 + dev, 1.0)
        rows.append({"deviation": dev, "discount": d["discount"], "guard": d["guard_engaged"]})
    expected = [0.20, 0.20, 0.20 * (1 - 5 / 15), 0.20 * (1 - 10 / 15), 0.0, 0.0]
    ok = all(r["guard"] == (r["deviation"] > 0.15) for r in rows) and all(
        abs(r["discount"] - e) < 1e-6 for r, e in zip(rows, expected)
    )
    # symmetric low spot
    low = compute_discount(0.20, 0.80, 1.0)
    ok = ok and low["guard_engaged"] and abs(low["discount"] - 0.20 * (1 - 5 / 15)) < 1e-6
    return ok, {"deviationCurve": rows, "lowSpotGuard": low}


def check_pumped_spot_uses_twap():
    q = build_quote(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=0.02)
    ok = (
        q["guard_engaged"]
        and q["discount"] == 0.0
        and q["amount_holoio_units"] == 10_000_000  # 0.10/0.01 TWAP, not 0.10/0.02 spot
        and q["conversion_basis"] == "twap_7d"
    )
    return ok, {
        "twapUsd": TWAP, "spotUsd": q["spot_usd"], "deviation": q["deviation"],
        "discount": q["discount"], "amountHoloioUnits": q["amount_holoio_units"],
        "spotBasedAmountWouldBe": 5_000_000, "conversionBasis": q["conversion_basis"],
    }


def check_stale_quote_refused():
    payload = accepts_at(slot=SLOT)
    fresh = accept_payment(payload, "HOLOIO", current_slot=SLOT, quote=payload["quote"])
    stale = accept_payment(payload, "HOLOIO", current_slot=SLOT + 1)
    stale_q = accept_payment(payload, "HOLOIO", current_slot=SLOT + 1, quote=payload["quote"])
    usdc_any = accept_payment(payload, "USDC", current_slot=SLOT + 100)
    settle_stale = settle_payment(payload, "HOLOIO", current_slot=SLOT + 1)
    ok = (
        fresh["accepted"]
        and not stale["accepted"] and stale["reason"] == "stale_quote_slot"
        and not stale_q["accepted"] and stale_q["reason"] == "stale_quote_slot"
        and usdc_any["accepted"]
        and not settle_stale["settled"] and settle_stale["reason"] == "stale_quote_slot"
        and quote_is_fresh(payload["quote"], SLOT)
        and not quote_is_fresh(payload["quote"], SLOT + 1)
    )
    return ok, {
        "quoteSlot": SLOT, "freshAccepted": fresh["accepted"],
        "staleReason": stale["reason"], "usdcAlwaysAccepted": usdc_any["accepted"],
        "staleSettlementReason": settle_stale["reason"],
    }


def check_split_50_50_and_conservation():
    payload = accepts_at()
    vault = VaultLedger()
    even = settle_payment(payload, "HOLOIO", current_slot=SLOT, vault=vault)
    vault2 = VaultLedger()
    odd = settle_payment(payload, "HOLOIO", current_slot=SLOT, amount_atomic=8_000_001, vault=vault2)
    ok = (
        even["vaultAtomic"] == 4_000_000 and even["burnAtomic"] == 4_000_000
        and even["splitConserved"]
        and odd["vaultAtomic"] == 4_000_000 and odd["burnAtomic"] == 4_000_001
        and odd["splitConserved"]
        and vault.holoio_atomic == 4_000_000 and vault.burned_atomic == 4_000_000
        and vault2.holoio_atomic + vault2.burned_atomic == 8_000_001
        and abs(VAULT_SHARE - 0.5) < 1e-12 and abs(BURN_SHARE - 0.5) < 1e-12
    )
    return ok, {
        "even": {"amountAtomic": even["amountAtomic"], "vaultAtomic": even["vaultAtomic"],
                 "burnAtomic": even["burnAtomic"], "conserved": even["splitConserved"]},
        "odd": {"amountAtomic": odd["amountAtomic"], "vaultAtomic": odd["vaultAtomic"],
                "burnAtomic": odd["burnAtomic"], "conserved": odd["splitConserved"]},
        "shares": {"vault": VAULT_SHARE, "burn": BURN_SHARE},
    }


def check_experts_paid_at_twap():
    payload = accepts_at()
    vault = VaultLedger()
    vault.credit(100_000_000)
    before = vault.holoio_atomic
    s = settle_payment(
        payload, "HOLOIO", current_slot=SLOT, vault=vault, pay_experts=True,
        routed_weights={"exp-a": 0.75, "exp-b": 0.25},
    )
    # pumped spot scenario: same TWAP, spot 2x -> still valued at TWAP
    pumped = accepts_at(spot=0.02)
    vp = VaultLedger()
    vp.credit(100_000_000)
    sp = settle_payment(pumped, "HOLOIO", current_slot=SLOT, vault=vp, pay_experts=True,
                        routed_weights={"exp": 1.0})
    paid_holoio = sp["amountAtomic"] / 1_000_000
    ok = (
        abs(s["amountUsdEquivAtTwap"] - 0.08) < 1e-9
        and abs(s["expertObligationUsd"] - 0.08 * (1 - PHI)) < 1e-9
        and s["expertHoloioAtTwapAtomic"] == 6_400_000
        and s["expertPaidFromVault"] == 6_400_000
        and s["expertPayoutShortfallAtomic"] == 0
        and vault.holoio_atomic == before + s["vaultAtomic"] - 6_400_000
        and sum(p["holoioAtomic"] for p in s["expertPayouts"].values()) == 6_400_000
        and s["expertPayouts"]["exp-a"]["holoioAtomic"] == 4_800_000
        and s["expertPayouts"]["exp-b"]["holoioAtomic"] == 1_600_000
        and abs(sp["amountUsdEquivAtTwap"] - paid_holoio * TWAP) < 1e-9
        and abs(sp["expertPayouts"]["exp"]["usdAtTwap"]
                - (sp["expertPayouts"]["exp"]["holoioAtomic"] / 1_000_000) * TWAP) < 1e-9
        and sp["expertValuationBasis"] == "twap_7d"
    )
    return ok, {
        "discountedUsd": s["amountUsdEquivAtTwap"],
        "expertObligationUsd": s["expertObligationUsd"],
        "verifiedWorkUsd": s["verifiedWorkUsd"],
        "expertHoloioAtTwapAtomic": s["expertHoloioAtTwapAtomic"],
        "payouts": s["expertPayouts"],
        "vaultBalanceBefore": before,
        "vaultBalanceAfter": vault.holoio_atomic,
        "vaultBurn": vault.burned_atomic,
        "pumpedSpot": {"spotUsd": pumped["quote"]["spot_usd"], "twapUsd": pumped["quote"]["twap_usd"],
                       "discount": pumped["quote"]["discount"],
                       "expertValuedAtTwap": sp["expertPayouts"]["exp"]["usdAtTwap"]},
        "phi": PHI,
    }


def check_demand_never_verification():
    led = ReceiptLedger()
    r_unverified = led.record(expert="e1", asset="HOLOIO", slot=SLOT, verified=False,
                              example="paid but unchecked", opted_in=True)
    after_unverified = led.summary()
    # Verified results with the SAME score in two separate ledgers, one paid
    # in USDC and one paid in HOLOIO: trust must be identical.
    led_u = ReceiptLedger()
    led_h = ReceiptLedger()
    r_ver_usdc = led_u.record(expert="e2", asset="USDC", slot=SLOT, verified=True, score=0.8)
    r_ver_holo = led_h.record(expert="e2", asset="HOLOIO", slot=SLOT, verified=True, score=0.8)
    after_verified = {"usdcPaid": led_u.summary(), "holoioPaid": led_h.summary()}
    ok = (
        after_unverified["demand_by_asset"] == {"HOLOIO": 1}
        and after_unverified["trust"].get("e1", 0.0) == 0.0
        and after_unverified["verified_count"].get("e1", 0) == 0
        and after_unverified["trainable_count"] == 0
        and after_unverified["paid_but_unverified"].get("e1", 0) == 1
        and r_unverified["trust_delta"] == 0.0
        and r_unverified["demand_only"]
        and not r_unverified["payment"]["truth_label"]
        and not r_unverified["verification"]["verified"]
        and r_ver_usdc["trust_delta"] == r_ver_holo["trust_delta"] == 0.8
        and led_u.trust["e2"] == led_h.trust["e2"] == 0.8
        and led_u.summary()["trainable_count"] == 0
        and led_h.summary()["trainable_count"] == 0
        and led_u.demand_by_asset == {"USDC": 1}
        and led_h.demand_by_asset == {"HOLOIO": 1}
        and r_ver_usdc["verification"]["asset_used"] is None
        and r_ver_holo["verification"]["asset_used"] is None
    )
    return ok, {
        "afterUnverifiedHoloio": after_unverified,
        "afterVerifiedSameScore": after_verified,
        "trustDeltaUsdc": r_ver_usdc["trust_delta"],
        "trustDeltaHoloio": r_ver_holo["trust_delta"],
        "trustEqualAcrossAssets": led_u.trust["e2"] == led_h.trust["e2"],
        "demandIsNotTruth": True,
    }


def check_challenge_accounting():
    book = ChallengeBook(beta=BETA)
    c1 = book.post("challenger-1", 100, "bad-node", slot=SLOT)
    up = book.resolve(c1["id"], upheld=True, slash_atomic=1000, slot=SLOT + 5)
    c2 = book.post("challenger-2", 250, "good-node", slot=SLOT)
    friv = book.resolve(c2["id"], upheld=False, slash_atomic=1000, slot=SLOT + 6)
    double = book.resolve(c1["id"], upheld=True, slash_atomic=1000)
    ok = (
        up["resolved"] and up["bond_returned_atomic"] == 100
        and up["bounty_atomic"] == 500 and up["burned_atomic"] == 500
        and up["challenger_credit_atomic"] == 600
        and up["bounty_atomic"] + up["burned_atomic"] == 1000
        and friv["resolved"] and friv["bond_returned_atomic"] == 0
        and friv["burned_atomic"] == 250 and friv["bounty_atomic"] == 0
        and not double["resolved"] and double["reason"] == "already_resolved"
        and book.escrow_atomic == 0
        and book.burned_atomic == 750
        and book.bounty_paid_atomic == 500
        and book.returned_atomic == 100
    )
    return ok, {"upheld": up, "frivolous": friv, "doubleResolve": double,
                "summary": book.summary(), "beta": BETA}


def check_expert_bounty_escrow():
    book = ExpertBountyBook()
    b = book.post("poster", domain="solana-idl", eval_bar=0.90,
                  amount_atomic=5_000_000, slot=SLOT, task_cairn="task-hash")
    non_can = book.release(b["id"], expert="e1", is_canonical=False,
                           domain="solana-idl", eval_score=1.0)
    wrong_dom = book.release(b["id"], expert="e1", is_canonical=True,
                             domain="other", eval_score=1.0)
    low_bar = book.release(b["id"], expert="e1", is_canonical=True,
                           domain="solana-idl", eval_score=0.80)
    escrow_still = book.escrow_atomic
    rel = book.release(b["id"], expert="e1", is_canonical=True,
                       domain="solana-idl", eval_score=0.95, slot=SLOT + 20)
    again = book.release(b["id"], expert="e2", is_canonical=True,
                         domain="solana-idl", eval_score=1.0)
    ok = (
        not non_can["released"] and non_can["reason"] == "expert_not_canonical"
        and not wrong_dom["released"] and wrong_dom["reason"] == "domain_mismatch"
        and not low_bar["released"] and low_bar["reason"] == "eval_below_bar"
        and escrow_still == 5_000_000
        and rel["released"] and rel["amount_atomic"] == 5_000_000
        and not again["released"] and again["reason"] == "already_released"
        and book.escrow_atomic == 0 and book.released_atomic == 5_000_000
        and book.bounties[b["id"]]["releasedTo"] == "e1"
    )
    return ok, {
        "nonCanonical": non_can, "wrongDomain": wrong_dom, "belowBar": low_bar,
        "escrowHeldWhileNotCanonical": escrow_still,
        "released": rel, "secondClaim": again, "summary": book.summary(),
    }


def check_agent_vouchers_and_x402():
    book = AgentVoucherBook()
    book.fund("agentA", 10_000_000)
    book.fund("agentB", 1_000_000)
    total0 = book.total_supply()
    v = book.issue_voucher("agentA", "agentB", 3_000_000, slot=SLOT)["voucher"]
    locked_mid = dict(book.locked)
    r1 = book.redeem(v, current_slot=SLOT)
    replay = book.redeem(v, current_slot=SLOT)
    after_peer = {"balances": dict(book.balances), "total": book.total_supply()}

    # agent x402 call in HOLOIO: 50/50 vault/burn, no USDC hop
    payload = accepts_at()
    pay_book = AgentVoucherBook()
    pay_book.fund("agent-payer", 20_000_000)
    pay_total0 = pay_book.total_supply()
    pay = agent_pay_x402(pay_book, "agent-payer", payload, current_slot=SLOT)
    stale = agent_pay_x402(pay_book, "agent-payer", payload, current_slot=SLOT + 1)

    # expiry + insufficient
    exp_book = AgentVoucherBook()
    exp_book.fund("A", 100)
    ev = exp_book.issue_voucher("A", "B", 50, slot=SLOT, expiry_slot=SLOT + 5)["voucher"]
    expired = exp_book.redeem(ev, current_slot=SLOT + 6)
    poor = exp_book.issue_voucher("A", "B", 101, slot=SLOT)

    ok = (
        r1["redeemed"] and not r1["usdcHop"]
        and locked_mid.get("agentA") == 3_000_000
        and replay["reason"] == "voucher_already_redeemed"
        and after_peer["balances"].get("agentB") == 4_000_000
        and after_peer["total"] == total0
        and pay["paid"] and not pay["usdcHop"] and pay["splitApplied"]
        and pay["amountAtomic"] == 8_000_000
        and pay["vaultAtomic"] == 4_000_000 and pay["burnAtomic"] == 4_000_000
        and pay_book.balances[VAULT_ADDRESS] == 4_000_000
        and pay_book.burned_atomic == 4_000_000
        and pay_book.balances["agent-payer"] == 12_000_000
        and pay_book.total_supply() == pay_total0 - 4_000_000
        and all(not k.upper().startswith("USDC") for k in pay_book.balances)
        and not stale["paid"] and stale["reason"] == "stale_quote_slot"
        and not expired["redeemed"] and expired["reason"] == "voucher_expired"
        and not poor["issued"] and poor["reason"] == "insufficient_balance"
    )
    return ok, {
        "peerVoucher": {"redeemed": r1["redeemed"], "replayReason": replay["reason"],
                        "lockedMid": locked_mid, "balances": after_peer["balances"],
                        "totalConserved": after_peer["total"] == total0},
        "agentX402Holoio": {
            "paid": pay["paid"], "amountAtomic": pay["amountAtomic"],
            "vaultAtomic": pay["vaultAtomic"], "burnAtomic": pay["burnAtomic"],
            "vaultWalletBalance": pay_book.balances[VAULT_ADDRESS],
            "burned": pay_book.burned_atomic,
            "payerBalance": pay_book.balances["agent-payer"],
            "supplyBefore": pay_total0, "supplyAfter": pay_book.total_supply(),
            "usdcHop": pay["usdcHop"], "splitApplied": pay["splitApplied"],
            "staleReason": stale["reason"],
        },
        "expiredReason": expired["reason"], "insufficientReason": poor["reason"],
    }


def check_eval_bond_slash_on_leak():
    book = EvalBondBook(beta=BETA)
    examples = ["heldout-example-1", "heldout-example-2"]
    bond = book.post_bond("contributor", eval_set_hash="evalhash123", eval_examples=examples,
                          amount_atomic=2_000_000, slot=SLOT)
    corpus = ["public item", "training item containing heldout-example-1", "other"]
    root = book.register_training_corpus(corpus)
    good = make_leak_proof(
        eval_set_hash="evalhash123", leaked_examples=[examples[0]],
        corpus_items=corpus, training_corpus_root_hex=root,
        task="eval-task", prev="result", body="payloadhash", slot=SLOT + 2,
    )
    # invalid proof first: corpus doesn't contain example
    other_corpus = ["nothing stolen"]
    other_root = book.register_training_corpus(other_corpus)
    bad = make_leak_proof(eval_set_hash="evalhash123", leaked_examples=[examples[0]],
                          corpus_items=other_corpus, training_corpus_root_hex=other_root)
    bad_out = book.submit_leak_proof(bond["id"], bad, prover="verifier")
    escrow_after_bad = book.escrow_atomic
    good_out = book.submit_leak_proof(bond["id"], good, prover="verifier")
    double = book.submit_leak_proof(bond["id"], good, prover="verifier")
    ok = (
        not bad_out["slashed"] and bad_out["reason"] == "leaked_example_not_in_training_corpus"
        and escrow_after_bad == 2_000_000
        and good_out["slashed"] and good_out["reason"] == "leak_proof_valid"
        and good_out["bond_atomic"] == 2_000_000
        and good_out["burned_atomic"] == 1_000_000
        and good_out["bounty_atomic"] == 1_000_000
        and good_out["burned_atomic"] + good_out["bounty_atomic"] == 2_000_000
        and not double["slashed"] and double["reason"] == "bond_slashed"
        and book.escrow_atomic == 0 and book.burned_atomic == 1_000_000
        and book.bounty_paid_atomic == 1_000_000
    )
    return ok, {
        "invalidProof": bad_out,
        "escrowAfterInvalidProof": escrow_after_bad,
        "validProofSlash": good_out,
        "secondSubmit": double,
        "summary": book.summary(),
        "slashSplit": {"burned": 1_000_000, "proverBounty": 1_000_000},
    }


def check_priority_lane_route_unchanged():
    def calls():
        return [
            {"id": "u1", "slot": SLOT, "prompt": "p1", "seed": 7, "manifest": MANIFEST,
             "asset": "USDC", "priceUsd": 0.10},
            {"id": "h1", "slot": SLOT, "prompt": "p1", "seed": 7, "manifest": MANIFEST,
             "asset": "HOLOIO", "priceUsd": 0.10},
            {"id": "u2", "slot": SLOT, "prompt": "p2", "seed": 7, "manifest": MANIFEST,
             "asset": "USDC", "priceUsd": 0.10},
            {"id": "h2", "slot": SLOT, "prompt": "p2", "seed": 7, "manifest": MANIFEST,
             "asset": "HOLOIO", "priceUsd": 0.10},
        ]

    res = priority_lane_order(calls())
    override_rejected = False
    c = calls()
    c[0]["routeOverride"] = "exp-a"
    try:
        priority_lane_order(c)
    except RouteLockError:
        override_rejected = True
    ok = (
        res["routeUnchanged"] and res["routes"] == res["baselineRoutes"]
        and res["order"] == ["h1", "h2", "u1", "u2"]
        and res["baselineOrder"] == ["u1", "h1", "u2", "h2"]
        and res["routes"]["h1"] == res["routes"]["u1"]
        and res["routes"]["h2"] == res["routes"]["u2"]
        and override_rejected
    )
    return ok, {
        "order": res["order"], "baselineOrder": res["baselineOrder"],
        "routeUnchanged": res["routeUnchanged"],
        "routes": {k: v["expert"] for k, v in res["routes"].items()},
        "routeHashesEqualForSameRequest": res["routes"]["h1"] == res["routes"]["u1"],
        "routeOverrideRejected": override_rejected,
    }


def check_forbidden_uses_rejected():
    rows = []
    for use in sorted(FORBIDDEN_USES):
        ev = evaluate_use(use)
        raised = False
        try:
            assert_use_allowed(use)
        except ForbiddenUseError:
            raised = True
        buy = purchase_use(use, amount_atomic=10_000_000)
        rows.append({
            "use": use, "allowed": ev["allowed"], "rejected": ev["rejected"],
            "raise": raised, "spent": buy["spent_atomic"], "refund": buy["refund_atomic"],
            "purchased": buy["purchased"],
        })
    allowed_rows = [{"use": u, "allowed": evaluate_use(u)["allowed"]} for u in sorted(ALLOWED_USES)]
    ok = (
        all(not r["allowed"] and r["rejected"] and r["raise"] and r["spent"] == 0
            and r["refund"] == 10_000_000 and not r["purchased"] for r in rows)
        and all(a["allowed"] for a in allowed_rows)
        and not evaluate_use("routing_weight")["allowed"]
        and not evaluate_use("audit_exemption")["allowed"]
        and not evaluate_use("trust")["allowed"]
        and not evaluate_use("canonical_status")["allowed"]
    )
    return ok, {"forbidden": rows, "allowedUses": allowed_rows}


def check_patch_proposal_truthful():
    p = patch_proposal()
    targets = " ".join(t["service"] for t in p["targets"]).lower()
    joined_pre = " ".join(p["pre_ship_confirmation"]).lower()
    ok = (
        p["status"] == "PROPOSED_NOT_APPLIED"
        and p["honesty"]["coin_minted"] is False
        and p["honesty"]["remote_modified"] is False
        and p["honesty"]["payai_arbitrary_spl_mint"] == "UNCONFIRMED"
        and p["honesty"]["payai_token_2022"] == "UNCONFIRMED"
        and "USDC only" in p["honesty"]["launch_rail"]
        and "holo-gw" in targets and "aichat" in targets
        and all(t["env"]["HOLOIO_X402_ENABLED"].startswith("0") for t in p["targets"])
        and "payai" in joined_pre and "token-2022" in joined_pre and "gate 1" in joined_pre
    )
    return ok, {
        "status": p["status"],
        "honesty": p["honesty"],
        "targets": [t["service"] for t in p["targets"]],
        "envDefaults": [t["env"]["HOLOIO_X402_ENABLED"] for t in p["targets"]],
        "preShipConfirmationCount": len(p["pre_ship_confirmation"]),
    }


CHECKS = [
    ("accepts_usdc_always_present", check_accepts_usdc_always_present),
    ("price_formula_holoio", check_price_formula),
    ("discount_default_and_clamp", check_discount_clamps),
    ("manipulation_guard_shrinks_discount", check_manipulation_guard),
    ("pumped_spot_uses_twap_not_spot", check_pumped_spot_uses_twap),
    ("stale_quote_slot_refused", check_stale_quote_refused),
    ("split_50_50_conservation", check_split_50_50_and_conservation),
    ("experts_paid_at_twap", check_experts_paid_at_twap),
    ("demand_never_verification_or_trust", check_demand_never_verification),
    ("challenge_bounty_accounting", check_challenge_accounting),
    ("expert_bounty_escrow_release", check_expert_bounty_escrow),
    ("agent_vouchers_and_x402_no_usdc_hop", check_agent_vouchers_and_x402),
    ("eval_bond_slash_on_leak_proof", check_eval_bond_slash_on_leak),
    ("priority_lane_queue_only_route_unchanged", check_priority_lane_route_unchanged),
    ("forbidden_uses_rejected", check_forbidden_uses_rejected),
    ("patch_proposal_truthful_unapplied", check_patch_proposal_truthful),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="results/x402_holoio_sim.json")
    args = ap.parse_args()
    out_path = pathlib.Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)

    results = []
    for name, fn in CHECKS:
        t0 = time.time()
        try:
            passed, evidence = fn()
        except Exception as exc:  # noqa: BLE001 - recorded as a failed check
            passed, evidence = False, {"error": f"{type(exc).__name__}: {exc}"}
        results.append({
            "name": name,
            "pass": bool(passed),
            "elapsed_ms": round((time.time() - t0) * 1000, 3),
            "evidence": evidence,
        })
    passed_n = sum(1 for c in results if c["pass"])
    all_checks = passed_n == len(results)
    patch = patch_proposal()
    payload = {
        "worker": "w39_x402_holoio",
        "spec": ["SPEC §18.7 x402 rail", "SPEC §18.8 other uses", "SPEC_PLAN §15", "SPEC §0/§6/§13/§18.1-18.4"],
        "offline_only": True,
        "remote_gateways_modified": False,
        "live_services_modified": False,
        "coin_minted": False,
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "all_checks": all_checks,
        "passed": passed_n,
        "total": len(results),
        "params": {
            "discountDefault": DEFAULT_DISCOUNT,
            "discountClamp": [DISCOUNT_MIN, DISCOUNT_MAX],
            "manipulationGuardDeviation": 0.15,
            "vaultShare": VAULT_SHARE,
            "burnShare": BURN_SHARE,
            "beta": BETA,
            "phi": PHI,
            "twapDays": 7,
            "devHours": 1,
        },
        "checks": results,
        "patch_proposal": patch,
        "truthfulness_notes": [
            "COIN NOT MINTED as of 2026-12-17: HOLOIO mint is a placeholder in this offline module; devnet test mint used in simulation only.",
            "Gate 1 = HEADER_ONLY: both public gateways send a stub X-Holo-Receipt; not replayable. No live gateway was modified by this worker.",
            "PayAI settlement of arbitrary SPL mints and Token-2022 is UNCONFIRMED; must be confirmed before shipping, else holo-gw self-settles the same receipt.",
            "SPEC_PLAN §15/§18.6-18.8 note: x402 launch in USDC only; HOLOIO accepts[] and priority lane stay off at launch until outside verifiers bond.",
            "Payment in HOLOIO is demand only, never verification/trust/routing/canonical/audit exemption.",
        ],
    }
    out_path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    print(f"wrote {out_path} all_checks={all_checks} ({passed_n}/{len(results)})")
    for c in results:
        if not c["pass"]:
            print(f"FAIL {c['name']}: {c['evidence']}")
    return 0 if all_checks else 1


if __name__ == "__main__":
    raise SystemExit(main())
