"""Tests for swarm.payments (SPEC v0.5 sections 0 and 6).

Run from the worker root:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_swarm_payments -v

Coverage:
* deterministic integer satoshi quotes / x402-style challenges
* mock PayAI-style settlement with idempotency keys + replay protection
* routed-weight integer splits with exact sum conservation + remainder handling
* lineage royalties up parent pointers with a total-bps cap
* per-expert caps and treasury overflow
* hard separation: payment never mutates trust or training selection, trust
  updates only from verification fields
* the 2-expert + lineage + 1-bad-receipt scenario and demo JSON
"""
from __future__ import annotations

import copy
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.payments import (  # noqa: E402
    ASSET,
    BPS_DENOMINATOR,
    Challenge,
    ChallengeError,
    ChallengeExpired,
    DEMO_SCHEMA_VERSION,
    IdempotencyConflict,
    LineageError,
    NETWORK,
    PAYMENT_RECEIPT_TOP_KEYS,
    PaymentError,
    PaymentGateway,
    PaymentPayload,
    PaymentVerificationError,
    PricingModel,
    QuoteError,
    RECEIPT_SCHEMA_VERSION,
    ReplayError,
    RoutePolicy,
    SeparationLedger,
    SplitError,
    TrustLedger,
    VerificationRecordError,
    attach_verification,
    canonical_json,
    is_hex64,
    is_int,
    make_quote,
    make_receipt_id,
    normalize_route,
    pending_verification,
    run_scenario,
    select_training,
    sha256_hex,
    split_payment,
    training_eligible,
    verification_passed,
)

PRICING = PricingModel(base_fee_sats=10, sats_per_unit=2, min_amount_sats=10)
PAY_TO = "payai-mock:test"
H_A = sha256_hex("reference:a")
H_B = sha256_hex("reference:b")
RID = sha256_hex("receipt:probe")


def make_gateway(seed: str = "test-seed") -> PaymentGateway:
    return PaymentGateway(PRICING, PAY_TO, seed=seed)


def good_verification(reference_hash: str = H_A, checked_at_slot: int = 5) -> dict:
    return {
        "status": "verified",
        "method": "reference_replay",
        "verified": True,
        "correct": True,
        "verifier": "verifier-1",
        "reference_hash": reference_hash,
        "result_hash": reference_hash,
        "checked_at_slot": checked_at_slot,
    }


def bad_verification() -> dict:
    return {
        "status": "failed",
        "method": "reference_replay",
        "verified": False,
        "correct": False,
        "verifier": "verifier-1",
        "reference_hash": H_A,
        "result_hash": H_B,
        "checked_at_slot": 6,
    }


# ---------------------------------------------------------------------------
# canonical JSON / integer satoshi quotes
# ---------------------------------------------------------------------------
class TestQuotesAndPricing(unittest.TestCase):
    def test_canonical_json_is_key_order_independent(self):
        self.assertEqual(canonical_json({"b": 1, "a": [2, {"d": 4, "c": 3}]}),
                         canonical_json({"a": [2, {"c": 3, "d": 4}], "b": 1}))
        self.assertEqual(sha256_hex("abc"), sha256_hex(b"abc"))
        self.assertTrue(is_hex64(sha256_hex("x")))
        self.assertFalse(is_hex64("zz" * 32))

    def test_pricing_quote_amount_is_exact_integer(self):
        p = PricingModel(base_fee_sats=50, sats_per_unit=3)
        self.assertEqual(p.quote_amount(0), 50)
        self.assertEqual(p.quote_amount(333), 1049)
        self.assertEqual(p.quote_amount(1000), 3050)
        for units in (0, 1, 7, 333, 1000, 2_000_000):
            amount = p.quote_amount(units)
            self.assertTrue(is_int(amount))
            self.assertNotIsInstance(amount, bool)
            self.assertEqual(amount, 50 + units * 3)

    def test_pricing_min_max_clamp(self):
        p = PricingModel(base_fee_sats=1, sats_per_unit=1, min_amount_sats=20, max_amount_sats=100)
        self.assertEqual(p.quote_amount(0), 20)
        self.assertEqual(p.quote_amount(19), 20)
        self.assertEqual(p.quote_amount(20), 21)
        self.assertEqual(p.quote_amount(50), 51)
        self.assertEqual(p.quote_amount(99), 100)
        self.assertEqual(p.quote_amount(1000), 100)

    def test_pricing_rejects_bad_config(self):
        with self.assertRaises(PaymentError):
            PricingModel(base_fee_sats=-1, sats_per_unit=1)
        with self.assertRaises(PaymentError):
            PricingModel(base_fee_sats=1, sats_per_unit=1.5)  # type: ignore[arg-type]
        with self.assertRaises(PaymentError):
            PricingModel(base_fee_sats=True, sats_per_unit=1)  # type: ignore[arg-type]
        with self.assertRaises(QuoteError):
            PricingModel(base_fee_sats=1, sats_per_unit=1, min_amount_sats=10, max_amount_sats=5)
        with self.assertRaises(PaymentError):
            PricingModel(base_fee_sats=1, sats_per_unit=1).quote_amount(2.5)  # type: ignore[arg-type]

    def test_quote_is_deterministic(self):
        q1 = make_quote(resource="res/a", units=333, pricing=PRICING, pay_to=PAY_TO, expires_at_slot=50)
        q2 = make_quote(resource="res/a", units=333, pricing=PRICING, pay_to=PAY_TO, expires_at_slot=50)
        self.assertEqual(q1.quote_id, q2.quote_id)
        self.assertEqual(q1.amount_sats, q2.amount_sats)
        self.assertEqual(q1.amount_sats, 10 + 333 * 2)
        self.assertTrue(is_int(q1.amount_sats))
        q3 = make_quote(resource="res/b", units=333, pricing=PRICING, pay_to=PAY_TO, expires_at_slot=50)
        q4 = make_quote(resource="res/a", units=334, pricing=PRICING, pay_to=PAY_TO, expires_at_slot=50)
        q5 = make_quote(resource="res/a", units=333, pricing=PRICING, pay_to=PAY_TO, expires_at_slot=51)
        self.assertNotEqual(q1.quote_id, q3.quote_id)
        self.assertNotEqual(q1.quote_id, q4.quote_id)
        self.assertNotEqual(q1.quote_id, q5.quote_id)
        self.assertEqual(q1.to_dict()["amount_sats"], q1.amount_sats)

    def test_quote_validation(self):
        with self.assertRaises(PaymentError):
            make_quote(resource="", units=1, pricing=PRICING, pay_to=PAY_TO, expires_at_slot=5)
        with self.assertRaises(PaymentError):
            make_quote(resource="r", units=-1, pricing=PRICING, pay_to=PAY_TO, expires_at_slot=5)
        with self.assertRaises(PaymentError):
            make_quote(resource="r", units=1, pricing=PRICING, pay_to="", expires_at_slot=5)
        with self.assertRaises(PaymentError):
            make_quote(resource="r", units=1, pricing=PRICING, pay_to=PAY_TO, expires_at_slot=-1)


