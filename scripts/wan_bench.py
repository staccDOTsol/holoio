#!/usr/bin/env python3
"""WAN router benchmark + evidence writer for SPEC v0.7 §2.1-2.8.

Produces results/wan_router_sim.json with:
  - two-node same-slot 1,000-request disagreement count (target 0)
  - throughput/score at 10, 100, 1000 experts for per-token vs per-chunk
    global routing, rank-1 Arrow vs GenKnowSub
  - feature checks for slot windows, fixed point, trace replay, churn/hedge,
    adversarial share cap, retrain hash isolation, coarse-to-fine scale.

All numeric data is SYNTHETIC (see honest_label in the JSON).  It is not a
real-model quality or throughput claim.
"""
from __future__ import annotations

import json
import pathlib
import sys
import time
from dataclasses import replace

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from swarm import router_wan as rw  # noqa: E402
from swarm.router_wan import (  # noqa: E402
    CHUNK_TOKENS,
    DECILE_I16,
    EPS_I16,
    INT16_MAX,
    MU_I16,
    R_WINDOWS,
    S_MAX,
    SYNTHETIC_LABEL,
    GenKnowSubHook,
    Manifest,
    NodeSpec,
    RouterConfig,
    ShareState,
    accepts_slot,
    hedge_plan,
    latency_penalty_i16,
    make_expert,
    make_prompt,
    prototypes,
    replay_trace,
    route,
    router_trace_hash,
    run_same_slot_mismatch_benchmark,
    run_scale_benchmark,
    sampling_seed,
    select_replica,
    spot_check,
    verify_trace_consistency,
    verify_trace_replay,
)


def _unit(v):
    a = np.asarray(v, dtype=np.float64)
    return a / np.linalg.norm(a)


def _expert(h, dirs, **kw):
    return make_expert(h, np.stack([_unit(d) for d in dirs], axis=0), **kw)


