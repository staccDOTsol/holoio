"""Tests for SPEC v0.9 §15 deployment checklist (w34_deployment_checklist).

Uses mocked HTTP fetchers and temp evidence dirs so tests never depend on the
network. Also includes one opt-in live probe test gated by
HOLOIO_LIVE_CHECKLIST=1.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import deployment_checklist as DC  # noqa: E402

AICHAT = "https://aichat.fyi/v1/models"
RPC = "https://rpc.holosol.xyz/"


def fake_fetch_factory(aichat_headers, rpc_headers, aichat_status=200, rpc_status=200):
    def fetch(url, timeout):  # noqa: ARG001
        if "aichat.fyi" in url:
            return aichat_status, list(aichat_headers), b'{"data":[]}'
        if "rpc.holosol.xyz" in url:
            return rpc_status, list(rpc_headers), b'{"node":"holosol-lt-1"}'
        raise AssertionError(f"unexpected url {url}")
    return fetch


class TestGatewayProbe(unittest.TestCase):
    def test_header_present_case_insensitive(self):
        fetch = fake_fetch_factory([("X-Holo-Receipt", "rcpt-1")], [("Content-Type", "application/json")])
        probes = DC.probe_all_gateways(fetcher=fetch, now="2026-12-17T01:00:00+00:00")
        self.assertEqual(probes["aichat"]["http_status"], 200)
        self.assertTrue(probes["aichat"]["x_holo_receipt_present"])
        self.assertEqual(probes["aichat"]["x_holo_receipt_value"], "rcpt-1")
        self.assertIn("X-Holo-Receipt", probes["aichat"]["header_names"])
        self.assertFalse(probes["rpc"]["x_holo_receipt_present"])
        self.assertFalse(probes["both_live"])

    def test_lowercase_header_name_detected(self):
        fetch = fake_fetch_factory([("x-holo-receipt", "v")], [("x-holo-receipt", "v2")])
        probes = DC.probe_all_gateways(fetcher=fetch)
        self.assertTrue(probes["aichat"]["x_holo_receipt_present"])
        self.assertTrue(probes["rpc"]["x_holo_receipt_present"])
        self.assertTrue(probes["both_live"])

    def test_both_gateways_present_is_live(self):
        fetch = fake_fetch_factory([("X-Holo-Receipt", "a")], [("X-Holo-Receipt", "b")])
        probes = DC.probe_all_gateways(fetcher=fetch)
        self.assertTrue(probes["both_live"])
        self.assertTrue(DC.gateway_ok(probes["aichat"]))
        self.assertTrue(DC.gateway_ok(probes["rpc"]))

    def test_header_on_error_status_not_live(self):
        fetch = fake_fetch_factory([("X-Holo-Receipt", "a")], [("X-Holo-Receipt", "b")],
                                   aichat_status=503, rpc_status=200)
        probes = DC.probe_all_gateways(fetcher=fetch)
        self.assertTrue(probes["aichat"]["x_holo_receipt_present"])
        self.assertFalse(DC.gateway_ok(probes["aichat"]))
        self.assertFalse(probes["both_live"])

    def test_fetch_exception_recorded_honestly(self):
        def boom(url, timeout):  # noqa: ARG001
            raise OSError("connection refused")
        r = DC.probe_gateway(AICHAT, fetcher=boom)
        self.assertIsNone(r["http_status"])
        self.assertFalse(r["x_holo_receipt_present"])
        self.assertIn("connection refused", r["error"])
        self.assertFalse(DC.gateway_ok(r))


class TestCrosscheck(unittest.TestCase):
    def test_missing_gates_file(self):
        with tempfile.TemporaryDirectory() as td:
            fetcher = fake_fetch_factory([], [])
            probes = DC.probe_all_gateways(fetcher=fetcher)
            c = DC.crosscheck_rebuild_gates(pathlib.Path(td) / "rebuild_gates.json", probes)
            self.assertFalse(c["present"])
            self.assertIsNone(c["matches_live_probe"])

    def test_matching_recorded_probe(self):
        with tempfile.TemporaryDirectory() as td:
            fetcher = fake_fetch_factory([], [])
            probes = DC.probe_all_gateways(fetcher=fetcher)
            g = pathlib.Path(td) / "rebuild_gates.json"
            g.write_text(json.dumps({"live_gateway_header_probe": {
                "aichat": {"x_holo_receipt_present": False},
                "rpc": {"x_holo_receipt_present": False},
            }}))
            c = DC.crosscheck_rebuild_gates(g, probes)
            self.assertTrue(c["present"])
            self.assertTrue(c["matches_live_probe"])

    def test_mismatched_recorded_probe(self):
        with tempfile.TemporaryDirectory() as td:
            fetcher = fake_fetch_factory([("X-Holo-Receipt", "x")], [])
            probes = DC.probe_all_gateways(fetcher=fetcher)
            g = pathlib.Path(td) / "rebuild_gates.json"
            g.write_text(json.dumps({"live_gateway_header_probe": {
                "aichat": {"x_holo_receipt_present": False},
                "rpc": {"x_holo_receipt_present": False},
            }}))
            c = DC.crosscheck_rebuild_gates(g, probes)
            self.assertTrue(c["present"])
            self.assertFalse(c["matches_live_probe"])
            self.assertIn("aichat", c["detail"])

    def test_uncomparable_recorded_probe(self):
        with tempfile.TemporaryDirectory() as td:
            probes = DC.probe_all_gateways(fetcher=fake_fetch_factory([], []))
            g = pathlib.Path(td) / "rebuild_gates.json"
            g.write_text(json.dumps({"live_gateway_header_probe": {"note": "local demo only"}}))
            c = DC.crosscheck_rebuild_gates(g, probes)
            self.assertTrue(c["present"])
            self.assertIsNone(c["matches_live_probe"])

    def test_real_rebuild_gates_schema_matches(self):
        # Actual results/rebuild_gates.json shape: aichat_v1_models / holo_gw_rpc
        # with header_present + x_holo_receipt + stringified header_names list.
        with tempfile.TemporaryDirectory() as td:
            fetcher = fake_fetch_factory([("x-holo-receipt", "hr1.a.b")], [("x-holo-receipt", "hr1.c.d")])
            probes = DC.probe_all_gateways(fetcher=fetcher)
            g = pathlib.Path(td) / "rebuild_gates.json"
            g.write_text(json.dumps({"live_gateway_header_probe": {
                "aichat_v1_models": {"http": 200, "header_present": True, "x_holo_receipt": True,
                                     "header_names": "['x-holo-receipt']"},
                "holo_gw_rpc": {"http": 200, "header_present": True, "x_holo_receipt": True,
                                "header_names": ["x-holo-receipt", "server"]},
                "live_header_deployed": True,
            }}))
            c = DC.crosscheck_rebuild_gates(g, probes)
            self.assertTrue(c["present"])
            self.assertTrue(c["matches_live_probe"], c)
            self.assertTrue(c["per_gateway"]["aichat"]["header_present_agree"])
            self.assertEqual(c["per_gateway"]["aichat"]["local_http"], 200)
            self.assertTrue(c["per_gateway"]["aichat"]["http_agree"])
            self.assertTrue(c["per_gateway"]["rpc"]["header_names_agree"])
            self.assertTrue(c["recorded_live_header_deployed"])

    def test_real_schema_mismatch_when_local_absent(self):
        with tempfile.TemporaryDirectory() as td:
            probes = DC.probe_all_gateways(fetcher=fake_fetch_factory([], []))
            g = pathlib.Path(td) / "rebuild_gates.json"
            g.write_text(json.dumps({"live_gateway_header_probe": {
                "aichat_v1_models": {"http": 200, "header_present": True, "x_holo_receipt": True},
                "holo_gw_rpc": {"http": 200, "header_present": True, "x_holo_receipt": True},
            }}))
            c = DC.crosscheck_rebuild_gates(g, probes)
            self.assertFalse(c["matches_live_probe"])
            self.assertIn("aichat", c["detail"])
            self.assertIn("rpc", c["detail"])

    def test_resolve_gates_path_prefers_worker_then_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            explicit = pathlib.Path(td) / "x.json"
            self.assertEqual(DC.resolve_gates_path(root, explicit), explicit)
            local = root / "results" / "rebuild_gates.json"
            local.parent.mkdir(parents=True)
            local.write_text("{}")
            self.assertEqual(DC.resolve_gates_path(root), local)


class TestChecklistHonesty(unittest.TestCase):
    def _empty_hf(self):
        return {
            "repos": {
                "staccs/HoloIO-1": {"repo": "staccs/HoloIO-1", "latest_commit_sha": "a" * 40,
                                    "last_modified_utc": "2026-12-17T01:04:20+00:00", "error": None},
                "staccs/HoloIO-2": {"repo": "staccs/HoloIO-2", "latest_commit_sha": "b" * 40,
                                    "last_modified_utc": "2026-12-17T01:07:19+00:00", "error": None},
            },
            "all_resolved": True,
            "error": None,
        }

    def test_live_ready_false_when_headers_absent(self):
        with tempfile.TemporaryDirectory() as td:
            rep = DC.build_report(root=pathlib.Path(td), fetcher=fake_fetch_factory([], []),
                                  hf_state=self._empty_hf(),
                                  git_override={"git_repo_present": False})
            self.assertFalse(rep["status"]["live_ready"])
            self.assertFalse(rep["items"]["1_gateways_x_holo_receipt_live"]["status"])
            self.assertFalse(rep["items"]["2_receipts_in_anchored_cairn_batch_one_window"]["status"])
            self.assertFalse(rep["items"]["3_spotcheck_audits_live_at_p_audit"]["status"])

    def test_offline_sim_results_never_unlock_live(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "workers" / "w34_deployment_checklist"
            res = root / "results"
            res.mkdir(parents=True)
            # Offline sim evidence claiming everything true must never unlock live_ready.
            for w in DC.OFFLINE_SIM_WORKERS:
                d = pathlib.Path(td) / "workers" / w / "results"
                d.mkdir(parents=True)
                (d / "sim.json").write_text(json.dumps({
                    "source": "offline_simulation", "all_checks": True,
                    "within_one_anchor_window": True, "audits_fired_at_p_audit": True,
                }))
            # Even if bogus live-named files exist but marked offline_simulation, reject.
            (res / "live_anchored_cairn_batch.json").write_text(json.dumps({
                "source": "offline_simulation", "within_one_anchor_window": True}))
            (res / "live_spotcheck_audits.json").write_text(json.dumps({
                "source": "offline_simulation", "audits_fired_at_p_audit": True}))
            fetch = fake_fetch_factory([("X-Holo-Receipt", "a")], [("X-Holo-Receipt", "b")])
            rep = DC.build_report(root=root, fetcher=fetch, hf_state=self._empty_hf(),
                                  git_override={"git_repo_present": False})
            # Headers true, but items 2/3 must stay false (offline_simulation rejected).
            self.assertTrue(rep["items"]["1_gateways_x_holo_receipt_live"]["status"])
            self.assertFalse(rep["items"]["2_receipts_in_anchored_cairn_batch_one_window"]["status"])
            self.assertFalse(rep["items"]["3_spotcheck_audits_live_at_p_audit"]["status"])
            self.assertFalse(rep["status"]["live_ready"])
            # Item 4 invariant holds and offline sims are flagged not counted.
            self.assertTrue(rep["items"]["4_offline_sims_never_count"]["status"])
            for f in rep["items"]["4_offline_sims_never_count"]["detected"]:
                self.assertFalse(f["counted_as_live"])

    def test_live_ready_true_only_when_all_three_live(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "workers" / "w34_deployment_checklist"
            res = root / "results"
            res.mkdir(parents=True)
            (res / "live_anchored_cairn_batch.json").write_text(json.dumps({
                "within_one_anchor_window": True, "anchor_slot": 123}))
            (res / "live_spotcheck_audits.json").write_text(json.dumps({
                "audits_fired_at_p_audit": True, "p_audit": 0.01}))
            fetch = fake_fetch_factory([("X-Holo-Receipt", "a")], [("X-Holo-Receipt", "b")])
            rep = DC.build_report(root=root, fetcher=fetch, hf_state=self._empty_hf(),
                                  git_override={"git_repo_present": False})
            self.assertTrue(rep["status"]["live_ready"])
            self.assertTrue(all(rep["items"][k]["status"] for k in (
                "1_gateways_x_holo_receipt_live",
                "2_receipts_in_anchored_cairn_batch_one_window",
                "3_spotcheck_audits_live_at_p_audit")))

    def test_missing_live_evidence_keeps_2_3_false(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "workers" / "w34_deployment_checklist"
            (root / "results").mkdir(parents=True)
            fetch = fake_fetch_factory([("X-Holo-Receipt", "a")], [("X-Holo-Receipt", "b")])
            old_fallback = DC.REPO_FALLBACK
            DC.REPO_FALLBACK = root
            try:
                rep = DC.build_report(root=root, fetcher=fetch, hf_state=self._empty_hf(),
                                      git_override={"git_repo_present": False})
            finally:
                DC.REPO_FALLBACK = old_fallback
            self.assertTrue(rep["items"]["1_gateways_x_holo_receipt_live"]["status"])
            self.assertFalse(rep["items"]["2_receipts_in_anchored_cairn_batch_one_window"]["status"])
            self.assertFalse(rep["items"]["3_spotcheck_audits_live_at_p_audit"]["status"])
            self.assertFalse(rep["status"]["live_ready"])


class TestFreshness(unittest.TestCase):
    def _hf(self, ts="2026-12-17T01:07:19+00:00"):
        return {
            "repos": {
                "staccs/HoloIO-1": {"repo": "staccs/HoloIO-1", "latest_commit_sha": "a" * 40,
                                    "last_modified_utc": ts, "error": None},
                "staccs/HoloIO-2": {"repo": "staccs/HoloIO-2", "latest_commit_sha": "b" * 40,
                                    "last_modified_utc": ts, "error": None},
            },
            "all_resolved": True, "error": None,
        }

    def test_gate_newer_than_head_flags_stale(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            gates = root / "results" / "rebuild_gates.json"
            gates.parent.mkdir(parents=True)
            gates.write_text("{}")
            # HEAD commit time far in the past relative to gate mtime (now).
            git = {"git_repo_present": True, "head_sha": "c" * 40,
                   "head_timestamp": 1_600_000_000, "dirty": False}
            f = DC.freshness_check(root, gates, hf_state=self._hf("2099-01-01T00:00:00+00:00"),
                                   git_override=git)
            self.assertTrue(f["stale_flags"]["gate_file_newer_than_git_head"])
            self.assertTrue(f["stale"])
            self.assertTrue(any("STALE" in g for g in f["guidance"]))
            self.assertFalse(f["status"])

    def test_gate_older_than_head_not_stale(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            gates = root / "results" / "rebuild_gates.json"
            gates.parent.mkdir(parents=True)
            gates.write_text("{}")
            future = 4_102_444_800  # 2100-01-01
            git = {"git_repo_present": True, "head_sha": "c" * 40,
                   "head_timestamp": future, "dirty": False}
            f = DC.freshness_check(root, gates, hf_state=self._hf("2099-01-01T00:00:00+00:00"),
                                   git_override=git)
            self.assertFalse(f["stale_flags"]["gate_file_newer_than_git_head"])
            self.assertFalse(f["stale"])
            self.assertTrue(f["status"])

    def test_missing_gate_file_and_no_git_not_stale(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            gates = root / "results" / "rebuild_gates.json"
            f = DC.freshness_check(root, gates, hf_state=self._hf(),
                                   git_override={"git_repo_present": False})
            self.assertFalse(f["stale"])
            self.assertIsNone(f["stale_flags"]["gate_file_newer_than_git_head"])
            self.assertTrue(any("no local git repo" in g for g in f["guidance"]))
            self.assertTrue(any("not written yet" in g for g in f["guidance"]))

    def test_hf_unresolved_fails_item5(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            gates = root / "results" / "rebuild_gates.json"
            hf = {"repos": {"staccs/HoloIO-1": {"latest_commit_sha": None, "error": "404"}},
                  "all_resolved": False, "error": None}
            f = DC.freshness_check(root, gates, hf_state=hf,
                                   git_override={"git_repo_present": False})
            self.assertFalse(f["status"])


class TestSchemaAndMain(unittest.TestCase):
    def test_report_schema_keys(self):
        with tempfile.TemporaryDirectory() as td:
            rep = DC.build_report(root=pathlib.Path(td), fetcher=fake_fetch_factory([], []),
                                  hf_state={"repos": {}, "all_resolved": False},
                                  git_override={"git_repo_present": False})
            self.assertEqual(rep["schema"], "holoio.deployment_checklist.v0.9")
            self.assertIn("status", rep)
            self.assertIn("live_ready", rep["status"])
            self.assertIn("rebuild_gates_crosscheck", rep)
            for k in ("1_gateways_x_holo_receipt_live",
                      "2_receipts_in_anchored_cairn_batch_one_window",
                      "3_spotcheck_audits_live_at_p_audit",
                      "4_offline_sims_never_count",
                      "5_public_record_freshness"):
                self.assertIn(k, rep["items"])
                self.assertIn("status", rep["items"][k])
                self.assertIsInstance(rep["items"][k]["status"], bool)
            json.dumps(rep)  # serializable

    def test_main_no_network_writes_json(self):
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "dc.json"
            rc = DC.main(["--out", str(out), "--gates", str(pathlib.Path(td) / "rg.json"), "--no-network"])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text())
            self.assertFalse(data["status"]["live_ready"])
            self.assertIsInstance(data["items"]["1_gateways_x_holo_receipt_live"]["status"], bool)

    def test_item5_git_fallback_shape_is_honest(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            gates = root / "results" / "rebuild_gates.json"
            gates.parent.mkdir(parents=True)
            gates.write_text("{}")
            git = {"git_repo_present": True, "head_sha": "d" * 40,
                   "head_timestamp": 4_102_444_800, "dirty": True,
                   "fallback_repo_root": "/Users/stacc/holoio"}
            f = DC.freshness_check(root, gates, hf_state={
                "repos": {
                    "staccs/HoloIO-1": {"latest_commit_sha": "a" * 40,
                                         "last_modified_utc": "2099-01-01T00:00:00+00:00", "error": None},
                    "staccs/HoloIO-2": {"latest_commit_sha": "b" * 40,
                                         "last_modified_utc": "2099-01-01T00:00:00+00:00", "error": None},
                }, "all_resolved": True, "error": None,
            }, git_override=git)
            self.assertFalse(f["stale"])
            self.assertEqual(f["local_git"]["fallback_repo_root"], "/Users/stacc/holoio")
            self.assertTrue(f["local_git"]["dirty"])
            self.assertTrue(f["status"])


@unittest.skipUnless(os.environ.get("HOLOIO_LIVE_CHECKLIST") == "1", "opt-in live probe")
class TestLiveProbe(unittest.TestCase):
    def test_live_gateways_respond(self):
        probes = DC.probe_all_gateways()
        for name in ("aichat", "rpc"):
            self.assertIsNotNone(probes[name]["http_status"], probes[name].get("error"))
            self.assertIsInstance(probes[name]["header_names"], list)
            self.assertIsInstance(probes[name]["x_holo_receipt_present"], bool)


if __name__ == "__main__":
    unittest.main(verbosity=2)
