"""Tests for swarm.bribe_v09 (SPEC v0.9 §2.9 items 7-13).

Run with:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_bribe_v09 -v
"""
from __future__ import annotations

import hashlib
import itertools
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.bribe_v09 import (  # noqa: E402
    ANCHOR_WINDOW_SLOTS,
    AUDIT_RATE_DEFAULT,
    CHALLENGE_WINDOW_W,
    COMMITTEE_N,
    COMMITTEE_T,
    D,
    FEE_REF_WINDOW_SLOTS,
    KAPPA,
    PINNED_KERNEL_ID,
    WEIGHT_TOLERANCE_INT16,
    AnchorBatch,
    BeaconError,
    CborError,
    CommitteePending,
    CommitteeVRF,
    ConflictGraph,
    ConflictGraphError,
    DomainListingRefused,
    FeeRecord,
    NoEligibleVerifier,
    OnChainStakeProgram,
    PinnedReferenceKernel,
    ReplayRequest,
    SignedReceipt,
    SigningKey,
    StakeLedger,
    TraceError,
    apply_tolerance_noise,
    audit_fraction,
    audit_ticket,
    build_anchor_batch,
    cbor_decode,
    cbor_encode,
    canonical_trace,
    catch_probability,
    calls_for_confidence,
    check_inclusion,
    check_withdrawal,
    combine_beacon_seed,
    compare_traces,
    compute_stake_requirement,
    derive_beacon,
    evaluate_domain_listing,
    is_audited,
    make_honest_trace,
    median_fee_ref,
    min_withdrawal_cooldown,
    mock_slot_hash,
    owner_node,
    prove_withholding,
    receipt_hash,
    select_audited_receipts,
    settle_payment,
    sign_receipt,
    simulate_catch_times,
    simulate_honest_node,
    slash_covering_verifier,
    slot_hash_seed,
    trace_cbor,
    trace_hash,
    verify_receipt_signature,
    verify_trace_replay,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def make_trace(slot=42, f_version="f1", request_id="req-1", pool="pool-a"):
    return {
        "f_version": f_version,
        "slot": slot,
        "request_id": request_id,
        "pool": pool,
        "node_set": ["node-a", "node-b"],
        "chunks": [
            {
                "chunk_idx": 0,
                "layers": [
                    {"layer": 0, "experts": ["exp-a", "exp-b"], "weights": [20000, 12767]},
                    {"layer": 1, "experts": ["exp-b", "exp-c"], "weights": [10000, 22767]},
                ],
            },
            {
                "chunk_idx": 1,
                "layers": [
                    {"layer": 0, "experts": ["exp-c"], "weights": [32767]},
                ],
            },
        ],
    }


def make_signed_receipt(
    node_seed="node-seed-1",
    node_id="node-a",
    receipt_id="r-1",
    served_slot=1000,
    fee_sol=0.002,
    domain="solana-idl",
):
    key = SigningKey(node_seed)
    rec = SignedReceipt(
        receipt_id=receipt_id,
        node_id=node_id,
        domain=domain,
        served_slot=served_slot,
        fee_sol=fee_sol,
        trace_hash=trace_hash(make_trace(slot=served_slot)),
        request_id="req-1",
        pool="pool-a",
    )
    return sign_receipt(rec, key)


def make_replay_request(request_id="req-1", slot=42, pool="pool-a"):
    return ReplayRequest(
        f_version="f1",
        slot=slot,
        request_id=request_id,
        pool=pool,
        node_set=("node-a",),
        candidate_experts=("exp-a", "exp-b", "exp-c"),
        top_k=2,
    )


# ---------------------------------------------------------------------------
# Item 7: Beacon
# ---------------------------------------------------------------------------

class TestBeacon(unittest.TestCase):
    def setUp(self):
        self.anchor = 1000
        self.target = self.anchor + D
        self.slot_hashes = {
            self.anchor: mock_slot_hash(self.anchor, b"anchor-slot"),
            self.target: mock_slot_hash(self.target, b"target-slot"),
            self.target + 1: mock_slot_hash(self.target + 1, b"next-slot"),
        }
        self.vrf = CommitteeVRF()

    def test_seed_uses_slot_hash_at_anchor_plus_D(self):
        revs = self.vrf.reveals([0, 1, 2])
        b = derive_beacon(self.anchor, self.slot_hashes, revs, committee_vrf=self.vrf)
        self.assertEqual(b.status, "committee")
        self.assertEqual(b.target_slot, self.anchor + D)
        self.assertEqual(b.deadline_slot, self.anchor + 2 * D)
        self.assertEqual(b.slot_hash, self.slot_hashes[self.target])
        self.assertEqual(b.slot_seed, slot_hash_seed(self.slot_hashes[self.target]))
        self.assertEqual(
            b.seed, combine_beacon_seed(self.slot_hashes[self.target], b.vrf_output)
        )
        # Changing the anchor slot hash or next slot hash must not change the seed.
        sh2 = dict(self.slot_hashes)
        sh2[self.anchor] = mock_slot_hash(self.anchor, b"other-anchor")
        sh2[self.target + 1] = mock_slot_hash(self.target + 1, b"other-next")
        b2 = derive_beacon(self.anchor, sh2, revs, committee_vrf=self.vrf)
        self.assertEqual(b.seed, b2.seed)
        # Changing the target slot hash must change the seed.
        sh3 = dict(self.slot_hashes)
        sh3[self.target] = mock_slot_hash(self.target, b"other-target")
        b3 = derive_beacon(self.anchor, sh3, revs, committee_vrf=self.vrf)
        self.assertNotEqual(b.seed, b3.seed)

    def test_committee_any_t_of_5_shares_reveal_same_output(self):
        members = list(range(COMMITTEE_N))
        context = slot_hash_seed(self.slot_hashes[self.target])
        outputs = set()
        secrets = set()
        for subset in itertools.combinations(members, COMMITTEE_T):
            revs = self.vrf.reveals(subset)
            out = self.vrf.output(context, revs)
            outputs.add(out)
            secrets.add(self.vrf.reconstruct_secret(revs))
        self.assertEqual(len(outputs), 1)
        self.assertEqual(secrets, {self.vrf.secret})
        # Every 3-member subset yields the same beacon seed.
        seeds = {
            derive_beacon(
                self.anchor, self.slot_hashes, self.vrf.reveals(subset), committee_vrf=self.vrf
            ).seed
            for subset in itertools.combinations(members, COMMITTEE_T)
        }
        self.assertEqual(len(seeds), 1)

    def test_fewer_than_t_shares_insufficient(self):
        revs = self.vrf.reveals([0, 1])
        with self.assertRaises(BeaconError):
            self.vrf.reconstruct_secret(revs)
        # Before the 2D deadline the beacon is pending, not silently weak.
        with self.assertRaises(CommitteePending) as ctx:
            derive_beacon(
                self.anchor,
                self.slot_hashes,
                revs,
                now_slot=self.anchor + 2 * D - 1,
                committee_vrf=self.vrf,
            )
        self.assertEqual(ctx.exception.reveals, 2)

    def test_duplicate_or_bogus_shares_do_not_count(self):
        revs = self.vrf.reveals([0, 1])
        dup = list(revs) + [dict(revs[0])]
        bogus = dict(self.vrf.reveal(4))
        bogus["y"] = (bogus["y"] + 1) % (2 ** 255 - 19)
        with self.assertRaises(CommitteePending):
            derive_beacon(
                self.anchor,
                self.slot_hashes,
                dup + [bogus],
                now_slot=self.anchor + 2 * D - 1,
                committee_vrf=self.vrf,
            )

    def test_stall_past_2D_falls_back_to_slot_hash_and_doubles_p_audit(self):
        revs = self.vrf.reveals([0, 1])  # only 2 < t
        fb = derive_beacon(
            self.anchor,
            self.slot_hashes,
            revs,
            now_slot=self.anchor + 2 * D,
            committee_vrf=self.vrf,
            p_audit=0.01,
        )
        self.assertEqual(fb.status, "fallback")
        self.assertEqual(fb.seed, slot_hash_seed(self.slot_hashes[self.target]))
        self.assertEqual(fb.vrf_output, None)
        self.assertEqual(fb.p_audit_configured, 0.01)
        self.assertEqual(fb.p_audit_effective, 0.02)
        self.assertIn("stalled_past_2D", fb.reason)
        # No reveals at all also falls back at the deadline.
        fb0 = derive_beacon(
            self.anchor,
            self.slot_hashes,
            [],
            now_slot=self.anchor + 2 * D + 5,
            committee_vrf=self.vrf,
        )
        self.assertEqual(fb0.status, "fallback")
        self.assertEqual(fb0.reveals_count, 0)
        # Doubling is capped at 1.0.
        fbcap = derive_beacon(
            self.anchor,
            self.slot_hashes,
            [],
            now_slot=self.anchor + 2 * D + 5,
            committee_vrf=self.vrf,
            p_audit=0.75,
        )
        self.assertEqual(fbcap.p_audit_effective, 1.0)

    def test_committee_reveal_before_deadline_keeps_p_audit(self):
        revs = self.vrf.reveals([0, 1, 2])
        b = derive_beacon(
            self.anchor,
            self.slot_hashes,
            revs,
            now_slot=self.anchor + 2 * D + 100,
            committee_vrf=self.vrf,
            p_audit=0.10,
        )
        self.assertEqual(b.status, "committee")
        self.assertEqual(b.p_audit_effective, 0.10)

    def test_missing_unfinalized_slot_hash_raises(self):
        with self.assertRaises(BeaconError):
            derive_beacon(
                self.anchor,
                {self.anchor: self.slot_hashes[self.anchor]},
                self.vrf.reveals([0, 1, 2]),
                committee_vrf=self.vrf,
            )

    def test_audit_selection_deterministic_order_independent(self):
        seed = derive_beacon(
            self.anchor, self.slot_hashes, self.vrf.reveals([0, 1, 2]), committee_vrf=self.vrf
        ).seed
        ids = [f"receipt-{i}" for i in range(5000)]
        chosen = select_audited_receipts(ids, seed, 0.01)
        rev = select_audited_receipts(list(reversed(ids)), seed, 0.01)
        self.assertEqual(chosen, rev)
        # p_audit = 1% -> roughly 50 of 5000; deterministic exact sanity range.
        self.assertGreater(len(chosen), 20)
        self.assertLess(len(chosen), 90)
        self.assertEqual(
            all(is_audited(r, seed, 0.01) for r in chosen), True
        )
        self.assertEqual(audit_ticket("r", seed), audit_ticket("r", seed))
        self.assertTrue(0.0 <= audit_fraction("r", seed) <= 1.0)


# ---------------------------------------------------------------------------
# Items 8 & 9: Stake sizing and lockup
# ---------------------------------------------------------------------------

class TestStakeSizing(unittest.TestCase):
    def setUp(self):
        self.now = 10_000_000
        self.records = [
            # inside 7d window, domain A
            FeeRecord("r1", "dom-a", 0.001, 9_900_000, self.now - 100),
            FeeRecord("r2", "dom-a", 0.003, 9_900_100, self.now - 500),
            FeeRecord("r3", "dom-a", 0.002, 9_900_200, self.now - 1000),
            # even-count median check: add 0.010 -> median (0.002+0.003)/2 = 0.0025
            FeeRecord("r4", "dom-a", 0.010, 9_900_300, self.now - 2000),
            # other domain
            FeeRecord("r5", "dom-b", 0.050, 9_900_000, self.now - 100),
            # unanchored -> excluded
            FeeRecord("r6", "dom-a", 0.500, 9_900_400, None, anchored=False),
            # anchored too old (> 7d) -> excluded
            FeeRecord("r7", "dom-a", 9.0, self.now - FEE_REF_WINDOW_SLOTS - 1, self.now - FEE_REF_WINDOW_SLOTS - 1),
            # anchored in future -> excluded
            FeeRecord("r8", "dom-a", 9.0, self.now + 10, self.now + 10),
        ]

    def test_fee_ref_is_median_of_7d_anchored_receipts(self):
        fee = median_fee_ref(self.records, "dom-a", self.now)
        # included: 0.001, 0.003, 0.002, 0.010 -> median 0.0025
        self.assertAlmostEqual(fee, 0.0025, places=12)
        self.assertAlmostEqual(median_fee_ref(self.records, "dom-b", self.now), 0.05)
        self.assertIsNone(median_fee_ref(self.records, "dom-missing", self.now))
        # Exactly at the 7-day boundary is included (inclusive).
        boundary = FeeRecord("rb", "dom-bound", 0.007, self.now - FEE_REF_WINDOW_SLOTS, self.now - FEE_REF_WINDOW_SLOTS)
        self.assertAlmostEqual(median_fee_ref([boundary], "dom-bound", self.now), 0.007)

    def test_kappa_50_kickback_cap_and_2x_slot_margin(self):
        req = compute_stake_requirement(
            self.records, "dom-a", self.now, p_audit=0.01, concurrent_request_slots=1
        )
        self.assertEqual(req.kappa, 50.0)
        self.assertAlmostEqual(req.fee_ref_sol, 0.0025)
        self.assertAlmostEqual(req.kickback_cap_sol, 50 * 0.0025)  # 0.125 SOL
        self.assertAlmostEqual(req.required_stake_sol, 0.125 / 0.01 * 2)  # 25 SOL
        self.assertEqual(req.required_stake_lamports, 25_000_000_000)
        # Per concurrent request slot multiplier.
        req3 = compute_stake_requirement(
            self.records, "dom-a", self.now, p_audit=0.01, concurrent_request_slots=3
        )
        self.assertAlmostEqual(req3.required_stake_sol, 75.0)
        # Higher audit rate lowers required stake.
        req_hi = compute_stake_requirement(
            self.records, "dom-a", self.now, p_audit=0.10
        )
        self.assertAlmostEqual(req_hi.required_stake_sol, 2.5)
        self.assertAlmostEqual(req_hi.kickback_cap_sol, 50 * 0.0025)
        # Rule-fork raises kappa per domain.
        req_k = compute_stake_requirement(
            self.records, "dom-a", self.now, p_audit=0.01, kappa=100
        )
        self.assertAlmostEqual(req_k.kickback_cap_sol, 0.25)
        self.assertAlmostEqual(req_k.required_stake_sol, 50.0)

    def test_domain_refused_without_both_fee_ref_and_p_audit(self):
        no_fee = evaluate_domain_listing([], "dom-empty", self.now, p_audit=0.01)
        self.assertFalse(no_fee["listed"])
        self.assertEqual(no_fee["missing"], ["fee_ref"])
        self.assertIn("fee_ref", no_fee["reason"])
        no_p = evaluate_domain_listing(self.records, "dom-a", self.now, p_audit=None)
        self.assertFalse(no_p["listed"])
        self.assertEqual(no_p["missing"], ["p_audit"])
        both = evaluate_domain_listing([], "dom-empty", self.now, p_audit=None)
        self.assertFalse(both["listed"])
        self.assertEqual(both["missing"], ["p_audit", "fee_ref"])
        ok = evaluate_domain_listing(self.records, "dom-a", self.now, p_audit=0.01)
        self.assertTrue(ok["listed"])
        self.assertAlmostEqual(ok["requirement"]["required_stake_sol"], 25.0)
        with self.assertRaises(DomainListingRefused):
            compute_stake_requirement([], "dom-empty", self.now, p_audit=0.01)
        with self.assertRaises(DomainListingRefused):
            compute_stake_requirement(self.records, "dom-a", self.now, p_audit=None)

    def test_onchain_stake_program_values_sol_at_anchor_slot(self):
        prog = OnChainStakeProgram()
        anchor = 5000
        prog.set_stake("node-a", 10.0, anchor - 100)
        prog.set_stake("node-a", 40.0, anchor)          # effective at anchor
        prog.set_stake("node-a", 99.0, anchor + 1)      # after anchor, ignored
        prog.set_stake("node-b", 5.0, anchor - 10)
        local_records = [
            FeeRecord("l1", "dom-a", 0.001, anchor - 100, anchor - 50),
            FeeRecord("l2", "dom-a", 0.002, anchor - 200, anchor - 20),
            FeeRecord("l3", "dom-a", 0.003, anchor - 300, anchor),
        ]
        req = compute_stake_requirement(local_records, "dom-a", anchor, p_audit=0.01)
        self.assertEqual(prog.stake_at("node-a", anchor), 40.0)
        self.assertEqual(prog.stake_at("node-b", anchor), 5.0)
        self.assertEqual(prog.stake_at("unknown", anchor), 0.0)
        res_a = prog.meets_requirement("node-a", req)
        self.assertTrue(res_a["meets"])
        self.assertEqual(res_a["stake_sol_at_anchor"], 40.0)
        res_b = prog.meets_requirement("node-b", req)
        self.assertFalse(res_b["meets"])
        self.assertAlmostEqual(res_b["shortfall_sol"], 15.0)
        # Required stake scales with concurrent slots, so node-a fails at 3 slots.
        req3 = compute_stake_requirement(
            local_records, "dom-a", anchor, p_audit=0.01, concurrent_request_slots=3
        )
        self.assertFalse(prog.meets_requirement("node-a", req3)["meets"])

    def test_withdrawal_cooldown_W_plus_2D_plus_anchor_window(self):
        req = min_withdrawal_cooldown()
        self.assertEqual(req, CHALLENGE_WINDOW_W + 2 * D + ANCHOR_WINDOW_SLOTS)
        self.assertEqual(req, 150 + 64 + 150)
        self.assertEqual(req, 364)
        below = check_withdrawal(1000, 1000 + 363, 363)
        self.assertFalse(below["allowed"])
        self.assertEqual(below["reason"], "cooldown_below_min")
        locked = check_withdrawal(1000, 1000 + 363, req)
        self.assertFalse(locked["allowed"])
        self.assertEqual(locked["reason"], "locked")
        self.assertEqual(locked["unlock_slot"], 1364)
        open_ = check_withdrawal(1000, 1000 + 364, req)
        self.assertTrue(open_["allowed"])
        self.assertEqual(open_["reason"], "cooldown_elapsed_and_ge_min")
        # On-chain program enforces the same minimum.
        prog = OnChainStakeProgram()
        prog.set_cooldown("node-a", 363)
        with self.assertRaises(DomainListingRefused):
            prog.request_withdrawal("node-a", 1000)
        prog.set_cooldown("node-a", 364)
        r = prog.request_withdrawal("node-a", 1000)
        self.assertEqual(r["unlock_slot"], 1364)
        self.assertFalse(prog.withdrawal_status("node-a", 1363)["allowed"])
        self.assertTrue(prog.withdrawal_status("node-a", 1364)["allowed"])
        with self.assertRaises(DomainListingRefused):
            prog2 = OnChainStakeProgram()
            prog2.request_withdrawal("node-x", 1000)


# ---------------------------------------------------------------------------
# Item 10: Inclusion / withholding
# ---------------------------------------------------------------------------

class TestInclusionWithholding(unittest.TestCase):
    def test_sign_and_verify_receipt(self):
        rec = make_signed_receipt()
        self.assertTrue(verify_receipt_signature(rec))
        tampered = SignedReceipt(**{**rec.__dict__, "fee_sol": rec.fee_sol + 1.0})
        self.assertFalse(verify_receipt_signature(tampered))
        self.assertNotEqual(receipt_hash(rec), receipt_hash(tampered))

    def test_inclusion_only_within_one_anchor_window(self):
        rec = make_signed_receipt(served_slot=1000)
        rh = receipt_hash(rec)
        batch_ok = build_anchor_batch(1000 + ANCHOR_WINDOW_SLOTS, [rec])
        self.assertTrue(batch_ok.verify())
        self.assertIn(rhash := rh, batch_ok.receipt_hashes)
        self.assertEqual(rhash, receipt_hash(rec))
        inc = check_inclusion(rec, [batch_ok])
        self.assertTrue(inc["valid"])
        self.assertEqual(inc["anchor_slot"], 1150)
        self.assertEqual(inc["delay_slots"], 150)
        self.assertEqual(inc["reason"], "included_within_one_anchor_window")
        # Same window edge inclusive; 151 slots late invalid.
        batch_late = build_anchor_batch(1000 + ANCHOR_WINDOW_SLOTS + 1, [rec])
        inc_late = check_inclusion(rec, [batch_late])
        self.assertFalse(inc_late["valid"])
        self.assertEqual(inc_late["reason"], "anchored_late")
        # Anchor before serving invalid.
        batch_early = build_anchor_batch(999, [rec])
        self.assertFalse(check_inclusion(rec, [batch_early])["valid"])
        # Unfinalized batch invalid.
        batch_unfin = build_anchor_batch(1100, [rec], finalized=False)
        inc_unfin = check_inclusion(rec, [batch_unfin])
        self.assertFalse(inc_unfin["valid"])
        self.assertEqual(inc_unfin["reason"], "not_finalized")
        # Missing receipt invalid.
        other = make_signed_receipt(receipt_id="r-other")
        batch_other = build_anchor_batch(1100, [other])
        inc_missing = check_inclusion(rec, [batch_other])
        self.assertFalse(inc_missing["valid"])
        self.assertEqual(inc_missing["reason"], "not_anchored")
        # Invalid signature invalid even if the hash is anchored.
        bad = SignedReceipt(**{**rec.__dict__, "signature": "00" * 64})
        self.assertEqual(check_inclusion(bad, [batch_ok])["reason"], "invalid_signature")

    def test_withholding_proof_slashes_node_and_forfeits_fee(self):
        rec = make_signed_receipt(served_slot=1000, fee_sol=0.004)
        ledger = StakeLedger({rec.node_id: 25.0})
        # Window still open: no proof yet.
        early = prove_withholding(rec, [], 1000 + ANCHOR_WINDOW_SLOTS, ledger=ledger)
        self.assertFalse(early["withholding"])
        self.assertEqual(early["reason"], "anchor_window_still_open")
        self.assertEqual(ledger.stake(rec.node_id), 25.0)
        # Past the window with no anchored batch: proof.
        wh = prove_withholding(rec, [], 1000 + ANCHOR_WINDOW_SLOTS + 1, ledger=ledger)
        self.assertTrue(wh["withholding"])
        self.assertTrue(wh["slashed"])
        self.assertEqual(wh["fee_forfeited_sol"], 0.004)
        self.assertEqual(ledger.stake(rec.node_id), 0.0)
        self.assertEqual(ledger.trust(rec.node_id), 0.0)
        self.assertEqual(ledger.forfeited_fee_sol, 0.004)
        # Re-proving the same withholding event is idempotent.
        wh2 = prove_withholding(rec, [], 1000 + ANCHOR_WINDOW_SLOTS + 10, ledger=ledger)
        self.assertTrue(wh2["withholding"])
        self.assertFalse(wh2["slashed"])
        self.assertEqual(len(ledger.events), 1)
        self.assertEqual(ledger.forfeited_fee_sol, 0.004)

    def test_signed_unanchored_forgery_cannot_slash(self):
        rec = make_signed_receipt(served_slot=1000)
        rec.signature = "ff" * 64
        ledger = StakeLedger({rec.node_id: 25.0})
        res = prove_withholding(rec, [], 5000, ledger=ledger)
        self.assertFalse(res["withholding"])
        self.assertEqual(res["reason"], "invalid_signature")
        self.assertEqual(ledger.stake(rec.node_id), 25.0)

    def test_payment_settles_only_against_anchored_receipt(self):
        rec = make_signed_receipt(served_slot=1000, fee_sol=0.002)
        ledger = StakeLedger({rec.node_id: 25.0})
        # Anchored case: paid.
        batch = build_anchor_batch(1100, [rec])
        paid = settle_payment(rec, [batch], 1200, ledger)
        self.assertTrue(paid["settled"])
        self.assertEqual(paid["paid_sol"], 0.002)
        self.assertEqual(ledger.paid_fee_sol, 0.002)
        self.assertEqual(ledger.stake(rec.node_id), 25.0)
        # Withheld case: no payment, fee forfeited, node slashed.
        ledger2 = StakeLedger({rec.node_id: 25.0})
        res = settle_payment(rec, [], 1000 + ANCHOR_WINDOW_SLOTS + 1, ledger2)
        self.assertFalse(res["settled"])
        self.assertEqual(res["reason"], "withholding_forfeit")
        self.assertEqual(res["forfeited_fee_sol"], 0.002)
        self.assertTrue(res["slashed"])
        self.assertEqual(ledger2.paid_fee_sol, 0.0)
        self.assertEqual(ledger2.forfeited_fee_sol, 0.002)
        self.assertEqual(ledger2.stake(rec.node_id), 0.0)


# ---------------------------------------------------------------------------
# Item 11: Canonical CBOR trace + pinned reference kernel replay
# ---------------------------------------------------------------------------

class TestCanonicalTrace(unittest.TestCase):
    def test_cbor_rfc8949_core_deterministic_examples(self):
        self.assertEqual(cbor_encode(0), bytes.fromhex("00"))
        self.assertEqual(cbor_encode(23), bytes.fromhex("17"))
        self.assertEqual(cbor_encode(24), bytes.fromhex("1818"))
        self.assertEqual(cbor_encode(1000), bytes.fromhex("1903e8"))
        self.assertEqual(cbor_encode(1_000_000), bytes.fromhex("1a000f4240"))
        self.assertEqual(cbor_encode(-1), bytes.fromhex("20"))
        self.assertEqual(cbor_encode("a"), bytes.fromhex("6161"))
        self.assertEqual(cbor_encode(b""), bytes.fromhex("40"))
        self.assertEqual(cbor_encode([1, 2, 3]), bytes.fromhex("83010203"))
        self.assertEqual(cbor_encode({1: 2, 3: 4}), bytes.fromhex("a201020304"))
        # Map keys sorted by bytewise lexicographic order of encoded keys.
        self.assertEqual(
            cbor_encode({"b": 1, "a": 2}), bytes.fromhex("a2616102616201")
        )
        self.assertEqual(cbor_encode(True), bytes.fromhex("f5"))
        self.assertEqual(cbor_encode(False), bytes.fromhex("f4"))
        self.assertEqual(cbor_encode(None), bytes.fromhex("f6"))
        with self.assertRaises(CborError):
            cbor_encode(1.5)
        # Roundtrip for the supported deterministic subset.
        obj = {"b": [1, -2, "x"], "a": {3: b"\x00\x01", "k": None}}
        self.assertEqual(cbor_decode(cbor_encode(obj)), obj)

    def test_trace_schema_fields_and_validation(self):
        tr = make_trace()
        canon = canonical_trace(tr)
        self.assertEqual(list(canon.keys()), ["f_version", "slot", "request_id", "pool", "node_set", "chunks"])
        # Shuffled input keys produce identical canonical bytes/hash.
        rev = dict(reversed(list(tr.items())))
        self.assertEqual(canonical_trace(rev), canon)
        self.assertEqual(trace_cbor(rev), trace_cbor(tr))
        self.assertEqual(trace_hash(rev), trace_hash(tr))
        self.assertEqual(trace_hash(tr), hashlib.sha256(trace_cbor(tr)).hexdigest())
        # Missing/extra top-level field rejected.
        missing = dict(tr); missing.pop("pool")
        with self.assertRaises(TraceError):
            canonical_trace(missing)
        extra = dict(tr); extra["bogus"] = 1
        with self.assertRaises(TraceError):
            canonical_trace(extra)
        # Nested field order/shape validation.
        bad = make_trace()
        bad["chunks"][0]["layers"][0]["weights"] = [40000, 1]
        with self.assertRaises(TraceError):
            canonical_trace(bad)
        bad2 = make_trace()
        bad2["chunks"][0]["layers"][0]["weights"] = [1]
        with self.assertRaises(TraceError):
            canonical_trace(bad2)
        bad3 = make_trace()
        bad3["chunks"][0]["layers"][0]["weights"] = [1.5, 2.0]
        with self.assertRaises(TraceError):
            canonical_trace(bad3)
        # int16 bounds accepted exactly.
        edge = make_trace()
        edge["chunks"][0]["layers"][0]["weights"] = [-32768, 32767]
        # Six top-level trace fields -> CBOR map header with 6 pairs.
        self.assertEqual(trace_cbor(edge)[0], 0xA6)

    def test_trace_hash_deterministic_and_field_sensitive(self):
        a = make_trace()
        b = make_trace()
        self.assertEqual(trace_hash(a), trace_hash(b))
        for mutate in (
            lambda t: t.__setitem__("slot", 43),
            lambda t: t.__setitem__("f_version", "f2"),
            lambda t: t.__setitem__("request_id", "req-2"),
            lambda t: t.chain_setitem if False else t["node_set"].append("node-c"),
            lambda t: t["chunks"][0]["layers"][0]["weights"].__setitem__(0, 19999),
            lambda t: t["chunks"][0]["layers"][0]["experts"].__setitem__(0, "exp-z"),
        ):
            m = make_trace()
            mutate(m)
            self.assertNotEqual(trace_hash(m), trace_hash(a))

    def test_pinned_reference_kernel_replay_and_tolerance(self):
        req = make_replay_request()
        honest = make_honest_trace(req)
        self.assertEqual(canonical_trace(honest)["request_id"], "req-1")
        res = verify_trace_replay(req, honest)
        self.assertTrue(res["match"])
        self.assertFalse(res["slashable"])
        self.assertEqual(res["kernel_id"], PINNED_KERNEL_ID)
        self.assertEqual(res["reason"], "match_on_pinned_reference_kernel")
        # Tolerance-band noise (within ±1 int16) never slashes.
        noisy = apply_tolerance_noise(honest, "noise-seed", max_delta=WEIGHT_TOLERANCE_INT16)
        self.assertTrue(verify_trace_replay(req, noisy)["match"])
        self.assertFalse(verify_trace_replay(req, noisy)["slashable"])
        # Reference kernel replay is deterministic across calls.
        k = PinnedReferenceKernel()
        self.assertEqual(k.replay(req, honest), k.replay(req, honest))

    def test_replay_mismatch_counts_only_if_reproduced_on_pinned_kernel(self):
        req = make_replay_request()
        honest = make_honest_trace(req)
        # Off-trace expert pick -> deterministic mismatch reproduced on pinned kernel.
        cheat = make_honest_trace(req)
        layer0 = cheat["chunks"][0]["layers"][0]
        alternative = [e for e in req.candidate_experts if e not in layer0["experts"]]
        old_experts = list(layer0["experts"])
        layer0["experts"] = [alternative[0], old_experts[0]]
        layer0["weights"] = [20000, 12767]
        res = verify_trace_replay(req, cheat)
        self.assertFalse(res["match"])
        self.assertTrue(res["slashable"])
        self.assertEqual(res["reason"], "mismatch_reproduced_on_pinned_reference_kernel")
        self.assertTrue(res["reference_reruns_agree"])
        # Weight drift beyond tolerance also reproduces.
        weight_cheat = make_honest_trace(req)
        weight_cheat["chunks"][0]["layers"][0]["weights"][0] += 50
        wres = verify_trace_replay(req, weight_cheat)
        self.assertTrue(wres["slashable"])
        # Boundary: delta == tolerance accepted, delta == tolerance+1 slashable.
        base = make_honest_trace(req)
        w = base["chunks"][0]["layers"][0]["weights"]
        accepted = make_honest_trace(req)
        accepted["chunks"][0]["layers"][0]["weights"][0] = w[0] + WEIGHT_TOLERANCE_INT16
        self.assertFalse(verify_trace_replay(req, accepted)["slashable"])
        rejected = make_honest_trace(req)
        rejected["chunks"][0]["layers"][0]["weights"][0] = w[0] + WEIGHT_TOLERANCE_INT16 + 1
        self.assertTrue(verify_trace_replay(req, rejected)["slashable"])

        # Unpinned kernel: mismatch must NOT count.
        class UnpinnedKernel(PinnedReferenceKernel):
            pinned = False
            kernel_id = "gpu-unpinned"

        res_unpinned = verify_trace_replay(req, cheat, kernel=UnpinnedKernel())
        self.assertFalse(res_unpinned["slashable"])
        self.assertFalse(res_unpinned["match"])
        self.assertEqual(res_unpinned["reason"], "unpinned_kernel_mismatch_does_not_count")

        # Nondeterministic reference kernel: mismatch must NOT count.
        class DriftingKernel(PinnedReferenceKernel):
            kernel_id = "drifting-ref"
            def __init__(self):
                self.i = 0
            def replay(self, request, template):
                self.i += 1
                out = super().replay(request, template)
                if self.i == 1:
                    out["chunks"][0]["layers"][0]["weights"][0] += 5
                return out

        res_drift = verify_trace_replay(req, cheat, kernel=DriftingKernel(), reruns=2)
        self.assertFalse(res_drift["slashable"])
        self.assertEqual(res_drift["reason"], "reference_kernel_nondeterministic_no_slash")

    def test_compare_traces_reports_mismatches(self):
        req = make_replay_request()
        base = make_honest_trace(req)
        res = compare_traces(base, base)
        self.assertTrue(res["match"])
        other = make_honest_trace(ReplayRequest(
            f_version="f1", slot=42, request_id="req-2", pool="pool-a",
            node_set=("node-a",), candidate_experts=req.candidate_experts, top_k=2,
        ))
        cmp_ = compare_traces(base, other)
        self.assertFalse(cmp_["match"])
        kinds = {m["kind"] for m in cmp_["mismatches"]}
        self.assertIn("header", kinds)


# ---------------------------------------------------------------------------
# Item 12: Verifier conflict graph
# ---------------------------------------------------------------------------

class TestConflictGraph(unittest.TestCase):
    def make_graph(self):
        g = ConflictGraph()
        # node N owned by owner-node; expert owned by owner-expert
        g.declare_key("N", "owner-node", 100.0, funding_paths=["fund/wallet-1/tx-0"])
        g.declare_key("N_alt", "owner-node", 50.0)          # same owner as node
        g.declare_key("E_key", "owner-expert", 50.0)        # expert's own key
        g.declare_key("cosigner", "owner-c", 50.0)          # co-signs N -> dist 1
        g.declare_key("funded", "owner-f", 50.0, funding_paths=["fund/wallet-1/tx-2"])
        g.declare_key("repeat", "owner-r", 50.0)            # repeated verify with N
        g.declare_key("chain1", "owner-x1", 50.0)           # cosign N, cosign chain2
        g.declare_key("chain2", "owner-x2", 50.0)           # dist 2 from N
        g.declare_key("indep1", "owner-i1", 10.0)           # independent, dist None
        g.declare_key("indep2", "owner-i2", 30.0)
        g.declare_key("indep3", "owner-i3", 60.0)
        g.declare_key("zero", "owner-z", 0.0)               # zero stake excluded
        g.add_cosign(["N", "cosigner"])
        g.declare_key("N_fund", "owner-node", 50.0, funding_paths=["fund/wallet-1/tx-1"])
        g.record_verify("repeat", "N")
        g.record_verify("N", "repeat")  # pair count 2 -> edge
        g.add_cosign(["N", "chain1"])
        g.add_cosign(["chain1", "chain2"])
        return g

    def test_owner_declaration_required_and_identity_edges(self):
        g = ConflictGraph()
        with self.assertRaises(ConflictGraphError):
            g.record_verify("ghost", "ghost2")
        with self.assertRaises(ConflictGraphError):
            g.add_cosign(["ghost", "N"])
        g.declare_key("k1", "owner-a", 10.0)
        self.assertEqual(g.distance("k1", owner_node("owner-a")), 1)
        g.declare_key("k2", "owner-a", 10.0)
        self.assertEqual(g.distance("k1", "k2"), 2)  # via owner node, but dist to owner is 1
        # Same owner as node is excluded because distance to node's owner < 2.
        with self.assertRaises(ConflictGraphError):
            g.declare_key("owner:bad", "owner-a", 10.0)
        with self.assertRaises(ConflictGraphError):
            g.declare_key("bad", "", 10.0)

    def test_edges_cosign_funding_repeated_verify(self):
        g = self.make_graph()
        self.assertEqual(g.distance("N", "cosigner"), 1)
        self.assertEqual(g.distance("N", "funded"), 1)
        self.assertEqual(g.distance("N", "repeat"), 1)
        self.assertEqual(g.distance("N", "chain1"), 1)
        self.assertEqual(g.distance("N", "chain2"), 2)
        # One verify alone is not yet "repeatedly verify each other".
        g2 = ConflictGraph()
        g2.declare_key("a", "oa", 10.0)
        g2.declare_key("b", "ob", 10.0)
        r1 = g2.record_verify("a", "b")
        self.assertFalse(r1["edge"])
        self.assertIsNone(g2.distance("a", "b"))
        r2 = g2.record_verify("a", "b")
        self.assertTrue(r2["edge"])
        self.assertEqual(g2.distance("a", "b"), 1)

    def test_eligible_verifiers_distance_ge_2_from_node_and_expert_owner(self):
        g = self.make_graph()
        elig = g.eligible_verifiers("N", "owner-expert")
        for bad in ("N", "N_alt", "N_fund", "cosigner", "funded", "repeat", "zero"):
            self.assertNotIn(bad, elig)
        self.assertEqual(g.distance("E_key", owner_node("owner-expert")), 1)
        self.assertNotIn("E_key", elig)
        # chain2 is exactly distance 2 from N and independent from owners.
        self.assertIn("chain2", elig)
        self.assertIn("indep1", elig)
        self.assertIn("indep2", elig)
        self.assertIn("indep3", elig)
        # Forbidden key can never be sampled.
        for i in range(100):
            pick = g.sample_verifier("N", "owner-expert", f"seed-{i}")
            self.assertIn(pick["verifier"], elig)
            self.assertNotIn(pick["verifier"], {"N", "N_alt", "cosigner", "funded", "repeat", "E_key"})
            self.assertNotEqual(pick["distance_key"], 1)
            if pick["distance_key"] is not None:
                self.assertGreaterEqual(pick["distance_key"], 2)
            self.assertNotEqual(pick["distance_expert_owner"], 1)
            self.assertNotEqual(pick["distance_node_owner"], 1)

    def test_stake_weighted_sampling_distribution_and_determinism(self):
        g = ConflictGraph()
        g.declare_key("N", "owner-node", 100.0)
        g.declare_key("v1", "o1", 10.0)
        g.declare_key("v2", "o2", 30.0)
        g.declare_key("v3", "o3", 60.0)
        first = g.sample_verifier("N", "owner-exp", "fixed-seed")
        self.assertEqual(first, g.sample_verifier("N", "owner-exp", "fixed-seed"))
        counts = {"v1": 0, "v2": 0, "v3": 0}
        n = 3000
        for i in range(n):
            v = g.sample_verifier("N", "owner-exp", f"s-{i}")["verifier"]
            counts[v] += 1
        self.assertAlmostEqual(counts["v1"] / n, 0.10, delta=0.04)
        self.assertAlmostEqual(counts["v2"] / n, 0.30, delta=0.05)
        self.assertAlmostEqual(counts["v3"] / n, 0.60, delta=0.05)
        # No eligible verifier -> explicit error.
        g2 = ConflictGraph()
        g2.declare_key("N", "o", 10.0)
        with self.assertRaises(NoEligibleVerifier):
            g2.sample_verifier("N", "exp-owner", "seed")

        # Distance 2 verifier is allowed; make sure a graph-only sample sees it.
        g3 = ConflictGraph()
        g3.declare_key("N", "on", 10.0)
        g3.declare_key("a", "oa", 10.0)
        g3.declare_key("b", "ob", 10.0)
        g3.add_cosign(["N", "a"])
        g3.add_cosign(["a", "b"])
        pick = g3.sample_verifier("N", "oe", "seed")
        self.assertEqual(pick["verifier"], "b")
        self.assertEqual(pick["distance_key"], 2)

    def test_covering_mismatch_slashes_verifier(self):
        ledger = StakeLedger({"verifier-1": 20.0, "verifier-2": 20.0})
        # Not reproduced on pinned kernel -> no slash.
        r0 = slash_covering_verifier(
            ledger, "verifier-1", "r-1", mismatch_reproduced_on_pinned_kernel=False
        )
        self.assertFalse(r0["slashed"])
        self.assertEqual(ledger.stake("verifier-1"), 20.0)
        # Retract not upheld by k others -> no slash.
        r1 = slash_covering_verifier(
            ledger, "verifier-1", "r-1", retract_upheld_by=1, k_required=2
        )
        self.assertFalse(r1["slashed"])
        self.assertEqual(ledger.stake("verifier-1"), 20.0)
        # Upheld retract -> covering verifier slashed, trust dropped.
        r2 = slash_covering_verifier(
            ledger, "verifier-1", "r-1", retract_upheld_by=2, k_required=2
        )
        self.assertTrue(r2["slashed"])
        self.assertEqual(ledger.stake("verifier-1"), 0.0)
        self.assertEqual(ledger.trust("verifier-1"), 0.0)
        self.assertEqual(ledger.stake("verifier-2"), 20.0)
        self.assertEqual(ledger.trust("verifier-2"), 1.0)
        # Idempotent.
        r3 = slash_covering_verifier(
            ledger, "verifier-1", "r-1", retract_upheld_by=2, k_required=2
        )
        self.assertFalse(r3["slashed"])
        self.assertEqual(len(ledger.events), 1)


# ---------------------------------------------------------------------------
# Item 13: Audit confidence and item 8 simulation
# ---------------------------------------------------------------------------

class TestAuditConfidence(unittest.TestCase):
    def test_catch_probability_formula(self):
        self.assertEqual(catch_probability(0.05, 0.01, 0), 0.0)
        self.assertEqual(catch_probability(0.0, 0.01, 1000), 0.0)
        self.assertEqual(catch_probability(0.05, 0.0, 1000), 0.0)
        p1000 = catch_probability(0.05, 0.01, 1000)
        self.assertAlmostEqual(p1000, 0.393545177159905, places=12)
        self.assertAlmostEqual(1 - (1 - 0.05 * 0.01) ** 1000, p1000, places=15)
        p9200 = catch_probability(0.05, 0.01, 9200)
        self.assertAlmostEqual(p9200, 0.98995972107, places=6)
        self.assertGreater(p9200, 0.989)
        self.assertLess(p9200, 0.991)
        n99 = calls_for_confidence(0.05, 0.01, 0.99)
        self.assertEqual(n99, 9209)
        self.assertGreaterEqual(catch_probability(0.05, 0.01, n99), 0.99)
        self.assertLess(catch_probability(0.05, 0.01, n99 - 1), 0.99)
        self.assertEqual(calls_for_confidence(0.0, 0.01, 0.99), 10 ** 18)
        with self.assertRaises(ValueError):
            catch_probability(1.2, 0.01, 10)
        with self.assertRaises(ValueError):
            catch_probability(0.05, 0.01, -1)

    def test_item8_catch_time_distribution_over_100_seeds(self):
        with self.assertRaises(ValueError):
            simulate_catch_times(seeds=99)
        res = simulate_catch_times(seeds=100, c=0.05, p=0.01, max_calls=20000)
        self.assertEqual(res["seeds"], 100)
        self.assertEqual(len(res["catch_times"]), 100)
        self.assertEqual(res["caught"] + res["censored"], 100)
        self.assertEqual(res["c"], 0.05)
        self.assertEqual(res["p"], 0.01)
        d = res["distribution"]
        for key in ("min", "p10", "p25", "median", "mean", "p75", "p90", "p95", "p99", "max"):
            self.assertIn(key, d)
            self.assertIsNotNone(d[key])
        self.assertLessEqual(d["min"], d["p10"])
        self.assertLessEqual(d["p25"], d["median"])
        self.assertLessEqual(d["median"], d["p75"])
        self.assertLessEqual(d["p90"], d["p95"])
        self.assertLessEqual(d["p95"], d["p99"])
        self.assertLessEqual(d["p99"], d["max"])
        # Empirical catch fraction near the closed-form formula.
        h1000 = res["by_horizon"]["1000"]
        self.assertAlmostEqual(h1000["empirical_catch_fraction"], 0.393545177159905, delta=0.12)
        h9200 = res["by_horizon"]["9200"]
        self.assertAlmostEqual(h9200["empirical_catch_fraction"], 0.989959721072, delta=0.03)
        self.assertGreater(res["empirical_catch_fraction"], 0.985)
        self.assertEqual(
            res["theoretical"]["calls_for_99pct_confidence"], 9209
        )
        # deterministic rerun
        res2 = simulate_catch_times(seeds=100, c=0.05, p=0.01, max_calls=20000)
        self.assertEqual(res["catch_times"], res2["catch_times"])

    def test_item8_honest_node_zero_slashes_through_disputes_and_noise(self):
        with self.assertRaises(ValueError):
            simulate_honest_node(seeds=99, calls_per_seed=100)
        res = simulate_honest_node(
            seeds=100, p_audit=0.01, calls_per_seed=1500, disputes_per_seed=3
        )
        self.assertEqual(res["seeds"], 100)
        self.assertEqual(res["slashes"], 0)
        self.assertTrue(res["honest_zero_slashes"])
        self.assertGreater(res["audits_run"], 100)
        self.assertEqual(res["disputes_filed"], 300)
        self.assertEqual(res["disputes_rejected"], 300)
        self.assertGreater(res["tolerance_band_noise_events"], 0)


if __name__ == "__main__":
    unittest.main()
