#!/usr/bin/env python3
"""Tests for docs/evidence consolidation (worker w8_docs_evidence).

Run:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_docs_evidence -v
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio import docs_evidence as M  # noqa: E402


class TestDocsEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = M.load_evidence(ROOT)
        cls.ver = M.verify_claims(cls.ev)
        cls.facts = cls.ver["facts"]

    def test_evidence_files_exist_and_hashed(self):
        for key, item in self.ev.items():
            self.assertIn("sha256", item, key)
            self.assertEqual(len(item["sha256"]), 64, key)
            self.assertTrue((ROOT / item["path"]).exists(), item["path"])
        self.assertIn("tor_live_onion_http", self.ev)
        self.assertIn("live_bittorrent_swarm", self.ev)
        self.assertIn("amd_raw_socket", self.ev)
        self.assertIn("amd_vulkan_bench", self.ev)
        self.assertIn("xmemory_bench", self.ev)

    def test_all_claims_pass(self):
        self.assertTrue(self.ver["ok"], self.ver["failures"])
        self.assertEqual(self.ver["checks_passed"], self.ver["checks_total"])
        self.assertGreaterEqual(self.ver["checks_total"], 45)
        # Known historical metadata warning is surfaced, not hidden.
        self.assertTrue(any("19500" in w for w in self.ver["warnings"]), self.ver["warnings"])

    def test_clean_checkpoint_step_15500(self):
        ck = self.facts["checkpoint"]
        self.assertEqual(ck["metadata_step"], "15500")
        self.assertEqual(ck["tensor_count"], 79)
        self.assertEqual(ck["sha256"], M.CLEAN_CKPT_SHA256)

    def test_live_tor_fact(self):
        tor = self.facts["tor_live"]
        self.assertEqual(tor["onion"], M.ONION)
        self.assertEqual(tor["http_code"], 200)
        self.assertAlmostEqual(tor["time_total_s"], 4.169657, places=6)
        self.assertEqual(tor["tor_version"], "0.4.9.8")
        self.assertTrue(tor["live_circuit"])
        self.assertEqual(tor["node_step"], 15500)
        tr = self.facts["tor_remote"]
        self.assertTrue(tr["accepted_by_real_tor"])
        self.assertEqual(tr["tor_written_hostname"], M.ONION)

    def test_live_bittorrent_fact(self):
        bt = self.facts["bittorrent"]
        self.assertEqual(bt["live_handshakes_ok_total"], 3)
        self.assertEqual(bt["peers_tried_total"], 25)
        self.assertTrue(bt["all_model_handshakes_valid"])
        names = {t["torrent_name"]: t for t in bt["torrents"]}
        ubuntu = [t for n, t in names.items() if "ubuntu" in n.lower()][0]
        sintel = [t for n, t in names.items() if "sintel" in n.lower()][0]
        self.assertEqual(ubuntu["live_handshakes_ok"], 1)
        self.assertEqual(sintel["live_handshakes_ok"], 2)
        self.assertEqual(len(ubuntu["ok_peers"]), 1)
        self.assertEqual(len(sintel["ok_peers"]), 2)
        for t in bt["torrents"]:
            self.assertTrue(t["model_handshake_valid"])
            for p in t["ok_peers"]:
                self.assertEqual(p["handshake_len"], 68)
                self.assertTrue(p["handshake_ok"])
                self.assertTrue(p["infohash_echo_ok"])

    def test_amd_raw_socket_fact(self):
        raw = self.facts["amd_raw_socket"]
        self.assertTrue(raw["success"])
        self.assertEqual(raw["payload"], "HOLOIO-RAW-WIRE-OK")
        self.assertEqual(raw["received"][0]["data"], "HOLOIO-RAW-WIRE-OK")
        self.assertEqual(raw["received"][0]["peer"], ["127.0.0.1", 40001])
        self.assertEqual([a["len"] for a in raw["attempts"]], [46, 46])

    def test_amd_vulkan_fact(self):
        vk = self.facts["amd_vulkan"]
        self.assertTrue(vk["all_exact"])
        self.assertEqual(vk["n_cases"], 6)
        self.assertTrue(all(c["exact_match"] for c in vk["cases"]))
        self.assertEqual(vk["min_tokens_per_s"], 170.1)
        self.assertEqual(vk["max_tokens_per_s"], 1073.8)
        b = vk["burst"]
        self.assertEqual((b["requests"], b["ok"]), (20, 20))
        self.assertAlmostEqual(b["req_per_s"], 26.47, places=6)
        self.assertEqual(b["generated_tokens_per_s"], 608.8)

    def test_xmemory_fact(self):
        xm = self.facts["xmemory"]
        self.assertEqual(xm["n_queries"], 36)
        self.assertEqual(xm["xmemory_no_expand_accuracy"], 1.0)
        self.assertEqual(xm["xmemory_topdown_accuracy"], 1.0)
        self.assertEqual(xm["best_flat_rag"], "flat_rag_hybrid_k5")
        self.assertEqual(xm["best_flat_rag_accuracy"], 0.6389)
        self.assertEqual(xm["xmemory_topdown_state_acc"], 1.0)
        self.assertEqual(xm["best_flat_rag_state_acc"], 0.2778)
        self.assertEqual(xm["xmemory_topdown_avg_tokens"], 35.8)
        self.assertEqual(xm["best_flat_rag_avg_tokens"], 101.4)
        self.assertEqual(xm["throughput_multiplier_topdown"], 2.83)
        self.assertEqual(xm["throughput_multiplier_backbone"], 4.49)
        self.assertEqual(xm["accuracy_gain_points"], 36.11)

    def test_cluster_e2e_fact(self):
        cm = self.facts["cluster_main"]
        self.assertTrue(cm["all_nodes_ok"])
        self.assertTrue(cm["cross_node_onion_consistent"])
        self.assertEqual(set(cm["nodes"]), {"mac1", "mac2", "amd"})
        for n in cm["nodes"].values():
            self.assertEqual(n["checks_passed"], "13/13")
            self.assertTrue(n["all_ok"])
            self.assertEqual(n["onion_hostname"], "aoqqpp7tzyil4hlq3umoos6atft6jvrqtosq2xy53sdgiesvgg4bqead.onion")

    def test_docs_contain_required_terms(self):
        docs = M.check_docs(ROOT)
        self.assertTrue(docs["ok"], json.dumps(docs, indent=1))
        for rel in M.DOC_FILES:
            self.assertTrue(docs["files"][rel]["ok"], (rel, docs["files"][rel]["missing"]))

    def test_tampered_evidence_is_detected(self):
        bad = copy.deepcopy(self.ev)
        bad["tor_live_onion_http"]["data"]["http_code"] = 503
        v = M.verify_claims(bad)
        self.assertFalse(v["ok"])
        ids = {f["id"] for f in v["failures"]}
        self.assertIn("tor_live.http_code", ids)

        bad2 = copy.deepcopy(self.ev)
        bad2["checkpoint"]["data"]["step"] = "19500"
        v2 = M.verify_claims(bad2)
        self.assertFalse(v2["ok"])
        self.assertIn("checkpoint.step", {f["id"] for f in v2["failures"]})

    def test_cli_writes_machine_readable_json(self):
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "docs_evidence.json"
            rc = M.main(["--out", str(out)])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["schema"], "holoio/docs-evidence/1")
            self.assertTrue(data["ok"])
            self.assertEqual(data["checks_passed"], data["checks_total"])
            self.assertIn("facts", data)
            self.assertIn("docs", data)
            self.assertTrue(data["docs"]["ok"])
            for rel in M.DOC_FILES:
                self.assertTrue(data["docs"]["files"][rel]["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
