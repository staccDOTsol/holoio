"""Tests for scripts/pow_cost_measurement.py (step 6 gate: PoW cost measurement only).

Run: /Users/stacc/holoio/.venv/bin/python -m unittest tests/test_pow_cost.py -v
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.pow_cost_measurement import (
    BASELINE_SECONDS_DEFAULT,
    HEADER_BYTES_PER_EXPERT,
    HoloioForwardHasher,
    Sha256StubHasher,
    bits_for_budget,
    build_mock_manifest,
    calibrate_hashrate,
    decide,
    measure_overhead,
    per_expert_target,
    pow_search,
    project_block_cost,
    resolve_checkpoint,
    run_measurement,
    target_from_bits,
    verify_pow,
)

RESULTS_JSON = ROOT / "results" / "pow_cost_measurement.json"


class TestMockManifestAndOverhead(unittest.TestCase):
    def test_mock_manifest_deterministic_and_lookup(self):
        for n in (10, 100):
            a = build_mock_manifest(n, slot=1234, seed=7)
            b = build_mock_manifest(n, slot=1234, seed=7)
            self.assertEqual(a["manifest_hash"], b["manifest_hash"])
            self.assertEqual(len(a["manifest"]["experts"]), n)
            self.assertEqual(len({e["expert_hash"] for e in a["manifest"]["experts"]}), n)
            for e in a["manifest"]["experts"]:
                self.assertIn(e["expert_hash"], a["by_hash"])
                self.assertEqual(a["by_hash"][e["expert_hash"]], e)
                self.assertEqual(len(e["expert_hash"]), 64)
                self.assertEqual(len(e["adapter_hash"]), 64)
                self.assertEqual(len(e["arrow_fp"]), 64)
            # slot/seed change the manifest hash
            self.assertNotEqual(a["manifest_hash"], build_mock_manifest(n, slot=1235, seed=7)["manifest_hash"])

    def test_per_expert_target_deterministic_and_expert_specific(self):
        man = build_mock_manifest(10, slot=1234, seed=7)
        e1, e2 = man["manifest"]["experts"][0], man["manifest"]["experts"][1]
        t1a = per_expert_target(man["manifest_hash"], e1["expert_hash"], 20)
        t1b = per_expert_target(man["manifest_hash"], e1["expert_hash"], 20)
        t2 = per_expert_target(man["manifest_hash"], e2["expert_hash"], 20)
        self.assertEqual(t1a, t1b)
        self.assertNotEqual(t1a["derivation_hash"], t2["derivation_hash"])
        self.assertEqual(int(t1a["target_hex"], 16), target_from_bits(20))

    def test_overhead_measurement_small(self):
        for n in (10, 100):
            ov = measure_overhead(n, slot=1234, seed=7, bits=20)
            self.assertTrue(ov["lookup_ok"])
            self.assertEqual(ov["header_bytes"], n * HEADER_BYTES_PER_EXPERT)
            self.assertEqual(ov["header_bytes"], n * 32)
            # lookup + target derivation must be microseconds, well under 1% of a 1 s block
            self.assertLess(ov["manifest_lookup_total_us"], 10_000)
            self.assertLess(ov["target_derivation_total_us"], 100_000)
            self.assertLess(ov["manifest_build_ms"], 50)


class TestDifficultyAndPoW(unittest.TestCase):
    def test_target_and_budget_calibration(self):
        self.assertEqual(target_from_bits(0), 1 << 256)
        self.assertEqual(target_from_bits(2), 1 << 254)
        self.assertEqual(target_from_bits(256), 1)
        # 1e6 H/s * 1 s -> 19 bits (2^19 <= 1e6 < 2^20)
        self.assertEqual(bits_for_budget(1_000_000, 1.0), 19)
        # aggregate-fixed divides work by N
        self.assertEqual(bits_for_budget(1_000_000, 1.0, 100, "aggregate_fixed"), 13)
        self.assertEqual(bits_for_budget(1_000_000, 1.0, 10, "aggregate_fixed"), 16)
        with self.assertRaises(ValueError):
            bits_for_budget(1e6, 1.0, 10, "bogus")

    def test_stub_pow_search_verify_and_determinism(self):
        hasher = Sha256StubHasher()
        eh = bytes.fromhex(build_mock_manifest(3)["manifest"]["experts"][0]["expert_hash"])
        prev = b"\x11" * 32
        bits = 8  # expected 256 attempts, ~microseconds
        rec = pow_search(hasher, eh, prev, bits)
        self.assertTrue(verify_pow(hasher, eh, prev, rec["nonce"], bits)["valid"])
        # nonce scan order is deterministic: same nonce on rerun
        rec2 = pow_search(hasher, eh, prev, bits)
        self.assertEqual(rec["nonce"], rec2["nonce"])
        self.assertEqual(rec["digest"], rec2["digest"])
        self.assertEqual(rec["attempts"], rec["nonce"] + 1)
        self.assertLess(int(rec["digest"], 16), target_from_bits(bits))
        # wrong nonce / harder target fails verification
        self.assertFalse(verify_pow(hasher, eh, prev, rec["nonce"] + 1, 24)["valid"])

    def test_hashrate_calibration(self):
        hasher = Sha256StubHasher()
        hr = calibrate_hashrate(hasher.digest_preimage, 5000)
        self.assertEqual(hr["hashes"], 5000)
        self.assertGreater(hr["hashrate_hps"], 100_000)
        self.assertGreater(hr["wall_s"], 0)

    @unittest.skipUnless(resolve_checkpoint(), "no HoloIO-1 checkpoint available")
    def test_real_forward_digest_deterministic_and_pow(self):
        hasher = HoloioForwardHasher()
        pre = b"pow-test-preimage"
        d1 = hasher.digest_preimage(pre)
        d2 = hasher.digest_preimage(pre)
        self.assertEqual(len(d1), 32)
        self.assertEqual(d1, d2)  # same machine / same kernels
        eh = bytes.fromhex(build_mock_manifest(3)["manifest"]["experts"][0]["expert_hash"])
        prev = b"\x22" * 32
        rec = pow_search(hasher, eh, prev, 2, max_attempts=256)  # ~4 expected forwards
        self.assertTrue(verify_pow(hasher, eh, prev, rec["nonce"], 2)["valid"])
        self.assertLess(int(rec["digest"], 16), target_from_bits(2))


class TestProjectionsAndDecision(unittest.TestCase):
    def test_per_expert_fixed_scales_linearly_with_block_time(self):
        hps = 1_000_000.0
        p10 = project_block_cost(10, hps, 1.0, "per_expert_fixed", "cpu", parallel_workers=4)
        p100 = project_block_cost(100, hps, 1.0, "per_expert_fixed", "cpu", parallel_workers=4)
        self.assertEqual(p10["difficulty_bits_per_expert"], p100["difficulty_bits_per_expert"])
        self.assertAlmostEqual(p10["per_expert_seconds"], p100["per_expert_seconds"])
        self.assertAlmostEqual(p100["serial_block_seconds"], 10.0 * p10["serial_block_seconds"])
        self.assertGreater(p100["serial_block_time_multiplier_vs_baseline"], 19.0)
        self.assertEqual(p100["header_bytes"], 3200)
        self.assertAlmostEqual(p100["ideal_parallel_block_seconds"], p100["serial_block_seconds"] / 4)
        self.assertTrue(p100["verifier_ok_under_10pct_block"])

    def test_aggregate_fixed_dilutes_per_expert_work(self):
        hps = 1_000_000.0
        p10 = project_block_cost(10, hps, 1.0, "aggregate_fixed", "cpu")
        p100 = project_block_cost(100, hps, 1.0, "aggregate_fixed", "cpu")
        self.assertAlmostEqual(p10["per_expert_seconds"] * 10, 1.0, delta=0.6)
        self.assertAlmostEqual(p100["per_expert_seconds"] * 100, 1.0, delta=0.6)
        self.assertAlmostEqual(p100["per_expert_seconds"], p10["per_expert_seconds"] / 10, delta=0.02)
        self.assertLess(p100["serial_block_seconds"], 2.0)
        self.assertLess(p100["per_expert_seconds"], 0.02)

    def _synthetic_projections(self, serial_mult, per_expert_s):
        return {
            "v": {
                "mode": {
                    "10": {"n_experts": 10, "serial_block_seconds": 1.0, "serial_block_time_multiplier_vs_baseline": 1.0, "per_expert_seconds": per_expert_s * 10},
                    "100": {"n_experts": 100, "serial_block_seconds": serial_mult, "serial_block_time_multiplier_vs_baseline": serial_mult, "per_expert_seconds": per_expert_s},
                }
            }
        }

    def _overhead(self):
        return {"100": {"manifest_build_ms": 0.2, "manifest_lookup_total_us": 3.0, "target_derivation_total_us": 150.0}}

    def test_decision_keep_requires_both_block_time_and_sybil_cost(self):
        keep = decide(self._synthetic_projections(1.5, 0.8), self._overhead())
        self.assertEqual(keep["decision"], "keep_expert_hash_header_rule")
        self.assertTrue(keep["step_6_header_rule_exists"])
        self.assertTrue(keep["any_variant_mode_scales"])

        # fast block but tiny per-expert work (aggregate dilution) -> drop
        dilute = decide(self._synthetic_projections(1.0, 0.01), self._overhead())
        self.assertEqual(dilute["decision"], "drop_expert_hash_header_rule")
        self.assertFalse(dilute["step_6_header_rule_exists"])

        # strong per-expert work but 100x block time -> drop
        slow = decide(self._synthetic_projections(100.0, 1.0), self._overhead())
        self.assertEqual(slow["decision"], "drop_expert_hash_header_rule")

    def test_decision_drop_on_actual_scaling_shape(self):
        projs = {
            "sha256_stub": {
                "per_expert_fixed": {"10": project_block_cost(10, 5e6, 1.0, "per_expert_fixed"), "100": project_block_cost(100, 5e6, 1.0, "per_expert_fixed")},
                "aggregate_fixed": {"10": project_block_cost(10, 5e6, 1.0, "aggregate_fixed"), "100": project_block_cost(100, 5e6, 1.0, "aggregate_fixed")},
            }
        }
        d = decide(projs, {"100": measure_overhead(100)})
        self.assertEqual(d["decision"], "drop_expert_hash_header_rule")
        self.assertTrue(d["overhead_ok"])
        self.assertFalse(d["any_variant_mode_scales"])
        self.assertEqual(len(d["failing_variant_modes"]), 2)


class TestIntegrationAndEvidence(unittest.TestCase):
    def test_small_stub_only_run(self):
        res = run_measurement(
            expert_counts=[4, 8],
            baseline_seconds=1.0,
            use_forward=False,
            stub_calibration_hashes=20_000,
            stub_measure_bits_cap=8,
        )
        self.assertEqual(res["decision"]["decision"], "drop_expert_hash_header_rule")
        self.assertFalse(res["decision"]["step_6_header_rule_exists"])
        self.assertTrue(res["checks"]["sha256_stub_pow_valid_all_experts"])
        self.assertTrue(res["checks"]["mock_manifest_deterministic"])
        self.assertTrue(res["checks"]["decision_matches_criteria"])
        self.assertFalse(res["environment"]["mlx_forward_available"])
        self.assertIn("sha256_stub", res["variants"])

    @unittest.skipUnless(RESULTS_JSON.is_file(), "results/pow_cost_measurement.json not generated yet")
    def test_results_json_evidence(self):
        r = json.loads(RESULTS_JSON.read_text())
        self.assertTrue(r["all_checks_true"])
        self.assertEqual(r["passed"], r["total"])
        self.assertGreaterEqual(r["total"], 15)
        self.assertTrue(all(r["checks"].values()))
        self.assertEqual(r["decision"]["decision"], "drop_expert_hash_header_rule")
        self.assertFalse(r["recommendation"]["step_6_header_rule_exists"])
        # honest bookends: SPEC 7 stays serving proof; stub vs real forward marked
        self.assertIn("SPEC 7", r["honesty"]["serving_proof"])
        self.assertIn("NOT", r["honesty"]["serving_proof"])
        self.assertIn("NOT a model forward", r["honesty"]["pow_variants"]["sha256_stub"])
        self.assertFalse(r["honesty"]["header_rule_implemented"])

        # both expert counts measured, both difficulty modes projected
        for name in ("sha256_stub", "holoio_forward"):
            v = r["variants"][name]
            self.assertTrue(v["all_pow_valid"])
            for n in ("10", "100"):
                self.assertIn(n, v["measured"])
                self.assertIn(n, v["projections"]["per_expert_fixed"])
                self.assertIn(n, v["projections"]["aggregate_fixed"])
                self.assertTrue(v["measured"][n]["verify_all_valid"])
            p100_seq = v["projections"]["per_expert_fixed"]["100"]
            p100_agg = v["projections"]["aggregate_fixed"]["100"]
            self.assertGreater(p100_seq["serial_block_time_multiplier_vs_baseline"], 50.0)
            self.assertLess(p100_agg["per_expert_seconds"], 0.02)
            self.assertEqual(p100_seq["header_bytes"], 3200)

        # overhead breakdown present and negligible at 100 experts
        ov100 = r["overhead_by_experts"]["100"]
        self.assertTrue(ov100["lookup_ok"])
        self.assertLess(
            ov100["manifest_build_ms"] * 1000.0 + ov100["manifest_lookup_total_us"] + ov100["target_derivation_total_us"],
            10_000.0,  # < 10 ms, i.e. < 1% of a 1 s block
        )
        # forward variant really used the real model when a checkpoint is available
        if r["environment"]["mlx_forward_available"]:
            self.assertIn("holoio_forward", r["variants"])
            self.assertTrue(r["checks"]["real_forward_pow_valid_all_experts"])
            self.assertLess(r["variants"]["holoio_forward"]["hashrate"]["hashrate_hps"], 100_000)
            self.assertGreater(r["variants"]["sha256_stub"]["hashrate"]["hashrate_hps"], 100_000)
        # runtime budget
        self.assertLess(r["runtime_s"], 180.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
