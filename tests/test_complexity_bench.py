"""Tests for SPEC v0.12 §10 add-on / §16 complexity benchmark (w37).

Run:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_complexity_bench -v
"""

from __future__ import annotations

import importlib.util
import json
import math
import pathlib
import unittest

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "complexity_bench.py"
RESULTS = ROOT / "results" / "complexity_bench.json"

_spec = importlib.util.spec_from_file_location("complexity_bench_w37", SCRIPT)
cb = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(cb)


def _all_finite(obj) -> bool:
    if isinstance(obj, bool):
        return True
    if isinstance(obj, (int, float)):
        return math.isfinite(float(obj))
    if isinstance(obj, dict):
        return all(_all_finite(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return all(_all_finite(v) for v in obj)
    return True


class TestCBOR(unittest.TestCase):
    def test_canonical_scalar_and_container_encodings(self):
        self.assertEqual(cb.cbor_encode(0), b"\x00")
        self.assertEqual(cb.cbor_encode(23), b"\x17")
        self.assertEqual(cb.cbor_encode(24), b"\x18\x18")
        self.assertEqual(cb.cbor_encode(-1), b"\x20")
        self.assertEqual(cb.cbor_encode(-25), b"\x38\x18")
        self.assertEqual(cb.cbor_encode(b"abc"), b"\x43abc")
        self.assertEqual(cb.cbor_encode("z"), b"\x61z")
        self.assertEqual(cb.cbor_encode("aa"), b"\x62aa")
        self.assertEqual(cb.cbor_encode([1, [2, 3]]), b"\x82\x01\x82\x02\x03")
        # uint16 / uint32 / uint64 heads are minimal definite-length.
        self.assertEqual(cb.cbor_encode(256), b"\x19\x01\x00")
        self.assertEqual(cb.cbor_encode(65536), b"\x1a\x00\x01\x00\x00")

    def test_canonical_map_key_ordering_is_insertion_independent(self):
        # RFC 8949 §4.2 core deterministic order: bytewise lexicographic of
        # encoded keys; "z" (0x61 0x7a) sorts before "aa" (0x62 0x61 0x61).
        expected = b"\xa2\x61z\x02\x62aa\x01"
        self.assertEqual(cb.cbor_encode({"aa": 1, "z": 2}), expected)
        self.assertEqual(cb.cbor_encode({"z": 2, "aa": 1}), expected)
        self.assertEqual(
            cb.cbor_encode({"b": [1, 2], "a": b"x"}),
            cb.cbor_encode({"a": b"x", "b": [1, 2]}),
        )

    def test_leaf_encoding_is_deterministic_and_validated(self):
        hashes = [bytes([i]) * 32 for i in range(4)]
        weights = [100, 200, 300, 400]
        leaf_a = cb.encode_trace_leaf(7, 3, hashes, weights)
        leaf_b = cb.encode_trace_leaf(7, 3, hashes, weights)
        self.assertEqual(leaf_a, leaf_b)
        self.assertEqual(leaf_a[0], 0x84)  # 4-element CBOR array
        # 4 expert hashes (32 bytes) + 4 weights must fit inside the leaf.
        self.assertGreater(len(leaf_a), 4 * 32 + 4 * 2)
        self.assertEqual(len(cb.leaf_hash(leaf_a)), 32)
        with self.assertRaises(ValueError):
            cb.encode_trace_leaf(0, 0, [b"short"], [1])
        with self.assertRaises(ValueError):
            cb.encode_trace_leaf(0, 0, hashes, [1, 2, 3, 40000])
        with self.assertRaises(ValueError):
            cb.encode_trace_leaf(0, 0, hashes, [1, 2, 3])


class TestMerkleTrace(unittest.TestCase):
    def test_small_tree_proofs_and_tamper_rejection(self):
        picks, weights, hashes = cb._make_trace_picks(8, 4, 4, seed=123)
        tree = cb.build_trace_merkle(8, 4, 4, picks, weights, hashes)
        self.assertEqual(tree["leaf_count"], 32)
        self.assertEqual(tree["tree_leaves"], 32)
        self.assertEqual(tree["padded_leaves"], 0)
        self.assertEqual(tree["depth"], 5)
        self.assertEqual(len(tree["root"]), 32)
        self.assertEqual(tree["total_leaf_bytes"], sum(len(b) for b in tree["leaf_bytes"]))

        for idx in range(32):
            proof = cb.merkle_proof(tree["levels"], idx)
            self.assertEqual(len(proof), 5)
            serialized = cb.serialize_proof(idx, proof)
            self.assertEqual(len(serialized), 8 + 32 * 5)
            self.assertTrue(
                cb.verify_serialized_proof(tree["leaf_bytes"][idx], serialized, tree["root"])
            )
            parsed_idx, parsed_proof = cb.parse_proof(serialized)
            self.assertEqual(parsed_idx, idx)
            self.assertEqual(parsed_proof, proof)

        # Tampered leaf and tampered sibling both fail.
        idx0 = 7
        leaf0 = tree["leaf_bytes"][idx0]
        proof0 = cb.serialize_proof(idx0, cb.merkle_proof(tree["levels"], idx0))
        bad_leaf = bytes([leaf0[0] ^ 1]) + leaf0[1:]
        self.assertFalse(cb.verify_serialized_proof(bad_leaf, proof0, tree["root"]))
        _idx, parsed = cb.parse_proof(proof0)
        bad_sibling = bytes([parsed[0][0] ^ 1]) + parsed[0][1:]
        bad_proof = cb.serialize_proof(idx0, [bad_sibling] + parsed[1:])
        self.assertFalse(cb.verify_serialized_proof(leaf0, bad_proof, tree["root"]))
        self.assertFalse(cb.verify_serialized_proof(leaf0, proof0, b"\x00" * 32))

        # Deterministic rebuild gives the same root.
        tree2 = cb.build_trace_merkle(8, 4, 4, picks, weights, hashes)
        self.assertEqual(tree["root"], tree2["root"])

        with self.assertRaises(IndexError):
            cb.merkle_proof(tree["levels"], 32)
        with self.assertRaises(ValueError):
            cb.parse_proof(b"\x00" * 7)
        with self.assertRaises(ValueError):
            cb.parse_proof(b"\x00" * 8 + b"\x00" * 3)

    def test_non_power_of_two_tree_pads_and_proves(self):
        picks, weights, hashes = cb._make_trace_picks(5, 3, 4, seed=321)
        tree = cb.build_trace_merkle(5, 3, 4, picks, weights, hashes)
        self.assertEqual(tree["leaf_count"], 15)
        self.assertEqual(tree["tree_leaves"], 16)
        self.assertEqual(tree["padded_leaves"], 1)
        self.assertEqual(tree["depth"], 4)
        for idx in range(15):
            proof = cb.serialize_proof(idx, cb.merkle_proof(tree["levels"], idx))
            self.assertEqual(len(proof), 8 + 32 * 4)
            self.assertTrue(
                cb.verify_serialized_proof(tree["leaf_bytes"][idx], proof, tree["root"])
            )

    def test_trace_benchmark_contract_and_scaling_fields(self):
        res = cb.bench_trace_merkle(
            T=64,
            L=8,
            k=4,
            T_scaling=(16, 32, 64),
            k_scaling=(2, 4, 8),
            repeats=2,
            verify_samples=16,
            seed=7,
        )
        main = res["main"]
        self.assertEqual(main["leaves"], 512)
        self.assertEqual(main["picks"], 512 * 4)
        self.assertEqual(main["root_size_bytes"], 32)
        self.assertEqual(main["proof_depth_hashes"], int(math.log2(512)))
        self.assertEqual(main["proof_size_bytes"], 8 + 32 * main["proof_depth_hashes"])
        self.assertGreater(main["build_ms"]["median_ms"], 0)
        self.assertGreater(main["build_ms"]["min_ms"], 0)
        self.assertGreater(main["proof_verify_ms"]["median_ms"], 0)
        self.assertTrue(main["all_sampled_proofs_verify"])
        self.assertEqual(main["proof_verify_hash_calls"], main["proof_depth_hashes"] + 1)
        # Scaling rows exist with exact leaf/pick counts and depth.
        self.assertEqual([r["T"] for r in res["scaling_T"]], [16, 32, 64])
        for row in res["scaling_T"]:
            self.assertEqual(row["leaf_count"], row["T"] * 8)
            self.assertEqual(row["picks"], row["T"] * 8 * 4)
            self.assertEqual(row["proof_depth_hashes"], int(math.log2(row["leaf_count"])))
            self.assertEqual(row["proof_size_bytes"], 8 + 32 * row["proof_depth_hashes"])
            self.assertGreater(row["build_ms"]["median_ms"], 0)
        self.assertEqual([r["k"] for r in res["scaling_k"]], [2, 4, 8])
        self.assertTrue(
            res["scaling_k"][0]["avg_leaf_bytes"]
            < res["scaling_k"][1]["avg_leaf_bytes"]
            < res["scaling_k"][2]["avg_leaf_bytes"]
        )
        for row in res["scaling_k"]:
            self.assertEqual(row["picks"], 64 * 8 * row["k"])
            self.assertGreater(row["ms_per_pick"], 0)
        self.assertTrue(math.isfinite(res["build_T_power_exponent"]))
        self.assertTrue(res["checks"]["trace_leaf_count_equals_T_times_L"])
        self.assertTrue(res["checks"]["trace_root_is_32_bytes"])
        self.assertTrue(res["checks"]["trace_proof_size_equals_8_plus_32_per_level"])
        self.assertTrue(res["checks"]["trace_all_sampled_proofs_verify"])
        self.assertTrue(res["checks"]["trace_tampered_leaf_rejected"])
        self.assertTrue(res["checks"]["trace_tampered_proof_rejected"])
        self.assertTrue(res["checks"]["trace_root_stable_across_rebuilds"])
        self.assertTrue(all(isinstance(v, bool) for v in res["checks"].values()))
        self.assertTrue(_all_finite(res))


class TestGlobalHop(unittest.TestCase):
    def test_global_hop_bytes_and_latency_scaling(self):
        res = cb.bench_global_hop(
            E_values=(10, 100, 1000), d=4096, P=64, repeats=2, inner=2, seed=9
        )
        rows = {r["E"]: r for r in res["rows"]}
        self.assertEqual(sorted(rows), [10, 100, 1000])
        for E in (10, 100, 1000):
            row = rows[E]
            F = int(math.ceil(math.sqrt(E)))
            self.assertEqual(row["families"], F)
            self.assertEqual(row["centroid_bytes"], F * 4096 * 2)
            self.assertEqual(
                row["member_bytes_top_family"],
                row["chosen_family_member_count"] * 4096 * 2,
            )
            self.assertEqual(
                row["total_bytes_centroid_plus_top_family"],
                row["centroid_bytes"] + row["member_bytes_top_family"],
            )
            self.assertLessEqual(
                row["total_bytes_centroid_plus_top_family"],
                row["flat_all_E_prototype_bytes"],
            )
            self.assertGreaterEqual(row["total_bytes_over_sqrtE_d_bytes"], 1.5)
            self.assertLessEqual(row["total_bytes_over_sqrtE_d_bytes"], 2.5)
            self.assertGreater(row["pool_layer0_ms"]["median_ms"], 0)
            self.assertGreater(row["centroid_score_ms"]["median_ms"], 0)
            self.assertGreater(row["member_score_ms"]["median_ms"], 0)
            self.assertGreater(row["global_hop_compute_ms"]["median_ms"], 0)
            self.assertGreater(row["centroid_decode_int16_ms"]["median_ms"], 0)
            self.assertFalse(row["network_transfer_measured"])
            self.assertGreater(row["modeled_transfer_ms_at_10MBps"], 0)
            self.assertGreater(row["modeled_transfer_ms_at_50MBps"], 0)
            self.assertTrue(res["checks"][f"global_hop_E{E}_families_eq_ceil_sqrt_E"])
            self.assertTrue(res["checks"][f"global_hop_E{E}_centroid_bytes_exact"])
            self.assertTrue(res["checks"][f"global_hop_E{E}_member_bytes_exact"])
            self.assertTrue(res["checks"][f"global_hop_E{E}_total_bytes_le_flat"])
            self.assertTrue(res["checks"][f"global_hop_E{E}_latency_positive"])
        self.assertTrue(res["checks"]["global_hop_E1000_bytes_le_0.1_of_flat"])
        self.assertTrue(res["checks"]["global_hop_centroid_bytes_scale_sqrt"])
        self.assertTrue(all(isinstance(v, bool) for v in res["checks"].values()))
        self.assertTrue(_all_finite(res))


class TestLocalArrow(unittest.TestCase):
    def test_table_prediction_formula(self):
        self.assertAlmostEqual(
            cb.predict_arrow_overhead_ratio(100, 4096, 4, 16, lora_factor=1),
            (100 + 64) / 4096,
        )
        self.assertAlmostEqual(
            cb.predict_arrow_overhead_ratio(1000, 4096, 4, 16, lora_factor=1),
            (1000 + 64) / 4096,
        )
        self.assertAlmostEqual(
            cb.predict_arrow_overhead_ratio(1000, 4096, 4, 16, lora_factor=2),
            (1000 + 128) / 4096,
        )

    def test_measured_arrow_overhead_matches_table_and_reports_bounds(self):
        res = cb.bench_local_arrow(
            repeats=5, inner_base=1, inner_over=5, seed=11
        )
        self.assertEqual(res["params"]["d"], 4096)
        self.assertEqual(res["params"]["k"], 4)
        self.assertEqual(res["params"]["r"], 16)
        self.assertEqual(list(res["by_L"]), ["2", "4"])
        rows_by_key = {}
        for L in ("2", "4"):
            rows = res["by_L"][L]["rows"]
            self.assertEqual([r["A"] for r in rows], [10, 100, 1000])
            for r in rows:
                rows_by_key[(L, r["A"])] = r
                self.assertGreater(r["measured_arrow_overhead_ms"]["median_ms"], 0)
                self.assertGreater(r["measured_arrow_overhead_ms"]["min_ms"], 0)
                self.assertGreater(r["base_normalized_weight_ms"]["median_ms"], 0)
                self.assertGreater(r["measured_overhead_ratio_median"], 0)
                self.assertGreaterEqual(
                    r["measured_overhead_ratio_median"],
                    r["measured_overhead_ratio_min"],
                )
                self.assertAlmostEqual(
                    r["table_predicted_overhead_ratio"],
                    (r["A"] + 4 * 16) / 4096,
                )
                self.assertAlmostEqual(
                    r["actual_two_factor_predicted_ratio"],
                    (r["A"] + 2 * 4 * 16) / 4096,
                )
                self.assertIn("check_pass", r)
        for L in ("2", "4"):
            r10 = rows_by_key[(L, 10)]
            r100 = rows_by_key[(L, 100)]
            r1000 = rows_by_key[(L, 1000)]
            self.assertGreater(r1000["measured_overhead_ratio_median"], r100["measured_overhead_ratio_median"])
            self.assertGreater(r100["measured_overhead_ratio_median"], 0)
            # Broad sanity bounds with few repeats; full JSON has strict checks.
            self.assertLess(abs(r1000["measured_overhead_ratio_median"] - r1000["table_predicted_overhead_ratio"]), 0.15)
            self.assertGreater(r1000["measured_overhead_ratio_median"], 0.08)
            self.assertLess(r1000["measured_overhead_ratio_median"], 0.60)
            self.assertLess(abs(r100["measured_overhead_ratio_median"] - 0.04), 0.15)
            self.assertLess(abs(r10["measured_overhead_ratio_median"] - 0.018), 0.15)
        # L invariance: ratio is O(L*...)/O(L*d^2), so L=2 and L=4 agree.
        for A in (10, 100, 1000):
            diff = abs(
                rows_by_key[("2", A)]["measured_overhead_ratio_median"]
                - rows_by_key[("4", A)]["measured_overhead_ratio_median"]
            )
            self.assertLess(diff, 0.15)
        tol = res["tolerance"]
        self.assertIn("abs_pp", tol)
        self.assertIn("rel", tol)
        self.assertIn("stability_iqr_over_median_max", tol)
        self.assertIn("note", tol)
        self.assertTrue(all(isinstance(v, bool) for v in res["checks"].values()))
        self.assertTrue(_all_finite(res))


class TestSavedResults(unittest.TestCase):
    def test_results_json_contract_and_all_checks_true(self):
        self.assertTrue(RESULTS.exists(), f"missing {RESULTS}; run scripts/complexity_bench.py")
        data = json.loads(RESULTS.read_text())
        self.assertEqual(data["schema"], cb.SCHEMA)
        self.assertTrue(data["offline_only"])
        self.assertFalse(data["network_measured"])
        self.assertTrue(data["all_checks"])
        self.assertEqual(data["check_count"], len(data["checks"]))
        self.assertEqual(data["passed_check_count"], sum(1 for v in data["checks"].values() if v))
        self.assertTrue(all(data["checks"].values()))
        self.assertTrue(all(isinstance(v, bool) for v in data["checks"].values()))
        self.assertTrue(_all_finite(data))

        # Arrow: A=10/100/1000, L=2 and L=4, median+min recorded.
        arrow = data["local_arrow"]
        for L in ("2", "4"):
            rows = arrow["by_L"][L]["rows"]
            self.assertEqual([r["A"] for r in rows], [10, 100, 1000])
            for r in rows:
                self.assertIn("median_ms", r["base_normalized_weight_ms"])
                self.assertIn("min_ms", r["base_normalized_weight_ms"])
                self.assertIn("median_ms", r["measured_arrow_overhead_ms"])
                self.assertIn("min_ms", r["measured_arrow_overhead_ms"])
                self.assertIn("table_predicted_overhead_pct", r)
                self.assertIn("measured_overhead_pct", r)
        # Table comparison values at the primary L=4.
        rows4 = {r["A"]: r for r in arrow["by_L"]["4"]["rows"]}
        self.assertAlmostEqual(rows4[100]["table_predicted_overhead_pct"], 4.00390625, places=4)
        self.assertAlmostEqual(rows4[1000]["table_predicted_overhead_pct"], 25.9765625, places=4)
        self.assertLessEqual(abs(rows4[100]["diff_vs_table_pp"]), 4.0)
        self.assertLessEqual(abs(rows4[1000]["diff_vs_table_pp"]), 4.0)
        self.assertIn("measurement_note", arrow)

        # Trace at T=1024, L=32, k=4.
        trace = data["trace_merkle"]
        main = trace["main"]
        self.assertEqual((main["T"], main["L"], main["k"]), (1024, 32, 4))
        self.assertEqual(main["leaves"], 1024 * 32)
        self.assertEqual(main["picks"], 1024 * 32 * 4)
        self.assertEqual(main["root_size_bytes"], 32)
        self.assertEqual(main["proof_depth_hashes"], 15)
        self.assertEqual(main["proof_size_bytes"], 8 + 32 * 15)
        self.assertGreater(main["build_ms"]["median_ms"], 0)
        self.assertGreater(main["build_ms"]["min_ms"], 0)
        self.assertGreater(main["proof_verify_ms"]["median_ms"], 0)
        self.assertGreater(main["proof_verify_ms"]["min_ms"], 0)
        self.assertTrue(main["all_sampled_proofs_verify"])
        self.assertEqual(main["proof_verify_hash_calls"], 16)
        self.assertGreater(main["total_leaf_bytes"], 4_000_000)
        self.assertLess(main["total_leaf_bytes"], 6_000_000)
        self.assertTrue(0.75 <= trace["build_T_power_exponent"] <= 1.25)
        self.assertTrue(1.0 <= trace["k8_over_k4_build_ratio"] <= 2.2)

        # Global hop at E=10, 100, 1000.
        hop = data["global_hop"]
        rows = {r["E"]: r for r in hop["rows"]}
        self.assertEqual(sorted(rows), [10, 100, 1000])
        self.assertEqual(rows[10]["families"], 4)
        self.assertEqual(rows[100]["families"], 10)
        self.assertEqual(rows[1000]["families"], 32)
        self.assertEqual(rows[10]["centroid_bytes"], 4 * 4096 * 2)
        self.assertEqual(rows[1000]["centroid_bytes"], 32 * 4096 * 2)
        self.assertLessEqual(rows[1000]["total_bytes_centroid_plus_top_family"], 0.10 * rows[1000]["flat_all_E_prototype_bytes"])
        self.assertFalse(rows[10]["network_transfer_measured"])
        self.assertIn("latency_interpretation", hop)
        self.assertIn("tolerance", hop)

        # §16 comparison table is present and every section states tolerance.
        self.assertGreaterEqual(len(data["section16_comparison"]), 3)
        self.assertIn("tolerance", arrow)
        self.assertIn("tolerance", trace)
        self.assertIn("tolerance", hop)


if __name__ == "__main__":
    unittest.main()
