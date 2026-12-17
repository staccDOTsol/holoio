#!/usr/bin/env python3
"""Tests for web/landing_api.py (Python wrapper around the static demo)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import landing_api as api  # noqa: E402


class LandingApiTests(unittest.TestCase):
    def test_manifest_fields(self):
        m = api.landing_manifest()
        self.assertEqual(m["component"], "w18_web_demo")
        self.assertEqual(m["entrypoint"], "web/index.html")
        self.assertTrue(m["single_file"])
        self.assertEqual(m["collection_url"], api.COLLECTION_URL)
        self.assertEqual(m["spec_terms"]["receipt_fields"], ["payment", "verification", "slot"])
        self.assertEqual(m["spec_terms"]["cairn_schema"], "qwg/cairn/1")
        self.assertIn("manifest(S)", m["spec_terms"]["manifest"])
        self.assertEqual([l["name"] for l in m["lanes"]], ["Compiled", "Specialist", "Personal", "Router"])
        self.assertEqual(len(m["proof_bullets"]), 3)
        self.assertIn("demos", m["sections"])
        self.assertIn("swarm", m["sections"])

    def test_static_checks(self):
        c = api.static_checks()
        self.assertTrue(c["ok"], json.dumps(c, indent=2))
        self.assertEqual(c["missing_terms"], [])
        self.assertEqual(c["missing_ids"], [])
        self.assertTrue(c["no_external_script"])
        self.assertTrue(c["no_network_calls"])
        self.assertTrue(c["launch_copy_present"])

    def test_launch_copy_contains_cta_and_blocks(self):
        text = api.LAUNCH_COPY.read_text(encoding="utf-8")
        self.assertIn(api.COLLECTION_URL, text)
        for needle in ["## Hero", "## Three proof bullets", "## CTA", "Compact disclosure"]:
            self.assertIn(needle, text)
        self.assertIn("no outside verifier yet", text)
        self.assertIn("coin not minted", text)

    def test_smoke_test_passes_and_is_deterministic(self):
        r1 = api.run_smoke()
        r2 = api.run_smoke()
        self.assertTrue(r1["ok"], json.dumps(r1.get("failed"), indent=2))
        self.assertEqual(r1["checks_failed"], 0)
        self.assertGreaterEqual(r1["checks_total"], 40)
        self.assertEqual(r1["outputs_digest_sha256"], r2["outputs_digest_sha256"])
        self.assertEqual(r1["core_script_sha256"], r2["core_script_sha256"])
        self.assertTrue(r1["outputs"]["echo"]["exact"])
        self.assertEqual(r1["outputs"]["xmemory"]["answer"], "12C")
        self.assertTrue(r1["outputs"]["zero_order"]["converged"])

    def test_evidence_bundle(self):
        ev = api.build_evidence(include_smoke=True)
        self.assertTrue(ev["ok"])
        self.assertFalse(ev["gate_claims"]["outside_verifier"])
        self.assertFalse(ev["gate_claims"]["coin_minted"])
        self.assertEqual(ev["manifest"]["cta"]["url"], api.COLLECTION_URL)
        self.assertEqual(ev["smoke_test"]["returncode"], 0)
        # round-trip JSON
        again = json.loads(json.dumps(ev))
        self.assertEqual(again["files"]["web/index.html"]["sha256"], api.sha256_file(api.INDEX_HTML))

    def test_cli_check_exit_zero(self):
        proc = subprocess.run(
            [sys.executable, str(HERE / "landing_api.py"), "--check"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(data["static_checks"]["ok"])
        self.assertTrue(data["smoke_test"]["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
