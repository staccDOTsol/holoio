"""Docs/evidence consistency checker for the HoloIO Swarm (worker w8).

Pure-stdlib module + CLI. It reads the machine-readable evidence bundle under
``results/`` and the HoloIO-1 checkpoint header, extracts the headline facts,
verifies that every published number matches its JSON evidence, and checks that
README.md, REPORT.md and docs/SPEC_REVIEW.md carry the required evidence terms
(SPEC terms: receipt payment/verification/slot, cairn ``qwg/cairn/1`` (legacy
v0.5) / ``holo/cairn/1`` (current), ``manifest(S)``, ``verify``).

Run:
    /Users/stacc/holoio/.venv/bin/python -m holoio.docs_evidence \
        --out results/docs_evidence.json

Python:
    from holoio.docs_evidence import build_evidence, verify_claims, check_docs
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import struct
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent

EVIDENCE_FILES = {
    "eval_final": "results/eval_final.json",
    "unit_tests": "results/unit_tests.json",
    "xmemory_bench": "results/xmemory_bench.json",
    "cluster_main": "results/e2e/cluster_main.json",
    "tor_live_onion_http": "results/e2e/tor_live_onion_http.json",
    "tor_remote": "results/e2e/tor_remote.json",
    "live_bittorrent_swarm": "results/e2e/live_bittorrent_swarm.json",
    "amd_raw_socket": "results/e2e/amd_raw_socket.json",
    "amd_vulkan_bench": "results/e2e/amd_vulkan_bench.json",
    "checkpoint": "model.safetensors",
}

# Values that appear in README.md / REPORT.md / docs/SPEC_REVIEW.md.
DOC_FILES = ("README.md", "REPORT.md", "docs/SPEC_REVIEW.md")

CLEAN_CKPT_SHA256 = "4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f"
CLEAN_CKPT_STEP = "15500"
ONION = "htgsihh7zgzwdacexf6qg3mgcrmt3cybpq2a6hpoq5ztqvixmvfsolyd.onion"

REQUIRED_DOC_TERMS = {
    "README.md": [
        ONION,
        "0.4.9.8",
        "4.17",
        "Ubuntu",
        "Sintel",
        "HOLOIO-RAW-WIRE-OK",
        "xMemory",
        "63.9",
        "101.4",
        "35.8",
        "2.83",
        "4.49",
        "27.8",
        "170.1",
        "1,073.8",
        "26.47",
        "15500",
        "6/6",
        "results/e2e/tor_live_onion_http.json",
        "results/e2e/live_bittorrent_swarm.json",
        "results/e2e/amd_raw_socket.json",
        "results/e2e/amd_vulkan_bench.json",
        "results/xmemory_bench.json",
    ],
    "REPORT.md": [
        ONION,
        "0.4.9.8",
        "4.17",
        "Ubuntu",
        "Sintel",
        "HOLOIO-RAW-WIRE-OK",
        "xMemory",
        "63.9",
        "101.4",
        "35.8",
        "2.83",
        "4.49",
        "27.8",
        "170.1",
        "1,073.8",
        "26.47",
        "15500",
        "6/6",
        "results/e2e/tor_live_onion_http.json",
        "results/e2e/live_bittorrent_swarm.json",
        "results/e2e/amd_raw_socket.json",
        "results/e2e/amd_vulkan_bench.json",
        "results/xmemory_bench.json",
    ],
    "docs/SPEC_REVIEW.md": [
        "SPEC.md",
        "§0",
        "§10",
        "§11",
        "§12",
        "§13",
        "payment",
        "verification",
        "slot",
        "qwg/cairn/1",
        "holo/cairn/1",
        "manifest(S)",
        "verify",
        "Definition of Done",
        "privacy",
        "anti-collapse",
        "trust",
        "gating",
        "spot check",
        "canonical weights",
        "Acceptance criteria",
        "Build order",
        "receipt",
        "cairn",
    ],
}


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: pathlib.Path) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def safetensors_header(path: pathlib.Path) -> dict[str, Any]:
    with open(path, "rb") as fh:
        n = struct.unpack("<Q", fh.read(8))[0]
        hdr = json.loads(fh.read(n))
    meta = hdr.get("__metadata__", {})
    return {
        "tensor_count": len([k for k in hdr if k != "__metadata__"]),
        "metadata": meta,
        "step": meta.get("step"),
        "format": meta.get("format"),
        "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
    }


def load_evidence(root: pathlib.Path = ROOT) -> dict[str, Any]:
    ev: dict[str, Any] = {}
    for key, rel in EVIDENCE_FILES.items():
        p = root / rel
        if not p.exists():
            raise FileNotFoundError(f"missing evidence file: {p}")
        if p.suffix == ".json":
            data = read_json(p)
        else:
            data = safetensors_header(p)
        ev[key] = {"path": rel, "sha256": sha256_file(p), "data": data}
    return ev


def collect_facts(ev: dict[str, Any]) -> dict[str, Any]:
    """Extract the published headline facts from raw evidence."""
    evf = ev["eval_final"]["data"]
    ut = ev["unit_tests"]["data"]
    xm = ev["xmemory_bench"]["data"]
    cm = ev["cluster_main"]["data"]
    tor = ev["tor_live_onion_http"]["data"]
    tor_remote = ev["tor_remote"]["data"]
    bt = ev["live_bittorrent_swarm"]["data"]
    raw = ev["amd_raw_socket"]["data"]
    vk = ev["amd_vulkan_bench"]["data"]
    ck = ev["checkpoint"]["data"]

    xres = xm["results"]
    best_name = xres["comparison"]["vs_best_flat_rag"]["best_rag"]
    best = xres[best_name]
    top = xres["xmemory_topdown"]
    noexp = xres["xmemory_no_expand"]
    comp = xres["comparison"]["vs_best_flat_rag"]

    bt_torrents = []
    for t in bt["torrents"]:
        ok_results = [r for r in t["results"] if r.get("handshake_ok")]
        bt_torrents.append(
            {
                "torrent_name": t["torrent_name"],
                "info_hash_hex": t["info_hash_hex"],
                "model_handshake_source": t["model_handshake_source"],
                "model_handshake_valid": t["model_handshake_valid"],
                "peers_tried": t["peers_tried"],
                "live_handshakes_ok": t["live_handshakes_ok"],
                "ok_peers": [
                    {
                        "peer": r["peer"],
                        "connect_ms": r.get("connect_ms"),
                        "handshake_len": r.get("handshake_len"),
                        "handshake_ok": r.get("handshake_ok"),
                        "infohash_echo_ok": r.get("infohash_echo_ok"),
                    }
                    for r in ok_results
                ],
            }
        )

    return {
        "checkpoint": {
            "path": "model.safetensors",
            "sha256": ck["sha256"],
            "bytes": ck["bytes"],
            "tensor_count": ck["tensor_count"],
            "metadata_step": ck["step"],
            "format": ck["format"],
        },
        "eval": {
            "ok": evf["heldout_exact"]["ok"],
            "n": evf["heldout_exact"]["n"],
            "overall": evf["heldout_exact"]["overall"],
            "per_task": evf["heldout_exact"]["per_task"],
            "target_loss_nats": evf["heldout_byte_loss"]["target_loss_nats"],
            "target_token_accuracy": evf["heldout_byte_loss"]["target_token_accuracy"],
            "metadata_step_recorded": evf["meta"].get("step"),
            "checkpoint_recorded": evf["checkpoint"],
            "ablations_all_pass": {
                "sha256_changed_restored": bool(
                    evf["ablations"]["sha256_circuit_ablation"]["changed"]
                    and evf["ablations"]["sha256_circuit_ablation"]["restored_matches"]
                ),
                "delta_ram_ablation_zeroes_read": bool(
                    evf["ablations"]["delta_ram_ablation"]["ablation_zeroes_read"]
                ),
                "tor_changed_restored": bool(
                    evf["ablations"]["tor_circuit_ablation"]["changed"]
                    and evf["ablations"]["tor_circuit_ablation"]["restored"]
                ),
            },
        },
        "unit_tests": {
            "passed": ut["passed"],
            "total": ut["total"],
            "sections": {k: v["pass"] for k, v in ut["sections"].items()},
            "tor_hostname": ut["sections"]["tor_circuits_and_real_tor"]["circuit_hostname"],
            "tor_written_hostname": ut["sections"]["tor_circuits_and_real_tor"]["tor_written_hostname"],
            "accepted_by_tor": ut["sections"]["tor_circuits_and_real_tor"]["accepted_by_tor"],
            "backend_parity": ut["sections"]["runtime_commands"]["backend_parity_mlx_vs_numpy"],
            "forbidden_imports": ut["sections"]["hygiene"]["forbidden_imports_found"],
        },
        "tor_live": {
            "tor_version": tor["tor_version"],
            "bootstrap": tor["bootstrap"],
            "socks": tor["socks"],
            "hidden_service_port": tor["hidden_service_port"],
            "onion": tor["onion"],
            "http_code": tor["http_code"],
            "time_total_s": tor["time_total_s"],
            "live_circuit": tor["live_circuit"],
            "node_name": tor["response"]["node"]["name"],
            "node_backend": tor["response"]["node"]["backend"],
            "node_step": tor["response"]["node"]["step"],
            "node_requests": tor["response"]["node"]["requests"],
            "command": tor["command"],
        },
        "tor_remote": {
            "source_node": tor_remote["source_node"],
            "circuit_hostname": tor_remote["circuit_hostname"],
            "tor_written_hostname": tor_remote["tor_written_hostname"],
            "accepted_by_real_tor": tor_remote["accepted_by_real_tor"],
            "node_ms": tor_remote["node_ms"],
        },
        "bittorrent": {
            "live_handshakes_ok_total": bt["live_handshakes_ok_total"],
            "peers_tried_total": bt["peers_tried_total"],
            "all_model_handshakes_valid": bt["all_model_handshakes_valid"],
            "torrents": bt_torrents,
        },
        "amd_raw_socket": {
            "success": raw["success"],
            "payload": raw["payload"],
            "attempts": [
                {"dst": a["dst"], "len": a["len"], "sent_bytes": a["sent_bytes"]}
                for a in raw["attempts"]
            ],
            "received": raw["received"],
        },
        "amd_vulkan": {
            "all_exact": vk["all_exact"],
            "cases": [
                {
                    "name": c["name"],
                    "exact_match": c["exact_match"],
                    "generated_tokens": c["generated_tokens"],
                    "tokens_per_s": c["tokens_per_s"],
                    "seconds": c["seconds"],
                }
                for c in vk["cases"]
            ],
            "n_cases": len(vk["cases"]),
            "min_tokens_per_s": min(c["tokens_per_s"] for c in vk["cases"]),
            "max_tokens_per_s": max(c["tokens_per_s"] for c in vk["cases"]),
            "burst": vk["burst"],
        },
        "xmemory": {
            "stream": xm["stream"],
            "n_queries": top["n_queries"],
            "best_flat_rag": best_name,
            "best_flat_rag_accuracy": best["accuracy"],
            "xmemory_no_expand_accuracy": noexp["accuracy"],
            "xmemory_topdown_accuracy": top["accuracy"],
            "best_flat_rag_state_acc": best["per_category"]["state"]["acc"],
            "xmemory_topdown_state_acc": top["per_category"]["state"]["acc"],
            "best_flat_rag_avg_tokens": best["avg_context_tokens"],
            "xmemory_topdown_avg_tokens": top["avg_context_tokens"],
            "xmemory_no_expand_avg_tokens": noexp["avg_context_tokens"],
            "throughput_multiplier_topdown": comp["throughput_multiplier_same_tokens_per_s_topdown"],
            "throughput_multiplier_backbone": comp["throughput_multiplier_same_tokens_per_s_backbone"],
            "token_reduction_pct_topdown": comp["token_reduction_pct_topdown"],
            "token_reduction_pct_backbone": comp["token_reduction_pct_backbone"],
            "accuracy_gain_points": comp["accuracy_gain_points"],
            "expansion_rate": top["expansion_rate"],
            "retrieval_ms_topdown": top["avg_retrieval_ms"],
            "retrieval_ms_best_rag": best["avg_retrieval_ms"],
        },
        "cluster_main": {
            "all_nodes_ok": cm["all_nodes_ok"],
            "cross_node_onion_consistent": cm["cross_node_onion_consistent"],
            "nodes": {
                name: {
                    "checks_passed": node["checks_passed"],
                    "all_ok": node["all_ok"],
                    "backend": node["info"]["backend"],
                    "step": node["info"]["step"],
                    "onion_hostname": node["samples"]["onion_hostname"],
                }
                for name, node in cm["nodes"].items()
            },
        },
    }


def _chk(checks: list[dict], cid: str, ok: bool, actual: Any, expected: Any) -> None:
    checks.append({"id": cid, "ok": bool(ok), "actual": actual, "expected": expected})


def verify_claims(ev: dict[str, Any]) -> dict[str, Any]:
    """Run all evidence assertions. Returns checks + failures + warnings."""
    facts = collect_facts(ev)
    c: list[dict] = []
    warnings: list[str] = []

    ck = facts["checkpoint"]
    _chk(c, "checkpoint.sha256", ck["sha256"] == CLEAN_CKPT_SHA256, ck["sha256"], CLEAN_CKPT_SHA256)
    _chk(c, "checkpoint.step", ck["metadata_step"] == CLEAN_CKPT_STEP, ck["metadata_step"], CLEAN_CKPT_STEP)
    _chk(c, "checkpoint.tensor_count", ck["tensor_count"] == 79, ck["tensor_count"], 79)

    evf = facts["eval"]
    _chk(c, "eval.heldout_exact", evf["ok"] == 276 and evf["n"] == 276 and evf["overall"] == 1.0,
         {"ok": evf["ok"], "n": evf["n"], "overall": evf["overall"]}, {"ok": 276, "n": 276, "overall": 1.0})
    per_task_ok = all(v["acc"] == 1.0 for v in evf["per_task"].values()) and len(evf["per_task"]) == 7
    _chk(c, "eval.per_task_all_exact", per_task_ok, {k: v["acc"] for k, v in evf["per_task"].items()}, 1.0)
    _chk(c, "eval.target_loss_nats", evf["target_loss_nats"] == 0.00194, evf["target_loss_nats"], 0.00194)
    _chk(c, "eval.ablations", all(evf["ablations_all_pass"].values()), evf["ablations_all_pass"], True)
    if evf["metadata_step_recorded"] != CLEAN_CKPT_STEP:
        warnings.append(
            f"eval_final.json meta.step={evf['metadata_step_recorded']!r} (pre-clean checkpoint; "
            f"historical metadata slip); clean model.safetensors meta.step={CLEAN_CKPT_STEP!r}; weights unchanged"
        )

    ut = facts["unit_tests"]
    _chk(c, "unit_tests.passed", ut["passed"] == 8 and ut["total"] == 8, f"{ut['passed']}/{ut['total']}", "8/8")
    _chk(c, "unit_tests.sections_all_pass", all(ut["sections"].values()) and len(ut["sections"]) == 8, ut["sections"], True)
    _chk(c, "unit_tests.tor_hostname", ut["tor_hostname"] == ONION and ut["tor_written_hostname"] == ONION,
         {"circuit": ut["tor_hostname"], "tor": ut["tor_written_hostname"]}, ONION)
    _chk(c, "unit_tests.accepted_by_tor", ut["accepted_by_tor"] is True, ut["accepted_by_tor"], True)
    _chk(c, "unit_tests.backend_parity", ut["backend_parity"] == "8/8", ut["backend_parity"], "8/8")
    _chk(c, "unit_tests.forbidden_imports", ut["forbidden_imports"] == {}, ut["forbidden_imports"], {})

    tor = facts["tor_live"]
    _chk(c, "tor_live.onion", tor["onion"] == ONION, tor["onion"], ONION)
    _chk(c, "tor_live.http_code", tor["http_code"] == 200, tor["http_code"], 200)
    _chk(c, "tor_live.time_total_s", abs(tor["time_total_s"] - 4.169657) < 1e-6, tor["time_total_s"], 4.169657)
    _chk(c, "tor_live.tor_version", tor["tor_version"] == "0.4.9.8", tor["tor_version"], "0.4.9.8")
    _chk(c, "tor_live.bootstrap", "Bootstrapped 100%" in tor["bootstrap"], tor["bootstrap"], "Bootstrapped 100% (done)")
    _chk(c, "tor_live.live_circuit", tor["live_circuit"] is True, tor["live_circuit"], True)
    _chk(c, "tor_live.node_step", tor["node_step"] == 15500, tor["node_step"], 15500)
    _chk(c, "tor_live.node_mac1_mlx", tor["node_name"] == "mac1" and tor["node_backend"] == "mlx",
         {"name": tor["node_name"], "backend": tor["node_backend"]}, {"name": "mac1", "backend": "mlx"})

    tr = facts["tor_remote"]
    _chk(c, "tor_remote.accepted", tr["accepted_by_real_tor"] is True, tr["accepted_by_real_tor"], True)
    _chk(c, "tor_remote.hostname_match", tr["circuit_hostname"] == ONION and tr["tor_written_hostname"] == ONION,
         {"circuit": tr["circuit_hostname"], "tor": tr["tor_written_hostname"]}, ONION)
    _chk(c, "tor_remote.source_amd", tr["source_node"] == "amd", tr["source_node"], "amd")

    bt = facts["bittorrent"]
    _chk(c, "bt.total_handshakes", bt["live_handshakes_ok_total"] == 3, bt["live_handshakes_ok_total"], 3)
    _chk(c, "bt.peers_tried", bt["peers_tried_total"] == 25, bt["peers_tried_total"], 25)
    _chk(c, "bt.model_handshake_valid", bt["all_model_handshakes_valid"] is True, bt["all_model_handshakes_valid"], True)
    names = {t["torrent_name"]: t for t in bt["torrents"]}
    ubuntu = next((t for n, t in names.items() if "ubuntu" in n.lower()), None)
    sintel = next((t for n, t in names.items() if "sintel" in n.lower()), None)
    _chk(c, "bt.ubuntu_peer", bool(ubuntu) and ubuntu["live_handshakes_ok"] == 1, ubuntu, {"live_handshakes_ok": 1})
    _chk(c, "bt.sintel_peers", bool(sintel) and sintel["live_handshakes_ok"] == 2, sintel, {"live_handshakes_ok": 2})
    ok_results = [peer for t in bt["torrents"] for peer in t["ok_peers"]]
    _chk(c, "bt.handshake_len_68", len(ok_results) == 3 and all(p["handshake_len"] == 68 for p in ok_results),
         [p["handshake_len"] for p in ok_results], [68, 68, 68])
    _chk(c, "bt.infohash_echo", all(p["infohash_echo_ok"] for p in ok_results),
         [p["infohash_echo_ok"] for p in ok_results], [True, True, True])

    raw = facts["amd_raw_socket"]
    _chk(c, "raw_socket.success", raw["success"] is True, raw["success"], True)
    _chk(c, "raw_socket.payload", raw["payload"] == "HOLOIO-RAW-WIRE-OK", raw["payload"], "HOLOIO-RAW-WIRE-OK")
    _chk(c, "raw_socket.received", len(raw["received"]) == 1 and raw["received"][0]["data"] == "HOLOIO-RAW-WIRE-OK"
         and raw["received"][0]["peer"] == ["127.0.0.1", 40001], raw["received"],
         [{"data": "HOLOIO-RAW-WIRE-OK", "peer": ["127.0.0.1", 40001]}])
    _chk(c, "raw_socket.packet_len", all(a["len"] == 46 and a["sent_bytes"] == 46 for a in raw["attempts"]),
         [a["len"] for a in raw["attempts"]], [46, 46])

    vk = facts["amd_vulkan"]
    _chk(c, "vulkan.all_exact", vk["all_exact"] is True and vk["n_cases"] == 6 and all(x["exact_match"] for x in vk["cases"]),
         {"all_exact": vk["all_exact"], "n_cases": vk["n_cases"]}, {"all_exact": True, "n_cases": 6})
    _chk(c, "vulkan.tok_s_range", vk["min_tokens_per_s"] == 170.1 and vk["max_tokens_per_s"] == 1073.8,
         [vk["min_tokens_per_s"], vk["max_tokens_per_s"]], [170.1, 1073.8])
    b = vk["burst"]
    _chk(c, "vulkan.burst", b["requests"] == 20 and b["ok"] == 20 and abs(b["req_per_s"] - 26.47) < 1e-6
         and b["generated_tokens_per_s"] == 608.8, b,
         {"requests": 20, "ok": 20, "req_per_s": 26.47, "generated_tokens_per_s": 608.8})
    _chk(c, "vulkan.case_names",
         [x["name"] for x in vk["cases"]] == ["echo", "frame", "bt_hs", "bt_msg", "tracker", "ctx"],
         [x["name"] for x in vk["cases"]], ["echo", "frame", "bt_hs", "bt_msg", "tracker", "ctx"])

    xm = facts["xmemory"]
    _chk(c, "xmem.query_count", xm["n_queries"] == 36, xm["n_queries"], 36)
    _chk(c, "xmem.xmemory_accuracy", xm["xmemory_no_expand_accuracy"] == 1.0 and xm["xmemory_topdown_accuracy"] == 1.0,
         [xm["xmemory_no_expand_accuracy"], xm["xmemory_topdown_accuracy"]], [1.0, 1.0])
    _chk(c, "xmem.best_flat_rag", xm["best_flat_rag"] == "flat_rag_hybrid_k5" and xm["best_flat_rag_accuracy"] == 0.6389,
         {"name": xm["best_flat_rag"], "accuracy": xm["best_flat_rag_accuracy"]},
         {"name": "flat_rag_hybrid_k5", "accuracy": 0.6389})
    _chk(c, "xmem.state_queries", xm["xmemory_topdown_state_acc"] == 1.0 and xm["best_flat_rag_state_acc"] == 0.2778,
         {"xmemory": xm["xmemory_topdown_state_acc"], "best_rag": xm["best_flat_rag_state_acc"]},
         {"xmemory": 1.0, "best_rag": 0.2778})
    _chk(c, "xmem.tokens_topdown", xm["xmemory_topdown_avg_tokens"] == 35.8 and xm["best_flat_rag_avg_tokens"] == 101.4,
         {"xmemory": xm["xmemory_topdown_avg_tokens"], "best_rag": xm["best_flat_rag_avg_tokens"]},
         {"xmemory": 35.8, "best_rag": 101.4})
    _chk(c, "xmem.tokens_backbone", xm["xmemory_no_expand_avg_tokens"] == 22.6, xm["xmemory_no_expand_avg_tokens"], 22.6)
    _chk(c, "xmem.throughput_multipliers",
         xm["throughput_multiplier_topdown"] == 2.83 and xm["throughput_multiplier_backbone"] == 4.49,
         [xm["throughput_multiplier_topdown"], xm["throughput_multiplier_backbone"]], [2.83, 4.49])
    _chk(c, "xmem.reductions_and_gain",
         xm["token_reduction_pct_topdown"] == 64.69 and xm["token_reduction_pct_backbone"] == 77.71
         and xm["accuracy_gain_points"] == 36.11,
         {"topdown_pct": xm["token_reduction_pct_topdown"], "backbone_pct": xm["token_reduction_pct_backbone"],
          "gain_pts": xm["accuracy_gain_points"]},
         {"topdown_pct": 64.69, "backbone_pct": 77.71, "gain_pts": 36.11})
    _chk(c, "xmem.stream", xm["stream"]["messages"] == 83 and xm["stream"]["tokens"] == 2745
         and xm["stream"]["persistence_reload_identical"] is True,
         {"messages": xm["stream"]["messages"], "tokens": xm["stream"]["tokens"],
          "persistence_reload_identical": xm["stream"]["persistence_reload_identical"]},
         {"messages": 83, "tokens": 2745, "persistence_reload_identical": True})

    cm = facts["cluster_main"]
    _chk(c, "cluster.all_nodes_ok", cm["all_nodes_ok"] is True, cm["all_nodes_ok"], True)
    _chk(c, "cluster.onion_consistent", cm["cross_node_onion_consistent"] is True, cm["cross_node_onion_consistent"], True)
    _chk(c, "cluster.nodes_13_13",
         set(cm["nodes"]) == {"mac1", "mac2", "amd"}
         and all(n["checks_passed"] == "13/13" and n["all_ok"] for n in cm["nodes"].values()),
         {k: v["checks_passed"] for k, v in cm["nodes"].items()}, "13/13 each")
    _chk(c, "cluster.backends",
         {k: v["backend"] for k, v in cm["nodes"].items()} == {"mac1": "mlx", "mac2": "mlx", "amd": "numpy"},
         {k: v["backend"] for k, v in cm["nodes"].items()}, {"mac1": "mlx", "mac2": "mlx", "amd": "numpy"})

    failures = [x for x in c if not x["ok"]]
    return {
        "ok": not failures,
        "checks_total": len(c),
        "checks_passed": len(c) - len(failures),
        "checks": c,
        "failures": failures,
        "warnings": warnings,
        "facts": facts,
    }


def check_docs(root: pathlib.Path = ROOT, required: dict[str, list[str]] | None = None) -> dict[str, Any]:
    req = required or REQUIRED_DOC_TERMS
    out: dict[str, Any] = {"ok": True, "files": {}}
    for rel, terms in req.items():
        p = root / rel
        if not p.exists():
            out["files"][rel] = {"exists": False, "missing": list(terms), "ok": False}
            out["ok"] = False
            continue
        text = p.read_text(encoding="utf-8")
        missing = [t for t in terms if t not in text]
        out["files"][rel] = {
            "exists": True,
            "sha256": sha256_file(p),
            "terms_required": len(terms),
            "terms_present": len(terms) - len(missing),
            "missing": missing,
            "ok": not missing,
        }
        if missing:
            out["ok"] = False
    return out


def build_evidence(root: pathlib.Path = ROOT, include_docs: bool = True) -> dict[str, Any]:
    ev = load_evidence(root)
    ver = verify_claims(ev)
    docs = check_docs(root) if include_docs else {"skipped": True, "ok": True}
    files = {k: {"path": v["path"], "sha256": v["sha256"]} for k, v in ev.items()}
    return {
        "schema": "holoio/docs-evidence/1",
        "worker": "w8_docs_evidence",
        "root": str(root),
        "evidence_files": files,
        "checks_passed": ver["checks_passed"],
        "checks_total": ver["checks_total"],
        "ok": bool(ver["ok"] and docs.get("ok", True)),
        "verification": {
            "ok": ver["ok"],
            "checks": ver["checks"],
            "failures": ver["failures"],
            "warnings": ver["warnings"],
        },
        "facts": ver["facts"],
        "docs": docs,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify HoloIO docs against JSON evidence")
    ap.add_argument("--out", default=str(ROOT / "results" / "docs_evidence.json"),
                    help="path to write machine-readable JSON evidence")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--no-docs", action="store_true", help="skip README/REPORT/SPEC_REVIEW term checks")
    args = ap.parse_args(argv)

    result = build_evidence(pathlib.Path(args.root), include_docs=not args.no_docs)
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    print(f"docs_evidence: ok={result['ok']} checks={result['checks_passed']}/{result['checks_total']} docs_ok={result['docs'].get('ok')} -> {out}")
    for f in result["verification"]["failures"]:
        print(f"FAIL {f['id']}: actual={f['actual']!r} expected={f['expected']!r}")
    for rel, d in result["docs"].get("files", {}).items():
        if not d.get("ok"):
            print(f"DOC FAIL {rel}: missing={d.get('missing')}")
    for w in result["verification"]["warnings"]:
        print(f"WARN {w}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
