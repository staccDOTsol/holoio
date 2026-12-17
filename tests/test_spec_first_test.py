#!/usr/bin/env python3
"""Unit + end-to-end tests for scripts/spec_first_test.py (SPEC section 10).

Run:
    /Users/stacc/holoio/.venv/bin/python -m unittest discover -s tests -v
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
sys.path.insert(0, str(ROOT / "scripts"))

import spec_first_test as sft  # noqa: E402
import spec_first_test_ext as ext  # noqa: E402


class TestExactSchemaChecker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checker = sft.ExactSchemaChecker()
        cls.scenario = sft.build_scenario(sft.SEED)
        cls.fixture = cls.scenario["fixture"]
        cls.lane = sft.ReadOnlyLaneMock.from_fixture(cls.fixture)
        cls.sample = cls.lane.get_slot(0)[0]

    def test_all_fixture_receipts_schema_valid(self):
        n = 0
        for _slot, receipts in self.lane.iter_slots():
            for r in receipts:
                n += 1
                res = self.checker.validate_receipt(r)
                self.assertTrue(res.ok, f"slot {_slot} receipt {r.get('receipt_id')}: {res.errors}")
        self.assertEqual(n, self.lane.receipt_count())

    def test_fixture_paid_wrong_is_schema_valid_but_semantically_wrong(self):
        pw = self.scenario["paid_wrong_fixture"]
        self.assertTrue(self.checker.validate_receipt(pw).ok)
        self.assertEqual(pw["payment"]["amount_units"], 1_000_000)
        self.assertTrue(pw["verification"]["verified"])
        self.assertNotEqual(pw["verification"]["answer"], pw["slot"]["example"]["label"])
        self.assertEqual(sft.verify_receipt(pw).reason, "answer_mismatch")

    def test_negative_mutations_rejected(self):
        cases = {}
        r = copy.deepcopy(self.sample); r["extra"] = 1
        cases["extra"] = r
        r = copy.deepcopy(self.sample); r["payment"].pop("tx_sig")
        cases["missing_nested"] = r
        r = copy.deepcopy(self.sample); r["payment"]["amount_units"] = -1
        cases["negative_payment"] = r
        r = copy.deepcopy(self.sample); r["payment"]["amount_units"] = True
        cases["bool_payment"] = r
        r = copy.deepcopy(self.sample); r["slot"]["slot"] = True
        cases["bool_slot"] = r
        r = copy.deepcopy(self.sample); r["slot"]["slot"] = -3
        cases["negative_slot"] = r
        r = copy.deepcopy(self.sample)
        r["slot"]["example"]["features"] = r["slot"]["example"]["features"][:-1]
        cases["feature_dim"] = r
        r = copy.deepcopy(self.sample); r["slot"]["example"]["features"][0] = float("nan")
        cases["nan_feature"] = r
        r = copy.deepcopy(self.sample); r["slot"]["example"]["features"][0] = float("inf")
        cases["inf_feature"] = r
        r = copy.deepcopy(self.sample); r["schema_version"] = "wrong-v9"
        cases["wrong_version"] = r
        r = copy.deepcopy(self.sample); r["receipt_id"] = "ZZ" * 32
        cases["bad_hex_id"] = r
        r = copy.deepcopy(self.sample); r["verification"]["method"] = "self_attested"
        cases["bad_method"] = r
        r = copy.deepcopy(self.sample); r["verification"]["verified"] = 1
        cases["int_for_bool"] = r
        r = copy.deepcopy(self.sample); r["slot"]["example"]["domain"] = "C"
        cases["bad_domain"] = r
        r = copy.deepcopy(self.sample); r["slot"]["example"]["label"] = 4
        cases["label_range"] = r
        r = copy.deepcopy(self.sample)
        del r["slot"]["example"]["prompt_hash"]
        cases["missing_example_key"] = r
        for name, case in cases.items():
            res = self.checker.validate_receipt(case)
            self.assertFalse(res.ok, f"mutation {name} should be rejected")
            self.assertTrue(res.errors, f"mutation {name} should carry error messages")

    def test_canonical_hash_deterministic_and_key_order_independent(self):
        h1 = sft.canonical_hash(self.sample)
        h2 = sft.canonical_hash(copy.deepcopy(self.sample))
        # Rebuild with reversed top-level insertion order and nested key order
        reordered = {}
        for k in reversed(list(self.sample.keys())):
            v = self.sample[k]
            if isinstance(v, dict):
                v = {kk: v[kk] for kk in reversed(list(v.keys()))}
            reordered[k] = v
        h3 = sft.canonical_hash(reordered)
        self.assertEqual(h1, h2)
        self.assertEqual(h1, h3)
        mutated = copy.deepcopy(self.sample)
        mutated["payment"]["amount_units"] += 1
        self.assertNotEqual(h1, sft.canonical_hash(mutated))
        # canonical JSON has no whitespace and sorted keys
        cj = sft.canonical_json(self.sample)
        self.assertNotIn(" ", cj)
        self.assertNotIn("\n", cj)
        self.assertLess(cj.index('"payment"'), cj.index('"receipt_id"'))

    def test_manifest_schema(self):
        signer = sft.ManifestSigner()
        body = sft.build_manifest_body(
            adapter_id="expert-A",
            base_hash="a" * 64,
            adapter_hash="b" * 64,
            fingerprint_hash="c" * 64,
            example_count=10,
            issued_at_slot=5,
            version=1,
            trust_params=copy.deepcopy(sft.TRUST_PARAMS),
        )
        manifest = signer.sign(body)
        self.assertTrue(self.checker.validate_manifest(manifest).ok)
        tampered = copy.deepcopy(manifest); tampered["extra"] = True
        self.assertFalse(self.checker.validate_manifest(tampered).ok)
        tampered = copy.deepcopy(manifest); tampered["signature"] = "00" * 32
        self.assertFalse(self.checker.validate_manifest(tampered).ok)
        tampered = copy.deepcopy(manifest); tampered["trust_params"]["ema_alpha"] = 1.5
        self.assertFalse(self.checker.validate_manifest(tampered).ok)
        tampered = copy.deepcopy(manifest); tampered["example_count"] = -1
        self.assertFalse(self.checker.validate_manifest(tampered).ok)
        tampered = copy.deepcopy(manifest); tampered["base_hash"] = "xyz"
        self.assertFalse(self.checker.validate_manifest(tampered).ok)


class TestReadOnlyLaneMock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = sft.build_scenario(sft.SEED)
        cls.lane = sft.ReadOnlyLaneMock.from_fixture(cls.scenario["fixture"])

    def test_slots_and_reads(self):
        slots = self.lane.slot_numbers()
        self.assertEqual(slots, list(range(sft.TOTAL_SLOTS)))
        self.assertEqual(self.lane.latest_slot(), sft.TOTAL_SLOTS - 1)
        self.assertEqual(self.lane.lane_id, sft.LANE_ID)
        # iter_slots is ascending and honours [start, end)
        seen = [s for s, _r in self.lane.iter_slots(3, 7)]
        self.assertEqual(seen, [3, 4, 5, 6])
        # returned copies are isolated from lane state
        got = self.lane.get_slot(1)
        before = self.lane.get_slot(1)[0]["payment"]["amount_units"]
        got[0]["payment"]["amount_units"] = 123456789
        self.assertEqual(self.lane.get_slot(1)[0]["payment"]["amount_units"], before)

    def test_all_write_methods_raise_readonly(self):
        r = self.lane.get_slot(0)[0]
        calls = [
            lambda: self.lane.append_receipt(0, r),
            lambda: self.lane.write_slot(0, []),
            lambda: self.lane.inject_receipt(0, r),
            lambda: self.lane.mutate(0, r),
            lambda: self.lane.delete_receipt(0, 0),
            lambda: self.lane.set_slot(0, []),
        ]
        for fn in calls:
            with self.assertRaises(sft.LaneReadOnlyError):
                fn()

    def test_fixture_json_roundtrip(self):
        raw = json.dumps(self.scenario["fixture"])
        fixture2 = json.loads(raw)
        lane2 = sft.ReadOnlyLaneMock.from_fixture(fixture2)
        self.assertEqual(lane2.receipt_count(), self.lane.receipt_count())
        self.assertEqual(
            sft.canonical_hash(lane2.get_slot(7)),
            sft.canonical_hash(self.lane.get_slot(7)),
        )


class TestVerificationTrustAndReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checker = sft.ExactSchemaChecker()
        cls.scenario = sft.build_scenario(sft.SEED)
        cls.fixture = cls.scenario["fixture"]
        cls.lane = sft.ReadOnlyLaneMock.from_fixture(cls.fixture)

    def _engine(self):
        ledger = sft.TrustLedger(["expert-A", "expert-B"], sft.TRUST_PARAMS)
        engine = sft.ReplayEngine(
            self.checker, {"A": "expert-A", "B": "expert-B"}, ledger
        )
        return ledger, engine

    def test_verify_receipt_reasons(self):
        good = self.lane.get_slot(0)[0]
        self.assertEqual(sft.verify_receipt(good).reason, "verified")
        self.assertTrue(sft.verify_receipt(good).ok)

        r = copy.deepcopy(good)
        r["slot"]["example"]["permissioned"] = False
        self.assertEqual(sft.verify_receipt(r).reason, "not_permissioned")

        r = copy.deepcopy(good)
        r["verification"]["reference_hash"] = "0" * 64
        self.assertEqual(sft.verify_receipt(r).reason, "reference_hash_mismatch")

        r = copy.deepcopy(good)
        r["verification"]["verified"] = False
        r["verification"]["answer"] = (r["slot"]["example"]["label"] + 1) % sft.CLASSES
        self.assertEqual(sft.verify_receipt(r).reason, "verifier_reported_not_verified")

        r = copy.deepcopy(good)
        r["verification"]["verified"] = True
        r["verification"]["answer"] = (r["slot"]["example"]["label"] + 1) % sft.CLASSES
        self.assertEqual(sft.verify_receipt(r).reason, "answer_mismatch")

    def test_replay_slot_order_and_exclusions(self):
        ledger, engine = self._engine()
        summary = sft.replay_slots(self.lane, engine, 0, sft.TRAIN_SLOT_END, trust_epoch=0)
        self.assertEqual(len(engine.accepted), 2 * sft.N_TRAIN_PER_DOMAIN)
        self.assertEqual(summary["entries_processed"], len(engine.accepted) + len(engine.rejected))
        self.assertEqual(len(engine.rejected), 3)
        self.assertEqual(
            {r["reason"] for r in engine.rejected},
            {"not_permissioned", "verifier_reported_not_verified", "answer_mismatch"},
        )
        self.assertTrue(summary["accepted_slots_nondecreasing"])
        accepted_slots = [r["slot"]["slot"] for r in engine.accepted]
        self.assertEqual(accepted_slots, sorted(accepted_slots))
        self.assertEqual(len(engine.training_ids), len(engine.accepted))
        self.assertTrue(all(s <= sft.TRAIN_SLOTS[1] for s in accepted_slots))
        self.assertNotIn(self.scenario["paid_wrong_fixture"]["receipt_id"], engine.training_ids)
        self.assertEqual(summary["slots_visited"], list(range(0, sft.TRAIN_SLOT_END)))
        # held-out slots are not replayed
        self.assertTrue(all(r["slot"]["slot"] < sft.TRAIN_SLOT_END for r in engine.accepted))
        self.assertGreater(ledger.trust["expert-A"], sft.TRUST_PARAMS["bootstrap"])
        self.assertGreater(ledger.trust["expert-B"], sft.TRUST_PARAMS["bootstrap"])

    def test_paid_wrong_never_enters_training_or_trust(self):
        ledger, engine = self._engine()
        sft.replay_slots(self.lane, engine, 0, sft.TRAIN_SLOT_END, trust_epoch=0)
        ex = self.scenario["injected_example"]
        y = self.scenario["injected_true_label"]
        receipt = {
            "schema_version": sft.RECEIPT_SCHEMA_VERSION,
            "receipt_id": "f" * 64,
            "payment": {
                "payer": "attacker",
                "amount_units": 999_999_999,
                "currency": "MOCK",
                "tx_sig": "e" * 64,
            },
            "verification": {
                "verified": True,
                "verifier": "claimed",
                "method": "exact_label_check",
                "answer": (y + 1) % sft.CLASSES,
                "checked_at_slot": 11,
                "reference_hash": sft.example_reference_hash(ex),
            },
            "slot": {"lane": sft.LANE_ID, "slot": 11, "example": ex},
        }
        self.assertTrue(self.checker.validate_receipt(receipt).ok)
        trust_before = ledger.snapshot()
        events_before = len(ledger.events)
        train_before = set(engine.training_ids)
        accepted_before = len(engine.accepted)
        payment_before = engine.payment_demand_units

        result = engine.process(receipt, trust_epoch=1)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "answer_mismatch")
        self.assertNotIn("f" * 64, engine.training_ids)
        self.assertEqual(engine.training_ids, train_before)
        self.assertEqual(len(engine.accepted), accepted_before)
        self.assertEqual(ledger.snapshot(), trust_before)
        self.assertEqual(len(ledger.events), events_before)
        self.assertEqual(engine.payment_demand_units, payment_before + 999_999_999)

        with self.assertRaises(NotImplementedError):
            ledger.apply_payment("expert-A", 999_999_999)

    def test_trust_ledger_ema_decay_and_payment(self):
        ledger = sft.TrustLedger(["expert-A"], sft.TRUST_PARAMS)
        self.assertEqual(ledger.trust["expert-A"], sft.TRUST_PARAMS["bootstrap"])
        t1 = ledger.apply_verification("expert-A", True, epoch=0, receipt_id="r1")
        self.assertGreater(t1, sft.TRUST_PARAMS["bootstrap"])
        self.assertLessEqual(t1, 1.0)
        t2 = ledger.apply_verification("expert-A", False, epoch=0, receipt_id="r2")
        self.assertLess(t2, t1)
        before_decay = ledger.trust["expert-A"]
        ledger.decay_to("expert-A", 100)
        self.assertLess(ledger.trust["expert-A"], before_decay)
        with self.assertRaises(NotImplementedError):
            ledger.apply_payment("expert-A", 1)
        with self.assertRaises(KeyError):
            ledger.apply_verification("unknown", True, epoch=0, receipt_id="r")


class TestNumericRouting(unittest.TestCase):
    def test_router_topk_softmax_and_gating(self):
        rng = sft.np.random.default_rng(0)
        p0 = rng.normal(size=8); p0 /= sft.np.linalg.norm(p0)
        p1 = rng.normal(size=8); p1 /= sft.np.linalg.norm(p1)
        router = sft.ArrowRouter([p0, p1], top_k=2, tau=0.05)
        x = rng.normal(size=8)
        w, scores, sel = router.route(x)
        self.assertEqual(len(w), 2)
        self.assertAlmostEqual(float(w.sum()), 1.0, places=12)
        self.assertTrue(all(w >= 0.0))
        self.assertAlmostEqual(scores[0], abs(float(sft.unit(x) @ p0)), places=12)
        self.assertEqual(sorted(sel), [0, 1])

        # gating: ineligible adapter always gets exactly zero weight
        w_gated, _scores, _sel = router.route(x, eligible=[True, False])
        self.assertEqual(float(w_gated[1]), 0.0)
        self.assertAlmostEqual(float(w_gated[0]), 1.0, places=12)

    def test_paid_wrong_style_schema_valid_forged_verified_rejected(self):
        # Directly check the semantic gap between schema validity and truth.
        ex = {
            "example_id": "ex-direct-0000",
            "domain": "A",
            "permissioned": True,
            "features": [0.0] * sft.DIM,
            "label": 2,
            "prompt_hash": "a" * 64,
        }
        receipt = {
            "schema_version": sft.RECEIPT_SCHEMA_VERSION,
            "receipt_id": "b" * 64,
            "payment": {
                "payer": "p",
                "amount_units": 1,
                "currency": "MOCK",
                "tx_sig": "c" * 64,
            },
            "verification": {
                "verified": True,
                "verifier": "v",
                "method": "exact_label_check",
                "answer": 3,
                "checked_at_slot": 0,
                "reference_hash": sft.example_reference_hash(ex),
            },
            "slot": {"lane": sft.LANE_ID, "slot": 0, "example": ex},
        }
        checker = sft.ExactSchemaChecker()
        self.assertTrue(checker.validate_receipt(receipt).ok)
        self.assertEqual(sft.verify_receipt(receipt).reason, "answer_mismatch")


class TestManifestPromotionDirect(unittest.TestCase):
    def _manifest(self, signer, adapter_id, base_hash, adapter_hash, version, issued):
        body = sft.build_manifest_body(
            adapter_id=adapter_id,
            base_hash=base_hash,
            adapter_hash=adapter_hash,
            fingerprint_hash="9" * 64,
            example_count=3,
            issued_at_slot=issued,
            version=version,
            trust_params=copy.deepcopy(sft.TRUST_PARAMS),
        )
        return signer.sign(body)

    def _registry(self, finality, trusted, base_hash, adapter_id="expert-A"):
        return sft.ManifestRegistry(
            expected_base_hash=base_hash,
            trusted_signers=set(trusted),
            finality=finality,
            checker=sft.ExactSchemaChecker(),
            adapter_id=adapter_id,
        )

    def test_signed_manifest_verify_and_tamper(self):
        signer = sft.ManifestSigner()
        base = "1" * 64
        m = self._manifest(signer, "expert-A", base, "2" * 64, 1, 5)
        self.assertTrue(sft.ExactSchemaChecker().validate_manifest(m).ok)
        self.assertTrue(sft.verify_manifest_signature(m)[0])
        # tampering any signed field invalidates signature
        for field in ("adapter_hash", "base_hash", "version", "issued_at_slot", "adapter_id"):
            t = copy.deepcopy(m)
            t[field] = "3" * 64 if field.endswith("hash") else t[field]
            if field == "version":
                t[field] = 2
            elif field == "issued_at_slot":
                t[field] = 6
            elif field == "adapter_id":
                t[field] = "expert-B"
            self.assertFalse(sft.verify_manifest_signature(t)[0], field)

    def test_finality_gate_version_gate_and_pinning(self):
        signer = sft.ManifestSigner()
        base = "a" * 64
        finality = sft.MockFinality(finalized_slot=10)
        reg = self._registry(finality, {signer.public_hex}, base)
        m1 = self._manifest(signer, "expert-A", base, "b" * 64, 1, 5)
        m2 = self._manifest(signer, "expert-A", base, "c" * 64, 2, 12)

        # cannot promote before finality
        with self.assertRaises(sft.NotFinalizedError):
            reg.promote(m1, at_slot=11)
        self.assertEqual(len(reg.history), 0)

        # first manifest must be version 1
        with self.assertRaises(sft.ManifestVersionError):
            reg.promote(
                self._manifest(signer, "expert-A", base, "d" * 64, 2, 5), at_slot=10
            )

        ev1 = reg.promote(m1, at_slot=10)
        self.assertEqual(ev1["version"], 1)
        self.assertEqual(reg.version_at(10), 1)

        # in-flight request pins v1
        inflight = reg.begin_request("r-inflight")
        pinned_hash = inflight.manifest_hash
        self.assertEqual(inflight.manifest["version"], 1)

        # v2 issued at slot 12 cannot be promoted until finality reaches 12
        with self.assertRaises(sft.NotFinalizedError):
            reg.promote(m2, at_slot=12)
        finality.advance_to(12)
        ev2 = reg.promote(m2, at_slot=12)
        self.assertEqual(ev2["version"], 2)

        completed = reg.complete_request(inflight)
        self.assertEqual(completed["pinned_manifest_version"], 1)
        self.assertEqual(completed["pinned_manifest_hash"], pinned_hash)
        self.assertEqual(completed["active_version_at_completion"], 2)
        new_req = reg.begin_request("r-new")
        self.assertEqual(reg.complete_request(new_req)["pinned_manifest_version"], 2)

        # duplicate/wrong version rejected
        with self.assertRaises(sft.ManifestVersionError):
            reg.promote(m2, at_slot=12)

    def test_untrusted_signer_and_wrong_base_rejected(self):
        signer = sft.ManifestSigner("signer-1")
        other = sft.ManifestSigner("signer-2")
        base = "7" * 64
        finality = sft.MockFinality(finalized_slot=20)
        reg = self._registry(finality, {signer.public_hex}, base)
        bad_blob = self._manifest(other, "expert-A", base, "8" * 64, 1, 5)
        with self.assertRaises(sft.ManifestSignatureError):
            reg.promote(bad_blob, at_slot=20)
        wrong_base = self._manifest(signer, "expert-A", "0" * 64, "8" * 64, 1, 5)
        with self.assertRaises(sft.BaseHashError):
            reg.promote(wrong_base, at_slot=20)
        # wrong adapter id
        wrong_adapter = self._manifest(signer, "expert-B", base, "8" * 64, 1, 5)
        with self.assertRaises(sft.ManifestVersionError):
            reg.promote(wrong_adapter, at_slot=20)


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = sft.run_first_test(out_path=None)

    def test_all_checks_true(self):
        self.assertTrue(self.result["all_checks_true"])
        self.assertIn("checks", self.result)
        for name, value in self.result["checks"].items():
            self.assertTrue(value, f"check {name} was {value}")
        required = {
            "lane_mock_read_only",
            "exact_schema_checker",
            "two_same_base_adapters_signed",
            "slot_order_replay",
            "heldout_numeric_demo",
            "paid_but_wrong_rejected_no_training_no_trust",
            "manifest_promotion_and_inflight_pinning",
            "gating_ablation_excludes_unverified",
            "6_two_nodes_same_slot_1000_requests_zero_mismatch",
            "7_throughput_score_10_100_1000_experts",
            "section_14_rho10_delta1_parasite_fork_no_routing_gain",
            "v09_beacon_committee_vrf_threshold_and_fallback",
            "v09_stake_sizing_kappa50",
            "v09_lockup_cooldown",
            "v09_inclusion_withholding_slash",
            "v09_canonical_cbor_trace_hash",
            "v09_verifier_conflict_graph_distance2",
            "v10_local_arrow_overhead_10_100_1000",
            "v10_merkle_trace_build_T1024",
            "item_8_bribed_node_caught_and_slashed",
            "v09_honest_node_zero_slash_disputes_noise",
            "main_v09_audit_confidence_100_seeds",
            "v09_open_challenge_retract_window_slash",
            "swarm_stack_cairn_qwg_cairn_1_only_verify",
            "swarm_stack_receipt_cairn_manifest_verify_wiring",
            "swarm_stack_f_manifest_finalized_slot_inflight_pinning",
        }
        self.assertTrue(required.issubset(set(self.result["checks"].keys())))
        for key in ("swarm_stack", "item_6", "item_7", "section_14_addon", "v0_8_item_8", "v0_9_tightening", "v0_10_measurements"):
            self.assertIn(key, self.result["details"])
        for key in ("receipt", "cairn", "manifest", "verify"):
            self.assertIn(key, self.result["terms"])
        self.assertTrue(self.result["offline_simulation"])
        self.assertFalse(self.result["unlocks_rebuild_gates"])
        self.assertIn("qwg/cairn/1", self.result["terms"]["cairn"]["schema"])
        # clean API re-exports for wiring into the single swarm stack
        for api in (
            "trace_hash_cbor", "merkle_root", "make_cairn", "validate_cairn",
            "f_manifest_from_cairns", "verify_evidence_from_cairns",
            "build_swarm_receipt", "required_stake_sol", "compute_audit_beacon",
            "SwarmSigner", "run_item6", "run_item7", "run_item8",
            "run_fitness_addon", "run_v09_checks", "run_v10_measurements",
            "run_swarm_stack",
        ):
            self.assertTrue(callable(getattr(sft, api)), api)

    def test_accuracy_ordering_and_costs(self):
        acc = self.result["metrics"]["accuracy_summary"]
        self.assertLess(acc["base"], 0.25)
        self.assertGreater(acc["arrow"], acc["base"])
        self.assertGreater(acc["arrow_gks"], acc["arrow"])
        self.assertGreaterEqual(acc["arrow_gks"], 0.85)
        self.assertAlmostEqual(
            acc["arrow_minus_base"], acc["arrow"] - acc["base"], places=12
        )
        self.assertAlmostEqual(
            acc["arrow_gks_minus_arrow"], acc["arrow_gks"] - acc["arrow"], places=12
        )
        cost = self.result["metrics"]["cost_summary"]
        self.assertEqual(cost["base"]["adapter_applications_per_query"], 0.0)
        self.assertEqual(cost["arrow"]["adapter_applications_per_query"], 2.0)
        self.assertEqual(cost["arrow_gks"]["adapter_applications_per_query"], 3.0)
        self.assertEqual(cost["arrow"]["delta_elements_per_query"], 2 * sft.DIM * sft.CLASSES)
        self.assertEqual(cost["arrow_gks"]["delta_elements_per_query"], 3 * sft.DIM * sft.CLASSES)

    def test_heldout_is_later_slots_and_disjoint_from_training(self):
        nd = self.result["details"]["numeric_demo"]
        self.assertEqual(nd["heldout_slots"], list(sft.HELDOUT_SLOTS))
        self.assertEqual(nd["heldout_example_count"], 2 * sft.N_HELDOUT_PER_DOMAIN)
        self.assertTrue(nd["heldout_ids_disjoint_from_training"])
        self.assertTrue(nd["heldout_schema_ok"])
        self.assertTrue(nd["heldout_verified_ok"])
        self.assertGreater(nd["prototype_cosines"]["raw_A_dot_raw_B"], 0.9)
        self.assertLess(nd["prototype_cosines"]["residual_A_dot_residual_B"], 0.5)

    def test_replay_details(self):
        rep = self.result["details"]["replay"]
        self.assertEqual(rep["accepted"], 2 * sft.N_TRAIN_PER_DOMAIN)
        self.assertEqual(rep["accepted_A"], sft.N_TRAIN_PER_DOMAIN)
        self.assertEqual(rep["accepted_B"], sft.N_TRAIN_PER_DOMAIN)
        self.assertEqual(rep["rejected"], 3)
        self.assertTrue(rep["accepted_slots_nondecreasing"])
        self.assertTrue(rep["paid_wrong_fixture_rejected"])
        self.assertEqual(
            set(rep["rejection_reasons"]),
            {"not_permissioned", "verifier_reported_not_verified", "answer_mismatch"},
        )

    def test_paid_but_wrong_metrics(self):
        pw = self.result["details"]["paid_but_wrong"]
        self.assertTrue(pw["injected_schema_valid"])
        self.assertTrue(pw["claimed_verified"])
        self.assertEqual(pw["payment_units"], 1_000_000)
        self.assertNotEqual(pw["claimed_answer"], pw["true_label"])
        self.assertTrue(pw["lane_injection_blocked_read_only"])
        self.assertFalse(pw["admission_result"]["accepted"])
        self.assertEqual(pw["rejected_reason"], "answer_mismatch")
        self.assertFalse(pw["entered_training"])
        self.assertEqual(pw["training_set_size_before"], pw["training_set_size_after"])
        self.assertFalse(pw["trust_raised"])
        self.assertTrue(pw["trust_unchanged"])
        for adapter, delta in pw["trust_delta"].items():
            self.assertEqual(delta, 0.0, adapter)
        self.assertEqual(pw["trust_ledger_events_before"], pw["trust_ledger_events_after"])
        self.assertTrue(pw["adapter_weights_unchanged"])
        self.assertTrue(pw["payment_cannot_call_trust_api"])
        self.assertTrue(pw["fixture_paid_wrong_excluded"])

    def test_manifest_details(self):
        md = self.result["details"]["manifests"]
        self.assertTrue(md["same_base_hash"])
        self.assertTrue(md["adapter_hashes_differ"])
        self.assertTrue(md["expert_A_v1"]["schema_ok"])
        self.assertTrue(md["expert_A_v1"]["signature_ok"])
        self.assertTrue(md["expert_B_v1"]["schema_ok"])
        self.assertTrue(md["expert_B_v1"]["signature_ok"])
        self.assertTrue(md["expert_A_v2"]["schema_ok"])
        self.assertTrue(md["expert_A_v2"]["signature_ok"])
        self.assertFalse(md["tampered_signature_verified"])
        self.assertEqual(
            md["expert_A_v1"]["base_hash"], md["expert_A_v2"]["base_hash"]
        )

        mp = self.result["details"]["manifest_promotion"]
        self.assertEqual(mp["mock_finalized_slot"], 20)
        self.assertTrue(mp["unfinalized_promotion_rejected"])
        self.assertTrue(mp["tampered_promotion_rejected"])
        self.assertTrue(mp["wrong_base_promotion_rejected"])
        self.assertEqual(len(mp["history"]), 2)
        self.assertEqual([e["version"] for e in mp["history"]], [1, 2])
        inflight = mp["in_flight_request"]
        self.assertEqual(inflight["started_version"], 1)
        self.assertTrue(inflight["stayed_on_old_manifest"])
        comp = inflight["completion"]
        self.assertEqual(comp["pinned_manifest_version"], 1)
        self.assertEqual(comp["pinned_manifest_hash"], inflight["started_manifest_hash"])
        self.assertEqual(comp["active_version_at_completion"], 2)
        self.assertNotEqual(comp["pinned_manifest_hash"], comp["active_manifest_hash_at_completion"])
        newr = mp["new_request_after_promotion"]
        self.assertTrue(newr["sees_new_manifest"])
        self.assertEqual(newr["completion"]["pinned_manifest_version"], 2)

    def test_determinism(self):
        r2 = sft.run_first_test(out_path=None)
        self.assertEqual(self.result["checks"], r2["checks"])
        self.assertEqual(
            self.result["metrics"]["accuracy_summary"],
            r2["metrics"]["accuracy_summary"],
        )
        self.assertEqual(
            self.result["details"]["manifests"]["adapter_hashes"],
            r2["details"]["manifests"]["adapter_hashes"],
        )
        self.assertEqual(
            self.result["details"]["replay"]["accepted_order_hash"],
            r2["details"]["replay"]["accepted_order_hash"],
        )
        self.assertEqual(
            self.result["details"]["manifest_promotion"]["in_flight_request"]["completion"],
            r2["details"]["manifest_promotion"]["in_flight_request"]["completion"],
        )

    def test_cli_writes_machine_readable_json(self):
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "results.json"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "spec_first_test.py"), "--out", str(out)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            self.assertIn("all_checks_true=True", proc.stdout)
            self.assertTrue(out.exists())
            data = json.loads(out.read_text())
            self.assertTrue(data["all_checks_true"])
            self.assertTrue(all(data["checks"].values()))
            self.assertEqual(data["spec_section"], "10 First test")
            self.assertIn("metrics", data)
            self.assertIn("details", data)
            self.assertIn("generated_at_utc", data)
            self.assertGreater(data["elapsed_s"], 0.0)
            # Every check flagged true in JSON
            self.assertEqual(
                set(k for k, v in data["checks"].items() if not v), set()
            )


class TestCborAndMerkle(unittest.TestCase):
    def test_cbor_rfc8949_deterministic_vectors(self):
        vectors = [
            (0, "00"), (1, "01"), (10, "0a"), (23, "17"), (24, "1818"),
            (100, "1864"), (1000, "1903e8"), (-1, "20"), (-10, "29"),
            ("", "60"), ("a", "6161"), ([1, 2, 3], "83010203"),
            ({"a": 1, "b": [2, 3]}, "a26161016162820203"),
            ({"b": 2, "aa": 1}, "a261620262616101"),
            ({"aa": 1, "b": 2}, "a261620262616101"),
        ]
        for value, expected in vectors:
            self.assertEqual(ext.cbor_hex(value), expected, msg=repr(value))
        self.assertEqual(ext.cbor_encode({"a": 1, "b": 2}), ext.cbor_encode({"b": 2, "a": 1}))
        with self.assertRaises(ValueError):
            ext.cbor_encode(float("nan"))

    def test_merkle_root_proof_and_tamper(self):
        leaves = [ext.cbor_encode({"i": i, "v": i * i}) for i in range(64)]
        root = ext.merkle_root(leaves)
        self.assertEqual(len(root), 64)
        self.assertEqual(root, ext.merkle_root(leaves))
        self.assertNotEqual(root, ext.merkle_root(leaves[:-1]))
        for idx in (0, 1, 31, 63):
            proof = ext.merkle_proof(leaves, idx)
            self.assertTrue(ext.verify_merkle_proof(leaves[idx], idx, proof, root))
            self.assertFalse(ext.verify_merkle_proof(leaves[(idx + 1) % 64], idx, proof, root))
        with self.assertRaises(IndexError):
            ext.merkle_proof(leaves, 64)


class TestItem6Item7AndV10(unittest.TestCase):
    def test_item6_two_nodes_1000_requests_zero_mismatch(self):
        ok, d = ext.run_item6()
        self.assertTrue(ok)
        self.assertEqual(d["n_requests"], 1000)
        self.assertEqual(d["mismatches"], 0)
        self.assertEqual(d["global_hop_mismatches"], 0)
        self.assertEqual(d["local_arrow_mismatches"], 0)
        self.assertEqual(d["trace_root_mismatches"], 0)
        self.assertEqual(d["distinct_trace_roots"], 1000)
        self.assertEqual(d["sampling_seed_formula_ok"], 1000)
        self.assertTrue(d["tie_break_by_expert_hash_ok"])
        self.assertTrue(d["hysteresis_engaged"])
        self.assertGreater(d["hysteresis_suppressed_switches"], 0)
        self.assertGreaterEqual(d["ties_seen"], 40)
        self.assertEqual(d["fixed_point"]["score_type"], "int16 cosine after L2 normalize")
        self.assertEqual(d["fixed_point"]["eps_int16"], 655)
        ok2, d2 = ext.run_item6()
        self.assertTrue(ok2)
        self.assertEqual(d["mismatches"], d2["mismatches"])
        self.assertEqual(d["ties_seen"], d2["ties_seen"])
        self.assertEqual(d["sample_receipts"], d2["sample_receipts"])
        for rec in d["sample_receipts"]:
            self.assertIn("payment", rec)
            self.assertIn("verification", rec)
            self.assertIn("slot", rec)

    def test_item7_throughput_and_score_table(self):
        ok, d = ext.run_item7()
        self.assertTrue(ok)
        self.assertTrue(all(d["checks"].values()))
        self.assertEqual(d["expert_counts"], [10, 100, 1000])
        self.assertEqual(d["chunk_size_C"], 64)
        self.assertEqual(len(d["rows"]), 12)
        by = {(r["n_experts"], r["method"], r["prototype"]): r for r in d["rows"]}
        for n in (10, 100, 1000):
            for proto in ("arrow_rank1", "genknowsub"):
                pt = by[(n, "per_token", proto)]
                pc = by[(n, "per_chunk_C64", proto)]
                self.assertEqual(pt["routing_calls"], 2048)
                self.assertEqual(pc["routing_calls"], 32)
                self.assertGreater(pc["measured_compute_tokens_per_sec"], pt["measured_compute_tokens_per_sec"])
                self.assertGreater(pc["modeled_wan_tokens_per_sec"], pt["modeled_wan_tokens_per_sec"])
                self.assertTrue(0.0 <= pt["score"] <= 1.0)
            for method in ("per_token", "per_chunk_C64"):
                self.assertGreater(
                    by[(n, method, "genknowsub")]["score"],
                    by[(n, method, "arrow_rank1")]["score"],
                )

    def test_v10_local_arrow_overhead_and_merkle_t1024(self):
        ok, d = ext.run_v10_measurements()
        self.assertTrue(ok)
        self.assertTrue(all(d["checks"].values()))
        ar = d["details"]["local_arrow_overhead"]
        self.assertTrue(all(ar["checks"].values()))
        self.assertEqual([r["n_adapters_A"] for r in ar["rows"]], [10, 100, 1000])
        self.assertAlmostEqual(ar["rows"][1]["analytic_overhead_d4096_k4_r16"], 0.0400390625, places=9)
        self.assertAlmostEqual(ar["rows"][2]["analytic_overhead_d4096_k4_r16"], 0.259765625, places=9)
        mk = d["details"]["merkle_trace_build"]
        self.assertEqual(mk["T"], 1024)
        self.assertEqual(mk["proof_len"], 10)
        self.assertTrue(mk["root_deterministic"])
        self.assertTrue(mk["proof_valid"])
        self.assertTrue(mk["wrong_leaf_rejected"])
        self.assertGreater(mk["merkle_root_build_ms_median"], 0.0)


class TestFitnessAddon(unittest.TestCase):
    def test_rho10_delta1_parasite_fork_no_gain(self):
        ok, d = ext.run_fitness_addon()
        self.assertTrue(ok)
        self.assertTrue(all(d["checks"].values()))
        self.assertEqual(d["parameters"]["rho_exploration"], 0.10)
        self.assertEqual(d["parameters"]["delta_eval_margin"], 1.0)
        alloc = d["allocation_with_parasite"]
        self.assertAlmostEqual(alloc["exploration_share_realized"], 0.10, places=12)
        self.assertAlmostEqual(alloc["total_allocated"], 1.0, places=12)
        self.assertLessEqual(max(alloc["shares"].values()), 0.25 + 1e-12)
        pa = d["parasite_analysis"]
        self.assertFalse(pa["displaces_parent"])
        self.assertEqual(pa["margin"], 0.0)
        self.assertEqual(pa["parasite_exploitation_share"], 0.0)
        self.assertLessEqual(pa["parasite_total_share"], pa["parent_share_with_parasite"])
        self.assertAlmostEqual(
            pa["parent_share_with_parasite"], pa["parent_share_without_parasite"], places=12
        )
        h = d["honest_improvement_contrast"]
        self.assertEqual(h["fork_eval"], 71.0)
        self.assertEqual(h["margin"], 1.0)
        self.assertTrue(h["displaces_parent"])


class TestV09Tightening(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ok, cls.res = ext.run_v09_checks()

    def test_all_v09_checks_true(self):
        self.assertTrue(self.ok)
        self.assertTrue(all(self.res["checks"].values()))
        self.assertEqual(len(self.res["checks"]), 6)

    def test_beacon_threshold_and_fallback(self):
        b = self.res["details"]["beacon"]
        self.assertEqual(b["threshold_3"]["status"], "committee_vrf")
        self.assertEqual(b["threshold_3"]["valid_reveals"], 3)
        self.assertEqual(b["threshold_3"]["threshold"], 3)
        self.assertEqual(b["threshold_3"]["committee_n"], 5)
        self.assertEqual(b["threshold_3"]["D"], 32)
        self.assertTrue(b["threshold_3_shuffled_same"])
        self.assertTrue(b["threshold_2_insufficient"]["beacon"] is None)
        self.assertTrue(b["outsider_reveal_ignored"])
        self.assertEqual(b["stall_fallback"]["status"], "fallback_slot_hash_only")
        self.assertAlmostEqual(b["stall_fallback"]["p_audit"], 0.02, places=12)

    def test_stake_lockup_inclusion_cbor_conflict(self):
        st = self.res["details"]["stake_sizing"]
        self.assertEqual(st["kappa"], 50.0)
        self.assertAlmostEqual(st["required_default_p01"], 80.0, places=9)
        self.assertAlmostEqual(st["required_high_value_p10"], 8.0, places=9)
        self.assertTrue(st["below_floor_rejected"])
        self.assertTrue(st["at_floor_accepted"])
        lk = self.res["details"]["lockup"]
        self.assertEqual(lk["cooldown_slots"], 150 + 2 * 32 + 60)
        inc = self.res["details"]["inclusion_withholding"]
        self.assertTrue(inc["receipt_signature_ok"])
        self.assertTrue(inc["honest_inclusion"]["ok"])
        self.assertFalse(inc["withholding"]["ok"])
        self.assertTrue(inc["withholding"]["node_slashed"])
        self.assertTrue(inc["client_direct_post_cairn"]["ok"])
        cbor = self.res["details"]["canonical_cbor"]
        self.assertTrue(cbor["rfc8949_vectors_ok"])
        self.assertTrue(cbor["trace_hash_insertion_order_independent"])
        self.assertTrue(cbor["trace_hash_changes_on_weight_mutation"])
        self.assertEqual(len(cbor["trace_hash"]), 64)
        cg = self.res["details"]["conflict_graph"]
        self.assertTrue(cg["forbidden_never_sampled"])
        self.assertTrue(cg["samples_only_eligible"])
        self.assertEqual(cg["eligible_expected"], ["node-far-1", "node-far-2"])
        self.assertEqual(cg["n_samples"], 500)
        self.assertLess(abs(cg["far2_frequency"] - cg["far2_expected_stake_share"]), 0.08)


class TestItem8BribedNode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ok, cls.res = ext.run_item8()

    def test_item8_all_checks_true(self):
        self.assertTrue(self.ok)
        self.assertTrue(all(self.res["checks"].values()))
        self.assertEqual(
            set(self.res["checks"].keys()),
            {
                "item_8_bribed_node_caught_and_slashed",
                "v09_honest_node_zero_slash_disputes_noise",
                "main_v09_audit_confidence_100_seeds",
                "v09_open_challenge_retract_window_slash",
            },
        )

    def test_bribed_caught_and_slashed_honest_not(self):
        details = self.res["details"]
        self.assertTrue(details["bribed_node"]["caught"])
        self.assertTrue(details["bribed_node"]["slash_applied"])
        self.assertIsNotNone(details["bribed_node"]["first_catch_call"])
        self.assertEqual(details["bribed_node"]["stake_after_sol"], 0.0)
        self.assertAlmostEqual(
            details["bribed_node"]["challenger_bounty_sol"]
            + details["bribed_node"]["burned_sol"],
            details["bribed_node"]["stake_before_sol"],
            places=9,
        )
        hn = details["honest_node"]
        self.assertFalse(hn["slashed"])
        self.assertTrue(hn["zero_slash"])
        self.assertEqual(hn["stream"]["mismatches"], 0)
        self.assertGreater(hn["stream"]["audited_calls"], 0)
        self.assertEqual(hn["disputes"]["upheld_retracts"], 0)

    def test_100_seed_catch_time_distribution(self):
        cd = self.res["details"]["catch_time_distribution"]
        self.assertEqual(cd["n_seeds"], 100)
        self.assertTrue(cd["all_caught_and_slashed"])
        self.assertEqual(cd["expected_catch_calls"], 2000.0)
        self.assertGreater(cd["mean_calls"], 1000.0)
        self.assertLess(cd["mean_calls"], 3000.0)
        self.assertAlmostEqual(cd["theoretical_confidence_1000_calls"], 0.3935, places=3)
        self.assertGreater(cd["theoretical_confidence_9200_calls"], 0.98)
        self.assertLess(abs(cd["empirical_fraction_caught_by_1000"] - cd["theoretical_confidence_1000_calls"]), 0.15)
        self.assertGreaterEqual(cd["empirical_fraction_caught_by_9200"], 0.94)
        self.assertEqual(len(cd["catch_times_first_10"]), 10)

    def test_open_challenge_retract_window(self):
        oc = self.res["details"]["open_challenge_retract"]
        self.assertTrue(oc["challenge_inside_W_valid"])
        self.assertFalse(oc["challenge_after_W_valid"])
        self.assertTrue(oc["retract_with_k2_upheld"]["upheld"])
        self.assertFalse(oc["retract_after_W_rejected"]["upheld"])
        self.assertEqual(oc["retract_after_W_rejected"]["reason"], "challenge_after_W")
        self.assertFalse(oc["retract_with_0_support_rejected"]["upheld"])
        self.assertFalse(oc["retract_with_unstaked_support_rejected"]["upheld"])
        self.assertEqual(oc["bad_verifier_stake_after_sol"], 0.0)


class TestCairnSchemaAndSwarmStack(unittest.TestCase):
    def test_cairn_exact_schema_signature_and_tamper(self):
        signer = ext.SwarmSigner("test-cairn-signer", role="worker")
        task = "a" * 64
        claim = ext.make_cairn(signer, "claim", task, task, slot=1, body="b" * 64, lease=10)
        self.assertTrue(sft.ExactSchemaChecker().validate_cairn(claim).ok)
        self.assertTrue(ext.validate_cairn_exact(claim).ok)
        # tamper body -> signature invalid
        tampered = copy.deepcopy(claim)
        tampered["body"] = "c" * 64
        self.assertFalse(ext.validate_cairn_exact(tampered).ok)
        # extra/missing keys rejected
        extra = copy.deepcopy(claim); extra["extra"] = 1
        self.assertFalse(ext.validate_cairn_exact(extra).ok)
        missing = copy.deepcopy(claim); missing.pop("lease")
        self.assertFalse(ext.validate_cairn_exact(missing).ok)
        # wrong schema / kind rejected
        old = copy.deepcopy(claim); old["schema"] = "qwg/cairn/0"
        self.assertFalse(ext.validate_cairn_exact(old).ok)
        vouch = copy.deepcopy(claim); vouch["kind"] = "vouch"
        self.assertFalse(ext.validate_cairn_exact(vouch).ok)
        # result/verify require score + eval_set_hash
        verify = ext.make_cairn(
            signer, "verify", task, task, slot=2, body="d" * 64,
            score=0.9, eval_set_hash="e" * 64,
        )
        self.assertTrue(ext.validate_cairn_exact(verify).ok)
        no_score = copy.deepcopy(verify); no_score.pop("score")
        self.assertFalse(ext.validate_cairn_exact(no_score).ok)

    def test_f_reads_only_qwg_cairn_1(self):
        worker = ext.SwarmSigner("only1-worker")
        verifier = ext.SwarmSigner("only1-verifier", role="verifier", stake_sol=10.0)
        attacker = ext.SwarmSigner("only1-attacker")
        task = "1" * 64
        result = ext.make_cairn(worker, "result", task, task, slot=5, body="2" * 64, score=0.9, eval_set_hash="3" * 64)
        rid = ext.cairn_id(result)
        legacy_vouch = {"schema": "qwg/vouch/1", "kind": "verify", "prev": rid, "score": 1.0, "author": attacker.public_hex, "signature": "00" * 64}
        legacy_tip = {"type": "tip", "kind": "verify", "target": rid, "score": 1.0}
        old_cairn = dict(ext.make_cairn(attacker, "verify", task, rid, slot=6, body="4" * 64, score=1.0, eval_set_hash="3" * 64))
        old_cairn["schema"] = "qwg/cairn/0"
        staked = {verifier.public_hex}
        self.assertEqual(
            ext.verify_evidence_from_cairns([legacy_vouch, legacy_tip, old_cairn], rid, worker.public_hex, staked),
            [],
        )
        fresh = ext.make_cairn(verifier, "verify", task, rid, slot=7, body="5" * 64, score=0.9, eval_set_hash="3" * 64)
        ev = ext.verify_evidence_from_cairns([legacy_vouch, legacy_tip, old_cairn, fresh], rid, worker.public_hex, staked)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["schema"], "qwg/cairn/1")

    def test_swarm_stack_end_to_end(self):
        ok, res = ext.run_swarm_stack()
        self.assertTrue(ok)
        self.assertTrue(all(res["checks"].values()))
        d = res["details"]
        self.assertTrue(d["verify_evidence"]["legacy_never_read_as_verify"])
        self.assertEqual(d["verify_evidence"]["eval_matched_verify_count"], 2)
        self.assertEqual(d["verify_evidence"]["legacy_non_staked_self_excluded_count"], 0)
        self.assertTrue(d["trust"]["only_verify_moves_trust"])
        self.assertEqual(d["trust"]["after_legacy_posts"], d["trust"]["bootstrap"])
        self.assertGreater(d["trust"]["after_fresh_verify_cairns"], d["trust"]["bootstrap"])
        self.assertEqual(d["manifest_259"]["expert_count"], 0)
        self.assertEqual(d["manifest_260"]["expert_count"], 1)
        self.assertAlmostEqual(d["manifest_260"]["eval_score"], 0.91, places=9)
        self.assertTrue(d["manifest_260"]["f_shuffle_deterministic"])
        self.assertTrue(d["manifest_260"]["schema_ok"])
        self.assertTrue(d["manifest_260"]["signature_ok"])
        self.assertTrue(d["manifest_261"]["promoted_at_finalized_slot"])
        self.assertEqual(len(d["manifest_261"]["expert_hashes"]), 2)
        self.assertTrue(d["in_flight"]["pinned_old_slot"])
        comp = d["in_flight"]["completion"]
        self.assertEqual(comp["finished_on_manifest_slot"], 260)
        self.assertTrue(comp["stayed_on_old_manifest"])
        self.assertEqual(d["receipt_wiring"]["slot"]["manifest_slot"], 260)
        self.assertTrue(d["receipt_wiring"]["receipt_signature_ok"])
        for key in ("receipt", "cairn", "manifest", "verify"):
            self.assertIn(key, d["terms"])
        self.assertEqual(d["terms"]["cairn"]["schema"], "qwg/cairn/1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
