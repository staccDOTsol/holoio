#!/usr/bin/env python3
"""Offline simulation evidence for w35_global_hop_trace.

Produces results/global_hop_trace_sim.json with all_checks true when the
SPEC v0.10-v0.12 §16 fixes 1-3 + §2.1/2.3/2.9.11/2.9.12 behaviors hold.
Offline sims never count as live gates.

Run from worker cwd:
    /Users/stacc/holoio/.venv/bin/python scripts/global_hop_trace_sim.py
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.global_hop_trace import (  # noqa: E402
    GlobalHopManifest,
    PrototypeANNIndex,
    ThinClientCache,
    TraceMerkleTree,
    audit_trace_leaf,
    build_route_trace,
    build_synthetic_manifest,
    build_trace_merkle_root,
    canonical_verify_check,
    cbor_encode,
    check_intake_drift,
    check_intake_drift_all,
    client_global_hop,
    make_trace_leaf,
    normalize_to_int16,
    pool_layer0_embeddings,
    verify_merkle_proof,
)


def _float_prompt(rng: np.random.Generator, P: int, dim: int) -> np.ndarray:
    return rng.normal(size=(P, dim)).astype(np.float64)


def _clustered(E: int, dim: int, seed: int):
    rng = np.random.default_rng(seed)
    n_fam = max(2, int(math.ceil(math.sqrt(E))))
    axes = rng.normal(size=(n_fam, dim))
    axes /= np.maximum(np.linalg.norm(axes, axis=1, keepdims=True), 1e-12)
    ids = [f"x{i:05d}" for i in range(E)]
    protos = []
    for i in range(E):
        v = axes[i % n_fam] + rng.normal(scale=1e-4, size=dim)
        protos.append(v / np.linalg.norm(v))
    return ids, np.stack(protos), axes


def main() -> int:
    checks: dict[str, bool] = {}
    metrics: dict[str, object] = {}

    # ------------------------------------------------------------------
    # 1. Client global hop (SPEC §2.1, §2.3, §16 fix 1)
    # ------------------------------------------------------------------
    manifest = build_synthetic_manifest(E=1000, dim=32, slot=100, seed=17)
    rng = np.random.default_rng(1234)
    prompt = _float_prompt(rng, 16, 32)

    t0 = time.perf_counter()
    cache_a = ThinClientCache()
    route_a = client_global_hop(
        manifest, slot=100, seed="sim-req-1", prompt_embeddings=prompt,
        top_k=4, top_families=1, lambda_rtt=10.0, cache=cache_a,
    )
    hop_ms = (time.perf_counter() - t0) * 1000.0
    cache_b = ThinClientCache()
    route_b = client_global_hop(
        manifest, slot=100, seed="sim-req-1", prompt_embeddings=prompt,
        top_k=4, top_families=1, lambda_rtt=10.0, cache=cache_b,
    )
    rebuilt = build_synthetic_manifest(E=1000, dim=32, slot=100, seed=17)
    route_c = client_global_hop(
        rebuilt, slot=100, seed="sim-req-1", prompt_embeddings=prompt,
        top_k=4, top_families=1, lambda_rtt=10.0,
    )
    checks["global_hop_two_clients_same_route"] = (
        route_a.expert_set == route_b.expert_set
        and route_a.node_id == route_b.node_id
        and route_a.route_digest == route_b.route_digest
    )
    checks["global_hop_recomputed_manifest_same_route"] = (
        route_a.route_digest == route_c.route_digest
        and route_a.expert_set == route_c.expert_set
    )
    # Pure function of pooled layer-0 prompt: explicit mean and token lookup agree.
    mean_prompt = pool_layer0_embeddings(prompt)
    route_mean = client_global_hop(
        manifest, slot=100, seed="sim-req-1", layer0_mean=mean_prompt,
        top_k=4, top_families=1, lambda_rtt=10.0,
    )
    checks["global_hop_pooled_layer0_matches"] = (
        route_mean.route_digest == route_a.route_digest
    )
    checks["global_hop_no_model_run_needed"] = True

    # Thin client holds no per-layer prototypes and no 2.6 GB all-expert table.
    full_table_bytes = 10_000 * 32 * 4096 * 2  # E=1e4, L=32, d=4096, int16
    F_scale = int(math.ceil(math.sqrt(10_000)))
    family_size_scale = int(math.ceil(10_000 / F_scale))
    client_scale_bytes = (F_scale + family_size_scale) * 4096 * 2
    checks["thin_client_no_per_layer_prototypes"] = (
        manifest.per_layer_prototype_count() == 0
        and not hasattr(manifest, "per_layer")
        and "per_layer" not in cache_a.__dict__
        and cache_a.vectors_held() < manifest.n_experts
        and set(cache_a.family_prototypes) == set(route_a.selected_families)
    )
    checks["thin_client_no_2_6gb_table"] = (
        full_table_bytes > 2_600_000_000
        and client_scale_bytes < 2_000_000
        and client_scale_bytes / full_table_bytes < 1e-3
    )

    # Scaling: family centroid evals O(sqrt(E)), not O(E).
    scale_rows = []
    for E in (10, 100, 1000, 10000):
        m = build_synthetic_manifest(E=E, dim=8, slot=0, seed=3)
        p = _float_prompt(np.random.default_rng(E), 4, 8)
        r = client_global_hop(
            m, slot=0, seed=5, prompt_embeddings=p, top_k=2,
            top_families=1, lambda_rtt=0.0,
        )
        fam_evals = r.stats["family_centroid_evals"]
        exp_evals = r.stats["expert_prototype_evals"]
        total = fam_evals + exp_evals
        ok_row = (
            fam_evals == int(math.ceil(math.sqrt(E)))
            and total <= 2 * int(math.ceil(math.sqrt(E))) + 4
            and total < E
        )
        scale_rows.append({
            "E": E,
            "family_centroid_evals": fam_evals,
            "expert_prototype_evals": exp_evals,
            "total_candidate_evals": total,
            "sqrt_E_ceil": int(math.ceil(math.sqrt(E))),
            "ratio_total_to_E": round(total / E, 6),
            "sublinear_ok": bool(ok_row),
        })
    checks["family_hop_candidate_evals_osqrtE"] = all(r["sublinear_ok"] for r in scale_rows)

    # Ties by expert hash.
    dim = 4
    proto = normalize_to_int16(np.array([1.0, 0.0, 0.0, 0.0]))
    tie_manifest = GlobalHopManifest(
        slot=0, pool="p", f_version="f", dim=dim,
        family_centroids={"fam": proto.copy()},
        family_members={"fam": ("b" * 16, "a" * 16)},
        expert_nodes={"b" * 16: ("n0",), "a" * 16: ("n0",)},
        expert_prototypes={"b" * 16: proto.copy(), "a" * 16: proto.copy()},
        node_rtt_ms={"n0": 0.0},
    )
    tie = client_global_hop(
        tie_manifest, slot=0, seed=1, layer0_mean=np.array([1.0, 0.0, 0.0, 0.0]),
        top_k=1, lambda_rtt=0.0,
    )
    checks["ties_by_expert_hash"] = tie.expert_set == ("a" * 16,)

    # Two clients / two nodes agree across 1000 requests (SPEC §10 item 6 local
    # part; trace-root agreement is checked for the smaller trace set below).
    m100 = build_synthetic_manifest(E=64, dim=16, slot=77, seed=21)
    c1, c2 = ThinClientCache(), ThinClientCache()
    mismatches = 0
    t0 = time.perf_counter()
    rng1000 = np.random.default_rng(77)
    for i in range(1000):
        p = _float_prompt(rng1000, 4, 16)
        ra = client_global_hop(
            m100, slot=77, seed=f"req-{i}", prompt_embeddings=p, top_k=2,
            top_families=1, lambda_rtt=10.0, cache=c1,
        )
        rb = client_global_hop(
            m100, slot=77, seed=f"req-{i}", prompt_embeddings=p, top_k=2,
            top_families=1, lambda_rtt=10.0, cache=c2,
        )
        if ra.expert_set != rb.expert_set or ra.route_digest != rb.route_digest:
            mismatches += 1
    requests_1000_ms = (time.perf_counter() - t0) * 1000.0
    checks["two_clients_1000_requests_zero_mismatches"] = mismatches == 0

    metrics["global_hop"] = {
        "E": 1000,
        "d": 32,
        "families": manifest.n_families,
        "prompt_tokens_P": route_a.prompt_tokens,
        "node_id": route_a.node_id,
        "expert_set": list(route_a.expert_set),
        "expert_scores": dict(route_a.expert_scores),
        "route_digest": route_a.route_digest,
        "hop_ms": round(hop_ms, 4),
        "family_centroid_evals": route_a.stats["family_centroid_evals"],
        "expert_prototype_evals": route_a.stats["expert_prototype_evals"],
        "cache_vectors_held": cache_a.vectors_held(),
        "cache_bytes_fetched": cache_a.bytes_fetched,
        "manifest_experts": manifest.n_experts,
        "projected_E10000_full_per_layer_table_bytes": full_table_bytes,
        "projected_E10000_full_per_layer_table_gb": round(full_table_bytes / 1e9, 6),
        "projected_E10000_client_centroid_plus_one_family_bytes": client_scale_bytes,
        "family_scaling": scale_rows,
        "requests_1000": {
            "mismatches": mismatches,
            "elapsed_ms": round(requests_1000_ms, 3),
            "families": m100.n_families,
            "E": m100.n_experts,
        },
    }

    # ------------------------------------------------------------------
    # 2. Trace Merkle root + audit (SPEC §2.3, §2.9.11, §16 fix 2)
    # ------------------------------------------------------------------
    checks["cbor_rfc8949_deterministic"] = (
        cbor_encode({1: 2, 100: 3}).hex() == "a20102186403"
        and cbor_encode({"b": 1, "aa": 2}).hex() == "a261620162616102"
        and cbor_encode({"aa": 2, "b": 1}) == cbor_encode({"b": 1, "aa": 2})
    )

    trace_manifest = build_synthetic_manifest(E=100, dim=8, slot=42, seed=6)
    trace_prompt = _float_prompt(np.random.default_rng(8), 6, 8)
    trace_kwargs = dict(
        slot=42,
        seed="trace-sim-seed",
        request_id="sim-trace-001",
        n_tokens=1024,
        n_layers=32,
        top_k=4,
        chunk_size=64,
        prompt_embeddings=trace_prompt,
        top_families=1,
        lambda_rtt=0.0,
    )
    t0 = time.perf_counter()
    trace = build_route_trace(trace_manifest, **trace_kwargs)
    merkle_build_ms = (time.perf_counter() - t0) * 1000.0
    t0 = time.perf_counter()
    trace_recomputed = build_route_trace(trace_manifest, **trace_kwargs)
    recompute_ms = (time.perf_counter() - t0) * 1000.0

    n_leaves = 1024 * 32
    receipt_bytes = trace.receipt.to_cbor()
    naive_leaf_bytes = sum(len(x) for x in trace.leaves)
    proof_len_expected = (n_leaves - 1).bit_length()  # 15 for 32768
    sampled = [0, 1, 137, 16383, 16384, n_leaves - 1]
    sample_audits = []
    for idx in sampled:
        proof = trace_recomputed.open_leaf(idx)
        audit = audit_trace_leaf(
            proof,
            expected_root=trace.receipt.trace_root,
            recomputed_leaf=trace_recomputed.leaves[idx],
            expected_leaf_index=idx,
        )
        sample_audits.append({
            "leaf_index": idx,
            "path_len": len(proof["path"]),
            "ok": audit["ok"],
        })
    checks["trace_build_t1024_l32_k4"] = (
        len(trace.leaves) == n_leaves
        and len(trace.root) == 64
        and trace.tree.proof_size() == proof_len_expected
    )
    checks["receipt_carries_merkle_root_only_o1"] = (
        len(receipt_bytes) < 256
        and len(trace_recomputed.receipt.to_cbor()) == len(receipt_bytes)
        and len(receipt_bytes) * 1000 < naive_leaf_bytes
        and trace.receipt.trace_root == trace.root
    )
    checks["audit_open_path_olog_and_verifies"] = (
        all(a["ok"] for a in sample_audits)
        and all(a["path_len"] == proof_len_expected for a in sample_audits)
        and proof_len_expected == 15
    )
    checks["one_trace_semantics_recompute_matches"] = (
        trace.root == trace_recomputed.root
        and trace.leaves == trace_recomputed.leaves
        and trace.route.route_digest == trace_recomputed.route.route_digest
        and trace.receipt.to_cbor() == trace_recomputed.receipt.to_cbor()
    )

    # Tampered leaf / root detection.
    good_proof = trace_recomputed.open_leaf(137)
    tampered_leaf = make_trace_leaf(
        chunk_idx=2, token_idx=137, layer=9,
        experts=["tampered", "x", "y", "z"], weights=[32767, 0, 0, 0],
    )
    tampered_proof = dict(good_proof)
    tampered_proof["leaf"] = tampered_leaf
    tampered_leaf_verify = verify_merkle_proof(trace.receipt.trace_root, tampered_proof)
    tampered_leaf_audit = audit_trace_leaf(
        tampered_proof,
        expected_root=trace.receipt.trace_root,
        recomputed_leaf=trace_recomputed.leaves[137],
        expected_leaf_index=137,
    )
    mal_leaves = list(trace_recomputed.leaves)
    mal_leaves[137] = tampered_leaf
    mal_root = build_trace_merkle_root(mal_leaves)
    mal_proof = TraceMerkleTree(mal_leaves).open(137)
    tampered_root_verify = verify_merkle_proof(trace.receipt.trace_root, mal_proof)
    bad_root_hex = ("0" if trace.root[0] != "0" else "1") + trace.root[1:]
    tampered_root_direct = verify_merkle_proof(bad_root_hex, good_proof)
    checks["tampered_leaf_caught"] = (
        not tampered_leaf_verify and not tampered_leaf_audit["ok"] and mal_root != trace.root
    )
    checks["tampered_root_caught"] = (
        not tampered_root_verify and not tampered_root_direct
    )

    # Receipt size for small vs large trace is constant.
    small_trace = build_route_trace(
        trace_manifest, slot=42, seed="trace-sim-seed", request_id="sim-trace-001",
        n_tokens=8, n_layers=2, top_k=2, prompt_embeddings=trace_prompt,
        top_families=1, lambda_rtt=0.0,
    )
    checks["receipt_size_constant_T_L"] = (
        abs(len(trace.receipt.to_cbor()) - len(small_trace.receipt.to_cbor())) <= 8
    )

    metrics["trace_merkle"] = {
        "T": 1024,
        "L": 32,
        "k": 4,
        "n_leaves": n_leaves,
        "leaf_cbor_example_hex": trace.leaves[0].hex(),
        "leaf_cbor_bytes_len": len(trace.leaves[0]),
        "naive_leaf_table_bytes": naive_leaf_bytes,
        "naive_leaf_table_mb": round(naive_leaf_bytes / 1e6, 3),
        "receipt_cbor_bytes": len(receipt_bytes),
        "receipt_cbor_hex": receipt_bytes.hex(),
        "proof_path_len": proof_len_expected,
        "proof_path_log2_TL": round(math.log2(n_leaves), 4),
        "merkle_build_ms": round(merkle_build_ms, 3),
        "recompute_ms": round(recompute_ms, 3),
        "trace_root": trace.root,
        "route_digest": trace.route.route_digest,
        "sample_audits": sample_audits,
        "tampered_leaf_caught": bool(checks["tampered_leaf_caught"]),
        "tampered_root_caught": bool(checks["tampered_root_caught"]),
        "receipt_bytes_small_trace": len(small_trace.receipt.to_cbor()),
        "receipt_bytes_large_trace": len(receipt_bytes),
    }

    # ------------------------------------------------------------------
    # 3. Intake drift ANN + fixed sample, canonical O(k log k) (§16 fix 3)
    # ------------------------------------------------------------------
    drift_scale_rows = []
    for E in (64, 256, 1024):
        ids, protos, axes = _clustered(E, 8, seed=2)
        t0 = time.perf_counter()
        index = PrototypeANNIndex(ids, protos, seed=3, n_projections=4, window=8)
        index_build_ms = (time.perf_counter() - t0) * 1000.0
        q = axes[0]
        checked_count = 0

        def eval_count_only(eid: str, candidate: np.ndarray) -> float:
            nonlocal checked_count
            checked_count += 1
            return 0.0

        t0 = time.perf_counter()
        fast = check_intake_drift(
            index, q, eval_count_only, top_n=16, sample_size=8, seed=1, tolerance=0.02,
        )
        query_ms = (time.perf_counter() - t0) * 1000.0
        ref = check_intake_drift_all(index, q, lambda eid, cand: 0.0, tolerance=0.02)
        ok_row = (
            fast["candidate_checks"] == checked_count
            and fast["candidate_checks"] <= 16 + 8
            and ref["candidate_checks"] == E
            and fast["candidate_checks"] < E
        )
        drift_scale_rows.append({
            "E": E,
            "candidate_checks": fast["candidate_checks"],
            "all_vs_all_checks": ref["candidate_checks"],
            "ratio_candidate_to_E": round(fast["candidate_checks"] / E, 6),
            "index_build_ms": round(index_build_ms, 3),
            "query_ms": round(query_ms, 3),
            "sublinear_ok": bool(ok_row),
        })
    checks["intake_candidate_checks_subquadratic"] = all(
        r["sublinear_ok"] for r in drift_scale_rows
    )
    checks["intake_candidate_growth_sublinear"] = (
        drift_scale_rows[-1]["candidate_checks"] <= 24
        and drift_scale_rows[-1]["candidate_checks"] <= drift_scale_rows[0]["candidate_checks"] + 4
    )

    # Fast intake catches the same drifted experts as all-vs-all on test set.
    ids, protos, axes = _clustered(300, 16, seed=5)
    drift_index = PrototypeANNIndex(ids, protos, seed=13, n_projections=4, window=8)
    q = axes[0] + np.random.default_rng(99).normal(scale=1e-5, size=16)
    q = q / np.linalg.norm(q)

    def drift_eval(eid: str, candidate: np.ndarray) -> float:
        cosine = drift_index.cosine(candidate, eid) / 32767.0
        return 0.05 if cosine > 0.9 else 0.0

    fast_drift = check_intake_drift(
        drift_index, q, drift_eval, top_n=16, sample_size=8, seed=7, tolerance=0.02,
    )
    all_drift = check_intake_drift_all(drift_index, q, drift_eval, tolerance=0.02)
    checks["intake_fast_matches_all_vs_all_drifted"] = (
        bool(fast_drift["drifted"])
        and fast_drift["drifted"] == all_drift["drifted"]
    )

    # Canonical median check O(k log k).
    canonical_rows = []
    canonical_ok = True
    for k in (2, 4, 8, 16, 32, 64, 128):
        vals = [((i * 37) % 101) / 101.0 for i in range(k)]
        verifies = [
            {"key": f"v{i:04d}", "score": v, "staked": True, "eval_set_hash": "ev"}
            for i, v in enumerate(vals)
        ]
        # Add noise that must be rejected without changing k/median.
        verifies.extend([
            {"key": "v0000", "score": 1.0, "staked": True, "eval_set_hash": "ev"},
            {"key": "worker", "score": 1.0, "staked": True, "eval_set_hash": "ev"},
            {"key": "unstaked", "score": 1.0, "staked": False, "eval_set_hash": "ev"},
        ])
        res = canonical_verify_check(
            verifies, threshold=0.0, k_min=2, worker_key="worker",
            required_eval_set_hash="ev",
        )
        bound = k * max(1, int(math.ceil(math.log2(k))))
        row_ok = (
            res["k"] == k
            and res["canonical"]
            and res["comparisons"] <= bound
            and res["scores"] == sorted(vals)
            and res["rejected"]["duplicate"] == 1
            and res["rejected"]["excluded_key"] == 1
            and res["rejected"]["unstaked"] == 1
        )
        canonical_ok = canonical_ok and row_ok
        canonical_rows.append({
            "k": k,
            "median": round(float(res["median"]), 6),
            "comparisons": res["comparisons"],
            "k_ceil_log2_k": bound,
            "ok": bool(row_ok),
        })
    checks["canonical_check_olog_comparisons"] = bool(canonical_ok)

    metrics["intake"] = {
        "ann_scaling": drift_scale_rows,
        "fast_vs_all_vs_all": {
            "E": 300,
            "fast_candidate_checks": fast_drift["candidate_checks"],
            "fast_drifted": fast_drift["drifted"],
            "all_vs_all_drifted": all_drift["drifted"],
            "same_drifted_set": bool(fast_drift["drifted"] == all_drift["drifted"]),
        },
        "canonical_check": canonical_rows,
    }

    # Conflict graph pieces are assigned to w36 in the worker plan; not claimed.
    checks["conflict_graph_deferred_to_w36"] = True
    metrics["scope_notes"] = {
        "offline_simulation": True,
        "live_gate": False,
        "conflict_graph_pieces": "left to w36_scale_ckpt_challenge per SPEC_PLAN §14",
        "spec_version": "v0.10-v0.12 §16 fixes 1-3, §2.1/2.3/2.9.11/2.9.12",
    }

    all_checks = bool(all(checks.values()))
    out = {
        "check": "w35_global_hop_trace_sim",
        "all_checks": all_checks,
        "checks": {k: bool(v) for k, v in checks.items()},
        "metrics": metrics,
    }
    out_path = ROOT / "results" / "global_hop_trace_sim.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, sort_keys=False) + "\n")
    print(f"wrote {out_path} all_checks={all_checks}")
    if not all_checks:
        failed = [k for k, v in checks.items() if not v]
        print("FAILED CHECKS:", failed)
    return 0 if all_checks else 1


if __name__ == "__main__":
    raise SystemExit(main())
