#!/usr/bin/env python3
"""Tests for scripts/spec_reindex.py (offline, deterministic)."""
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "spec_reindex.py"


class TestSpecReindex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls.tmp.name)
        cls.out_json = tmp / "spec_reindex.json"
        cls.out_md = tmp / "SPEC_REINDEX_STATUS.md"
        subprocess.run(
            [sys.executable, str(SCRIPT), "--no-live", "--out-json", str(cls.out_json), "--out-md", str(cls.out_md)],
            cwd=str(ROOT), check=True, capture_output=True, text=True,
        )
        cls.data = json.loads(cls.out_json.read_text())
        cls.items = cls.data["items"]
        cls.by_id = {it["id"]: it for it in cls.items}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_totals_and_preserved_ids(self):
        d = self.data
        self.assertEqual(d["total_items"], 313)
        self.assertEqual(d["preserved_ids_count"], 258)
        self.assertEqual(d["new_items_count"], 55)
        self.assertEqual(len(d["items"]), 313)
        self.assertEqual(len({x["id"] for x in d["items"]}), 313)
        self.assertEqual(d["baseline"]["total_items"], 258)

    def test_counts_sum_and_statuses_valid(self):
        d = self.data
        c = d["counts"]
        self.assertEqual(set(c), {"pass", "partial", "miss", "blocked"})
        self.assertEqual(sum(c.values()), d["total_items"])
        self.assertEqual(c["pass"], 232)
        self.assertEqual(c["partial"], 55)
        self.assertEqual(c["miss"], 23)
        self.assertEqual(c["blocked"], 3)
        self.assertEqual(d["not_hit_count"], 81)
        self.assertAlmostEqual(d["hit_rate"], 232 / 313, places=4)
        self.assertAlmostEqual(d["not_hit_rate_strict_partial_miss_blocked"], 81 / 313, places=4)
        for it in d["items"]:
            self.assertIn(it["status"], ("pass", "partial", "miss", "blocked"), it["id"])

    def test_high_priority_counts_sum(self):
        h = self.data["high_priority"]
        expected = sum(1 for it in self.items if it["priority"] == "high")
        self.assertEqual(sum(h.values()), expected)

    def test_new_v053_sections_present(self):
        ids = {it["id"] for it in self.items}
        self.assertTrue({"G16", "G17", "G18", "G19", "L11", "L12", "R27", "R28", "AB01"} <= ids)
        self.assertEqual(len([i for i in ids if i.startswith("U")]), 27)
        self.assertTrue({"RT01", "RT02", "RT03", "RT04", "RT05", "LG01", "LG02", "LG03", "LG04", "LG05", "LG06"} <= ids)
        self.assertTrue({f"W0{i}" for i in range(1, 9)} <= ids)
        secs = {it["section"] for it in self.items}
        self.assertTrue({"21", "22", "23"} <= secs)

    def test_honest_statuses_no_fake_live_pass(self):
        # Live gaps remain honest
        self.assertEqual(self.by_id["G01"]["status"], "miss")
        self.assertEqual(self.by_id["G06"]["status"], "miss")
        self.assertEqual(self.by_id["G10"]["status"], "miss")
        self.assertEqual(self.by_id["G14"]["status"], "miss")
        self.assertEqual(self.by_id["L03"]["status"], "miss")
        self.assertEqual(self.by_id["M12"]["status"], "miss")
        self.assertEqual(self.by_id["G15"]["status"], "partial")
        self.assertEqual(self.by_id["R19"]["status"], "miss")
        self.assertEqual(self.by_id["K01"]["status"], "miss")
        self.assertEqual(self.by_id["B07"]["status"], "blocked")
        self.assertEqual(self.by_id["R28"]["status"], "blocked")
        self.assertEqual(self.by_id["U25"]["status"], "blocked")
        self.assertEqual(self.by_id["U27"]["status"], "miss")
        # Wave2 local/sim results are partial and explicitly not live deployed
        for i in range(1, 9):
            it = self.by_id[f"W0{i}"]
            self.assertEqual(it["status"], "partial", it["id"])
            self.assertTrue(it["local_tested"])
            self.assertIs(it["live_deployed"], False)
        # No item claiming live_deployed=false is marked pass
        for it in self.items:
            if it.get("live_deployed") is False:
                self.assertEqual(it["status"], "partial", it["id"])

    def test_userland_statuses(self):
        self.assertEqual(self.by_id["U17"]["status"], "pass")   # v0.2.0 releases now present + E2E
        self.assertEqual(self.by_id["U23"]["status"], "pass")   # install E2E
        self.assertEqual(self.by_id["U24"]["status"], "pass")   # GPU bundle pipeline exists
        self.assertEqual(self.by_id["U25"]["status"], "blocked")  # GPU ISO hardware validation
        self.assertEqual(self.by_id["U14"]["status"], "partial")  # uid-compartment fallback not bwrap
        self.assertEqual(self.by_id["U18"]["status"], "partial")  # invention path not E2E
        self.assertEqual(self.by_id["U19"]["status"], "partial")  # context self-heal not E2E
        self.assertEqual(self.by_id["U21"]["status"], "partial")  # multi-turn loop not E2E

    def test_wave2_evidence_loaded(self):
        w = self.data["wave2_evidence"]
        expected = {
            "w42_live_trace_receipt", "w43_outside_verifier", "w44_xstest_or_bench",
            "w45_bench_gap_closure", "w46_coin_audit_reconciliation", "w47_verifier_audit_pipeline",
            "w48_holoio2_exactness_report", "w49_specialists_verified_traffic",
        }
        self.assertEqual(set(w), expected)
        for k in expected:
            self.assertTrue(w[k]["present"], k)
            self.assertTrue(pathlib.Path(ROOT / w[k]["path"]).exists(), k)
        self.assertTrue(w["w42_live_trace_receipt"]["all_checks_true"])
        self.assertIs(w["w42_live_trace_receipt"]["live_deployed"], False)
        self.assertTrue(w["w43_outside_verifier"]["all_checks_true"])
        self.assertIs(w["w43_outside_verifier"]["outside_human_party"], False)
        self.assertTrue(w["w44_xstest_or_bench"]["smoke_only"])
        self.assertFalse(w["w44_xstest_or_bench"]["official_scores"])
        self.assertEqual(w["w45_bench_gap_closure"]["local_plumbing_complete_count"], 7)
        self.assertEqual(w["w45_bench_gap_closure"]["can_pass_audit_locally_count"], 0)
        self.assertIs(w["w46_coin_audit_reconciliation"]["live_flags"]["onchain_staking_program_verified"], False)
        self.assertIs(w["w46_coin_audit_reconciliation"]["live_flags"]["wire_token_mint_verified"], True)
        self.assertIs(w["w47_verifier_audit_pipeline"]["outside_human_verifier"], False)
        self.assertTrue(w["w47_verifier_audit_pipeline"]["all_local_checks_pass"])
        self.assertIsNone(w["w48_holoio2_exactness_report"]["summary"]["holoio2_verified_exact_rate"])
        self.assertIs(w["w48_holoio2_exactness_report"]["summary"]["holoio2_exact"], False)
        self.assertIs(w["w49_specialists_verified_traffic"]["real_score"], False)
        self.assertTrue(w["w49_specialists_verified_traffic"]["synthetic_demo"])
        self.assertIs(w["w49_specialists_verified_traffic"]["route_trace_live_deployed"], False)

    def test_userland_evidence_loaded(self):
        u = self.data["userland_evidence"]
        e = u["e2e"]
        self.assertTrue(e["e2e_boot_direct_v0.2.0.json"]["all_checks_true"])
        self.assertEqual(e["e2e_boot_direct_v0.2.0.json"]["checks_true"], 15)
        self.assertEqual(e["e2e_boot_direct_v0.2.0.json"]["checks_total"], 15)
        self.assertTrue(e["e2e_install_v0.2.0.json"]["all_checks_true"])
        self.assertEqual(e["e2e_installed_boot_v0.2.0.json"]["default_tools"], 13)
        self.assertEqual(e["e2e_container_v0.2.0.json"]["sandbox"], "uid-compartment")

    def test_markdown_written_and_mentions_counts(self):
        txt = self.out_md.read_text()
        self.assertIn("Total items: 313", txt)
        self.assertIn("Fully hit (pass): **232**", txt)
        self.assertIn("Blocked: **3**", txt)
        self.assertIn("U17", txt)
        self.assertIn("W08", txt)
        self.assertIn("B07`: miss -> blocked", txt)


if __name__ == "__main__":
    unittest.main()