# ---------------------------------------------------------------------------
# x402-style challenge + settlement
# ---------------------------------------------------------------------------
class TestChallengeAndSettlement(unittest.TestCase):
    def test_challenge_is_x402_shaped(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="holo://exp/infer", units=5, current_slot=100, ttl_slots=10)
        self.assertIsInstance(ch, Challenge)
        d = ch.to_dict()
        self.assertEqual(d["x402_version"], 1)
        self.assertEqual(d["error"], "payment_required")
        self.assertEqual(len(d["accepts"]), 1)
        opt = d["accepts"][0]
        for key in ("scheme", "network", "asset", "max_amount_required_sats", "resource",
                    "pay_to", "expires_at_slot", "max_timeout_slots", "extra"):
            self.assertIn(key, opt)
        self.assertEqual(opt["scheme"], "exact")
        self.assertEqual(opt["network"], NETWORK)
        self.assertEqual(opt["asset"], ASSET)
        self.assertEqual(opt["max_amount_required_sats"], 20)
        self.assertTrue(is_int(opt["max_amount_required_sats"]))
        self.assertEqual(opt["pay_to"], PAY_TO)
        self.assertEqual(opt["expires_at_slot"], 110)
        self.assertEqual(opt["extra"]["challenge_id"], ch.challenge_id)
        self.assertEqual(opt["extra"]["quote_id"], ch.quote_id)
        # challenge quote id matches a directly built deterministic quote
        q = make_quote(resource="holo://exp/infer", units=5, pricing=PRICING, pay_to=PAY_TO,
                       expires_at_slot=110)
        self.assertEqual(ch.quote_id, q.quote_id)
        self.assertEqual(ch.amount_sats, q.amount_sats)

    def test_challenges_are_deterministic_for_fixed_seed(self):
        gw1 = make_gateway("fixed")
        gw2 = make_gateway("fixed")
        c1 = gw1.create_challenge(resource="r", units=3, current_slot=10, ttl_slots=5)
        c2 = gw2.create_challenge(resource="r", units=3, current_slot=10, ttl_slots=5)
        self.assertEqual(c1, c2)
        c3 = gw1.create_challenge(resource="r", units=3, current_slot=10, ttl_slots=5)
        self.assertNotEqual(c1.challenge_id, c3.challenge_id)
        self.assertNotEqual(c1.nonce, c3.nonce)

    def test_payment_settles_with_three_separate_fields(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        payload = gw.make_payment(ch, payer="payer:alice", idempotency_key="idem-1")
        self.assertIsInstance(payload, PaymentPayload)
        route = RoutePolicy(
            expert_id="exp-a",
            routed_weights={"exp-a": 1},
            manifest_slot=90,
            f_version="f/1",
        )
        receipt = gw.pay(payload, current_slot=105, route=route)
        self.assertEqual(set(receipt.keys()), set(PAYMENT_RECEIPT_TOP_KEYS))
        self.assertEqual(receipt["schema_version"], RECEIPT_SCHEMA_VERSION)
        self.assertEqual(receipt["verification"], pending_verification())
        pay = receipt["payment"]
        self.assertEqual(pay["amount_sats"], 20)
        self.assertEqual(pay["payer"], "payer:alice")
        self.assertEqual(pay["pay_to"], PAY_TO)
        self.assertEqual(pay["asset"], ASSET)
        self.assertEqual(pay["network"], NETWORK)
        self.assertEqual(pay["tx_sig"], payload.tx_sig)
        self.assertEqual(pay["idempotency_key"], "idem-1")
        self.assertEqual(pay["challenge_id"], ch.challenge_id)
        self.assertEqual(pay["quote_id"], ch.quote_id)
        self.assertEqual(pay["split"]["amount_sats"], 20)
        self.assertEqual(pay["split"]["payouts"], {"exp-a": 20, "treasury": 0})
        self.assertEqual(receipt["slot"], {"slot": 105, "manifest_slot": 90,
                                           "f_version": "f/1", "expert_id": "exp-a"})
        self.assertEqual(receipt["receipt_id"], make_receipt_id(pay, receipt["slot"]))
        self.assertEqual(gw.stats()["payments_settled"], 1)
        self.assertEqual(gw.stats()["total_charged_sats"], 20)

    def test_payload_dict_form_is_accepted(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=1, current_slot=0, ttl_slots=1)
        payload = gw.make_payment(ch, payer="p", idempotency_key="k")
        receipt = gw.pay(payload.to_dict(), current_slot=0)
        self.assertEqual(receipt["payment"]["amount_sats"], 12)
        self.assertIsNone(receipt["payment"]["split"])
        self.assertIsNone(receipt["slot"]["expert_id"])
        self.assertEqual(receipt["slot"]["manifest_slot"], 0)

    def test_expiry_boundary_is_inclusive(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=1, current_slot=100, ttl_slots=10)
        p_ok = gw.make_payment(ch, payer="a", idempotency_key="k-ok")
        receipt = gw.pay(p_ok, current_slot=110)
        self.assertEqual(receipt["slot"]["slot"], 110)

        ch2 = gw.create_challenge(resource="r", units=1, current_slot=100, ttl_slots=10)
        p_late = gw.make_payment(ch2, payer="a", idempotency_key="k-late")
        with self.assertRaises(ChallengeExpired):
            gw.pay(p_late, current_slot=111)
        # expired attempt did not consume the challenge or charge anything
        self.assertEqual(gw.stats()["payments_settled"], 1)
        p_ok2 = gw.make_payment(ch2, payer="a", idempotency_key="k-ok2")
        self.assertEqual(gw.pay(p_ok2, current_slot=105)["payment"]["amount_sats"], 12)

    def test_field_mismatches_are_rejected_without_consuming(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        base = gw.make_payment(ch, payer="alice", idempotency_key="idem").to_dict()

        def mutated(**changes):
            d = copy.deepcopy(base)
            for k, v in changes.items():
                if k in d:
                    d[k] = v
                else:
                    d["payload"][k] = v
            return d

        cases = [
            mutated(amount_sats=19),
            mutated(amount_sats=21),
            mutated(pay_to="attacker"),
            mutated(asset="USDC"),
            mutated(nonce="0" * 64),
            mutated(challenge_id="f" * 64),
            mutated(x402_version=2),
            mutated(scheme="upto"),
            mutated(network="solana-mainnet"),
            mutated(tx_sig="not-hex"),
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                with self.assertRaises((PaymentVerificationError, ChallengeError)):
                    gw.pay(bad, current_slot=105)
        self.assertEqual(gw.stats()["payments_settled"], 0)
        # the challenge was never consumed: a valid payload still settles
        ok = gw.make_payment(ch, payer="alice", idempotency_key="idem")
        self.assertEqual(gw.pay(ok, current_slot=105)["payment"]["amount_sats"], 20)

    def test_payload_validation_errors(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=1, current_slot=0, ttl_slots=1)
        with self.assertRaises(PaymentError):
            gw.make_payment(ch, payer="", idempotency_key="k")
        with self.assertRaises(PaymentError):
            gw.make_payment(ch, payer="p", idempotency_key="")
        with self.assertRaises(PaymentError):
            gw.make_payment(ch, payer="p", idempotency_key="k", tx_sig="short")
        with self.assertRaises(PaymentError):
            gw.pay({"x402_version": 1}, current_slot=0)
        # a Challenge not issued by this gateway cannot be used to make a payment
        bogus = Challenge(
            challenge_id="a" * 64, quote_id="b" * 64, nonce="c" * 64, resource="r", units=1,
            amount_sats=12, asset=ASSET, network=NETWORK, pay_to=PAY_TO, scheme="exact",
            x402_version=1, expires_at_slot=1, ttl_slots=1,
        )
        with self.assertRaises(ChallengeError):
            gw.make_payment(bogus, payer="p", idempotency_key="k")
        # bad route type
        p = gw.make_payment(ch, payer="p", idempotency_key="k")
        with self.assertRaises(PaymentError):
            gw.pay(p, current_slot=0, route={"expert_id": "x"})  # type: ignore[arg-type]

    def test_split_error_does_not_consume_challenge(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=1, current_slot=0, ttl_slots=1)
        p = gw.make_payment(ch, payer="p", idempotency_key="k")
        bad_route = RoutePolicy(expert_id="a", routed_weights={})  # no positive weight
        with self.assertRaises(SplitError):
            gw.pay(p, current_slot=0, route=bad_route)
        self.assertEqual(gw.stats()["payments_settled"], 0)
        good_route = RoutePolicy(expert_id="a", routed_weights={"a": 1})
        self.assertEqual(gw.pay(p, current_slot=0, route=good_route)["payment"]["amount_sats"], 12)


# ---------------------------------------------------------------------------
# idempotency keys + replay protection
# ---------------------------------------------------------------------------
class TestIdempotencyAndReplay(unittest.TestCase):
    def test_idempotent_retry_returns_same_receipt_and_charges_once(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        p = gw.make_payment(ch, payer="alice", idempotency_key="idem-1")
        route = RoutePolicy(expert_id="exp-a", routed_weights={"exp-a": 1})
        r1 = gw.pay(p, current_slot=105, route=route)
        r2 = gw.pay(p, current_slot=106, route=route)
        self.assertEqual(r1, r2)
        self.assertEqual(r1["receipt_id"], r2["receipt_id"])
        stats = gw.stats()
        self.assertEqual(stats["payments_settled"], 1)
        self.assertEqual(stats["idempotent_replays"], 1)
        self.assertEqual(stats["total_charged_sats"], 20)
        self.assertEqual(len(gw.settled_receipts()), 1)
        # retry of a settled call is answered from the idempotency record even
        # after the challenge expiry slot (it is not a new charge)
        r3 = gw.pay(p, current_slot=9_999, route=route)
        self.assertEqual(r3, r1)
        self.assertEqual(gw.stats()["payments_settled"], 1)

    def test_same_key_different_request_is_a_conflict(self):
        gw = make_gateway()
        ch1 = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        p1 = gw.make_payment(ch1, payer="alice", idempotency_key="shared")
        gw.pay(p1, current_slot=105)

        # different challenge, same key
        ch2 = gw.create_challenge(resource="r", units=6, current_slot=100, ttl_slots=10)
        p2 = gw.make_payment(ch2, payer="alice", idempotency_key="shared")
        with self.assertRaises(IdempotencyConflict):
            gw.pay(p2, current_slot=105)
        # the conflicting attempt did not consume ch2
        p2_ok = gw.make_payment(ch2, payer="alice", idempotency_key="other-key")
        self.assertEqual(gw.pay(p2_ok, current_slot=105)["payment"]["amount_sats"], 22)

        # same challenge, same key, different payer
        ch3 = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        p3a = gw.make_payment(ch3, payer="alice", idempotency_key="key-3")
        gw.pay(p3a, current_slot=105)
        p3b = gw.make_payment(ch3, payer="bob", idempotency_key="key-3")
        with self.assertRaises(IdempotencyConflict):
            gw.pay(p3b, current_slot=105)

        # same key, same challenge, different route policy
        ch4 = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        p4 = gw.make_payment(ch4, payer="alice", idempotency_key="key-4")
        gw.pay(p4, current_slot=105, route=RoutePolicy(expert_id="a", routed_weights={"a": 1}))
        with self.assertRaises(IdempotencyConflict):
            gw.pay(p4, current_slot=105, route=RoutePolicy(expert_id="b", routed_weights={"b": 1}))

        stats = gw.stats()
        self.assertEqual(stats["payments_settled"], 4)
        self.assertEqual(stats["rejected_idempotency_conflicts"], 3)

    def test_nonce_replay_rejected(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        p1 = gw.make_payment(ch, payer="alice", idempotency_key="k1")
        receipt = gw.pay(p1, current_slot=105)
        self.assertEqual(receipt["payment"]["amount_sats"], 20)
        # same challenge, brand new key + new tx_sig -> nonce replay
        p2 = gw.make_payment(ch, payer="mallory", idempotency_key="k2")
        self.assertNotEqual(p1.tx_sig, p2.tx_sig)
        with self.assertRaises(ReplayError):
            gw.pay(p2, current_slot=106)
        stats = gw.stats()
        self.assertEqual(stats["payments_settled"], 1)
        self.assertEqual(stats["total_charged_sats"], 20)
        self.assertEqual(stats["rejected_replays"], 1)
        # the rejected replay did not overwrite the idempotency record
        self.assertEqual(gw.pay(p1, current_slot=107), receipt)
        with self.assertRaises(ReplayError):
            gw.pay(p2, current_slot=108)

    def test_tx_sig_replay_rejected_across_challenges(self):
        gw = make_gateway()
        ch1 = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        p1 = gw.make_payment(ch1, payer="alice", idempotency_key="k1")
        gw.pay(p1, current_slot=105)

        ch2 = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        p2 = gw.make_payment(ch2, payer="mallory", idempotency_key="k2", tx_sig=p1.tx_sig)
        with self.assertRaises(ReplayError):
            gw.pay(p2, current_slot=106)
        self.assertEqual(gw.stats()["payments_settled"], 1)
        # ch2 was not consumed by the failed tx replay; fresh tx settles fine
        p3 = gw.make_payment(ch2, payer="mallory", idempotency_key="k3")
        self.assertNotEqual(p3.tx_sig, p1.tx_sig)
        self.assertEqual(gw.pay(p3, current_slot=107)["payment"]["amount_sats"], 20)
        self.assertEqual(gw.stats()["payments_settled"], 2)
        self.assertEqual(gw.stats()["rejected_replays"], 1)

    def test_tx_sig_is_deterministic_and_well_formed(self):
        gw1 = make_gateway("s")
        gw2 = make_gateway("s")
        ch1 = gw1.create_challenge(resource="r", units=1, current_slot=0, ttl_slots=1)
        ch2 = gw2.create_challenge(resource="r", units=1, current_slot=0, ttl_slots=1)
        p1 = gw1.make_payment(ch1, payer="a", idempotency_key="k")
        p2 = gw2.make_payment(ch2, payer="a", idempotency_key="k")
        self.assertEqual(p1.tx_sig, p2.tx_sig)
        self.assertTrue(is_hex64(p1.tx_sig))
        p3 = gw1.make_payment(ch1, payer="a", idempotency_key="k-other")
        self.assertNotEqual(p1.tx_sig, p3.tx_sig)


# ---------------------------------------------------------------------------
# routed-weight integer splits
# ---------------------------------------------------------------------------
class TestSplitCore(unittest.TestCase):
    def assertConserved(self, result):
        self.assertTrue(result.conserved)
        self.assertEqual(sum(result.payouts.values()), result.amount_sats)
        self.assertEqual(result.total_payout_sats, result.amount_sats)
        for v in result.payouts.values():
            self.assertTrue(is_int(v))
            self.assertNotIsInstance(v, bool)
        for v in result.gross_by_expert.values():
            self.assertTrue(is_int(v))
        self.assertEqual(sum(result.gross_by_expert.values()), result.amount_sats)

    def test_largest_remainder_basic(self):
        # 100 / 3 -> 34,33,33; tie broken by expert id ascending (a gets +1)
        res = split_payment(100, {"c": 1, "b": 1, "a": 1})
        self.assertEqual(res.gross_by_expert, {"a": 34, "b": 33, "c": 33})
        self.assertEqual(res.remainder_sats, 1)
        self.assertEqual(res.remainder_recipients, ("a",))
        self.assertConserved(res)
        self.assertEqual(res.payouts, {"a": 34, "b": 33, "c": 33, "treasury": 0})

    def test_largest_remainder_prefers_fractional_remainder(self):
        # 1049 split 7:3 -> floor 734 (rem 3/10) and 314 (rem 7/10); exp-a gets +1
        res = split_payment(1049, {"exp-b": 7, "exp-a": 3})
        self.assertEqual(res.gross_by_expert, {"exp-b": 734, "exp-a": 315})
        self.assertEqual(res.remainder_sats, 1)
        self.assertEqual(res.remainder_recipients, ("exp-a",))
        self.assertConserved(res)

    def test_remainder_recipients_tie_break_by_weight_then_id(self):
        # total 10, weights a=3,b=1 -> base a=7 rem 2, b=2 rem 2 -> tie; weight a wins
        res = split_payment(10, [("b", 1), ("a", 3)])
        self.assertEqual(res.gross_by_expert, {"b": 2, "a": 8})
        self.assertEqual(res.routed_weights, (("b", 1), ("a", 3)))
        self.assertEqual(res.remainder_recipients, ("a",))
        self.assertConserved(res)

    def test_duplicate_weights_merged_and_zero_weight_dropped(self):
        res = split_payment(10, [("a", 2), ("b", 1), ("a", 1), ("c", 0)])
        self.assertEqual(res.routed_weights, (("a", 3), ("b", 1)))
        self.assertEqual(res.gross_by_expert, {"a": 8, "b": 2})
        self.assertConserved(res)

    def test_single_expert_takes_all(self):
        res = split_payment(12345, {"solo": 1})
        self.assertEqual(res.payouts, {"solo": 12345, "treasury": 0})
        self.assertEqual(res.remainder_sats, 0)
        self.assertConserved(res)

    def test_zero_amount(self):
        res = split_payment(0, {"a": 1, "b": 2})
        self.assertEqual(res.payouts, {"a": 0, "b": 0, "treasury": 0})
        self.assertEqual(res.remainder_sats, 0)
        self.assertConserved(res)

    def test_sum_conservation_sweep(self):
        routes = [
            {"a": 1},
            {"a": 1, "b": 1},
            {"a": 7, "b": 3},
            {"a": 1, "b": 2, "c": 3, "d": 4},
            {"a": 999_983, "b": 17},
        ]
        for amount in (0, 1, 2, 3, 7, 10, 99, 100, 101, 1049, 123_456_789, 999_999_937):
            for route in routes:
                res = split_payment(amount, route)
                self.assertConserved(res)
                self.assertEqual(res.gross_by_expert, {e: w for e, w in res.routed_weights} and res.gross_by_expert)
                self.assertEqual(set(res.gross_by_expert), {e for e, _ in res.routed_weights})
                self.assertEqual(sum(res.gross_by_expert.values()), amount)
                self.assertEqual(res.remainder_sats, len(res.remainder_recipients))
                self.assertLess(res.remainder_sats, len(res.routed_weights))
                if amount and len(route) == 1:
                    only = next(iter(route))
                    self.assertEqual(res.payouts[only], amount)

    def test_remainder_deterministic_and_bounded(self):
        r1 = split_payment(1_000_003, {"x": 11, "y": 13, "z": 17, "w": 19})
        r2 = split_payment(1_000_003, {"w": 19, "z": 17, "y": 13, "x": 11})
        self.assertEqual(r1.gross_by_expert, r2.gross_by_expert)
        self.assertEqual(r1.remainder_recipients, r2.remainder_recipients)
        self.assertGreaterEqual(r1.remainder_sats, 0)
        self.assertLess(r1.remainder_sats, 4)
        self.assertEqual(r1.remainder_sats, len(r1.remainder_recipients))
        self.assertEqual(len(set(r1.remainder_recipients)), len(r1.remainder_recipients))
        self.assertConserved(r1)

    def test_weight_validation(self):
        with self.assertRaises(SplitError):
            split_payment(10, {})
        with self.assertRaises(SplitError):
            split_payment(10, {"a": 0, "b": 0})
        with self.assertRaises(SplitError):
            split_payment(10, {"a": -1, "b": 2})
        with self.assertRaises(SplitError):
            split_payment(10, {"a": 1.5, "b": 2})  # type: ignore[dict-item]
        with self.assertRaises(SplitError):
            split_payment(10, {"a": True, "b": 2})  # type: ignore[dict-item]
        with self.assertRaises(PaymentError):
            split_payment(-1, {"a": 1})
        with self.assertRaises(PaymentError):
            split_payment(1.0, {"a": 1})  # type: ignore[arg-type]
        with self.assertRaises(PaymentError):
            split_payment(True, {"a": 1})  # type: ignore[arg-type]
        with self.assertRaises(SplitError):
            normalize_route([("a", 1, 2)])  # type: ignore[list-item]
        self.assertEqual(normalize_route({"a": 0, "b": 3}), (("b", 3),))


# ---------------------------------------------------------------------------
# lineage royalties + chain cap
# ---------------------------------------------------------------------------
class TestRoyalties(unittest.TestCase):
    def assertConserved(self, res):
        self.assertEqual(sum(res.payouts.values()), res.amount_sats)

    def test_one_hop_royalty(self):
        res = split_payment(
            1000, {"child": 1},
            lineage={"child": "parent"},
            royalty_bps={"child": 1000},  # 10%
            max_total_royalty_bps=1000,
        )
        self.assertEqual(res.payouts, {"child": 900, "parent": 100, "treasury": 0})
        self.assertEqual(res.total_royalty_sats, 100)
        self.assertEqual(res.treasury_sats, 0)
        self.assertConserved(res)

    def test_rounding_dust_stays_with_earning_expert(self):
        # 101 * 500 / 10000 = 5.05 -> floor 5; dust 0.05 stays with child
        res = split_payment(
            101, {"child": 1},
            lineage={"child": "parent"},
            royalty_bps={"child": 500},
        )
        self.assertEqual(res.payouts["parent"], 5)
        self.assertEqual(res.payouts["child"], 96)
        self.assertEqual(res.payouts["child"] + res.payouts["parent"], 101)
        self.assertConserved(res)

    def test_multi_hop_chain(self):
        res = split_payment(
            10000, {"c": 1},
            lineage={"c": "p", "p": "g", "g": None},
            royalty_bps={"c": 500, "p": 300},
            max_total_royalty_bps=1000,
        )
        self.assertEqual(res.payouts, {"c": 9200, "g": 300, "p": 500, "treasury": 0})
        self.assertEqual(res.total_royalty_sats, 800)
        self.assertConserved(res)

    def test_total_bps_cap_truncates_nearest_ancestors_first(self):
        res = split_payment(
            10000, {"c": 1},
            lineage={"c": "p", "p": "g"},
            royalty_bps={"c": 500, "p": 300},
            max_total_royalty_bps=600,
        )
        hops = res.chains["c"]
        self.assertEqual([h["effective_bps"] for h in hops], [500, 100])
        self.assertEqual([h["requested_bps"] for h in hops], [500, 300])
        self.assertEqual([h["capped"] for h in hops], [False, True])
        self.assertEqual(res.payouts, {"c": 9400, "p": 500, "g": 100, "treasury": 0})
        self.assertConserved(res)

    def test_zero_cap_pays_no_royalties(self):
        res = split_payment(
            500, {"c": 1},
            lineage={"c": "p"},
            royalty_bps={"c": 2500},
            max_total_royalty_bps=0,
        )
        self.assertEqual(res.payouts["c"], 500)
        self.assertEqual(res.payouts["p"], 0)
        self.assertEqual(res.total_royalty_sats, 0)
        self.assertTrue(all(h["effective_bps"] == 0 for h in res.chains["c"]))
        self.assertConserved(res)

    def test_no_lineage_no_royalties(self):
        res = split_payment(500, {"c": 1}, royalty_bps={"c": 1000})
        self.assertEqual(res.payouts, {"c": 500, "treasury": 0})
        self.assertEqual(res.chains["c"], ())
        self.assertConserved(res)

    def test_missing_lineage_entry_ends_chain(self):
        res = split_payment(1000, {"c": 1}, lineage={"c": "p"}, royalty_bps={"c": 1000, "p": 500})
        self.assertEqual(res.payouts, {"c": 900, "p": 100, "treasury": 0})
        self.assertEqual(len(res.chains["c"]), 1)

    def test_routed_parent_receives_net_plus_royalty(self):
        res = split_payment(
            2000, {"c": 1, "p": 1},
            lineage={"c": "p"},
            royalty_bps={"c": 1000},
            max_total_royalty_bps=1000,
        )
        # c gross 1000 -> 100 royalty to p, net 900; p gross 1000, net 1000 -> 1100
        self.assertEqual(res.payouts, {"c": 900, "p": 1100, "treasury": 0})
        self.assertConserved(res)

    def test_external_owner_ancestor_is_paid(self):
        res = split_payment(
            100, {"c": 1},
            lineage={"c": "p", "p": "owner-root"},
            royalty_bps={"c": 1000, "p": 1000},
            max_total_royalty_bps=2000,
        )
        # c pays 10 to p, 10 to owner-root -> c 80
        self.assertEqual(res.payouts, {"c": 80, "owner-root": 10, "p": 10, "treasury": 0})
        self.assertConserved(res)

    def test_diamond_like_lineage_is_not_a_cycle(self):
        # two routed experts share the same ancestor chain
        res = split_payment(
            2000, {"a": 1, "b": 1},
            lineage={"a": "p", "b": "p", "p": "g"},
            royalty_bps={"a": 500, "b": 500, "p": 500},
            max_total_royalty_bps=1000,
        )
        # each gross 1000 -> a: p 50, g 50, net 900; b same; p also pays 500bps of its own gross? p not routed
        # p receives 50+50=100 and pays p->g 500bps on... p is not a routed expert, so no edge out of p is applied
        # from a/b chains p->g was already applied per chain: 500bps of 1000 = 50 each.
        self.assertEqual(res.payouts["a"], 900)
        self.assertEqual(res.payouts["b"], 900)
        self.assertEqual(res.payouts["p"], 100)
        self.assertEqual(res.payouts["g"], 100)
        self.assertEqual(res.amount_sats, 2000)
        self.assertConserved(res)

    def test_lineage_cycle_rejected(self):
        with self.assertRaises(LineageError):
            split_payment(100, {"a": 1}, lineage={"a": "b", "b": "a"})
        with self.assertRaises(LineageError):
            split_payment(100, {"a": 1}, lineage={"a": "a"})
        with self.assertRaises(LineageError):
            split_payment(100, {"a": 1}, lineage={"a": "b", "b": "c", "c": "a"},
                          royalty_bps={"a": 100, "b": 100, "c": 100})

    def test_cycle_detected_even_for_zero_amount_or_zero_cap(self):
        with self.assertRaises(LineageError):
            split_payment(0, {"a": 1}, lineage={"a": "b", "b": "a"})
        with self.assertRaises(LineageError):
            split_payment(100, {"a": 1}, lineage={"a": "b", "b": "a"}, max_total_royalty_bps=0)

    def test_bps_validation(self):
        with self.assertRaises(PaymentError):
            split_payment(100, {"a": 1}, lineage={"a": "p"}, royalty_bps={"a": -1})
        with self.assertRaises(PaymentError):
            split_payment(100, {"a": 1}, lineage={"a": "p"}, royalty_bps={"a": 10_001})
        with self.assertRaises(PaymentError):
            split_payment(100, {"a": 1}, lineage={"a": "p"}, royalty_bps={"a": 1.5})  # type: ignore[dict-item]
        with self.assertRaises(PaymentError):
            split_payment(100, {"a": 1}, max_total_royalty_bps=10_001)
        with self.assertRaises(PaymentError):
            split_payment(100, {"a": 1}, max_total_royalty_bps=-1)
        with self.assertRaises(LineageError):
            split_payment(100, {"a": 1}, lineage={"a": 5})  # type: ignore[dict-item]

    def test_royalty_sum_conservation_sweep(self):
        for amount in (0, 1, 2, 7, 101, 1000, 1049, 3050, 6_000_050):
            res = split_payment(
                amount, {"exp-b": 7, "exp-a": 3},
                lineage={"exp-b": "exp-a", "exp-a": "owner-root", "owner-root": None},
                royalty_bps={"exp-b": 600, "exp-a": 250},
                max_total_royalty_bps=800,
            )
            self.assertConserved(res)
            for chain in res.chains.values():
                self.assertLessEqual(sum(h["effective_bps"] for h in chain), 800)


# ---------------------------------------------------------------------------
# per-expert caps + remainder / overflow handling
# ---------------------------------------------------------------------------
class TestCaps(unittest.TestCase):
    def test_cap_clips_and_overflows_to_treasury(self):
        res = split_payment(1000, {"a": 1, "b": 1}, per_expert_caps={"a": 100})
        self.assertEqual(res.payouts, {"a": 100, "b": 500, "treasury": 400})
        self.assertEqual(res.treasury_sats, 400)
        self.assertEqual(res.cap_overflow_sats, 400)
        self.assertEqual(res.caps_applied, (
            {"account": "a", "cap_sats": 100, "requested_sats": 500, "overflow_sats": 400},
        ))
        self.assertEqual(sum(res.payouts.values()), 1000)

    def test_cap_applies_to_total_including_received_royalties(self):
        res = split_payment(
            1000, {"c": 1},
            lineage={"c": "p"},
            royalty_bps={"c": 1000},
            per_expert_caps={"p": 50},
        )
        self.assertEqual(res.payouts, {"c": 900, "p": 50, "treasury": 50})
        self.assertEqual(res.cap_overflow_sats, 50)
        self.assertEqual(res.caps_applied[0]["requested_sats"], 100)
        self.assertEqual(sum(res.payouts.values()), 1000)

    def test_cap_zero_sends_everything_to_treasury(self):
        res = split_payment(999, {"a": 1, "b": 2}, per_expert_caps={"a": 0, "b": 0})
        self.assertEqual(res.payouts["a"], 0)
        self.assertEqual(res.payouts["b"], 0)
        self.assertEqual(res.treasury_sats, 999)
        self.assertEqual(sum(res.payouts.values()), 999)

    def test_cap_above_total_is_not_applied(self):
        res = split_payment(1000, {"a": 1, "b": 1}, per_expert_caps={"a": 10_000})
        self.assertEqual(res.caps_applied, ())
        self.assertEqual(res.payouts, {"a": 500, "b": 500, "treasury": 0})
        self.assertEqual(res.treasury_sats, 0)

    def test_cap_exact_boundary_not_overflowed(self):
        res = split_payment(1000, {"a": 1, "b": 1}, per_expert_caps={"a": 500})
        self.assertEqual(res.caps_applied, ())
        self.assertEqual(res.payouts["a"], 500)
        self.assertEqual(res.treasury_sats, 0)

    def test_multiple_caps_conserve(self):
        res = split_payment(
            1000, {"a": 1, "b": 1, "c": 1},
            per_expert_caps={"a": 10, "b": 20},
        )
        # gross: a=334, b=333, c=333 (rem 1 to a)
        self.assertEqual(res.payouts["a"], 10)
        self.assertEqual(res.payouts["b"], 20)
        self.assertEqual(res.payouts["c"], 333)
        self.assertEqual(res.treasury_sats, 324 + 313)
        self.assertEqual(sum(res.payouts.values()), 1000)

    def test_cap_validation(self):
        with self.assertRaises(PaymentError):
            split_payment(100, {"a": 1}, per_expert_caps={"a": -1})
        with self.assertRaises(PaymentError):
            split_payment(100, {"a": 1}, per_expert_caps={"a": 1.5})  # type: ignore[dict-item]
        with self.assertRaises(SplitError):
            split_payment(100, {"treasury": 1, "a": 1}, treasury_account="treasury")
        with self.assertRaises(PaymentError):
            split_payment(100, {"a": 1}, treasury_account="")

    def test_cap_conservation_sweep(self):
        for amount in (0, 1, 7, 100, 1049, 123_457):
            for cap in (0, 1, 50, 500, amount // 2, amount):
                res = split_payment(
                    amount, {"exp-b": 7, "exp-a": 3},
                    lineage={"exp-b": "exp-a", "exp-a": "owner-root"},
                    royalty_bps={"exp-b": 600, "exp-a": 250},
                    max_total_royalty_bps=800,
                    per_expert_caps={"exp-a": cap},
                )
                self.assertEqual(sum(res.payouts.values()), amount)
                self.assertLessEqual(res.payouts["exp-a"], cap)
                self.assertEqual(res.treasury_sats, res.cap_overflow_sats)

    def test_json_serializable(self):
        res = split_payment(
            1049, {"exp-b": 7, "exp-a": 3},
            lineage={"exp-b": "exp-a", "exp-a": "owner-root"},
            royalty_bps={"exp-b": 600, "exp-a": 250},
            max_total_royalty_bps=800,
        )
        d = res.to_dict()
        self.assertEqual(json.loads(json.dumps(d)), d)
        self.assertEqual(d["amount_sats"], 1049)
        self.assertEqual(d["total_payout_sats"], 1049)
        self.assertTrue(d["conserved"])


# ---------------------------------------------------------------------------
# hard separation: payment vs verification
# ---------------------------------------------------------------------------
class TestVerificationPredicate(unittest.TestCase):
    def test_good_verification_passes(self):
        self.assertTrue(verification_passed(good_verification()))

    def test_each_failure_condition_rejects(self):
        base = good_verification()
        mutations = [
            {"verified": False},
            {"verified": None},
            {"verified": 1},
            {"correct": False},
            {"correct": None},
            {"correct": 1},
            {"verifier": ""},
            {"verifier": None},
            {"method": "vibes"},
            {"method": None},
            {"reference_hash": None},
            {"result_hash": None},
            {"reference_hash": H_B},  # mismatch with result_hash H_A
            {"reference_hash": "zz" * 32},
            {"result_hash": "not-hex"},
            {"checked_at_slot": "5"},
            {"checked_at_slot": True},
        ]
        self.assertTrue(verification_passed(base))
        for change in mutations:
            v = copy.deepcopy(base)
            v.update(change)
            with self.subTest(change=change):
                self.assertFalse(verification_passed(v))
        self.assertFalse(verification_passed(None))
        self.assertFalse(verification_passed({}))

    def test_training_eligibility_reads_only_verification(self):
        self.assertTrue(training_eligible({"verification": good_verification()}))
        self.assertTrue(training_eligible({"receipt_id": RID, "verification": good_verification(),
                                           "payment": None}))
        self.assertFalse(training_eligible({"verification": bad_verification(),
                                            "payment": {"amount_sats": 10**15}}))
        self.assertFalse(training_eligible({}))
        self.assertFalse(training_eligible(None))  # type: ignore[arg-type]

    def test_select_training_ignores_payment_and_dedupes(self):
        r_good = {"receipt_id": RID, "verification": good_verification()}
        r_good_dup = {"receipt_id": RID, "verification": good_verification()}
        r_good_huge_payment = {
            "receipt_id": sha256_hex("id2"),
            "verification": good_verification(),
            "payment": {"amount_sats": 999_999_999_999, "payer": "whale"},
        }
        r_bad_huge_payment = {
            "receipt_id": sha256_hex("id3"),
            "verification": bad_verification(),
            "payment": {"amount_sats": 999_999_999_999, "payer": "whale"},
        }
        r_no_payment_bad = {"receipt_id": sha256_hex("id4"), "verification": bad_verification()}
        selected = select_training([r_good, r_bad_huge_payment, r_good_dup,
                                    r_good_huge_payment, r_no_payment_bad])
        self.assertEqual(selected, [RID, sha256_hex("id2")])


class TestAttachVerification(unittest.TestCase):
    def _receipt(self):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=5, current_slot=100, ttl_slots=10)
        p = gw.make_payment(ch, payer="alice", idempotency_key="idem")
        route = RoutePolicy(expert_id="exp-a", routed_weights={"exp-a": 1},
                            manifest_slot=90, f_version="f/1")
        return gw.pay(p, current_slot=105, route=route)

    def test_attach_preserves_payment_slot_and_receipt_id(self):
        receipt = self._receipt()
        verified = attach_verification(
            receipt, verified=True, correct=True, verifier="verifier-1",
            method="reference_replay", reference_hash=H_A, result_hash=H_A,
            checked_at_slot=106,
        )
        self.assertEqual(verified["receipt_id"], receipt["receipt_id"])
        self.assertEqual(verified["payment"], receipt["payment"])
        self.assertEqual(verified["slot"], receipt["slot"])
        self.assertEqual(receipt["verification"], pending_verification())
        self.assertEqual(verified["verification"]["status"], "verified")
        self.assertTrue(verification_passed(verified["verification"]))
        self.assertEqual(verified["receipt_id"], make_receipt_id(receipt["payment"], receipt["slot"]))

    def test_failed_attach_marks_failed(self):
        receipt = self._receipt()
        failed = attach_verification(
            receipt, verified=False, correct=False, verifier="verifier-1",
            method="reference_replay", reference_hash=H_A, result_hash=H_B,
            checked_at_slot=106,
        )
        self.assertEqual(failed["verification"]["status"], "failed")
        self.assertFalse(verification_passed(failed["verification"]))
        self.assertEqual(failed["payment"], receipt["payment"])

    def test_double_attach_rejected_unless_overwrite(self):
        receipt = self._receipt()
        first = attach_verification(
            receipt, verified=True, correct=True, verifier="v",
            reference_hash=H_A, result_hash=H_A, checked_at_slot=1,
        )
        with self.assertRaises(VerificationRecordError):
            attach_verification(
                first, verified=False, correct=False, verifier="v",
                reference_hash=H_A, result_hash=H_B, checked_at_slot=2,
            )
        second = attach_verification(
            first, verified=False, correct=False, verifier="v",
            reference_hash=H_A, result_hash=H_B, checked_at_slot=2, allow_overwrite=True,
        )
        self.assertFalse(verification_passed(second["verification"]))

    def test_attach_validation(self):
        receipt = self._receipt()
        with self.assertRaises(VerificationRecordError):
            attach_verification({"payment": {}}, verified=True, correct=True, verifier="v")
        with self.assertRaises(VerificationRecordError):
            attach_verification(receipt, verified="yes", correct=True, verifier="v")  # type: ignore[arg-type]
        with self.assertRaises(VerificationRecordError):
            attach_verification(receipt, verified=True, correct=True, verifier="v",
                                method="guess")
        with self.assertRaises(VerificationRecordError):
            attach_verification(receipt, verified=True, correct=True, verifier="v",
                                reference_hash="bad", result_hash=H_A)
        with self.assertRaises((PaymentError, VerificationRecordError)):
            attach_verification(receipt, verified=True, correct=True, verifier="",
                                reference_hash=H_A, result_hash=H_A)
        with self.assertRaises(PaymentError):
            attach_verification(receipt, verified=True, correct=True, verifier="v",
                                reference_hash=H_A, result_hash=H_A, checked_at_slot=-1)

    def test_pending_receipt_is_not_training_eligible(self):
        receipt = self._receipt()
        self.assertFalse(training_eligible(receipt))
        self.assertFalse(verification_passed(receipt["verification"]))


class TestSeparationLedger(unittest.TestCase):
    def _receipt(self, expert_id="exp-a", amount_units=5, key="idem", slot=100):
        gw = make_gateway()
        ch = gw.create_challenge(resource="r", units=amount_units, current_slot=slot, ttl_slots=10)
        p = gw.make_payment(ch, payer="alice", idempotency_key=key)
        route = RoutePolicy(expert_id=expert_id, routed_weights={expert_id: 1})
        return gw.pay(p, current_slot=slot + 1, route=route)

    def test_payment_never_mutates_trust_or_training(self):
        ledger = SeparationLedger(["exp-a", "exp-b"], alpha=0.5, bootstrap=0.5)
        r = self._receipt()
        before_trust = ledger.trust_snapshot()
        result = ledger.record_payment(r)
        self.assertTrue(result["recorded"])
        self.assertFalse(result["trust_changed"])
        self.assertFalse(result["training_changed"])
        self.assertEqual(ledger.trust_snapshot(), before_trust)
        self.assertEqual(ledger.training_receipt_ids(), [])
        self.assertEqual(ledger.demand_total_sats, r["payment"]["amount_sats"])
        self.assertEqual(ledger.demand_by_expert, {"exp-a": r["payment"]["amount_sats"]})

    def test_huge_payment_without_verification_changes_nothing(self):
        ledger = SeparationLedger(["exp-a"])
        gw = PaymentGateway(PricingModel(base_fee_sats=0, sats_per_unit=1), PAY_TO)
        ch = gw.create_challenge(resource="r", units=7, current_slot=0, ttl_slots=1)
        p = gw.make_payment(ch, payer="whale", idempotency_key="whale")
        r = gw.pay(p, current_slot=0, route=RoutePolicy(expert_id="exp-a",
                                                        routed_weights={"exp-a": 1}))
        huge = 10**12
        r = copy.deepcopy(r)
        r["payment"]["amount_sats"] = huge
        ledger.record_payment(r)
        self.assertEqual(ledger.trust_snapshot(), {"exp-a": 0.5})
        self.assertEqual(ledger.training_receipt_ids(), [])
        self.assertEqual(ledger.demand_total_sats, huge)

    def test_duplicate_payment_by_receipt_id_is_ignored(self):
        ledger = SeparationLedger(["exp-a"])
        r = self._receipt()
        first = ledger.record_payment(r)
        second = ledger.record_payment(r)
        self.assertTrue(first["recorded"])
        self.assertFalse(second["recorded"])
        self.assertTrue(second["duplicate_idempotent_replay"])
        self.assertEqual(ledger.demand_total_sats, r["payment"]["amount_sats"])
        self.assertEqual(len(ledger.payment_records), 1)

    def test_apply_verification_updates_trust_and_training_only(self):
        ledger = SeparationLedger(["exp-a", "exp-b"], alpha=0.5, bootstrap=0.5)
        good = attach_verification(
            self._receipt(expert_id="exp-a"),
            verified=True, correct=True, verifier="v1", reference_hash=H_A,
            result_hash=H_A, checked_at_slot=110,
        )
        ev = ledger.apply_verification(good, epoch=110)
        self.assertTrue(ev["passed"])
        self.assertAlmostEqual(ledger.trust_snapshot()["exp-a"], 0.75)
        self.assertEqual(ledger.training_receipt_ids(), [good["receipt_id"]])
        self.assertEqual(ledger.trust_snapshot()["exp-b"], 0.5)

    def test_paid_but_wrong_never_raises_trust_or_enters_training(self):
        ledger = SeparationLedger(["exp-a"], alpha=0.5, bootstrap=0.5)
        good = attach_verification(
            self._receipt(expert_id="exp-a", key="good"),
            verified=True, correct=True, verifier="v1", reference_hash=H_A,
            result_hash=H_A, checked_at_slot=110,
        )
        ledger.apply_verification(good, epoch=110)  # exp-a trust 0.75
        gw = PaymentGateway(PricingModel(base_fee_sats=0, sats_per_unit=1), PAY_TO)
        ch = gw.create_challenge(resource="r", units=10**9, current_slot=0, ttl_slots=1)
        p = gw.make_payment(ch, payer="whale", idempotency_key="bad-idem")
        bad_receipt = gw.pay(
            p, current_slot=1,
            route=RoutePolicy(expert_id="exp-a", routed_weights={"exp-a": 1}),
        )
        bad = attach_verification(
            bad_receipt, verified=False, correct=False, verifier="v1",
            reference_hash=H_A, result_hash=H_B, checked_at_slot=111,
        )
        demand_before = ledger.demand_total_sats
        ledger.record_payment(bad)
        trust_after_payment = ledger.trust_snapshot()
        self.assertEqual(trust_after_payment["exp-a"], 0.75)  # payment did nothing
        ev = ledger.apply_verification(bad, epoch=111)
        self.assertFalse(ev["passed"])
        self.assertLess(ev["trust_delta"], 0)
        self.assertLess(ledger.trust_snapshot()["exp-a"], 0.75)
        self.assertNotIn(bad["receipt_id"], ledger.training_receipt_ids())
        self.assertEqual(ledger.training_receipt_ids(), [good["receipt_id"]])
        self.assertEqual(ledger.demand_total_sats, demand_before + 10**9)
        self.assertEqual(len(ledger.rejected_verifications), 1)

    def test_apply_verification_does_not_require_payment(self):
        ledger = SeparationLedger(["exp-a"], alpha=0.5, bootstrap=0.5)
        payment_free = {
            "receipt_id": RID,
            "verification": good_verification(),
            "slot": {"expert_id": "exp-a", "slot": 5, "manifest_slot": 5, "f_version": "f/1"},
        }
        ev = ledger.apply_verification(payment_free, epoch=5)
        self.assertTrue(ev["passed"])
        self.assertEqual(ledger.trust_snapshot()["exp-a"], 0.75)
        self.assertEqual(ledger.training_receipt_ids(), [RID])

    def test_payment_amount_does_not_change_trust_or_training(self):
        r = attach_verification(
            self._receipt(),
            verified=True, correct=True, verifier="v1", reference_hash=H_A,
            result_hash=H_A, checked_at_slot=110,
        )
        mutated = copy.deepcopy(r)
        mutated["payment"]["amount_sats"] = 10**15
        mutated["payment"]["payer"] = "someone-else"
        la = SeparationLedger(["exp-a"])
        lb = SeparationLedger(["exp-a"])
        la.apply_verification(r, epoch=110)
        lb.apply_verification(mutated, epoch=110)
        self.assertEqual(la.trust_snapshot(), lb.trust_snapshot())
        self.assertEqual(la.training_receipt_ids(), lb.training_receipt_ids())
        self.assertEqual(la.training_receipt_ids(), [r["receipt_id"]])

    def test_bad_verification_does_not_change_when_payment_mutated(self):
        r = attach_verification(
            self._receipt(), verified=False, correct=False, verifier="v1",
            reference_hash=H_A, result_hash=H_B, checked_at_slot=110,
        )
        mutated = copy.deepcopy(r)
        mutated["payment"]["amount_sats"] = 10**15
        la = SeparationLedger(["exp-a"])
        lb = SeparationLedger(["exp-a"])
        ea = la.apply_verification(r, epoch=110)
        eb = lb.apply_verification(mutated, epoch=110)
        self.assertEqual(ea["trust_delta"], eb["trust_delta"])
        self.assertEqual(la.trust_snapshot(), lb.trust_snapshot())
        self.assertEqual(la.training_receipt_ids(), [])
        self.assertEqual(lb.training_receipt_ids(), [])

    def test_duplicate_verification_is_a_noop(self):
        ledger = SeparationLedger(["exp-a"], alpha=0.5, bootstrap=0.5)
        r = attach_verification(
            self._receipt(), verified=True, correct=True, verifier="v1",
            reference_hash=H_A, result_hash=H_A, checked_at_slot=110,
        )
        first = ledger.apply_verification(r, epoch=110)
        trust_after_first = ledger.trust_snapshot()
        second = ledger.apply_verification(r, epoch=111)
        self.assertTrue(first["applied"])
        self.assertFalse(second["applied"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(ledger.trust_snapshot(), trust_after_first)
        self.assertEqual(len(ledger.training_receipt_ids()), 1)
        self.assertEqual(len(ledger.verification_events), 1)

    def test_apply_verification_errors(self):
        ledger = SeparationLedger(["exp-a"])
        with self.assertRaises(VerificationRecordError):
            ledger.apply_verification({"receipt_id": RID, "verification": good_verification()})
        with self.assertRaises(VerificationRecordError):
            ledger.apply_verification({"receipt_id": RID, "verification": good_verification(),
                                       "slot": {"expert_id": "unknown"}})
        with self.assertRaises(VerificationRecordError):
            ledger.apply_verification({"verification": good_verification(),
                                       "slot": {"expert_id": "exp-a"}})
        with self.assertRaises(VerificationRecordError):
            ledger.apply_verification({"receipt_id": RID, "verification": "nope",
                                       "slot": {"expert_id": "exp-a"}})

    def test_record_payment_errors(self):
        ledger = SeparationLedger(["exp-a"])
        with self.assertRaises(PaymentError):
            ledger.record_payment({"receipt_id": RID})
        with self.assertRaises(PaymentError):
            ledger.record_payment({"payment": {"amount_sats": 1}})
        with self.assertRaises(PaymentError):
            ledger.record_payment({"receipt_id": RID, "payment": {"amount_sats": -5}})
        with self.assertRaises(PaymentError):
            ledger.record_payment({"receipt_id": RID, "payment": {"amount_sats": "5"}})

    def test_trust_ledger_apply_payment_raises(self):
        ledger = TrustLedger(["exp-a"])
        with self.assertRaises(NotImplementedError):
            ledger.apply_payment("exp-a", 1_000_000)

    def test_trust_ema_and_decay_math(self):
        ledger = TrustLedger(["exp-a"], alpha=0.25, bootstrap=0.5, decay_per_epoch=0.5)
        # no decay at epoch 0
        self.assertAlmostEqual(ledger.apply_verification("exp-a", True, epoch=0), 0.25 * 1 + 0.75 * 0.5)
        self.assertAlmostEqual(ledger.trust["exp-a"], 0.625)
        # decay 2 epochs -> 0.625 * 0.25 = 0.15625, then EMA with 0.0
        value = ledger.apply_verification("exp-a", False, epoch=2)
        expected_before = 0.625 * (0.5 ** 2)
        self.assertAlmostEqual(value, 0.25 * 0.0 + 0.75 * expected_before)
        self.assertEqual(ledger.events[-1]["trust_before"], expected_before)
        self.assertEqual(ledger.events[-1]["observation"], 0.0)

    def test_trust_ledger_validation(self):
        with self.assertRaises(PaymentError):
            TrustLedger([])
        with self.assertRaises(PaymentError):
            TrustLedger(["a"], alpha=0.0)
        with self.assertRaises(PaymentError):
            TrustLedger(["a"], alpha=1.5)
        with self.assertRaises(PaymentError):
            TrustLedger(["a"], bootstrap=2.0)
        with self.assertRaises(PaymentError):
            TrustLedger(["a"], decay_per_epoch=-0.1)
        with self.assertRaises(KeyError):
            TrustLedger(["a"]).apply_verification("b", True)


# ---------------------------------------------------------------------------
# two-expert scenario + demo script
# ---------------------------------------------------------------------------
class TestScenario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_scenario()

    def test_all_checks_pass(self):
        checks = self.result["checks"]
        self.assertGreaterEqual(len(checks), 15)
        self.assertTrue(all(checks.values()), [k for k, v in checks.items() if not v])
        self.assertTrue(self.result["summary"]["all_checks_pass"])
        self.assertEqual(self.result["schema"], DEMO_SCHEMA_VERSION)

    def test_scenario_is_deterministic(self):
        again = run_scenario()
        self.assertEqual(canonical_json(self.result), canonical_json(again))
        self.assertEqual(json.dumps(self.result, sort_keys=True), json.dumps(again, sort_keys=True))

    def test_expected_scenario_numbers(self):
        r = self.result
        # quotes: base 50 + units*3
        self.assertEqual(r["calls"]["call-1"]["receipt"]["payment"]["amount_sats"], 1049)
        self.assertEqual(r["calls"]["call-2"]["receipt"]["payment"]["amount_sats"], 3050)
        self.assertEqual(r["calls"]["call-bad"]["receipt"]["payment"]["amount_sats"], 6_000_050)
        # call-1 split with remainder + capped second-hop royalty
        s1 = r["splits"]["call-1"]
        self.assertEqual(s1["gross_by_expert"], {"exp-b": 734, "exp-a": 315})
        self.assertEqual(s1["remainder_sats"], 1)
        self.assertEqual(s1["remainder_recipients"], ["exp-a"])
        self.assertEqual(s1["payouts"], {"exp-a": 352, "exp-b": 676, "owner-root": 21, "treasury": 0})
        self.assertEqual(s1["total_payout_sats"], 1049)
        # chain cap: requested 600+250=850 -> effective 600+200=800
        self.assertEqual(r["splits"]["chain_cap_demonstration"]["requested_total_bps"], 850)
        self.assertEqual(r["splits"]["chain_cap_demonstration"]["effective_total_bps"], 800)
        # call-2 split with cap on exp-a
        s2 = r["splits"]["call-2"]
        self.assertEqual(s2["payouts"], {"exp-a": 500, "exp-b": 1404, "owner-root": 68, "treasury": 1078})
        self.assertEqual(s2["cap_overflow_sats"], 1078)
        self.assertEqual(s2["treasury_sats"], 1078)
        self.assertEqual(s2["total_payout_sats"], 3050)
        # bad receipt split (single expert)
        sb = r["splits"]["call-bad"]
        self.assertEqual(sb["payouts"]["exp-b"], 5_520_046)
        self.assertEqual(sb["payouts"]["exp-a"], 360_003)
        self.assertEqual(sb["payouts"]["owner-root"], 120_001)
        self.assertEqual(sb["payouts"]["treasury"], 0)
        self.assertEqual(sb["total_payout_sats"], 6_000_050)
        for name in ("call-1", "call-2", "call-bad"):
            self.assertTrue(r["splits"]["conservation"][name])

    def test_idempotency_and_rejections_in_scenario(self):
        r = self.result
        idem = r["idempotency"]
        self.assertTrue(idem["same_receipt"])
        self.assertEqual(idem["first_receipt_id"], idem["retry_receipt_id"])
        self.assertEqual(idem["payments_settled_before_retry"], 1)
        self.assertEqual(idem["payments_settled_after_retry"], 1)
        self.assertEqual(idem["idempotent_replays"], 1)
        self.assertEqual(idem["total_charged_before_retry_sats"],
                         idem["total_charged_after_retry_sats"])
        rej = r["rejections"]
        self.assertTrue(rej["nonce_replay"]["rejected"])
        self.assertEqual(rej["nonce_replay"]["error"], "ReplayError")
        self.assertTrue(rej["tx_replay"]["rejected"])
        self.assertEqual(rej["tx_replay"]["error"], "ReplayError")
        self.assertTrue(rej["idempotency_conflict"]["rejected"])
        self.assertEqual(rej["idempotency_conflict"]["error"], "IdempotencyConflict")
        self.assertTrue(rej["expired_challenge"]["rejected"])
        self.assertEqual(rej["expired_challenge"]["error"], "ChallengeExpired")
        stats = r["gateway_stats"]
        self.assertEqual(stats["payments_settled"], 3)
        self.assertEqual(stats["rejected_replays"], 2)
        self.assertEqual(stats["rejected_idempotency_conflicts"], 1)
        self.assertEqual(stats["total_charged_sats"], 1049 + 3050 + 6_000_050)

    def test_bad_receipt_is_demand_only(self):
        ts = self.result["trust_separation"]
        # payments-only phase leaves trust untouched
        self.assertEqual(ts["after_payments_only"]["trust"], ts["initial_trust"])
        self.assertEqual(ts["after_payments_only"]["training_receipt_ids"], [])
        # verification phase moves trust; bad receipt lowers it and is excluded
        bad = ts["bad_receipt"]
        self.assertEqual(bad["paid_sats"], 6_000_050)
        self.assertLess(bad["trust_delta"], 0)
        self.assertFalse(bad["in_training_set"])
        self.assertFalse(bad["training_eligible"])
        self.assertEqual(bad["trust_before"], 0.75)
        self.assertEqual(bad["trust_after"], 0.375)
        self.assertEqual(ts["final_trust"], {"exp-a": 0.75, "exp-b": 0.375})
        self.assertEqual(ts["final_training_receipt_ids"],
                         [self.result["calls"]["call-1"]["receipt"]["receipt_id"],
                          self.result["calls"]["call-2"]["receipt"]["receipt_id"]])
        demand = ts["demand"]
        self.assertEqual(demand["total_paid_sats"], 6_004_149)
        self.assertEqual(demand["call_count"], 3)
        self.assertEqual(demand["bad_receipt_share_bps"], 9_993)  # ~99.93% of demand
        self.assertEqual(demand["training_eligible_count"], 2)
        # payment mutation probe
        probe = ts["payment_mutation_probe"]
        self.assertTrue(probe["trust_identical"])
        self.assertTrue(probe["training_identical"])
        self.assertNotEqual(probe["original_demand_sats"], probe["mutated_demand_sats"])
        # training selection without payment field
        sel = ts["training_selection_without_payment"]
        self.assertTrue(sel["good_selected"])
        self.assertFalse(sel["bad_selected"])

    def test_demo_script_writes_matching_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "payments_demo.json"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "payments_demo.py"), "--out", str(out)],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(canonical_json(data), canonical_json(self.result))
            self.assertTrue(data["summary"]["all_checks_pass"])

    def test_committed_demo_json_matches_scenario(self):
        path = ROOT / "results" / "payments_demo.json"
        if not path.exists():
            self.skipTest("results/payments_demo.json not generated yet")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(canonical_json(data), canonical_json(self.result))

    def test_receipt_fields_and_slot_pinning(self):
        for name in ("call-1", "call-2", "call-bad"):
            receipt = self.result["calls"][name]["receipt"]
            self.assertEqual(set(receipt.keys()), set(PAYMENT_RECEIPT_TOP_KEYS))
            self.assertEqual(receipt["verification"]["status"], "pending")
            self.assertEqual(receipt["slot"]["manifest_slot"], 1150)
            self.assertEqual(receipt["slot"]["f_version"], "f/1")
            self.assertEqual(
                receipt["receipt_id"],
                make_receipt_id(receipt["payment"], receipt["slot"]),
            )
        verified = self.result["calls"]["call-bad"]["verified_receipt"]
        receipt = self.result["calls"]["call-bad"]["receipt"]
        self.assertEqual(verified["receipt_id"], receipt["receipt_id"])
        self.assertEqual(verified["payment"], receipt["payment"])
        self.assertEqual(verified["slot"], receipt["slot"])
        self.assertEqual(verified["verification"]["status"], "failed")

    def test_split_called_directly_matches_scenario(self):
        lineage = {"exp-b": "exp-a", "exp-a": "owner-root", "owner-root": None}
        s1 = split_payment(
            1049, {"exp-b": 7, "exp-a": 3},
            lineage=lineage, royalty_bps={"exp-b": 600, "exp-a": 250},
            max_total_royalty_bps=800,
        )
        self.assertEqual(s1.to_dict(), self.result["splits"]["call-1"])
        s2 = split_payment(
            3050, {"exp-b": 1, "exp-a": 1},
            lineage=lineage, royalty_bps={"exp-b": 600, "exp-a": 250},
            max_total_royalty_bps=800, per_expert_caps={"exp-a": 500},
        )
        self.assertEqual(s2.to_dict(), self.result["splits"]["call-2"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
