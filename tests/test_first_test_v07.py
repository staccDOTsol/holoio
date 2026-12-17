#!/usr/bin/env python3
"""Tests for scripts/first_test_v07.py (SPEC v0.7 section 10 items 1-7 + section 14 add-on).

Run:  /Users/stacc/holoio/.venv/bin/python tests/test_first_test_v07.py
All numeric results are synthetic simulation; tests assert determinism/structural
invariants, not real-world performance.
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import first_test_v07 as ft  # noqa: E402

RESULTS_JSON = ROOT / "results" / "first_test_v07.json"

EXPECTED_CHECKS = [
    "1_one_readonly_lane_exact_schema_checker_two_same_base_adapters",
    "2_replay_permissioned_verified_slot_order",
    "3_base_vs_arrow_vs_arrow_genknowsub_heldout",
    "4_paid_but_wrong_never_trains_or_trust",
    "5_manifest_promotion_inflight_old_slot",
    "6_two_nodes_same_slot_1000_requests_zero_mismatch",
    "7_throughput_score_10_100_1000_experts",
    "14_rho10_delta1_parasite_fork_no_routing_gain",
]


class TestSchemaCheckerAndLane(unittest.TestCase):
    def _good(self) -> dict:
        return {
            "example_id": "e1",
            "prompt": "p",
            "completion": "c",
            "permissioned": True,
            "verified": True,
            "correct": True,
            "slot": 1,
            "domain": "domain-1",
            "payment": 1,
        }

    def test_exact_schema_accepts_valid(self):
        ok, reason = ft.schema_check(self._good())
        self.assertTrue(ok)
        self.assertEqual(reason, "ok")

    def test_exact_schema_rejects_missing_extra_and_wrong_types(self):
        good = self._good()
        cases = [
            {k: v for k, v in good.items() if k != "verified"},
            {**good, "extra": 1},
            {**good, "verified": 1},  # int is not bool
            {**good, "correct": "true"},
            {**good, "slot": "1"},
            {**good, "payment": -1},
            {**good, "slot": True},
            ["not", "a", "dict"],
        ]
        for bad in cases:
            ok, _ = ft.schema_check(bad)
            self.assertFalse(ok, msg=f"should reject: {bad!r}")

    def test_read_only_lane_refuses_writes(self):
        lane = ft.ReadOnlyLane("test-lane", [self._good()])
        self.assertTrue(lane.readonly)
        with self.assertRaises(PermissionError):
            lane.write({"x": 1})
        self.assertEqual(lane.write_attempts, 1)


class TestPrototypes(unittest.TestCase):
    def test_fingerprint_is_top_right_singular_vector(self):
        rng = np.random.default_rng(3)
        d = 16
        A = rng.normal(size=(2, d))
        B = rng.normal(size=(d, 2))
        v = ft.fingerprint(A, B)
        self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=9)
        M = B @ A
        _U, _S, Vt = np.linalg.svd(M)
        top = Vt[0]
        self.assertAlmostEqual(abs(float(v @ top)), 1.0, places=7)

    def test_genknowsub_removes_general_component(self):
        d = 32
        g = np.zeros(d)
        g[0] = 1.0
        u = np.zeros(d)
        u[1] = 1.0
        A, B = ft.domain_adapter(g, u, 2.0, 1.0)
        Ag, Bg = ft.general_adapter(g, 1.25)
        arrow = ft.prototype_arrow(A, B)
        gks = ft.prototype_genknowsub(A, B, Ag, Bg)
        self.assertIsNotNone(gks)
        # Arrow prototype is hijacked by the shared general direction g;
        # GenKnowSub residual prototype is the domain direction u.
        self.assertGreater(abs(float(arrow @ g)), 0.99)
        self.assertGreater(abs(float(gks @ u)), 0.99)


class TestFirstTestV07(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = ft.run_all(write=True)
        cls.det = cls.result["details"]

    def test_all_expected_checks_present_and_true(self):
        checks = self.result["checks"]
        self.assertEqual(sorted(checks.keys()), sorted(EXPECTED_CHECKS))
        for name, value in checks.items():
            self.assertIs(value, True, msg=f"check false: {name}")
        self.assertTrue(self.result["all_checks_true"])
        self.assertTrue(self.result["synthetic"])
        self.assertIn("SYNTHETIC", self.result["synthetic_note"])
        self.assertTrue(self.result["offline_simulation"])
        self.assertFalse(self.result["counts_as_rebuild_gate"])
        self.assertEqual(self.result["unlocks_rebuild_steps"], [])

    def test_results_json_emitted_and_valid(self):
        self.assertTrue(RESULTS_JSON.exists())
        loaded = json.loads(RESULTS_JSON.read_text(encoding="utf-8"))
        self.assertEqual(loaded["schema"], "qwg/first_test_v07/1")
        self.assertEqual(loaded["spec_version"], "v0.7")
        self.assertTrue(loaded["all_checks_true"])
        self.assertTrue(all(loaded["checks"].values()))
        self.assertTrue(loaded["offline_simulation"])
        self.assertFalse(loaded["counts_as_rebuild_gate"])
        self.assertEqual(loaded["unlocks_rebuild_steps"], [])
        self.assertEqual(sorted(loaded["checks"].keys()), sorted(EXPECTED_CHECKS))
        # required top-level term blocks
        for key in ("receipt", "cairn", "manifest", "verify"):
            self.assertIn(key, loaded["terms"])

    def test_items_1_to_5_echo(self):
        d = self.det["items_1_to_5"]
        self.assertTrue(d["lane"]["readonly"])
        self.assertTrue(d["lane"]["schema"]["exact"])
        self.assertTrue(d["adapters"]["same_base"])
        self.assertTrue(d["replay"]["slot_order_monotonic"])
        self.assertTrue(d["replay"]["all_permissioned_and_verified"])
        self.assertTrue(d["replay"]["rejected_records_excluded"])
        self.assertEqual(d["replay"]["examples_replayed"], 250)
        cmp_ = d["heldout_compare"]
        self.assertLess(cmp_["base_score"], cmp_["arrow_score"])
        self.assertLess(cmp_["arrow_score"], cmp_["arrow_genknowsub_score"])
        self.assertEqual(cmp_["n_eval"], 600)
        self.assertEqual(cmp_["heldout_slots"], [5000, 5599])
        pw = d["paid_but_wrong"]
        self.assertFalse(pw["ingested_into_training"])
        self.assertEqual(pw["examples_in_training_before"], pw["examples_in_training_after"])
        self.assertTrue(pw["trust_unchanged"])
        self.assertTrue(pw["never_raises_trust"])
        self.assertEqual(pw["receipt"]["payment"]["amount"], 1000)
        man = d["manifest"]
        self.assertTrue(man["f_recompute_identical"])
        self.assertTrue(man["signatures_verify"])
        self.assertTrue(man["inflight_stayed_on_old"])
        self.assertTrue(man["new_request_uses_new"])
        self.assertEqual(man["inflight_receipt"]["finished_on_manifest_slot"], 4999)
        self.assertEqual(
            man["inflight_receipt"]["finished_on_manifest_hash"], man["manifest_4999_hash"]
        )
        self.assertEqual(man["new_request_receipt"]["manifest_slot"], 5000)
        self.assertEqual(man["new_request_receipt"]["manifest_hash"], man["manifest_5000_hash"])

    def test_item6_two_nodes_1000_requests_zero_mismatch(self):
        d = self.det["item_6"]
        self.assertEqual(d["n_requests"], 1000)
        self.assertEqual(d["mismatches"], 0)
        self.assertEqual(d["mismatched_requests"], [])
        self.assertEqual(d["sampling_seed_formula_ok"], 1000)
        self.assertTrue(d["tie_break_by_expert_hash_ok"])
        self.assertTrue(d["hysteresis_engaged"])
        self.assertGreater(d["hysteresis_suppressed_switches"], 0)
        self.assertGreaterEqual(d["ties_seen"], 40)
        self.assertEqual(d["fixed_point"]["score_type"], "int16 cosine after L2 normalize")
        self.assertEqual(d["fixed_point"]["eps_int16"], 655)
        self.assertEqual(d["fixed_point"]["eps"], 0.02)
        self.assertEqual(d["sampling_seed_formula"], "H(slot_hash || request_id) = sha256(slot_hash + '||' + request_id)")
        # replay determinism: a second run gives identical routing evidence
        ok2, d2 = ft.run_item6()
        self.assertTrue(ok2)
        self.assertEqual(d2["mismatches"], 0)
        self.assertEqual(d2["ties_seen"], d["ties_seen"])
        self.assertEqual(d2["hysteresis_suppressed_switches"], d["hysteresis_suppressed_switches"])
        self.assertEqual(d2["sample_receipts"], d["sample_receipts"])

    def test_item7_throughput_and_score_table(self):
        d = self.det["item_7"]
        self.assertTrue(d["synthetic"])
        self.assertIn("SYNTHETIC", d["note"])
        self.assertEqual(d["expert_counts"], [10, 100, 1000])
        self.assertEqual(d["chunk_size_C"], 64)
        self.assertEqual(len(d["rows"]), 12)
        self.assertTrue(all(d["checks"].values()))
        by = {(r["n_experts"], r["method"], r["prototype"]): r for r in d["rows"]}
        for n in (10, 100, 1000):
            for proto in ("arrow_rank1", "genknowsub"):
                pt = by[(n, "per_token", proto)]
                pc = by[(n, "per_chunk_C64", proto)]
                self.assertEqual(pt["routing_calls"], 2048)
                self.assertEqual(pc["routing_calls"], 32)
                self.assertEqual(pc["chunk_size"], 64)
                self.assertGreater(pc["measured_compute_tokens_per_sec"], pt["measured_compute_tokens_per_sec"])
                self.assertGreater(pc["modeled_wan_tokens_per_sec"], pt["modeled_wan_tokens_per_sec"])
                self.assertGreater(pt["measured_compute_tokens_per_sec"], 0.0)
                self.assertTrue(0.0 <= pt["score"] <= 1.0)
                self.assertTrue(0.0 <= pc["score"] <= 1.0)
            # GenKnowSub beats rank-1 Arrow in both routing modes at every scale
            for method in ("per_token", "per_chunk_C64"):
                self.assertGreater(
                    by[(n, method, "genknowsub")]["score"],
                    by[(n, method, "arrow_rank1")]["score"],
                )
        # modelled WAN numbers are explicitly assumptions, not measurements
        self.assertIn("modeled", d["throughput_note"].lower())
        self.assertEqual(d["modeled_wan_rtt_s"], 0.05)

    def test_section14_addon(self):
        d = self.det["section_14_addon"]
        self.assertTrue(all(d["checks"].values()))
        p = d["parameters"]
        self.assertEqual(p["rho_exploration"], 0.10)
        self.assertEqual(p["delta_eval_margin"], 1.0)
        alloc = d["allocation_with_parasite"]
        self.assertAlmostEqual(alloc["exploration_share_realized"], 0.10, places=12)
        self.assertAlmostEqual(alloc["total_allocated"], 1.0, places=12)
        self.assertLessEqual(max(alloc["shares"].values()), 0.25 + 1e-12)
        pa = d["parasite_analysis"]
        self.assertFalse(pa["displaces_parent"])
        self.assertEqual(pa["margin"], 0.0)
        self.assertFalse(pa["explore_eligible"])
        self.assertEqual(pa["parasite_exploitation_share"], 0.0)
        self.assertEqual(pa["parasite_total_share"], 0.0)
        self.assertLessEqual(pa["parasite_total_share"], pa["parent_share_with_parasite"])
        self.assertLessEqual(pa["parasite_share_minus_parent_share"], 0.0)
        self.assertEqual(alloc["shares"]["parasite_fork"], 0.0)
        # parent share not displaced by the parasite
        self.assertAlmostEqual(
            pa["parent_share_with_parasite"], pa["parent_share_without_parasite"], places=12
        )
        # delta=1 is active: a fork exactly +1 eval point above parent does displace
        h = d["honest_improvement_contrast"]
        self.assertEqual(h["fork_eval"], 71.0)
        self.assertEqual(h["margin"], 1.0)
        self.assertTrue(h["displaces_parent"])
        self.assertAlmostEqual(h["shifted_share_if_displaced"], pa["parent_share_without_parasite"], places=12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