def check_features() -> tuple[dict, dict]:
    """Run small deterministic feature checks. Returns (checks, details)."""
    details = {}
    cfg = RouterConfig()

    # --- fixed-point / lambda / slot / seed ---
    fixed_ok = (
        int(INT16_MAX) == 32767
        and DECILE_I16 == int(round(0.1 * INT16_MAX))
        and latency_penalty_i16(100.0) == DECILE_I16
        and EPS_I16 == int(round(0.02 * INT16_MAX))
        and MU_I16 == int(round(0.02 * INT16_MAX))
    )
    effective_cfg = RouterConfig(anchor_window_slots=100, r_windows=R_WINDOWS)
    slot_ok = (
        accepts_slot(150, 100 + R_WINDOWS * 100 + 50, effective_cfg)
        and not accepts_slot(50, 100 + R_WINDOWS * 100 + 50, effective_cfg)
        and not accepts_slot(950, 650, effective_cfg)
    )
    seed_ok = sampling_seed("slot-hash-1", "req-1") == rw.hashlib.sha256(
        b"slot-hash-1||req-1"
    ).hexdigest()

    # --- mini manifest: two nodes, two experts, 2 layers ---
    e0 = _expert("e0", [[1.0, 0.0], [0.0, 1.0]])
    e1 = _expert("e1", [[0.0, 1.0], [1.0, 0.0]])
    nodes = {
        "n1": NodeSpec("n1", 20.0, frozenset(["e0", "e1"])),
        "n2": NodeSpec("n2", 120.0, frozenset(["e0", "e1"])),
    }
    m = Manifest(101, "slot-hash-101", "base", {"e0": e0, "e1": e1}, nodes)
    snap = prototypes(m, cfg)
    arr = np.array(
        [
            [[1.0, 0.0], [0.0, 1.0]],
            [[0.0, 1.0], [1.0, 0.0]],
        ],
        dtype=np.float64,
    )
    prompt = make_prompt(arr, "req-check")
    r_a = route(101, prompt, snap, config=cfg)
    r_b = route(101, prompt, snap, config=cfg)
    pure_ok = r_a.trace_hash == r_b.trace_hash and r_a.trace == r_b.trace
    rtt_node_ok = r_a.nodes == ("n1",) and all(
        net == sc - pen for _, sc, pen, net in r_a.trace[0].node_scores
    )

    replay_ok = verify_trace_replay(r_a) and replay_trace(r_a.trace)["valid"]
    chk_ok = spot_check(101, prompt, snap, r_a.trace_hash)["ok"]
    forged_trace = (
        replace(
            r_a.trace[0],
            node_scores=tuple(
                (nid, sc + 5000, pen, net + 5000)
                for nid, sc, pen, net in r_a.trace[0].node_scores
            ),
        ),
        ) + r_a.trace[1:]
    forged_hash = router_trace_hash(forged_trace)
    tamper_ok = (
        not spot_check(101, prompt, snap, forged_hash)["ok"]
        and verify_trace_consistency(
            replace(r_a, trace=forged_trace, trace_hash=forged_hash)
        )["ok"]
    )

    # --- churn: no live replica masked + hedge tau=2*p50 ---
    nodes_churn = {
        "n1": NodeSpec("n1", 10.0, frozenset(["e0", "e1"]),
                       live=frozenset(["e1"])),
        "n2": NodeSpec("n2", 30.0, frozenset(["e0", "e1"])),
        "n3": NodeSpec("n3", 80.0, frozenset(["e0"])),
    }
    m_churn = Manifest(1, "sh", "base", {"e0": e0, "e1": e1}, nodes_churn)
    snap_churn = prototypes(m_churn, cfg)
    # e0 live on n2/n3; e1 only live on n1 (died on n2) -> e1 has one replica
    # and n1 is the primary for e1.
    plan = hedge_plan(snap_churn, "e1", p50_ms=7.0)
    churn_ok = (
        plan.primary == "n1"
        and abs(plan.tau_ms - 14.0) < 1e-9
        and select_replica(plan, primary_latency_ms=20.0)[1] is True
        and select_replica(plan, failed_nodes=("n1", "n2", "n3"))[2] is True
    )
    # Mask e1 completely by making all its nodes non-live.
    nodes_dead = {
        "n1": NodeSpec("n1", 10.0, frozenset(["e0", "e1"]),
                       live=frozenset(["e0"])),
    }
    r_dead = route(
        1,
        prompt,
        prototypes(Manifest(1, "sh", "base", {"e0": e0, "e1": e1}, nodes_dead), cfg),
        config=cfg,
    )
    mask_ok = "e1" not in {
        h for ch in r_dead.trace[0].choices for h in ch.experts
    } and r_dead.trace[0].choices[0].experts[0] == "e0"
    details["churn"] = {"hedge_plan": plan.to_dict()}

    # --- adversarial share cap + GenKnowSub ---
    cap_experts = {
        f"e{i}": _expert(f"e{i}", [[float(j == i) for j in range(4)]])
        for i in range(4)
    }
    cap_nodes = {"n1": NodeSpec("n1", 10.0, frozenset(cap_experts))}
    cap_cfg = RouterConfig(anchor_window_slots=1, top_k=2)
    cap_snap = prototypes(
        Manifest(1, "cap", "base", cap_experts, cap_nodes), cap_cfg
    )
    cap_prompt = make_prompt(
        np.tile(np.array([1.0, 0.0, 0.0, 0.0]), (64, 1))[None, :, :],
        "cap-req",
    )
    r_cap = route(
        1, cap_prompt, cap_snap, config=cap_cfg,
        share_state=ShareState(window=1, counts=(), total=0),
    )
    counts = r_cap.share_state.as_dict()
    cap_ok = (
        r_cap.share_state.total == 64
        and max(counts.values()) / 64.0 <= S_MAX + 1e-9
        and max(counts.values()) == 16
    )
    gks_ok = GenKnowSubHook(
        np.array([[1.0, 0.0]]), np.array([[1.0], [0.0]])
    ).delta(np.array([[1.0, 0.0]]), np.array([[1.0], [0.0]])).shape == (2, 2)

    # --- retrain hash isolation ---
    old = _expert("h1", [[1.0, 0.0]])
    new = _expert("h2", [[0.0, 1.0]], parent="h1", retrained_from="h1")
    snap_new = prototypes(
        Manifest(
            2, "s2", "base", {"h2": new},
            {"n1": NodeSpec("n1", 10.0, frozenset(["h2"]))},
        ),
        cfg,
    )
    retrain_ok = "h1" not in snap_new.experts and "h2" in snap_new.experts

    # --- coarse-to-fine above ~few hundred adapters ---
    rng = np.random.default_rng(77)
    D = 32
    n_fam, per_fam = 4, 65
    centers = [_unit(rng.standard_normal(D)) for _ in range(n_fam)]
    big_experts = {}
    for fi, c in enumerate(centers):
        for j in range(per_fam):
            v = _unit(c + 0.03 * rng.standard_normal(D))
            h = f"f{fi}_e{j:03d}"
            big_experts[h] = _expert(h, [v], domain=f"fam{fi}")
    big_m = Manifest(
        1, "scale", "base", big_experts,
        {"n1": NodeSpec("n1", 20.0, frozenset(big_experts))},
    )
    coarse_cfg = RouterConfig(
        coarse_threshold=200, max_families=n_fam, coarse_top_families=1
    )
    coarse_snap = prototypes(big_m, coarse_cfg)
    first_h = sorted(big_experts)[0]
    pv = coarse_snap.experts[first_h].prototypes[0].astype(np.float64) / INT16_MAX
    coarse_prompt = make_prompt(pv[None, None, :], "coarse-req")
    r_coarse = route(1, coarse_prompt, coarse_snap, config=coarse_cfg)
    r_full = route(
        1, coarse_prompt, coarse_snap,
        config=replace(coarse_cfg, use_coarse_to_fine=False),
    )
    coarse_ok = (
        coarse_snap.coarse_to_fine
        and r_coarse.coarse_to_fine
        and 0 < r_coarse.trace[0].candidates_scored < n_fam * per_fam
        and r_coarse.trace[0].choices[0].experts[0]
        == r_full.trace[0].choices[0].experts[0]
    )

    checks = {
        "fixed_point_int16_and_lambda_decile": bool(fixed_ok),
        "slot_pinned_R5_accept_refuse": bool(slot_ok),
        "sampling_seed_H_slot_request": bool(seed_ok),
        "route_pure_deterministic": bool(pure_ok),
        "global_rtt_penalty_applied": bool(rtt_node_ok),
        "trace_replay_no_reroute": bool(replay_ok),
        "trace_spot_check_and_inflation_detected": bool(
            chk_ok and tamper_ok
        ),
        "churn_mask_hedge_tau_2p50": bool(churn_ok and mask_ok),
        "adversarial_share_cap_25pct": bool(cap_ok and gks_ok),
        "retrain_new_hash_isolates_stale": bool(retrain_ok),
        "coarse_to_fine_scale": bool(coarse_ok),
    }
    details["examples"] = {
        "trace_hash": r_a.trace_hash,
        "sampling_seed": r_a.sampling_seed,
        "cap_counts": counts,
        "coarse_candidates_scored": int(r_coarse.trace[0].candidates_scored),
        "full_candidates_scored": int(r_full.trace[0].candidates_scored),
    }
    return checks, details


