"""Tests for w40 marketing launch docs + claims lint.

Run: /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_marketing_claims -v
"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.verify_marketing_claims import (  # noqa: E402
    CLAIMS_DOC,
    LAUNCH_DOC,
    OUT,
    REQUIRED_CLAIM_IDS,
    REQUIRED_LAUNCH_PATTERNS,
    TRUTH,
    lint_text,
    no_posting_scan,
    parse_claims_ledger,
    required_launch_missing,
    verify_all,
    verify_evidence_content,
)

PY = "/Users/stacc/holoio/.venv/bin/python"


class TestMarketingDocsExist(unittest.TestCase):
    def test_files_exist(self):
        self.assertTrue(LAUNCH_DOC.exists(), LAUNCH_DOC)
        self.assertTrue(CLAIMS_DOC.exists(), CLAIMS_DOC)

    def test_launch_doc_required_sections_and_truth(self):
        text = LAUNCH_DOC.read_text(encoding="utf-8")
        self.assertEqual(required_launch_missing(text), [])
        self.assertRegex(text, r"DRAFT\s*[—–-]\s*DO NOT POST")
        self.assertRegex(text, r"X\s+thread[^\n]*DRAFT\s*[—–-]\s*DO NOT POST")
        self.assertRegex(text, r"pump\.fun[^\n]*template[^\n]*DRAFT\s*[—–-]\s*DO NOT POST")
        self.assertRegex(text, r"CA\s*[:=]\s*TBD")
        self.assertIn("Pinned FAQ", text)
        self.assertIn("Reply hooks", text)
        # At least three DRAFT markers: header, X thread, pump.fun template.
        self.assertGreaterEqual(len(re.findall(r"DRAFT\s*[—–-]\s*DO NOT POST", text)), 3)
        # Required truthful statements, not just keywords.
        self.assertRegex(text, r"header\s+present\s+only")
        self.assertRegex(text, r"pending[^\n]{0,60}w41_real_receipt")
        self.assertRegex(text, r"Gate\s*1\s*=\s*HEADER_ONLY")
        self.assertRegex(text, r"Gate\s*5\s*=\s*BLOCKED")
        self.assertRegex(text, r"Gate\s*6\s*=\s*MEASURED_DROPPED")
        self.assertRegex(text, r"not\s+launched")
        self.assertRegex(text, r"not\s+minted")
        self.assertRegex(text, r"no\s+CA")
        self.assertRegex(text, r"no\s+(?:external\s+)?audit")

    def test_no_ca_other_than_tbd(self):
        for path in (LAUNCH_DOC, CLAIMS_DOC):
            text = path.read_text(encoding="utf-8")
            for line in text.splitlines():
                for m in re.finditer(r"(?i)\bCA\s*[:=]\s*([A-Za-z0-9]+)", line):
                    self.assertEqual(m.group(1).upper(), "TBD", f"{path}:{line}")
            self.assertNotRegex(text, r"pump\.fun/coin/")
            # No Solana-looking mint addresses pasted into copy.
            self.assertNotRegex(text, r"(?i)\bCA\s*[:=]\s*[1-9A-HJ-NP-Za-km-z]{20,}")

    def test_docs_are_lint_clean(self):
        for path in (LAUNCH_DOC, CLAIMS_DOC):
            v = lint_text(path.read_text(encoding="utf-8"), str(path))
            self.assertEqual(v, [], f"lint violations in {path}: {v}")

    def test_no_posting_actions(self):
        for path in (LAUNCH_DOC, CLAIMS_DOC):
            self.assertEqual(no_posting_scan(path.read_text(encoding="utf-8")), [])


class TestClaimsLintBlocksOverclaims(unittest.TestCase):
    def assertBlocked(self, text, expected_rule=None):
        v = lint_text(text)
        self.assertTrue(v, f"expected lint violation for: {text!r}")
        if expected_rule:
            self.assertIn(expected_rule, {x["rule"] for x in v}, f"{text!r} -> {v}")

    def test_blocks_receipt_live_verifiable_replayable(self):
        samples = [
            "The X-Holo-Receipt is live on both gateways.",
            "Our receipt is verifiable today.",
            "Replayable receipts are live now.",
            "Both gateways now return a signed receipt.",
            "The signed three-field receipt is deployed.",
            "X-Holo-Receipt is live.",
            "The receipt is now verifiable and replayable.",
            "Live receipts for everyone.",
            "The header passes as a receipt.",
            "The header is enough.",
            "No cap: the receipt is live.",
            "The receipt is live, not a stub.",
            "The receipt is live after all.",
            "The receipt is live yet.",
            "The X-Holo-Receipt is now a signed receipt.",
            "The header is now a signed receipt.",
        ]
        for s in samples:
            with self.subTest(s=s):
                self.assertBlocked(s)

    def test_blocks_gate_overclaims(self):
        samples = [
            "Gate 1 passed.",
            "Gate 1 PASS",
            "Gate 5 passed.",
            "Gate 5 is green.",
            "Gate 5 PASS",
            "Gate 6 PASS.",
            "Gate 6 passed.",
            "6 PASS",
            "All six gates pass.",
            "Gates 1-5 + 7 PASS",
            "pass_count: 6",
            "Gate 6 is a PASS gate.",
            "Manifest gating passed.",
            "Manifest-gated /v1/models is live.",
        ]
        for s in samples:
            with self.subTest(s=s):
                self.assertBlocked(s)

    def test_blocks_coin_launch_minted_and_bad_ca(self):
        samples = [
            "Coin is live on pump.fun.",
            "$HOLOIO minted.",
            "Token launched on pump.fun.",
            "Coin exists.",
            "Launched on pump.fun today.",
            "CA: 7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
            "contract address: 7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
            "mint address is 7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
            "https://pump.fun/coin/7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
        ]
        for s in samples:
            with self.subTest(s=s):
                self.assertBlocked(s)

    def test_blocks_audit_and_fraud_overclaims(self):
        samples = [
            "Fully audited by a top firm.",
            "The protocol is audited.",
            "Audit passed clean.",
            "No fraud possible.",
            "Fraud-proof protocol.",
            "This is trustless.",
        ]
        for s in samples:
            with self.subTest(s=s):
                self.assertBlocked(s)

    def test_blocks_paid_call_claims(self):
        samples = [
            "We have 10,000 verified paid calls.",
            "Paid calls: 500",
            "We have unverified paid calls from strangers.",
            "Verified paid calls from outside users.",
            "Verified calls are flowing.",
            "500 paid buyers this week.",
        ]
        for s in samples:
            with self.subTest(s=s):
                self.assertBlocked(s)

    def test_blocks_invented_metrics(self):
        samples = [
            "99.9% accuracy on benchmarks.",
            "3x faster than vLLM.",
            "10,000 users already.",
            "5000 followers.",
            "Latency p50 12 ms.",
            "Throughput 500 req/s.",
            "HOLOIO-2 scored 394/436 on seed 7007.",
            "HOLOIO-2 polish2 fresh seed 7007 90.37%.",
            "Post-polish2 score 90.37.",
            "Accuracy improved 40%.",
        ]
        for s in samples:
            with self.subTest(s=s):
                self.assertBlocked(s)

    def test_blocks_post_polish2_metrics(self):
        for s in [
            "394/436",
            "90.37%",
            "391/436",
            "89.68%",
            "HOLOIO-2: 394/436 = 90.37%",
        ]:
            with self.subTest(s=s):
                self.assertBlocked(s)


class TestClaimsLintAllowsTruth(unittest.TestCase):
    def assertAllowed(self, text):
        v = lint_text(text)
        self.assertEqual(v, [], f"unexpected violation for {text!r}: {v}")

    def test_allows_negated_and_pending_truth(self):
        samples = [
            "Both gateways emit an X-Holo-Receipt header; it is temporary and header present only.",
            "The receipt is not live; signed receipt pending w41_real_receipt.",
            "The temporary header is not a signed three-field receipt; not verifiable, not replayable.",
            "Not live. Not verifiable. Not replayable.",
            "Signed three-field receipt pending w41_real_receipt.",
            "Gate 1 = HEADER_ONLY (not passed as a verifiable receipt).",
            "Gate 5 = BLOCKED (header does not gate /v1/models on a manifest).",
            "Gate 5 not passed.",
            "Gate 6 = MEASURED_DROPPED (not PASS).",
            "Coin not launched, not minted. No CA exists. CA: TBD.",
            "`$HOLOIO` is NOT minted. NOT launched. No CA exists. CA: TBD.",
            "No external audit; no fraud-proof claim.",
            "Zero verified paid calls evidenced. No number claimed.",
            "HoloIO-1 is a 5.25M-parameter byte-native model.",
            "HOLOIO-2 polish2 fresh seed 7007 result is not final or published; no metric quoted.",
            "No cap, but the receipt is NOT live.",
            "What's not: signed receipts; manifest-gated /v1/models; no external audit; zero verified paid calls.",
            "The token is never required to buy a call.",
            "DRAFT — DO NOT POST",
        ]
        for s in samples:
            with self.subTest(s=s):
                self.assertAllowed(s)


class TestClaimsLedger(unittest.TestCase):
    def setUp(self):
        self.text = CLAIMS_DOC.read_text(encoding="utf-8")
        self.rows = parse_claims_ledger(self.text)
        self.by_id = {r["id"]: r for r in self.rows}

    def test_all_required_claim_ids_present(self):
        for cid in REQUIRED_CLAIM_IDS:
            self.assertIn(cid, self.by_id, f"missing claims ledger row: {cid}")

    def test_every_claim_maps_to_existing_evidence_or_not_yet(self):
        for row in self.rows:
            ev = row["evidence"].lower()
            not_yet = "not yet" in ev
            self.assertTrue(
                row["evidence_paths"] or not_yet,
                f"claim {row['id']} has no evidence path and is not marked not yet",
            )
            if not_yet:
                continue
            self.assertTrue(row["evidence_paths"], f"claim {row['id']} has no evidence paths")
            for rel in row["evidence_paths"]:
                self.assertTrue((ROOT / rel).exists(), f"{row['id']}: missing {rel}")

    def test_not_yet_rows_are_honest(self):
        self.assertIn("signed_receipt_pending_w41", self.by_id)
        self.assertIn("not yet", self.by_id["signed_receipt_pending_w41"]["evidence"].lower())
        self.assertIn("verified_paid_calls_none", self.by_id)
        self.assertIn("not yet", self.by_id["verified_paid_calls_none"]["evidence"].lower())
        self.assertEqual(self.by_id["coin_not_launched"]["status"], "true")

    def test_evidence_content_checks_pass(self):
        content = verify_evidence_content()
        self.assertTrue(content["ok"], content)

    def test_no_post_polish2_metric_quoted_in_ledger(self):
        for token in ("394/436", "90.37", "391/436", "89.68"):
            self.assertNotIn(token, self.text)


class TestVerifierAndJson(unittest.TestCase):
    def test_verify_all_all_checks_true(self):
        res = verify_all()
        self.assertTrue(res["all_checks"], json.dumps(res["checks"], indent=2))
        self.assertTrue(res["all_checks_true"])
        self.assertEqual(res["violations"], [])
        self.assertEqual(res["backstop_hits"], [])
        self.assertEqual(res["posting_hits"], [])
        for name, ok in res["checks"].items():
            self.assertTrue(ok, f"check failed: {name}")
        # Truth constants encoded correctly.
        self.assertFalse(TRUTH["real_signed_receipt_deployed"])
        self.assertFalse(TRUTH["coin_launched"])
        self.assertFalse(TRUTH["coin_minted"])
        self.assertEqual(TRUTH["gate1"], "HEADER_ONLY")
        self.assertEqual(TRUTH["gate5"], "BLOCKED")
        self.assertEqual(TRUTH["gate6"], "MEASURED_DROPPED")
        self.assertEqual(TRUTH["ca"], "TBD")

    def test_cli_writes_json_all_checks_true(self):
        proc = subprocess.run(
            [PY, str(ROOT / "scripts" / "verify_marketing_claims.py")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(OUT.exists(), OUT)
        data = json.loads(OUT.read_text(encoding="utf-8"))
        self.assertTrue(data["all_checks"])
        self.assertTrue(data["all_checks_true"])
        self.assertEqual(data["violations"], [])
        self.assertTrue(all(data["checks"].values()))
        self.assertEqual(data["schema"], "holoio/marketing_claims/1")
        self.assertIn("not_yet_claim_ids", data)
        self.assertIn("signed_receipt_pending_w41", data["not_yet_claim_ids"])
        self.assertIn("verified_paid_calls_none", data["not_yet_claim_ids"])

    def test_verifier_makes_no_network_or_posting_calls(self):
        src = (ROOT / "scripts" / "verify_marketing_claims.py").read_text(encoding="utf-8")
        for forbidden in (
            "import requests",
            "import urllib",
            "from urllib",
            "http.client",
            "import socket",
            "import tweepy",
            "subprocess",
            "curl ",
        ):
            self.assertNotIn(forbidden, src, f"verifier must not use {forbidden!r}")


if __name__ == "__main__":
    unittest.main()