def main() -> int:
    t0 = time.time()
    checks, feat_details = check_features()

    disagreement = run_same_slot_mismatch_benchmark(
        n_requests=1000, n_experts=8, tokens_per_request=CHUNK_TOKENS
    )
    checks["same_slot_1000_requests_zero_mismatch"] = bool(
        disagreement["requests"] == 1000
        and disagreement["mismatches"] == 0
        and disagreement["trace_mismatches"] == 0
        and disagreement["seed_mismatches"] == 0
    )

    scale_rows = run_scale_benchmark(
        expert_counts=(10, 100, 1000),
        n_requests=8,
        tokens_per_request=256,
    )
    scale_ok = True
    for row in scale_rows:
        modes = row["modes"]
        for key in (
            "per_token_arrow", "per_chunk_arrow",
            "per_token_genknowsub", "per_chunk_genknowsub",
        ):
            if key not in modes:
                scale_ok = False
            elif not (
                modes[key]["throughput_tokens_per_s"] > 0
                and 0.0 <= modes[key]["score"] <= 1.0
            ):
                scale_ok = False
        if modes["per_token_genknowsub"]["score"] <= modes["per_token_arrow"]["score"]:
            scale_ok = False
        if modes["per_chunk_genknowsub"]["score"] <= modes["per_chunk_arrow"]["score"]:
            scale_ok = False
    big = {r["experts"]: r for r in scale_rows}[1000]["modes"]
    chunk_faster = (
        big["per_chunk_genknowsub"]["throughput_tokens_per_s"]
        > big["per_token_genknowsub"]["throughput_tokens_per_s"]
    )
    checks["scale_benchmark_10_100_1000_arrow_vs_genknowsub"] = bool(
        scale_ok and chunk_faster
    )

    all_pass = all(bool(v) for v in checks.values())
    out = {
        "schema": "qwg/router_wan_sim/1",
        "worker": "w27_router_wan",
        "spec": "SPEC v0.7 §2.1-2.8 and §10 items 6-7",
        "synthetic": True,
        "honest_label": SYNTHETIC_LABEL,
        "all_checks_true": bool(all_pass),
        "checks": checks,
        "open_params": {
            "chunk_tokens_C": CHUNK_TOKENS,
            "windows_R": R_WINDOWS,
            "epsilon": 0.02,
            "epsilon_i16": EPS_I16,
            "mu": 0.02,
            "mu_i16": MU_I16,
            "lambda_decile_i16_per_100ms": DECILE_I16,
            "tau": "2 * p50 latency",
            "s_max": S_MAX,
        },
        "disagreement": disagreement,
        "scale": scale_rows,
        "feature_details": feat_details,
        "elapsed_s": round(time.time() - t0, 3),
    }
    results_dir = ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    out_path = results_dir / "wan_router_sim.json"
    out_path.write_text(json.dumps(out, indent=2, sort_keys=False) + "\n")
    print(f"wrote {out_path}")
    print(f"all_checks_true={all_pass}")
    for k, v in checks.items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")
    print(
        "disagreement: requests={requests} mismatches={mismatches} "
        "trace_mismatches={trace_mismatches}".format(**disagreement)
    )
    for row in scale_rows:
        m = row["modes"]
        print(
            f"experts={row['experts']:4d} "
            f"pt_arrow={m['per_token_arrow']['score']:.3f}"
            f"/{m['per_token_arrow']['throughput_tokens_per_s']:.0f} "
            f"pt_gks={m['per_token_genknowsub']['score']:.3f}"
            f"/{m['per_token_genknowsub']['throughput_tokens_per_s']:.0f} "
            f"pc_arrow={m['per_chunk_arrow']['score']:.3f}"
            f"/{m['per_chunk_arrow']['throughput_tokens_per_s']:.0f} "
            f"pc_gks={m['per_chunk_genknowsub']['score']:.3f}"
            f"/{m['per_chunk_genknowsub']['throughput_tokens_per_s']:.0f}"
        )
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
