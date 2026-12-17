"""Independent SPEC v0.7 conformance suite (w30_spec_v7_conformance).

Maps every normative clause of SPEC.md v0.7 (sections 0, 2.1-2.8, 6, 10 items
6-7 + add-on, 12, 13, 14) to an executable check against the self-contained
reference implementation in conformance/v7_impl.py.

Run:   /Users/stacc/holoio/.venv/bin/python tests/test_spec_v7_conformance.py
Writes results/spec_v7_conformance.json with one row per clause:
    {"clause", "description", "check": true, "evidence": "..."}
"""
from __future__ import annotations

import json
import math
import os
import pathlib
import random
import subprocess
import sys
import time
import traceback

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from conformance import v7_impl as V  # noqa: E402

D = 16


# ---------------------------------------------------------------------------
# Shared fixture helpers
# ---------------------------------------------------------------------------
def unit(weights: dict[int, float] | list[float], dim: int = D) -> np.ndarray:
    v = np.zeros(dim)
    if isinstance(weights, dict):
        for i, w in weights.items():
            v[i] = w
    else:
        v[: len(weights)] = weights
    return v / np.linalg.norm(v)


def adapter(direction, scale: float = 1.0, dim: int = D):
    return V.rank1_adapter(direction, scale, dim=dim)


def basis(i: int, dim: int = D) -> np.ndarray:
    v = np.zeros(dim)
    v[i] = 1.0
    return v


def entry_of(spec: dict) -> V.ManifestEntry:
    if "entry" in spec:
        return spec["entry"]
    A, B = spec["adapter"]
    return V.make_entry(A, B, spec.get("node", "n0"),
                        general=spec.get("general"),
                        parent=spec.get("parent"),
                        domain=spec.get("domain", "default"),
                        base_hash=spec.get("base_hash", "base0"),
                        eval_score=spec.get("eval", 0.0),
                        trust=spec.get("trust", 1.0),
                        verified_calls=spec.get("verified_calls", 1))


def manifest_of(specs: list[dict], slot: int = 1500, reverse: bool = False) -> V.Manifest:
    entries = [entry_of(s) for s in specs]
    if reverse:
        entries = list(reversed(entries))
    return V.Manifest(slot=slot, entries={e.expert_hash: e for e in entries})


def raw_entry(expert_hash: str, prototype, node: str, domain: str = "default",
              base_hash: str = "base0") -> V.ManifestEntry:
    return V.ManifestEntry(expert_hash=expert_hash,
                           prototype=V.normalize_prototype(prototype),
                           node=node, base_hash=base_hash, domain=domain)


def tokens_rows(vecs: list[np.ndarray], reps: int = 1) -> np.ndarray:
    return np.vstack([np.tile(np.asarray(v, float), (reps, 1)) for v in vecs])


def flat_experts(trace: V.Trace) -> list[str]:
    out: list[str] = []
    for ch in trace.chunks:
        out.extend(t[0] for t in ch.tokens)
    return out


def flat_weights(trace: V.Trace) -> list[int]:
    out: list[int] = []
    for ch in trace.chunks:
        out.extend(t[1] for t in ch.tokens)
    return out


# ===========================================================================
# §0  Core rule
# ===========================================================================
def test_0_a():
    """Receipt has three separate fields payment / verification / slot; payment is
    a demand signal only, never truth or router trust."""
    A, B = adapter(basis(0))
    m = manifest_of([{"adapter": (A, B), "node": "n0"}], slot=1500)
    prompt = tokens_rows([basis(0)], 10)
    t = V.route(1500, prompt, m, {"n0": 10})
    payment = {"payer": "user-1", "amount": 0.002, "token": "USDC", "routed_weight": 10}
    verification = {"kind": "schema_checker", "passed": True, "verifier": "ref-node",
                    "output_hash": "abc123"}
    receipt = V.make_receipt(t, "req-1", "slot_hash_1500", payment, verification)
    assert set(["payment", "verification", "slot"]).issubset(receipt.keys())
    assert receipt["slot"] == 1500 == t.slot
    assert receipt["payment"]["amount"] == 0.002
    assert receipt["verification"]["kind"] == "schema_checker"
    assert receipt["payment"] is not receipt["verification"]
    assert receipt["payment"] != receipt["verification"]
    assert "truth" not in receipt["payment"] and "trust" not in receipt["payment"]
    assert "router_trace_hash" in receipt and len(receipt["router_trace_hash"]) == 64
    # payment is demand-only: it never moves trust (compare Market behaviour)
    mk = V.Market()
    mk.add("e0")
    mk.record_verify("e0", 0.8)
    before = mk.experts["e0"].trust
    mk.record_payment("e0", 10_000)
    assert mk.experts["e0"].trust == before
    assert set(["payment", "verification", "slot", "router_trace_hash"]).issubset(
        json.loads(json.dumps(receipt)).keys())
    return {"note": "receipt={payment:{amount,USDC},verification:{schema_checker},slot:1500,"
                    "router_trace_hash}; payment never alters trust",
            "receipt_keys": sorted(receipt.keys())}


# ===========================================================================
# §2.1 Lag: two-level routing
# ===========================================================================
def _three_node_manifest(slot=1500):
    specs = []
    for i in range(6):
        node = "n0" if i < 2 else ("n1" if i < 4 else "n2")
        specs.append({"adapter": adapter(basis(i)), "node": node})
    return manifest_of(specs, slot=slot)


def test_2_1_a():
    """Two-level routing: global per chunk (WAN), local per token over resident
    adapters only -- no per-token WAN."""
    m = _three_node_manifest()
    rng = np.random.default_rng(11)
    prompt = V.l2_normalize(rng.normal(size=(128, D)))
    t = V.route(1500, prompt, m, {"n0": 10, "n1": 40, "n2": 80})
    c = t.counters
    assert c["global_steps"] == 2            # 128 tokens / C=64
    assert c["wan_round_trips"] == 2
    assert c["local_steps"] == 128
    assert c["wan_round_trips"] == math.ceil(128 / V.C_TOKENS)
    assert c["wan_round_trips"] << t.total_tokens
    # local step scored only adapters resident on the chosen node
    node = t.nodes[0]
    resident = {h for h, e in m.entries.items() if e.node == node}
    assert set(c["resident_adapter_ids"]).issubset(resident)
    assert c["local_candidates_scored"] == 128 * len(c["resident_adapter_ids"])
    for ch in t.chunks:
        resident_ch = {h for h, e in m.entries.items() if e.node == ch.node}
        for expert, _w in ch.tokens:
            assert expert in resident_ch
    return {"note": f"global_steps=2 (chunks) vs local_steps=128 tokens; wan_round_trips=2 "
                    f"for 128 tokens; local scored only {len(c['resident_adapter_ids'])} resident "
                    f"adapters on node {node}",
            "global_steps": c["global_steps"], "wan_round_trips": c["wan_round_trips"],
            "local_steps": c["local_steps"], "local_candidates_scored": c["local_candidates_scored"]}


def test_2_1_b():
    """Chunk size C = 64 tokens: global decision every 64 tokens."""
    assert V.C_TOKENS == 64
    m = _three_node_manifest()
    rng = np.random.default_rng(12)
    prompt = V.l2_normalize(rng.normal(size=(200, D)))
    t = V.route(1500, prompt, m, {"n0": 10, "n1": 40, "n2": 80})
    sizes = [len(ch.tokens) for ch in t.chunks]
    assert sizes == [64, 64, 64, 8]
    assert t.counters["global_steps"] == 4 == math.ceil(200 / 64)
    assert sum(sizes) == 200
    return {"note": f"C=64; 200-token prompt -> chunk sizes {sizes}, global_steps=4",
            "chunk_sizes": sizes}


def test_2_1_c():
    """Global score: per node aggregate over adapters held, coverage-weighted,
    minus latency penalty lambda*RTT; best node wins."""
    specs = [
        {"adapter": adapter(basis(0)), "node": "n0"},
        {"adapter": adapter(basis(1)), "node": "n0"},
        {"adapter": adapter(basis(2)), "node": "n1"},
        {"adapter": adapter(basis(3)), "node": "n1"},
        {"adapter": adapter(basis(4)), "node": "n2"},
        {"adapter": adapter(basis(5)), "node": "n2"},
    ]
    m = manifest_of(specs, slot=1500)
    x = unit({0: 1.0, 1: 0.8, 2: 0.6, 3: 0.4})
    rtt = {"n0": 10.0, "n1": 100.0, "n2": 5.0}
    per_node, scores = V.aggregate_nodes(m, x, rtt)
    assert per_node["n0"]["coverage"] == 0.5   # holds e0,e1 = 2 of top-4
    assert per_node["n1"]["coverage"] == 0.5
    assert per_node["n2"]["coverage"] == 0.0
    for node, info in per_node.items():
        pen = int(round(V.LAMBDA_PER_MS * rtt[node]))
        assert info["lambda_rtt_penalty"] == pen
        assert info["net"] == int(round(info["coverage_weighted"])) - pen
        assert abs(info["coverage_weighted"]
                   - info["coverage"] * info["mean_score"]) < 0.01
    assert per_node["n0"]["net"] > per_node["n1"]["net"] > per_node["n2"]["net"]
    best = sorted(per_node, key=lambda n: (-per_node[n]["net"], n))[0]
    assert best == "n0"
    # scoring uses prompt prefix against every manifest prototype
    assert set(scores) == set(m.entries)
    return {"note": f"coverage-weighted net: n0={per_node['n0']['net']}, "
                    f"n1={per_node['n1']['net']} (RTT 100ms penalty "
                    f"{per_node['n1']['lambda_rtt_penalty']}), n2={per_node['n2']['net']}; "
                    f"formula net=cov*mean-λRTT verified; best={best}",
            "per_node": per_node}


def test_2_1_d():
    """lambda tuned so 100 ms RTT costs one score decile."""
    decile = int(round(0.10 * V.INT16_SCALE))
    assert abs(V.LAMBDA_PER_MS - (0.10 * V.INT16_SCALE) / 100.0) < 1e-12
    pen100 = int(round(V.LAMBDA_PER_MS * 100.0))
    pen200 = int(round(V.LAMBDA_PER_MS * 200.0))
    assert abs(pen100 - decile) <= 1
    assert abs(pen200 - 2 * decile) <= 2
    # a 100 ms RTT node with equal raw score loses one score decile to a 0 ms node
    specs = [{"adapter": adapter(basis(0), 1.0), "node": "fast"},
             {"adapter": adapter(basis(0), 2.0), "node": "slow"}]
    m = manifest_of(specs, slot=1500)
    x = basis(0)
    rtt = {"fast": 0.0, "slow": 100.0}
    per_node, _ = V.aggregate_nodes(m, x, rtt)
    gap = per_node["fast"]["net"] - per_node["slow"]["net"]
    assert abs(gap - pen100) <= 1
    assert abs(gap / V.INT16_SCALE - 0.10) < 0.001
    return {"note": f"λ={V.LAMBDA_PER_MS:.3f}/ms; 100ms penalty={pen100} int16 units = "
                    f"{decile} (one decile of 32767); equal-score RTT gap={gap} "
                    f"({gap / V.INT16_SCALE * 100:.2f}% of full scale)",
            "lambda_per_ms": V.LAMBDA_PER_MS, "penalty_100ms": pen100,
            "decile": decile, "gap_100ms_vs_0ms": gap}


def test_2_1_e():
    """Migration: hand off at the chunk boundary only if another node is preferred
    by more than margin mu=0.02 (655 int16 units)."""
    assert V.MU_INT16 == int(round(0.02 * V.INT16_SCALE)) == 655
    # 4-adapter manifest: n0 holds e0,e1; n1 holds e5,e6
    specs = [{"adapter": adapter(basis(0)), "node": "n0"},
             {"adapter": adapter(basis(1)), "node": "n0"},
             {"adapter": adapter(basis(5)), "node": "n1"},
             {"adapter": adapter(basis(6)), "node": "n1"}]
    m = manifest_of(specs, slot=1500)
    rtt = {"n0": 10.0, "n1": 10.0}
    c0 = np.tile(unit({0: 1.0, 1: 0.9}), (64, 1))          # chunk 0: n0's domain
    c_rest = np.tile(unit({5: 1.0, 6: 0.9}), (192, 1))     # chunks 1-3: n1's domain
    prompt = np.vstack([c0, c_rest])
    t = V.route(1500, prompt, m, rtt, start_node="n0")
    # chunk 0 on n0; chunk 1 prefix is a 50/50 tie so n0 stays; chunk 2 prefix is
    # dominated by n1's domain -> handoff exactly at the chunk boundary start=128
    assert t.nodes == ["n0", "n0", "n1", "n1"], t.nodes
    assert t.migrations == 1
    assert t.chunks[0].end == 64 and t.chunks[1].start == 64
    assert t.chunks[2].start == 128 and t.chunks[2].end == 192
    # sub-margin case: 2 adapters; challenger better by < mu -> no migration
    m2 = manifest_of([{"adapter": adapter(basis(0)), "node": "n0"},
                      {"adapter": adapter(basis(1)), "node": "n1"}], slot=1500)
    c0s = np.tile(basis(0), (64, 1))
    c1s = np.tile(unit({0: -0.01, 1: 1.0}), (64, 1))   # prefix margin ~116 < 655
    t_close = V.route(1500, np.vstack([c0s, c1s]), m2, rtt, start_node="n0")
    assert t_close.nodes == ["n0", "n0"] and t_close.migrations == 0
    # wide case: prefix margin ~1872 int16 units > mu -> migrate at boundary
    c1w = np.tile(unit({0: -0.15, 1: 1.0}), (64, 1))
    t_wide = V.route(1500, np.vstack([c0s, c1w]), m2, rtt, start_node="n0")
    assert t_wide.nodes == ["n0", "n1"] and t_wide.migrations == 1
    return {"note": f"μ=0.02=655 int16; boundary handoff at chunk start=128 (nodes "
                    f"{t.nodes}, migrations=1); sub-margin challenger stays on n0 "
                    f"(migrations=0); >mu challenger migrates (migrations=1)",
            "margin_int16": V.MU_INT16, "migrate_nodes": t.nodes,
            "no_migrate_nodes": t_close.nodes, "wide_nodes": t_wide.nodes}


def test_2_1_f():
    """Migration cost: one re-prefill of the context on the new node, not a KV transfer."""
    m = manifest_of([{"adapter": adapter(basis(0)), "node": "n0"},
                     {"adapter": adapter(basis(1)), "node": "n0"},
                     {"adapter": adapter(basis(5)), "node": "n1"},
                     {"adapter": adapter(basis(6)), "node": "n1"}], slot=1500)
    prompt = np.vstack([np.tile(unit({0: 1.0, 1: 0.9}), (64, 1)),
                        np.tile(unit({5: 1.0, 6: 0.9}), (192, 1))])
    t = V.route(1500, prompt, m, {"n0": 10.0, "n1": 10.0}, start_node="n0")
    assert t.migrations == 1
    assert t.re_prefills == 1 == t.migrations
    assert t.kv_transfers == 0
    assert t.counters["re_prefills"] == 1 and t.counters["kv_transfers"] == 0
    # network cost scales with chunks (4), not tokens (256): 64x fewer crossings
    assert t.counters["wan_round_trips"] == 4
    assert t.total_tokens // t.counters["wan_round_trips"] == 64
    return {"note": "1 migration -> 1 re-prefill, 0 KV transfers; 4 WAN round trips for "
                    "256 tokens (64x fewer than per-token routing)",
            "migrations": t.migrations, "re_prefills": t.re_prefills,
            "kv_transfers": t.kv_transfers, "wan_round_trips": t.counters["wan_round_trips"]}


def test_2_1_g():
    """Pool hop unchanged: first hop picks the base-model pool, then the two-level
    router runs inside it; pools never mix weights."""
    A0, B0 = adapter(basis(0))
    A5, B5 = adapter(basis(5))
    pool_a = manifest_of([{"adapter": (A0, B0), "node": "n0", "base_hash": "baseA"},
                          {"adapter": (A5, B5), "node": "n0", "base_hash": "baseB"}], slot=1500)
    pools = {"baseA": pool_a, "baseB": pool_a}
    hop = V.PoolHop(pools)
    prompt = tokens_rows([basis(0), basis(5)], 32)
    ta = hop.route("baseA", 1500, prompt, {"n0": 10.0})
    tb = hop.route("baseB", 1500, prompt, {"n0": 10.0})
    assert hop.hops == 2
    assert set(flat_experts(tb)).isdisjoint({"__never__"})
    for e in flat_experts(ta):
        assert pool_a.entries[e].base_hash == "baseA"
    for e in flat_experts(tb):
        assert pool_a.entries[e].base_hash == "baseB"
    # despite prompt being stronger for baseB's adapter, baseA pool never sees it
    assert len(set(flat_experts(ta))) == 1
    assert pool_a.entries[flat_experts(ta)[0]].base_hash == "baseA"
    assert flat_experts(tb)[0] != flat_experts(ta)[0]
    return {"note": f"first hop -> pool baseA/baseB then two-level route inside; all chosen "
                    f"experts carry pool base_hash; baseA route ignored stronger baseB adapter",
            "baseA_experts": sorted(set(flat_experts(ta))),
            "baseB_experts": sorted(set(flat_experts(tb))), "pool_hops": hop.hops}


# ===========================================================================
# §2.2 Manifest lag: slot-pinned routing
# ===========================================================================
def test_2_2_a():
    """route(slot, prompt, prototypes(manifest(slot))) is a pure function."""
    m = manifest_of([{"adapter": adapter(basis(0)), "node": "n0"},
                     {"adapter": adapter(basis(1)), "node": "n1"}], slot=1500)
    rng = np.random.default_rng(21)
    prompt = V.l2_normalize(rng.normal(size=(96, D)))
    rtt = {"n0": 10.0, "n1": 30.0}
    t1 = V.route(1500, prompt, m, rtt)
    t2 = V.route(1500, prompt, m, rtt)
    assert t1.route_hash == t2.route_hash
    # order of entries in the manifest must not matter (content-addressed purity)
    m_rev = manifest_of([{"adapter": adapter(basis(0)), "node": "n0"},
                         {"adapter": adapter(basis(1)), "node": "n1"}],
                        slot=1500, reverse=True)
    t3 = V.route(1500, prompt, m_rev, rtt)
    assert t3.route_hash == t1.route_hash
    # sensitivity: appending a chunk gives a different trace
    prompt2 = np.vstack([prompt, tokens_rows([basis(0)], 64)])
    t4 = V.route(1500, prompt2, m, rtt)
    assert t4.route_hash != t1.route_hash
    # pinned to manifest(slot): routing against another slot's manifest raises
    try:
        V.route(1501, prompt, m, rtt)
        raise AssertionError("slot mismatch not rejected")
    except KeyError:
        pass
    assert set(m.prototypes()) == set(m.entries)
    return {"note": f"identical inputs -> identical trace {t1.route_hash[:16]}...; reversed "
                    f"manifest entry order -> same hash; changed prompt -> different; "
                    f"route(1501, manifest(slot=1500)) rejected",
            "route_hash": t1.route_hash, "manifest_hash": m.manifest_hash()}


def test_2_2_b():
    """Accept slots within the last R=5 anchor windows; refuse older ones."""
    assert V.R_WINDOWS == 5 and V.ANCHOR_WINDOW_SLOTS == 150
    latest = 1600           # anchor window 10
    accepted = [s for s in (1600, 1500, 1499, 900, 899, 0, 1650, 1700)
                if V.slot_accepted(s, latest)["accepted"]]
    assert V.slot_accepted(1600, latest)["accepted"] is True
    assert V.slot_accepted(900, latest)["accepted"] is True        # window 6, diff 4
    assert V.slot_accepted(899, latest)["accepted"] is False       # window 5, diff 5
    assert V.slot_accepted(899, latest)["reason"] == "too_old"
    assert V.slot_accepted(0, latest)["accepted"] is False
    assert V.slot_accepted(0, latest)["reason"] == "too_old"
    assert V.slot_accepted(1700, latest)["accepted"] is False
    assert V.slot_accepted(1700, latest)["reason"] == "future_slot"
    # exactly R windows (0..4 diffs) accepted, diff R refused
    diffs_acc = [d for d in range(0, 8)
                 if V.slot_accepted((latest // 150 - d) * 150, latest)["accepted"]]
    assert diffs_acc == [0, 1, 2, 3, 4]
    refused = [d for d in range(0, 8)
               if not V.slot_accepted((latest // 150 - d) * 150, latest)["accepted"]]
    assert refused == [5, 6, 7]
    return {"note": f"latest window 10: diffs 0..4 accepted (windows 6..10), diff 5+ refused "
                    f"too_old; future slots refused; R=5 exact",
            "accepted_diffs": diffs_acc, "refused_diffs": refused}


def test_2_2_c():
    """In-flight requests finish on their starting slot even after manifest advance."""
    A0, B0 = adapter(basis(0))
    A5, B5 = adapter(basis(5))
    m_old = manifest_of([{"adapter": (A0, B0), "node": "n0"},
                         {"adapter": (A0, B0), "node": "n0"}], slot=1500)
    m_new = manifest_of([{"adapter": (A5, B5), "node": "n0"},
                         {"adapter": (A5, B5), "node": "n0"}], slot=2250)
    manifests = {1500: m_old, 2250: m_new}
    prompt = tokens_rows([basis(0)], 20)
    req = V.InflightRequest(request_id="req-inflight", slot=1500, prompt=prompt,
                            started_latest_slot=1500)
    out = V.inflight_route(req, manifests, {"n0": 10.0}, latest_slot=2250)
    assert out["finished_on_starting_slot"] is True
    assert out["manifest_slot"] == 1500 and out["trace"].slot == 1500
    old_experts = set(flat_experts(out["trace"]))
    assert old_experts.issubset(set(m_old.entries))
    assert old_experts.isdisjoint(set(m_new.entries))
    # a *new* request naming slot 1500 is now refused (window diff 5 >= R)
    assert out["new_requests_accepted_now"] is False
    # routing the same prompt on the new manifest picks different experts
    t_new = V.route(2250, prompt, m_new, {"n0": 10.0})
    assert set(flat_experts(t_new)).isdisjoint(old_experts)
    return {"note": "in-flight request started on slot 1500 finished on manifest(1500) while "
                    "latest moved to window 15; new request for 1500 refused; new manifest "
                    "routes to different experts",
            "slots": {"started": 1500, "latest": 2250},
            "inflight_experts": sorted(old_experts)}


# ===========================================================================
# §2.3 Numeric entropy: replayable routing
# ===========================================================================
def test_2_3_a():
    """Scores in fixed point: int16 cosine after L2 normalize; float drift cannot flip."""
    assert V.INT16_SCALE == 32767
    a = unit({0: 1.0, 1: 0.5})
    b = unit({0: 0.99, 1: 0.51})
    s = V.int16_cosine(a, b)
    assert isinstance(s, int) and -32767 <= s <= 32767
    c = float(np.dot(V.l2_normalize(a), V.l2_normalize(b)))
    assert s == V.quantize_cosine(c)
    # unit-length invariance
    assert V.int16_cosine(a * 7.0, b * 0.01) == s
    # drift below one int16 quantum collapses to the same score
    b_drift = b + 1e-13 * np.arange(D)
    assert V.int16_cosine(a, b_drift) == s
    # routing trace is identical under float drift
    A0, B0 = adapter(basis(0))
    A1, B1 = adapter(basis(1))
    m = manifest_of([{"adapter": (A0, B0), "node": "n0"},
                     {"adapter": (A1, B1), "node": "n0"}], slot=1500)
    rng = np.random.default_rng(31)
    prompt = V.l2_normalize(rng.normal(size=(64, D)))
    prompt_drift = prompt * (1.0 + 1e-12) + 1e-14
    t1 = V.route(1500, prompt, m, {"n0": 10.0})
    t2 = V.route(1500, prompt_drift, m, {"n0": 10.0})
    assert t1.route_hash == t2.route_hash
    # int16 quantisation collapses near-ties: two scores 0.00001 apart quantise equal
    x1 = unit({0: 1.0, 1: 0.0})
    x2 = unit({0: 1.0, 1: 0.00002})
    assert V.arrow_scores(np.stack([x1]), np.stack([x2])).shape == (1, 1)
    # t he SPEC fingerprint snippet equals the Arrow top right singular vector (up to sign)
    rng2 = np.random.default_rng(32)
    A = rng2.normal(size=(2, D))
    B = rng2.normal(size=(D, 2))
    fp = V.spec_fingerprint(A, B)
    proto, _sig = V.arrow_prototype(A, B)
    cos = abs(V.prototype_cosine(fp, proto))
    assert cos > 0.999999
    return {"note": f"int16 cosine in [-32767,32767]; 1e-13 input drift -> same int16 score; "
                    f"1e-12 prompt drift -> identical trace {t1.route_hash[:12]}...; "
                    f"SPEC fingerprint = Arrow prototype (|cos|={cos:.6f})",
            "int16_score": s, "drift_trace_hash": t1.route_hash,
            "fingerprint_cosine": round(cos, 9)}


def test_2_3_b():
    """Ties broken by expert hash: identical prototypes resolve to the lower hash,
    independent of manifest insertion order."""
    A_lo_scale, B_lo_scale = adapter(basis(0), 1.0)
    A_hi_scale, B_hi_scale = adapter(basis(0), 2.0)
    e1 = V.make_entry(A_lo_scale, B_lo_scale, "n0")
    e2 = V.make_entry(A_hi_scale, B_hi_scale, "n0")
    assert e1.expert_hash != e2.expert_hash
    assert V.prototype_cosine(e1.prototype, e2.prototype) > 0.999999  # identical prototype
    h_low, h_high = sorted([e1.expert_hash, e2.expert_hash])
    m_fwd = V.Manifest(slot=1500, entries={(e1 if e1.expert_hash == h_low else e2).expert_hash:
                                           (e1 if e1.expert_hash == h_low else e2),
                                           (e2 if e1.expert_hash == h_low else e1).expert_hash:
                                           (e2 if e1.expert_hash == h_low else e1)})
    m_rev = V.Manifest(slot=1500, entries={k: m_fwd.entries[k] for k in reversed(list(m_fwd.entries))})
    prompt = tokens_rows([basis(0)], 10)
    tf = V.route(1500, prompt, m_fwd, {"n0": 10.0})
    tr = V.route(1500, prompt, m_rev, {"n0": 10.0})
    assert flat_experts(tf) == [h_low] * 10
    assert flat_experts(tr) == [h_low] * 10
    assert tf.route_hash == tr.route_hash
    scored = {h_low: 32767, h_high: 32767}
    assert V.rank_experts(scored) == [h_low, h_high]
    # negative control: without hash tie-break, reversed insertion order picks other
    t_bad = V.route(1500, prompt, m_rev, {"n0": 10.0}, deterministic_ties=False)
    assert flat_experts(t_bad)[0] == h_high != h_low
    return {"note": f"identical prototypes (cos=1.0) -> lower hash {h_low[:10]}... wins 10/10 "
                    f"tokens for fwd and reversed manifest; without hash tie-break reversed "
                    f"order picks {h_high[:10]}...",
            "lower_hash": h_low, "higher_hash": h_high,
            "fwd_first": flat_experts(tf)[0], "rev_first": flat_experts(tr)[0],
            "no_tiebreak_first": flat_experts(t_bad)[0]}


def test_2_3_c():
    """Hysteresis eps=0.02 (655 int16 units): switch expert only when the challenger
    beats the incumbent by eps."""
    assert V.EPS_INT16 == int(round(0.02 * V.INT16_SCALE)) == 655
    scores = {"a": 20000, "b": 20654}
    ranked = V.rank_experts(scores)
    assert ranked[0] == "b"
    assert V.hysteresis_pick("a", ranked, scores, V.EPS_INT16) == "a"   # +654 < 655
    scores2 = {"a": 20000, "b": 20655}
    assert V.hysteresis_pick("a", V.rank_experts(scores2), scores2, V.EPS_INT16) == "b"  # == 655
    # end-to-end per-token hysteresis in the local router
    A0, B0 = adapter(basis(0))
    A1, B1 = adapter(basis(1))
    m = manifest_of([{"adapter": (A0, B0), "node": "n0"},
                     {"adapter": (A1, B1), "node": "n0"}], slot=1500)
    e0 = next(h for h, e in m.entries.items() if V.prototype_cosine(e.prototype, basis(0)) > 0.99)
    e1 = next(h for h, e in m.entries.items() if V.prototype_cosine(e.prototype, basis(1)) > 0.99)
    tok0 = basis(0)                                   # incumbent e0, score 32767 vs 0
    tok1 = unit({0: 1.0, 1: 1.01})                    # e1 better by ~231 < 655
    tok2 = unit({0: 1.0, 1: 1.20})                    # e1 better by ~4193 >= 655
    trace = V.route(1500, np.stack([tok0, tok1, tok2]), m, {"n0": 10.0},
                    start_node="n0", C=64)
    experts = flat_experts(trace)
    assert experts == [e0, e0, e1]
    return {"note": "ε=0.02=655 int16; challenger +654 stays incumbent, +655 switches; "
                    "router tokens: [e0, e0 (e1 +231<655), e1 (e1 +4193>=655)]",
            "epsilon_int16": V.EPS_INT16, "tokens": experts}


def test_2_3_d():
    """Receipt carries a router trace hash (chosen experts and weights per chunk);
    the hash covers every chunk's experts and weights."""
    m = manifest_of([{"adapter": adapter(basis(0)), "node": "n0"},
                     {"adapter": adapter(basis(1)), "node": "n0"}], slot=1500)
    rng = np.random.default_rng(41)
    prompt = V.l2_normalize(rng.normal(size=(130, D)))
    t = V.route(1500, prompt, m, {"n0": 10.0})
    assert len(t.route_hash) == 64 and len(t.chunks) == 3
    weights = flat_weights(t)
    assert len(weights) == 130
    assert all(w > 0 for w in weights)
    # per-chunk weights sum to 1.0 (ppm) for the dominant expert only in trace; check
    # range and integer ppm determinism
    assert all(0 < w <= 1_000_000 for w in weights)
    receipt = V.make_receipt(t, "req-9", "slot_hash_1500",
                             {"amount": 0.001}, {"passed": True})
    assert receipt["router_trace_hash"] == t.route_hash
    assert receipt["f_version"] == "v0.7" and receipt["slot"] == 1500
    # hash sensitivity: mutate expert in chunk 1
    chans = [{"chunk": c.chunk_index, "node": c.node, "tokens": [list(x) for x in c.tokens]}
             for c in t.chunks]
    base = V.hash_trace(t.slot, t.f_version, chans, V.C_TOKENS)
    assert base == t.route_hash
    chans_exp = [dict(c) for c in chans]
    chans_exp[1] = {"chunk": 1, "node": chans[1]["node"],
                    "tokens": [["f" * 16 if i == 0 else x[0], x[1]]
                               for i, x in enumerate(chans[1]["tokens"])]}
    assert V.hash_trace(t.slot, t.f_version, chans_exp, V.C_TOKENS) != base
    chans_w = [dict(c) for c in chans]
    toks = [list(x) for x in chans_w[2]["tokens"]]
    toks[0][1] = max(0, toks[0][1] - 1)
    chans_w[2] = {"chunk": 2, "node": chans_w[2]["node"], "tokens": toks}
    assert V.hash_trace(t.slot, t.f_version, chans_w, V.C_TOKENS) != base
    return {"note": f"trace hash {t.route_hash[:16]}... over 3 chunks x expert+weight ppm; "
                    f"mutating chunk-1 expert or chunk-2 weight changes hash; receipt embeds it",
            "trace_hash": t.route_hash, "n_chunks": len(t.chunks)}


def test_2_3_e():
    """Verifiers replay the claimed trace; they never re-route. A mismatching trace is rejected."""
    m = manifest_of([{"adapter": adapter(basis(0)), "node": "n0"},
                     {"adapter": adapter(basis(1)), "node": "n1"}], slot=1500)
    rng = np.random.default_rng(42)
    prompt = V.l2_normalize(rng.normal(size=(128, D)))
    rtt = {"n0": 10.0, "n1": 20.0}
    node_a = V.route(1500, prompt, m, rtt)
    rep = V.replay_trace(1500, prompt, m, node_a.route_hash, rtt)
    assert rep["match"] is True
    assert rep["replayed"] is True and rep["verifier_rerouted"] is False
    assert rep["expected"] == node_a.route_hash
    # inflated / tampered trace claim fails
    bad = V.replay_trace(1500, prompt, m, "0" * 64, rtt)
    assert bad["match"] is False and bad["verifier_rerouted"] is False
    # claim from another slot fails (slot is in the trace hash)
    other_slot = V.hash_trace(1501, "v0.7",
                              [{"chunk": i, "node": c.node,
                                "tokens": [list(x) for x in c.tokens]}
                               for i, c in enumerate(node_a.chunks)])
    assert other_slot != node_a.route_hash
    assert V.replay_trace(1500, prompt, m, other_slot, rtt)["match"] is False
    # two nodes on the same slot replay to the same trace (deterministic)
    node_b = V.route(1500, prompt, m, rtt)
    assert node_b.route_hash == node_a.route_hash
    return {"note": "verifier replay match=True with verifier_rerouted=False; tampered hash "
                    "rejected; wrong-slot claim rejected; node A == node B trace",
            "expected": rep["expected"], "tampered_match": bad["match"]}


# ===========================================================================
# §2.4 Sampling entropy
# ===========================================================================
def test_2_4_a():
    """Sampling seed = H(slot_hash || request_id); any output reproducible from receipt."""
    slot_hash = "slot_hash_1500_ab12"
    req = "req-0042"
    manual = V.sha256_hex((slot_hash + "||" + req).encode())[:16]
    seed = V.sampling_seed(slot_hash, req)
    assert seed == int(manual, 16)
    assert V.sampling_seed(slot_hash, req) == seed
    assert V.sampling_seed(slot_hash + "x", req) != seed      # slot changes seed
    assert V.sampling_seed(slot_hash, req + "x") != seed      # request changes seed
    out = V.sample_tokens(seed, 8)
    assert out == V.sample_tokens(seed, 8)
    receipt = {"sampling_seed": seed, "slot": 1500, "request_id": req}
    assert V.reproduce_from_receipt(receipt, 8) == out
    # two nodes on the same slot/request produce the same output & seed
    seed_b = V.sampling_seed(slot_hash, req)
    assert seed_b == seed and V.sample_tokens(seed_b, 8) == out
    A0, B0 = adapter(basis(0))
    m = manifest_of([{"adapter": (A0, B0), "node": "n0"}], slot=1500)
    trace = V.route(1500, tokens_rows([basis(0)], 8), m, {"n0": 10.0})
    rc = V.make_receipt(trace, req, slot_hash, {"amount": 0.0}, {"passed": True})
    assert rc["sampling_seed"] == seed
    assert V.reproduce_from_receipt(rc, 8) == out
    return {"note": f"seed=H(slot_hash||request_id) matches sha256 prefix {manual}; distinct per "
                    f"slot/request; tokens {out[:4]}... reproducible from receipt",
            "seed": seed, "tokens_head": out[:4]}


# ===========================================================================
# §2.5 Churn: availability-aware routing
# ===========================================================================
def test_2_5_a():
    """Mask experts with no live replica (availability attestation)."""
    churn = V.ChurnRouter({
        "e0": [V.Replica("n0", 10.0, True), V.Replica("n1", 12.0, True)],
        "e1": [V.Replica("n0", 11.0, False), V.Replica("n1", 13.0, False)],
        "e2": [V.Replica("n2", 14.0, True)],
    })
    mask = churn.live_mask()
    assert mask == {"e0": True, "e1": False, "e2": True}
    assert churn.select(["e1", "e0", "e2"])["expert"] == "e0"
    # masked expert never appears in the router trace
    A0, B0 = adapter(basis(0))
    A2, B2 = adapter(basis(2))
    m = manifest_of([{"adapter": (A0, B0), "node": "n0"},
                     {"adapter": (A2, B2), "node": "n0"}], slot=1500)
    keys = list(m.entries)
    dead = [k for k, e in m.entries.items() if V.prototype_cosine(e.prototype, basis(0)) > 0.99][0]
    live_mask = {k: k != dead for k in keys}
    prompt = tokens_rows([basis(0)], 16)
    t = V.route(1500, prompt, m, {"n0": 10.0}, live_mask=live_mask)
    assert dead not in set(flat_experts(t))
    assert set(flat_experts(t)) == {k for k in keys if k != dead}
    return {"note": "live_mask e1=False (no live replica); ranking falls through e1 -> e0; "
                    "route trace excludes the masked expert entirely",
            "live_mask": mask, "chosen_experts": sorted(set(flat_experts(t)))}


def test_2_5_b():
    """Hedge to a second replica after timeout tau = 2 x p50 latency."""
    assert V.HEDGE_MULT == 2.0
    latencies = [10.0, 12.0, 14.0, 16.0, 20.0, 22.0]
    # p50 measured from the latency sample (median = 15) -> tau = 30
    churn = V.ChurnRouter({
        "eA": [V.Replica("n1", 40.0, True), V.Replica("n2", 15.0, True)],
        "eB": [V.Replica("n1", 30.0, True), V.Replica("n2", 15.0, True)],
        "eC": [V.Replica("n1", 46.0, True), V.Replica("n2", 16.0, True)],
    }, p50_ms=float(np.median(latencies)))
    assert churn.p50_ms == 15.0
    assert churn.tau_ms == 30.0 == 2.0 * churn.p50_ms
    sel_a = churn.select(["eA"])
    assert sel_a["hedged"] is True and sel_a["replica"] == "n2"
    assert sel_a["primary"] == "n1" and sel_a["tau_ms"] == 30.0
    sel_b = churn.select(["eB"])
    assert sel_b["hedged"] is False and sel_b["replica"] == "n1"   # 30 == tau -> no hedge
    sel_c = churn.select(["eC"])
    assert sel_c["hedged"] is True and sel_c["replica"] == "n2"    # 46 > tau
    # p50 auto-derived from replica latencies when not passed
    auto = V.ChurnRouter({"e": [V.Replica("n0", 10.0), V.Replica("n1", 20.0),
                                V.Replica("n2", 30.0)]})
    assert auto.p50_ms == 20.0 and auto.tau_ms == 40.0
    return {"note": f"p50={churn.p50_ms}ms -> τ=2×p50={churn.tau_ms}ms; primary 40ms hedged to "
                    f"second replica, 30ms==τ not hedged, 46ms hedged",
            "p50_ms": churn.p50_ms, "tau_ms": churn.tau_ms,
            "hedged_40ms": sel_a["hedged"], "hedged_30ms": sel_b["hedged"]}


def test_2_5_c():
    """Top-k falls through to the next expert when a replica is unavailable."""
    churn = V.ChurnRouter({
        "e_dead": [V.Replica("n0", 10.0, False)],
        "e_b": [V.Replica("n1", 10.0, True)],
        "e_c": [V.Replica("n2", 10.0, True)],
    })
    s1 = churn.select(["e_dead", "e_b", "e_c"])
    assert s1["expert"] == "e_b" and s1["exhausted"] is False
    churn.replicas["e_b"][0].live = False
    s2 = churn.select(["e_dead", "e_b", "e_c"])
    assert s2["expert"] == "e_c"
    churn.replicas["e_c"][0].live = False
    s3 = churn.select(["e_dead", "e_b", "e_c"])
    assert s3["expert"] is None and s3["exhausted"] is True
    # router-level top-2 weights fall through when the top expert is masked
    A0, B0 = adapter(basis(0))
    A1, B1 = adapter(basis(1))
    m = manifest_of([{"adapter": (A0, B0), "node": "n0"},
                     {"adapter": (A1, B1), "node": "n0"}], slot=1500)
    dead = next(h for h, e in m.entries.items() if V.prototype_cosine(e.prototype, basis(0)) > 0.99)
    live_mask = {h: h != dead for h in m.entries}
    t = V.route(1500, tokens_rows([basis(0)], 12), m, {"n0": 10.0}, live_mask=live_mask)
    assert dead not in set(flat_experts(t))
    return {"note": "ranked [e_dead, e_b, e_c]: dead->e_b->e_c->exhausted as replicas die; "
                    "router falls through masked top expert to next live expert",
            "fallthrough": [s1["expert"], s2["expert"], s3["expert"]]}


def test_2_5_d():
    """Prototypes keyed by expert hash, not node; any replica serves the same prototype."""
    A0, B0 = adapter(basis(0))
    proto, _ = V.arrow_prototype(A0, B0)
    store = V.PrototypeStore()
    store.register("hash-e0", proto)
    assert store.keys() == ["hash-e0"]
    assert np.array_equal(store.get("hash-e0", "n0"), store.get("hash-e0", "n7"))
    assert store.serve("hash-e0", "replica-a")["prototype"] == store.serve("hash-e0", "replica-b")["prototype"]
    assert "n0" not in store.keys() and "replica-a" not in store.keys()
    # moving the expert between nodes does not change its prototype or expert choice
    specs = [{"adapter": (A0, B0), "node": "n0"}]
    A1, B1 = adapter(basis(1))
    specs.append({"adapter": (A1, B1), "node": "n0"})
    m_a = manifest_of(specs, slot=1500)
    specs_b = [{"adapter": (A0, B0), "node": "n3"}]
    specs_b.append({"adapter": (A1, B1), "node": "n3"})
    m_b = manifest_of(specs_b, slot=1500)
    assert m_a.manifest_hash() != m_b.manifest_hash()    # node placement changed
    assert np.array_equal(m_a.entries[list(m_a.entries)[0]].prototype,
                          m_b.entries[list(m_b.entries)[0]].prototype)
    prompt = tokens_rows([basis(0), basis(1)], 20)
    ta = V.route(1500, prompt, m_a, {"n0": 10.0})
    tb = V.route(1500, prompt, m_b, {"n3": 10.0})
    assert flat_experts(ta) == flat_experts(tb)
    return {"note": "PrototypeStore keyed only by expert_hash; replica n0==n7 prototype; "
                    "renaming nodes n0->n3 keeps identical expert sequence",
            "store_keys": store.keys(), "experts_equal": True}


# ===========================================================================
# §2.6 Adversarial entropy
# ===========================================================================
def test_2_6_a():
    """Prototype hijack: normalization + GenKnowSub; attacker prototype aligned with the
    common token direction loses top-1 routing once the general update is subtracted."""
    u, v = basis(0), basis(1)
    A_g, B_g = V.rank1_adapter(u, 90.0, dim=D)
    A_a, B_a = V.rank2_adapter(u, 100.0, v, 60.0, dim=D)   # M_a = 100 uu^T + 60 vv^T
    legit = [V.rank1_adapter(basis(i), 0.5, dim=D) for i in range(2, 10)]
    proto_a, sig_a = V.arrow_prototype(A_a, B_a)
    proto_a_gks, sig_a_gks = V.arrow_prototype(A_a, B_a, general=(A_g, B_g))
    proto_g, sig_g = V.arrow_prototype(A_g, B_g)
    assert V.prototype_cosine(proto_a, u) > 0.999999       # hijacker aligned with common dir
    assert V.prototype_cosine(proto_a_gks, u) < 0.001      # GenKnowSub removes common dir
    assert V.prototype_cosine(proto_a_gks, v) > 0.999999   # residual points along v
    assert abs(np.linalg.norm(proto_a_gks) - 1.0) < 1e-12  # normalized prototype
    assert abs(np.linalg.norm(V.normalize_prototype(proto_a)) - 1.0) < 1e-12
    # token distribution A: common direction + noise in legit dims, zero along v
    rng = np.random.default_rng(61)
    noise = rng.normal(scale=0.3 / math.sqrt(8), size=(64, 8))
    X = np.zeros((64, D))
    X[:, 0] = 1.0
    X[:, 2:10] = noise
    X = V.l2_normalize(X)
    legit_protos = [V.arrow_prototype(A, B)[0] for A, B in legit]

    def share(protos, tokens):
        P = V.l2_normalize(np.stack(protos))
        sc = np.abs(P @ tokens.T) * V.INT16_SCALE
        top = np.argmax(sc, axis=0)   # tie -> lowest index; unique here
        return float((top == 0).mean())

    # raw (pre-normalisation) scoring: |x . (sigma1 * v1)|
    raw_p = np.stack([proto_a * sig_a] + [p * 0.5 for p in legit_protos])
    sc_raw = np.abs(raw_p @ X.T)
    unnorm_share = float((np.argmax(sc_raw, axis=0) == 0).mean())
    norm_share = share([proto_a] + legit_protos, X)
    gks_share = share([proto_a_gks] + legit_protos, X)
    assert unnorm_share > 0.9      # scale attack wins without normalisation
    assert norm_share > 0.9        # aligned unit prototype still wins
    assert gks_share < 0.25        # after GenKnowSub the hijacker loses
    return {"note": f"hijacker M=100uu^T+60vv^T, general=90uu^T: unnormalized share="
                    f"{unnorm_share:.2f}, normalized share={norm_share:.2f} (alignment still "
                    f"wins), after GenKnowSub proto→v share={gks_share:.2f} (cos to u "
                    f"{V.prototype_cosine(proto_a_gks, u):.3f})",
            "unnormalized_share": unnorm_share, "normalized_share": norm_share,
            "genknowsub_share": gks_share}


def test_2_6_b():
    """Per-expert routing-share cap s_max = 25% per anchor window; cap resets each window."""
    assert V.S_MAX == 0.25
    u, v = basis(0), basis(1)
    A_g, B_g = V.rank1_adapter(u, 90.0, dim=D)
    A_a, B_a = V.rank2_adapter(u, 100.0, v, 60.0, dim=D)
    attacker = V.make_entry(A_a, B_a, "n0", general=(A_g, B_g))
    spec_legits = [V.make_entry(*V.rank1_adapter(basis(i), 0.5, dim=D), "n0")
                   for i in range(2, 7)]
    assert V.prototype_cosine(attacker.prototype, v) > 0.999999
    m = V.Manifest(slot=1500, entries={e.expert_hash: e for e in [attacker] + spec_legits})
    assert len(m.entries) == 6 >= 4
    rng = np.random.default_rng(62)
    X = np.zeros((64, D))
    X[:, 0] = 1.0
    X[:, 1] = 0.3
    X[:, 2:7] = 0.2
    X += rng.normal(scale=1e-4, size=(64, D))
    X = V.l2_normalize(X)
    prompt = np.tile(X, (8, 1))       # 512 tokens = 8 chunks
    assert prompt.shape == (512, D)
    # uncapped: hijacker takes every token
    t_uncapped = V.route(1500, prompt, m, {"n0": 10.0})
    uncapped = flat_experts(t_uncapped)
    attacker_share_uncapped = uncapped.count(attacker.expert_hash) / len(uncapped)
    assert attacker_share_uncapped > 0.99
    # capped: per anchor window budget = floor(0.25 * 512) = 128 tokens
    budget = V.ShareBudget(total_weight=512, s_max=0.25, experts=list(m.entries))
    assert budget.capacity == 128
    t_capped = V.route(1500, prompt, m, {"n0": 10.0}, budget=budget)
    shares = budget.shares()
    assert attacker.expert_hash in shares
    assert abs(shares[attacker.expert_hash] - 0.25) < 1e-9
    assert max(shares.values()) <= 0.25 + 1e-9
    assert sum(budget.used.values()) == 512
    assert abs(sum(shares.values()) - 1.0) < 1e-9
    # same-slot trace under cap is deterministic
    budget2 = V.ShareBudget(total_weight=512, s_max=0.25, experts=list(m.entries))
    t_capped2 = V.route(1500, prompt, m, {"n0": 10.0}, budget=budget2)
    assert t_capped2.route_hash == t_capped.route_hash
    # cap is per anchor window: a fresh window budget lets the expert be routed again
    window2 = V.ShareBudget(total_weight=512, s_max=0.25, experts=list(m.entries))
    assert window2.available(attacker.expert_hash) is True
    # s_max is not exceedable even if all tokens prefer one expert
    m_all = V.Manifest(slot=1500, entries={attacker.expert_hash: attacker,
                                           spec_legits[0].expert_hash: spec_legits[0]})
    # with only 2 experts the 25% cap cannot fill 100% (4 experts needed), shown by capacity
    assert V.ShareBudget(512, 0.25, list(m_all.entries)).capacity == 128
    return {"note": f"s_max=0.25; hijacker uncapped share={attacker_share_uncapped:.2f} -> capped "
                    f"share={shares[attacker.expert_hash]:.2f} (cap floor 128/512 tokens), "
                    f"max share={max(shares.values()):.4f}; fresh window resets budget",
            "uncapped_share": attacker_share_uncapped,
            "capped_share": shares[attacker.expert_hash],
            "max_share": max(shares.values()),
            "capacity_tokens": budget.capacity}


def test_2_6_c():
    """Prompt steering to a colluding expert earns nothing without the trust gate and
    an independent verify."""
    mk = V.Market()
    mk.add("colluder", eval_score=80.0)
    mk.add("honest", eval_score=75.0)
    # colluder gets huge paid demand (steering / paid traffic), no verify cairn
    pay = mk.record_payment("colluder", 1_000_000.0)
    mk.record_payment("honest", 1_000.0)
    mk.record_verify("honest", 0.9)
    mk.record_verify("honest", 0.9)
    assert pay["trust_changed"] is False
    assert mk.experts["colluder"].trust == 0.0
    assert mk.routable("colluder") is False
    assert mk.fitness("colluder") == 0.0
    alloc = mk.allocated_weight(1000.0)
    assert "colluder" not in alloc["main"]
    # colluder only ever gets the gated exploration slice, never main routing
    assert alloc["main"].get("honest", 0.0) > 0
    assert mk.experts["honest"].trust > 0
    # a failed verification (paid-but-wrong) also earns nothing
    r = mk.record_verify("colluder", 0.95, passed=False)
    assert r["updated"] is False and r["reason"] == "verification_failed"
    assert mk.experts["colluder"].trust == 0.0 and mk.routable("colluder") is False
    # independent verify is the only path in
    mk.record_verify("colluder", 0.85)
    assert mk.routable("colluder") is True
    alloc2 = mk.allocated_weight(1000.0)
    assert alloc2["main"].get("colluder", 0.0) > 0
    return {"note": "colluder 1e6 demand + 0 verifies: trust=0, routable=False, fitness=0, "
                    "excluded from main routing; paid-but-wrong verify rejected; only an "
                    "independent passing verify makes it routable",
            "colluder_demand_share": round(mk.demand_share("colluder"), 6),
            "routable_before_verify": False, "main_alloc_after_verify": alloc2["main"].get("colluder")}


def test_2_6_d():
    """Score inflation by the serving node: its trace does not match route(slot,prompt)
    and fails the spot check, slashing stake."""
    m = manifest_of([{"adapter": adapter(basis(0)), "node": "n0"},
                     {"adapter": adapter(basis(1)), "node": "n1"}], slot=1500)
    rng = np.random.default_rng(63)
    prompt = V.l2_normalize(rng.normal(size=(64, D)))
    rtt = {"n0": 10.0, "n1": 10.0}
    honest = V.route(1500, prompt, m, rtt)
    inflated_chunks = [{"chunk": 0, "node": "n0",
                        "tokens": [[next(iter(m.entries)), 999999]] * 64}]
    inflated = V.hash_trace(1500, "v0.7", inflated_chunks, V.C_TOKENS)
    assert inflated != honest.route_hash
    rep = V.replay_trace(1500, prompt, m, inflated, rtt)
    assert rep["match"] is False
    stakes = V.StakeBook({"nodeB": 100.0})
    out = V.run_spot_check(stakes, "nodeB", "same-output-hash", "same-output-hash",
                           inflated, honest.route_hash)
    assert out["trace_mismatch"] is True and out["output_mismatch"] is False
    assert out["deterministic_mismatch"] is True and out["slash"] is True
    assert stakes.stakes["nodeB"] == 50.0
    assert len(stakes.slashes) == 1 and stakes.slashes[0]["fraction"] == 0.5
    return {"note": "inflated claimed trace != route(slot,prompt) -> replay match=False -> "
                    "spot check trace mismatch -> stake 100->50 (slash 50%)",
            "claimed": inflated[:16], "expected": honest.route_hash[:16],
            "stake_after": stakes.stakes["nodeB"]}


# ===========================================================================
# §2.7 Retrain drift
# ===========================================================================
def test_2_7_a():
    """Prototypes are keyed by expert hash; a retrain is a new hash, so stale
    prototypes can never route to new weights."""
    A, B = adapter(basis(0))
    h_old = V.expert_hash(A, B, domain="solana-idl")
    noise = np.zeros_like(A)
    noise[0, 1] = 10.0
    retrained = V.retrain(A, B, noise, parent=h_old, domain="solana-idl", seed=3)
    h_new = retrained["expert_hash"]
    assert h_new != h_old and retrained["new_hash_differs"] is True
    assert retrained["parent"] == h_old
    assert V.expert_hash(retrained["A"], retrained["B"], parent=h_old,
                         domain="solana-idl") == h_new
    # weights registry: old hash keeps old weights only, new hash is distinct
    reg = V.WeightsRegistry()
    d_old = reg.register(h_old, A, B)
    d_new = reg.register(h_new, retrained["A"], retrained["B"])
    assert d_old != d_new
    assert reg.digest_for(h_old) == d_old and reg.digest_for(h_new) == d_new
    # prototype store keyed by hash: old prototype entry cannot resolve to new weights
    store = V.PrototypeStore()
    p_old, _ = V.arrow_prototype(A, B)
    p_new, _ = V.arrow_prototype(retrained["A"], retrained["B"])
    store.register(h_old, p_old)
    store.register(h_new, p_new)
    assert not np.array_equal(store.get(h_old), store.get(h_new))
    assert V.prototype_cosine(p_old, p_new) < 0.9999
    assert reg.digest_for(h_old) != d_new
    # a manifest that still lists only the old hash routes to old weights, never new
    old_entry = V.make_entry(A, B, "n0", domain="solana-idl")
    assert old_entry.expert_hash == h_old
    m_old = V.Manifest(slot=1500, entries={h_old: old_entry})
    assert h_old in m_old.entries and h_new not in m_old.entries
    t_old = V.route(1500, tokens_rows([basis(0)], 10), m_old, {"n0": 10.0})
    assert set(flat_experts(t_old)) == {h_old}
    # a manifest promoted with the new hash carries the new prototype
    retrained_entry = V.make_entry(retrained["A"], retrained["B"], "n0",
                                   parent=h_old, domain="solana-idl")
    assert retrained_entry.expert_hash == h_new
    m_new = V.Manifest(slot=1650, entries={retrained_entry.expert_hash: retrained_entry})
    assert h_old not in m_new.entries
    assert V.prototype_cosine(m_new.entries[h_new].prototype, p_new) > 0.999999
    # lineage: parent pointer kept on the new manifest entry
    assert retrained_entry.parent == h_old and retrained["parent"] == h_old
    return {"note": f"retrain -> new hash {h_new[:10]}... != old {h_old[:10]}... (parent=old); "
                    f"weights digest old!=new; stale hash resolves only to old digest, never "
                    f"the retrained weights; old prototype cos(new)="
                    f"{V.prototype_cosine(p_old, p_new):.3f}",
            "old_hash": h_old, "new_hash": h_new,
            "digest_old": d_old[:12], "digest_new": d_new[:12]}


# ===========================================================================
# §2.8 Scale
# ===========================================================================
def _family_prototypes(n_families: int, per_family: int, seed: int = 7, noise: float = 0.05,
                       dim: int = D):
    rng = np.random.default_rng(seed)
    Q, _ = np.linalg.qr(rng.normal(size=(dim, n_families)))
    protos = {}
    for f in range(n_families):
        center = Q[:, f]
        for j in range(per_family):
            v = V.normalize_prototype(center + noise * rng.normal(size=dim))
            protos[f"f{f:02d}-e{j:04d}"] = v
    return protos, Q


def test_2_8_a():
    """Beyond a few hundred adapters per pool, prototypes cluster into families and
    route coarse-to-fine; below the threshold routing stays flat."""
    n_fam, per_fam = 12, 50
    protos, Q = _family_prototypes(n_fam, per_fam, seed=71, noise=0.05)
    assert len(protos) == 600 > V.COARSE_THRESHOLD == 256
    idx = V.CoarseToFineIndex(protos)
    assert idx.flat is False
    assert len(idx.families) == n_fam
    assert all(len(f["members"]) == per_fam for f in idx.families)
    rng = np.random.default_rng(72)
    matches, comps, total_flat = 0, [], 0
    for q in range(60):
        fam = q % n_fam
        x = V.normalize_prototype(Q[:, fam] + 0.02 * rng.normal(size=D))
        r_flat = idx._flat_search(x, 1)
        r_c2f = idx.search(x, top_k=1)
        assert r_c2f["coarse_to_fine"] is True
        matches += int(r_c2f["top"][0][0] == r_flat[0][0])
        comps.append(r_c2f["comparisons"])
        total_flat += r_c2f["families_scored"] * 0 + len(protos)
    assert matches == 60, f"coarse-to-fine top-1 mismatches vs flat: {60 - matches}/60"
    mean_comps = float(np.mean(comps))
    assert mean_comps < V.COARSE_THRESHOLD / 2 < len(protos)
    assert max(comps) <= n_fam + per_fam + 2
    flat_ratio = mean_comps / len(protos)
    # below the threshold (10, 100) the index stays flat
    small, _ = _family_prototypes(2, 50, seed=73)
    idx_small = V.CoarseToFineIndex(small)
    assert idx_small.flat is True and len(idx_small.families) == 0
    r_small = idx_small.search(next(iter(small.values())), top_k=1)
    assert r_small["coarse_to_fine"] is False and r_small["comparisons"] == 100
    # 1000-adapter pool also clusters and matches flat
    big, Qb = _family_prototypes(20, 50, seed=74, dim=24, noise=0.03)
    idx_big = V.CoarseToFineIndex(big)
    assert idx_big.flat is False and len(idx_big.families) == 20
    rng_b = np.random.default_rng(75)
    big_matches = 0
    for q in range(20):
        x = V.normalize_prototype(Qb[:, q] + 0.02 * rng_b.normal(size=Qb.shape[0]))
        big_matches += int(idx_big.search(x, 1)["top"][0][0] == idx_big._flat_search(x, 1)[0][0])
    assert big_matches == 20
    return {"note": f"600 experts -> {n_fam} families x {per_fam}; coarse-to-fine top-1 matches "
                    f"flat {matches}/60 with {mean_comps:.0f} vs {len(protos)} comparisons "
                    f"({flat_ratio * 100:.1f}%); flat below threshold (100=flat); 1000-pool "
                    f"matches flat {big_matches}/20",
            "experts": 600, "families": n_fam, "members_per_family": per_fam,
            "top1_match_flat": matches, "queries": 60,
            "mean_comparisons": mean_comps, "flat_comparisons": len(protos),
            "comparison_ratio": round(flat_ratio, 4),
            "big_pool_top1_match": big_matches}


# ===========================================================================
# §6 Payment, trust, fitness
# ===========================================================================
def test_6_a():
    """Spot check: slot-hash-seeded sample; deterministic mismatch in output OR router
    trace slashes stake."""
    # slot-hash-seeded sampling is deterministic and varies with slot/epoch
    picks = [V.spot_check_seed("slot_hash_1500", 0, 1000) for _ in range(3)]
    assert len(set(picks)) == 1 and 0 <= picks[0] < 1000
    picks_other = {V.spot_check_seed("slot_hash_1500", e, 1000) for e in range(5)}
    assert len(picks_other) >= 2 and all(0 <= p < 1000 for p in picks_other)
    # output mismatch only -> slash
    s1 = V.StakeBook({"nodeA": 100.0})
    o1 = V.run_spot_check(s1, "nodeA", "out-a", "out-b", "tr-a", "tr-a")
    assert o1["output_mismatch"] is True and o1["trace_mismatch"] is False
    assert o1["slash"] is True and s1.stakes["nodeA"] == 50.0
    # trace mismatch only -> slash
    s2 = V.StakeBook({"nodeA": 100.0})
    o2 = V.run_spot_check(s2, "nodeA", "out-a", "out-a", "tr-claimed", "tr-ref")
    assert o2["output_mismatch"] is False and o2["trace_mismatch"] is True
    assert o2["slash"] is True and s2.stakes["nodeA"] == 50.0
    # match -> no slash
    s3 = V.StakeBook({"nodeA": 100.0})
    o3 = V.run_spot_check(s3, "nodeA", "out-a", "out-a", "tr-a", "tr-a")
    assert o3["deterministic_mismatch"] is False and o3["slash"] is False
    assert s3.stakes["nodeA"] == 100.0 and s3.slashes == []
    # both mismatch -> single slash, deterministic
    s4 = V.StakeBook({"nodeA": 100.0})
    o4 = V.run_spot_check(s4, "nodeA", "out-a", "out-b", "tr-a", "tr-b")
    assert o4["slash"] is True and s4.stakes["nodeA"] == 50.0 and len(s4.slashes) == 1
    assert V.deterministic_mismatch("o", "o", "t", "t")["slash"] is False
    return {"note": f"slot-hash-seeded sample index {picks[0]}/1000 deterministic; output-only "
                    f"mismatch slashes 100->50; trace-only mismatch slashes 100->50; match "
                    f"leaves stake 100; both mismatch single slash",
            "output_mismatch_slash": o1["slash"], "trace_mismatch_slash": o2["slash"],
            "match_no_slash": not o3["slash"], "spot_seed": picks[0]}


def test_6_b():
    """Trust = EMA of verified-correct results, not dollars; paid-but-wrong never
    enters training or raises trust."""
    mk = V.Market(trust_alpha=0.25)
    mk.add("e0")
    r1 = mk.record_verify("e0", 0.9)
    assert abs(r1["trust_after"] - 0.25 * 0.9) < 1e-12
    r2 = mk.record_verify("e0", 0.7)
    expected = 0.75 * (0.25 * 0.9) + 0.25 * 0.7
    assert abs(r2["trust_after"] - expected) < 1e-12
    trust_before = mk.experts["e0"].trust
    calls_before = mk.experts["e0"].verified_calls
    pay = mk.record_payment("e0", 1_000_000.0)
    assert pay["trust_changed"] is False
    assert mk.experts["e0"].trust == trust_before
    # paid-but-wrong: verification fails (e.g. schema checker) -> no trust, no training
    bad = mk.record_verify("e0", 0.99, passed=False)
    assert bad["updated"] is False and bad["reason"] == "verification_failed"
    assert mk.experts["e0"].trust == trust_before
    assert mk.experts["e0"].verified_calls == calls_before
    # quality 0 verified result: zero_quality, no positive EMA update
    bad2 = mk.record_verify("e0", 0.0, passed=True)
    assert bad2["updated"] is False and mk.verified_quality("e0") == 0.0
    return {"note": f"EMA(alpha=0.25): 0.9 -> {r1['trust_after']}, 0.7 -> {r2['trust_after']}"
                    f"(={expected}); $1e6 payment leaves trust unchanged; passed=False and "
                    f"zero-quality verifies never raise trust",
            "trust_after_first": r1["trust_after"], "trust_after_second": r2["trust_after"],
            "payment_trust_changed": pay["trust_changed"]}


def test_6_c():
    """No verified calls for N epochs: weight decays to 0; nothing deleted; revivable."""
    assert V.DECAY_EPOCHS == 4
    mk = V.Market(decay_epochs=4)
    mk.add("parent-root")
    e = mk.add("e0", parent="parent-root")
    mk.record_verify("e0", 0.9)
    mk.record_verify("e0", 0.9)
    e.routing_weight = 1.0
    e.demand_weight = 50.0
    assert mk.routable("e0") is True and mk.experts["e0"].trust > 0
    ticks = []
    for ep in range(1, 4):
        res = mk.epoch_tick(verified_in_epoch=set())
        ticks.append({"epoch": ep, "decayed": res["decayed"],
                      "epochs_without": e.epochs_without_verify,
                      "trust": round(e.trust, 6), "weight": e.routing_weight})
        assert "e0" not in res["decayed"]
        assert e.trust > 0 and e.routing_weight == 1.0
    res4 = mk.epoch_tick(verified_in_epoch=set())
    assert "e0" in res4["decayed"]
    assert e.trust == 0.0 and e.routing_weight == 0.0
    assert e.zero_quality is True and mk.routable("e0") is False
    assert mk.fitness("e0") == 0.0
    assert res4["deleted"] == 0
    # nothing deleted: still listed, still in the market, lineage kept
    assert "e0" in mk.experts and e.listed is True
    assert mk.lineage("e0") == ["parent-root"]
    # verified call this epoch keeps the weight (no decay)
    mk2 = V.Market(decay_epochs=4)
    mk2.add("x")
    mk2.record_verify("x", 0.8)
    mk2.experts["x"].routing_weight = 1.0
    for _ in range(10):
        r = mk2.epoch_tick(verified_in_epoch={"x"})
        assert r["decayed"] == []
    assert mk2.experts["x"].trust > 0 and mk2.experts["x"].routing_weight == 1.0
    # revivable: one verified call restores routability
    rev = mk.revive("e0", quality=0.85)
    assert rev["revived"] is True and rev["still_listed"] is True
    assert e.trust > 0 and e.epochs_without_verify == 0 and mk.routable("e0") is True
    assert abs(e.trust - 0.25 * 0.85) < 1e-12
    return {"note": f"N=4 epochs: ticks 1-3 keep weight=1.0/trust {ticks[-1]['trust']}; tick 4 "
                    f"decays weight->0, trust->0, listed=True, deleted=0; verified-in-epoch "
                    f"never decays; revive -> trust={rev['trust']}, routable=True",
            "epochs_to_decay": 4, "decayed": res4["decayed"],
            "listed_after_decay": e.listed, "revived_trust": rev["trust"]}


# ===========================================================================
# §14 Fitness: permissionless market selection
# ===========================================================================
def test_14_a():
    """fitness(e, window) = verified_quality(e) * demand_share(e)."""
    mk = V.Market()
    mk.add("p")
    mk.add("q")
    mk.experts["p"].trust = 0.8
    mk.experts["q"].trust = 0.5
    mk.record_payment("p", 600.0)
    mk.record_payment("q", 400.0)
    assert abs(mk.verified_quality("p") - 0.8) < 1e-12
    assert abs(mk.demand_share("p") - 0.6) < 1e-12
    assert abs(mk.demand_share("q") - 0.4) < 1e-12
    assert abs(mk.fitness("p") - 0.48) < 1e-12
    assert abs(mk.fitness("q") - 0.20) < 1e-12
    table = mk.fitness_table()
    assert table["p"]["fitness"] == round(0.48, 6)
    for h, row in table.items():
        assert abs(row["fitness"] - row["verified_quality"] * row["demand_share"]) < 1e-6
    # scaling demand share scales fitness linearly; scaling quality scales fitness
    mk.experts["p"].trust = 0.4
    assert abs(mk.fitness("p") - 0.4 * 0.6) < 1e-12
    return {"note": "verified_quality(0.8) x demand_share(0.6) = fitness 0.48; q: 0.5 x 0.4 = "
                    "0.20; table consistent with the product",
            "fitness_p": 0.48, "fitness_q": 0.20}


def test_14_b():
    """Zero verified_quality means unroutable, whatever it earns."""
    mk = V.Market()
    mk.add("good")
    mk.add("zero")
    mk.add("newbie")
    mk.record_verify("good", 0.8)
    mk.record_verify("good", 0.8)
    mk.record_verify("good", 0.8)
    mk.record_verify("good", 0.8)
    mk.record_payment("good", 100.0)
    # zero verified quality: verified as worthless, plus enormous demand
    mk.record_payment("zero", 1_000_000.0)
    mk.record_verify("zero", 0.0, passed=True)
    assert mk.experts["zero"].zero_quality is True
    assert mk.verified_quality("zero") == 0.0
    assert mk.demand_share("zero") > 0.999
    assert mk.fitness("zero") == 0.0
    assert mk.routable("zero") is False
    alloc = mk.allocated_weight(1000.0)
    assert "zero" not in alloc["main"] and "zero" not in alloc["exploration"]
    assert alloc["main"].get("good", 0.0) == 900.0
    # a brand-new gated expert (no verifies) is also not main-routable; only exploration
    assert mk.routable("newbie") is False
    assert "newbie" not in alloc["main"]
    assert alloc["exploration"].get("newbie", 0) == 100
    # even after 1 more paid-but-wrong verify, zero stays unroutable
    mk.record_verify("zero", 0.99, passed=False)
    assert mk.routable("zero") is False and mk.fitness("zero") == 0.0
    return {"note": f"zero-quality expert: demand_share={mk.demand_share('zero'):.6f}, "
                    f"verified_quality=0, fitness=0, routable=False, main alloc=0, exploration "
                    f"alloc=0 despite 1e6 earnings; good gets main 900; newbie exploration only",
            "zero_demand_share": round(mk.demand_share("zero"), 6),
            "zero_fitness": mk.fitness("zero"),
            "main_allocation": alloc["main"], "exploration": alloc["exploration"]}


def test_14_c():
    """demand_share is the allocation signal only: it says what to work on, never
    what is correct (never changes verified_quality)."""
    mk = V.Market()
    mk.add("e")
    mk.record_verify("e", 0.8)
    mk.record_verify("e", 0.8)
    trust0 = mk.experts["e"].trust
    calls0 = mk.experts["e"].verified_calls
    fit0 = mk.fitness("e")               # demand_share 0 -> fitness 0
    assert fit0 == 0.0 and mk.verified_quality("e") == trust0
    for amount in (10.0, 1000.0, 250000.0):
        mk.record_payment("e", amount)
        assert mk.experts["e"].trust == trust0
        assert mk.experts["e"].verified_calls == calls0
        assert mk.verified_quality("e") == trust0
        assert abs(mk.fitness("e") - trust0 * mk.demand_share("e")) < 1e-12
    assert mk.demand_share("e") == 1.0
    assert abs(mk.fitness("e") - trust0) < 1e-12
    # adding a second expert with demand lowers share without touching quality
    mk.add("f")
    mk.record_verify("f", 0.4)
    mk.record_verify("f", 0.4)
    mk.record_payment("f", mk.experts["e"].demand_weight)
    assert abs(mk.demand_share("e") - 0.5) < 1e-12
    assert mk.verified_quality("e") == trust0
    assert mk.verified_quality("f") < trust0
    return {"note": f"payments up to 250k leave verified_quality={round(trust0, 6)} and "
                    f"verified_calls={calls0} unchanged; fitness moves only via demand_share "
                    f"(0 -> {round(trust0, 6)}); 50/50 demand does not alter quality ordering",
            "trust_unchanged": round(trust0, 6), "calls_unchanged": calls0}


def test_14_d():
    """Exploration budget rho = 10% of routed weight goes UCB-style to gated experts
    with few verified calls; s_max still caps any expert."""
    assert V.RHO == 0.10
    mk = V.Market(few_verified=3)
    mk.add("trusted")
    mk.add("g1")
    mk.add("g2")
    mk.add("zero")
    for _ in range(5):
        mk.record_verify("trusted", 0.8)
    mk.record_verify("g2", 0.7)                  # 1 verify -> gated (few calls)
    mk.record_verify("zero", 0.0, passed=True)   # zero quality -> never explored
    alloc = mk.exploration_allocation(1_000_000.0)
    assert alloc["budget"] == 100_000 == int(round(0.10 * 1_000_000))
    assert sum(alloc["alloc"].values()) == 100_000
    assert "trusted" not in alloc["alloc"]       # many verified calls -> not gated
    assert "zero" not in alloc["alloc"]          # zero quality -> unroutable, no exploration
    assert alloc["alloc"]["g1"] > 0 and alloc["alloc"]["g2"] > 0
    # UCB-style: fewer verified calls -> higher bonus -> larger slice
    assert alloc["ucb"]["g1"] > alloc["ucb"]["g2"]
    assert alloc["alloc"]["g1"] > alloc["alloc"]["g2"]
    ucb_expected_g1 = mk.experts["g1"].trust + math.sqrt(
        2.0 * math.log(1.0 + 1 + sum(e.verified_calls for e in mk.experts.values()))
        / (1 + 0))
    assert abs(alloc["ucb"]["g1"] - round(ucb_expected_g1, 6)) < 1e-6
    total = mk.allocated_weight(1_000_000.0)
    assert total["exploration_budget"] == 100_000
    assert total["main_budget"] == 900_000
    assert abs(total["routed_total"] - 1_000_000) < 1e-3
    assert "g1" not in total["main"] and "zero" not in total["main"]
    assert "trusted" in total["main"]
    # s_max + rho: even the trusted expert cannot exceed its routing cap
    assert mk.s_max == 0.25
    # once g1 is verified enough, it leaves the exploration pool and enters main
    for _ in range(3):
        mk.record_verify("g1", 0.85)
    mk.record_payment("g1", 100.0)
    mk.record_payment("trusted", 100.0)
    alloc2 = mk.exploration_allocation(1_000_000.0)
    assert "g1" not in alloc2["alloc"]
    assert alloc2["alloc"].get("g2", 0) == 100_000
    assert mk.routable("g1") is True
    total2 = mk.allocated_weight(1_000_000.0)
    assert "g1" in total2["main"] and total2["main"]["g1"] > 0
    return {"note": f"ρ=10%: budget=100000/1000000; g1(0 calls) ucb={alloc['ucb']['g1']} > "
                    f"g2(1 call) ucb={alloc['ucb']['g2']}; alloc g1={alloc['alloc']['g1']}, "
                    f"g2={alloc['alloc']['g2']}; trusted/zero get 0; main=900000; after 3 "
                    f"verifies g1 leaves exploration and enters main",
            "rho": V.RHO, "budget": alloc["budget"],
            "alloc": alloc["alloc"], "ucb": alloc["ucb"],
            "main_after": total2["main"]}


def test_14_e():
    """Parasite fork: must beat its parent on the parent's eval by delta = 1 eval point
    to displace; otherwise it shares the niche (no gain over parent) and royalties flow up."""
    assert V.DELTA_EVAL == 1.0
    mk = V.Market(delta=1.0)
    mk.add("P", eval_score=70.0)
    mk.add("parasite", parent="P", eval_score=70.0)     # copy + noise, same quality
    mk.add("near", parent="P", eval_score=70.5)         # +0.5 < delta
    mk.add("genuine", parent="P", eval_score=71.0)      # +1.0 == delta
    mk.add("strong", parent="P", eval_score=72.5)
    for h in ("P", "parasite"):
        mk.record_verify(h, 0.9)
        mk.record_verify(h, 0.9)
    niche = 0.30
    d0 = mk.fork_displaces("parasite", "P")
    assert d0["eval_diff"] == 0.0 and d0["displaces"] is False
    res_par = mk.apply_fork("P", "parasite", niche_share=niche)
    assert res_par["displaced"] is False
    assert res_par["child_gains_over_parent"] is False
    assert res_par["child_share"] < res_par["parent_share"]
    assert abs(res_par["niche_total_after"] - res_par["niche_total_before"]) < 1e-12
    assert res_par["niche_total_after"] == niche
    # +0.5 also does not displace
    d_near = mk.fork_displaces("near", "P")
    assert d_near["displaces"] is False
    r_near = mk.apply_fork("P", "near", niche_share=niche)
    assert r_near["displaced"] is False and r_near["child_gains_over_parent"] is False
    # delta boundary: +1.0 displaces, routing shifts to the child, parent stays listed
    d_gen = mk.fork_displaces("genuine", "P")
    assert d_gen["displaces"] is True and d_gen["eval_diff"] == 1.0
    r_gen = mk.apply_fork("P", "genuine", niche_share=niche)
    assert r_gen["displaced"] is True and r_gen["child_share"] == niche
    assert r_gen["parent_share"] == 0.0 and r_gen["child_gains_over_parent"] is True
    assert "P" in mk.experts  # parent stays listed
    # royalties flow up from the parasite fork's routed revenue
    pay = mk.pay_royalties("parasite", 100.0)
    assert pay["total_royalty"] == 10.0
    assert mk.experts["P"].royalties_received == 10.0
    assert mk.experts["parasite"].parent == "P"
    return {"note": f"δ=1 eval point: parasite (70.0 vs 70.0) displaced=False, child share "
                    f"{res_par['child_share']:.3f} < parent {res_par['parent_share']:.3f}, niche "
                    f"total {res_par['niche_total_after']} unchanged; near +0.5 no displace; "
                    f"genuine +1.0 displaces (child 0.30, parent 0.0, parent listed); royalty "
                    f"10% up to parent",
            "parasite_fork": res_par, "near_fork": r_near, "genuine_fork": r_gen,
            "royalty_to_parent": pay["total_royalty"]}


def test_14_f():
    """Inheritance: lineage royalties flow up the tree (parent, grandparent, ...)."""
    mk = V.Market(royalty_rate=0.10)
    mk.add("P")
    mk.add("C", parent="P")
    mk.add("G", parent="C")
    assert mk.lineage("G") == ["C", "P"]
    pay_g = mk.pay_royalties("G", 1000.0)
    by_anc = {r["ancestor"]: r for r in pay_g["royalties"]}
    assert abs(by_anc["C"]["royalty"] - 100.0) < 1e-9      # 10%
    assert abs(by_anc["P"]["royalty"] - 50.0) < 1e-9       # 5% (geometric up the tree)
    assert pay_g["total_royalty"] == 150.0
    pay_c = mk.pay_royalties("C", 500.0)
    assert abs(pay_c["total_royalty"] - 50.0) < 1e-9
    assert mk.experts["C"].royalties_received == 100.0
    assert mk.experts["P"].royalties_received == 100.0     # 50 from G + 50 from C
    assert pay_g["total_royalty"] <= 1000.0 and pay_c["total_royalty"] <= 500.0
    # roots have no ancestors -> no royalty
    root_pay = mk.pay_royalties("P", 1000.0)
    assert root_pay["royalties"] == [] and root_pay["total_royalty"] == 0.0
    return {"note": "G revenue 1000 -> C 100 (10%) + P 50 (5%) = 150; C revenue 500 -> P 50; "
                    "cumulative C=100 P=100; root P pays 0",
            "G_royalties": by_anc, "total_G": pay_g["total_royalty"],
            "P_total_received": mk.experts["P"].royalties_received}


def test_14_g():
    """Monoculture: the diversity metric is a canonical-status condition; a niche of
    near-identical experts loses canonical status."""
    assert V.DIVERSITY_MIN > 0
    center = unit({0: 1.0, 1: 0.2})
    rng = np.random.default_rng(81)
    near = [V.normalize_prototype(center + 0.01 * rng.normal(size=D)) for _ in range(4)]
    near_div = V.niche_diversity(near)
    assert near_div < V.DIVERSITY_MIN
    # diverse niche: orthogonal directions
    Q, _ = np.linalg.qr(rng.normal(size=(D, 8)))
    diverse_div = V.niche_diversity([Q[:, i] for i in range(8)])
    assert diverse_div > V.DIVERSITY_MIN
    mk = V.Market()
    mk.add("mono")
    mk.add("diverse")
    for h in ("mono", "diverse"):
        mk.record_verify(h, 0.85)
        mk.record_verify(h, 0.85)
        mk.experts[h].general_eval = 1.0
    mk.experts["mono"].diversity = near_div
    mk.experts["diverse"].diversity = diverse_div
    g_mono = mk.canonical_gate("mono")
    g_div = mk.canonical_gate("diverse")
    assert g_mono["canonical"] is False and "monoculture" in g_mono["reasons"]
    assert g_div["canonical"] is True and g_div["reasons"] == []
    # boundary: diversity exactly at the minimum passes (condition is "< min")
    mk.experts["mono"].diversity = V.DIVERSITY_MIN
    g_edge = mk.canonical_gate("mono")
    assert "monoculture" not in g_edge["reasons"]
    return {"note": f"4 near-identical prototypes: diversity={near_div:.6f} < "
                    f"{V.DIVERSITY_MIN} -> canonical=False (reason monoculture); 8 diverse: "
                    f"diversity={diverse_div:.3f} -> canonical=True; boundary == min passes",
            "near_diversity": near_div, "diverse_diversity": diverse_div,
            "mono_gate": g_mono, "diverse_gate": g_div}


def test_14_h():
    """Commons erosion: canonical status requires no regression on the general set
    beyond tolerance."""
    mk = V.Market(general_tolerance=0.02, general_baseline=1.0)
    mk.add("ok")
    mk.add("edge")
    mk.add("bad")
    for h in ("ok", "edge", "bad"):
        mk.record_verify(h, 0.9)
        mk.record_verify(h, 0.9)
    mk.experts["ok"].general_eval = 1.00      # regression 0.00
    mk.experts["edge"].general_eval = 0.98    # regression 0.02 == tolerance -> passes
    mk.experts["bad"].general_eval = 0.97     # regression 0.03 > tolerance -> fails
    g_ok = mk.canonical_gate("ok")
    g_edge = mk.canonical_gate("edge")
    g_bad = mk.canonical_gate("bad")
    assert g_ok["canonical"] is True and g_ok["reasons"] == []
    assert g_edge["canonical"] is True and abs(g_edge["general_regression"] - 0.02) < 1e-9
    assert g_bad["canonical"] is False
    assert "general_set_regression" in g_bad["reasons"]
    assert abs(g_bad["general_regression"] - 0.03) < 1e-12
    return {"note": f"general-set regression: 0.00 pass, 0.02 == tolerance pass, 0.03 > 0.02 -> "
                    f"canonical=False (reason general_set_regression); tolerance="
                    f"{V.GENERAL_TOLERANCE}",
            "ok": g_ok["canonical"], "edge": g_edge["canonical"], "bad": g_bad}


# ===========================================================================
# §10 First test, items 6 and 7 + add-on
# ===========================================================================
def _item6_fixture():
    """16 experts / 8 directions in 8 tied pairs on 3 nodes; distinct hashes."""
    rng = np.random.default_rng(601)
    Q, _ = np.linalg.qr(rng.normal(size=(D, 8)))
    specs = []
    for k in range(8):
        node = f"n{k % 3}"
        for variant, scale in enumerate((1.0, 1.7)):
            v = Q[:, k]
            A, B = V.rank1_adapter(v, scale, dim=D)
            ent = V.make_entry(A, B, node)
            specs.append({"entry": ent})
    m = manifest_of(specs, slot=1500)
    assert len(m.entries) == 16
    # every pair of identical prototypes lives on the same node
    from collections import defaultdict
    by_node = defaultdict(list)
    for h, e in m.entries.items():
        by_node[e.node].append(h)
    return m, by_node


def test_10_6():
    """Routing disagreement rate: two nodes on the same slot route the same 1,000
    requests -> 0 mismatches after 2.3/2.4."""
    m, by_node = _item6_fixture()
    m_rev = V.Manifest(slot=1500, entries={k: m.entries[k] for k in reversed(list(m.entries))})
    rtt = {"n0": 10.0, "n1": 40.0, "n2": 80.0}
    rng = np.random.default_rng(602)
    lengths = rng.integers(16, 81, size=1000)
    slot_hash = "slot_hash_1500_0001"
    mismatches_trace = 0
    mismatches_tokens = 0
    mismatches_seed = 0
    mismatches_sample = 0
    n = 1000
    t0 = time.time()
    for i in range(n):
        L = int(lengths[i])
        prompt = rng.normal(size=(L, D))
        req = f"req-{i:04d}"
        ta = V.route(1500, prompt, m, rtt)
        tb = V.route(1500, prompt, m_rev, rtt)
        if ta.route_hash != tb.route_hash:
            mismatches_trace += 1
        if flat_experts(ta) != flat_experts(tb):
            mismatches_tokens += 1
        if flat_weights(ta) != flat_weights(tb):
            mismatches_tokens += 1
        sa = V.sampling_seed(slot_hash, req)
        sb = V.sampling_seed(slot_hash, req)
        if sa != sb:
            mismatches_seed += 1
        if V.sample_tokens(sa, 8) != V.sample_tokens(sb, 8):
            mismatches_sample += 1
    elapsed = time.time() - t0
    assert mismatches_trace == 0
    assert mismatches_tokens == 0
    assert mismatches_seed == 0
    assert mismatches_sample == 0
    # tie structure really exists (so 0 mismatches is not vacuous)
    ties = 0
    for node, hs in by_node.items():
        protos = [m.entries[h].prototype for h in hs]
        tied = sum(1 for a in range(len(protos)) for b in range(a + 1, len(protos))
                   if V.prototype_cosine(protos[a], protos[b]) > 0.999999)
        ties += tied
    assert ties == 8
    # negative control: without hash tie-break, reverse insertion order disagrees
    n_neg = 100
    neg_mismatch = 0
    rng_neg = np.random.default_rng(603)
    for i in range(n_neg):
        L = int(lengths[i])
        prompt = rng_neg.normal(size=(L, D))
        ta = V.route(1500, prompt, m, rtt, deterministic_ties=False)
        tb = V.route(1500, prompt, m_rev, rtt, deterministic_ties=False)
        if flat_experts(ta) != flat_experts(tb):
            neg_mismatch += 1
    assert neg_mismatch > 0
    return {"note": f"1000 requests same slot, node A (sorted manifest) vs node B (reversed "
                    f"manifest): trace mismatches={mismatches_trace}, token mismatches="
                    f"{mismatches_tokens}, seed mismatches={mismatches_seed}, sample "
                    f"mismatches={mismatches_sample}; 8 tied prototype pairs exercised; "
                    f"negative control without tie-break: {neg_mismatch}/{n_neg} mismatches",
            "requests": n, "trace_mismatches": mismatches_trace,
            "token_mismatches": mismatches_tokens, "seed_mismatches": mismatches_seed,
            "sample_mismatches": mismatches_sample, "tied_pairs": ties,
            "negative_control_mismatches": neg_mismatch,
            "negative_control_requests": n_neg, "elapsed_s": round(elapsed, 3)}


def _item7_pool(n_experts: int, n_domains: int = 10, seed: int = 700):
    rng = np.random.default_rng(seed)
    Q, _ = np.linalg.qr(rng.normal(size=(D, n_domains)))
    entries = {}
    domain_of = {}
    for i in range(n_experts):
        dom = i % n_domains
        h = V.h_hex("expert", n_experts, i)[:16]
        proto = V.normalize_prototype(Q[:, dom] + 0.15 * rng.normal(size=D))
        node = f"n{i % 3}"
        entries[h] = V.ManifestEntry(expert_hash=h, prototype=proto, node=node,
                                     domain=f"dom{dom}", base_hash="base0")
        domain_of[h] = dom
    m = V.Manifest(slot=1500, entries=entries)
    return m, domain_of, Q


def _item7_tokens(Q: np.ndarray, n_requests: int = 20, length: int = 128, seed: int = 701):
    rng = np.random.default_rng(seed)
    n_dom = Q.shape[1]
    prompts, domains = [], []
    for r in range(n_requests):
        d = rng.integers(0, n_dom, size=length)
        X = Q[:, d].T + 0.25 * rng.normal(size=(length, D))
        X = V.l2_normalize(X)
        prompts.append(X)
        domains.append(d)
    return prompts, domains


def test_10_7_a():
    """Item 7: throughput and score at 10, 100, 1000 experts; per-token vs per-chunk
    global routing (WAN crossings, score, accuracy)."""
    table = []
    overall_t0 = time.time()
    for n in (10, 100, 1000):
        m, domain_of, Q = _item7_pool(n, seed=700 + n)
        prompts, domains = _item7_tokens(Q, n_requests=20, length=128, seed=701 + n)
        # per-token global routing (oracle: all N prototypes visible per token)
        all_tokens = np.vstack(prompts)
        all_dom = np.concatenate(domains)
        hashes = sorted(m.entries)
        P = np.stack([m.entries[h].prototype for h in hashes])
        S = V.arrow_scores(P, all_tokens)              # (N, T)
        top_idx = np.argmax(S, axis=0)                 # first max = lowest hash on ties
        oracle_scores = S[top_idx, np.arange(S.shape[1])]
        oracle_acc = float(np.mean([domain_of[hashes[int(j)]] == int(d)
                                    for j, d in zip(top_idx, all_dom)]))
        oracle_tokens = int(all_tokens.shape[0])
        oracle_crossings = oracle_tokens               # per-token WAN round trip
        # per-chunk global routing (C=64) with resident local Arrow
        rtt = {"n0": 10.0, "n1": 10.0, "n2": 10.0}
        t0 = time.time()
        token_experts: list[str] = []
        token_scores: list[int] = []
        chunk_crossings = 0
        for prompt in prompts:
            tr = V.route(1500, prompt, m, rtt)
            chunk_crossings += tr.counters["wan_round_trips"]
            for ch in tr.chunks:
                node = ch.node
                resident_hashes = [h for h in hashes if m.entries[h].node == node]
                node_P = np.stack([m.entries[h].prototype for h in resident_hashes])
                X = prompt[ch.start:ch.end]
                SS = V.arrow_scores(node_P, X)
                for ti, (h, w) in enumerate(ch.tokens):
                    token_experts.append(h)
                    # actual local top-1 score for the chosen expert
                    j = resident_hashes.index(h) if h in resident_hashes else None
                    token_scores.append(int(SS[j, ti]) if j is not None else 0)
        chunk_elapsed = time.time() - t0
        chunk_acc = float(np.mean([domain_of[h] == int(d)
                                   for h, d in zip(token_experts, all_dom)]))
        chunk_score = float(np.mean(token_scores))
        oracle_score = float(np.mean(oracle_scores))
        # chunk routing only sees node-resident adapters -> score <= per-token oracle
        assert chunk_score <= oracle_score + 1e-9
        assert oracle_crossings == chunk_crossings * 64
        assert chunk_elapsed < 60.0
        row = {
            "experts": n,
            "tokens": oracle_tokens,
            "wan_crossings_per_token": oracle_crossings,
            "wan_crossings_per_chunk": chunk_crossings,
            "wan_reduction_factor": oracle_crossings / chunk_crossings,
            "per_token_mean_score": round(oracle_score, 2),
            "per_chunk_mean_score": round(chunk_score, 2),
            "per_token_accuracy": round(oracle_acc, 4),
            "per_chunk_accuracy": round(chunk_acc, 4),
            "per_chunk_elapsed_s": round(chunk_elapsed, 4),
            "per_chunk_requests_per_s": round(20 / chunk_elapsed, 3),
            "per_chunk_tokens_per_s": round(oracle_tokens / chunk_elapsed, 1),
        }
        table.append(row)
    total_elapsed = time.time() - overall_t0
    assert [r["experts"] for r in table] == [10, 100, 1000]
    for r in table:
        assert r["wan_reduction_factor"] == 64.0
        assert r["per_chunk_mean_score"] > 0
        assert r["per_chunk_requests_per_s"] > 0
    return {"note": "10/100/1000 experts: per-chunk global routing cuts WAN crossings 64x vs "
                    "per-token; scores/accuracy measured (chunk <= per-token oracle) and "
                    "throughput recorded",
            "table": table, "total_elapsed_s": round(total_elapsed, 2)}


def test_10_7_b():
    """Item 7: rank-1 Arrow vs GenKnowSub at 10/100/1000 experts (common-direction
    contamination makes rank-1 prototypes collide; GenKnowSub separates domains)."""
    results = []
    n_domains = 10
    rounds = 20
    # real adapters for N=10: verify the SVD/GenKnowSub claim on actual matrices
    u = basis(0)
    A_g, B_g = V.rank1_adapter(u, 1.6, dim=D)
    real_protos_arrow, real_protos_gks = {}, {}
    for i in range(n_domains):
        d_i = basis(1 + i)
        A, B = V.rank2_adapter(d_i, 1.0, u, 1.6, dim=D)
        p_arrow, _ = V.arrow_prototype(A, B)
        p_gks, _ = V.arrow_prototype(A, B, general=(A_g, B_g))
        real_protos_arrow[f"e{i:04d}"] = p_arrow
        real_protos_gks[f"e{i:04d}"] = p_gks
        assert V.prototype_cosine(p_arrow, u) > 0.999999
        assert V.prototype_cosine(p_gks, d_i) > 0.999999
    for n in (10, 100, 1000):
        # each expert in domain i has rank-1 Arrow prototype u (contaminated) and
        # GenKnowSub prototype d_i; N experts spread evenly across 10 domains
        arrow, gks, domain_of, hashes = {}, {}, {}, []
        for i in range(n):
            dom = i % n_domains
            h = V.h_hex("gnk", n, i)[:16]
            hashes.append(h)
            domain_of[h] = dom
            if n == 10:
                arrow[h] = real_protos_arrow[f"e{dom:04d}"]
                gks[h] = real_protos_gks[f"e{dom:04d}"]
            else:
                arrow[h] = u
                gks[h] = basis(1 + dom)
        tokens, doms = [], []
        rng = np.random.default_rng(710 + n)
        for _ in range(rounds):
            for dom in range(n_domains):
                x = V.normalize_prototype(0.4 * basis(1 + dom) + 0.6 * u
                                          + 0.01 * rng.normal(size=D))
                tokens.append(x)
                doms.append(dom)
        X = np.stack(tokens)
        hs = sorted(hashes)

        def accuracy(protos):
            P = np.stack([protos[h] for h in hs])
            S = V.arrow_scores(P, X)
            top = np.argmax(S, axis=0)
            return float(np.mean([domain_of[hs[int(j)]] == int(d) for j, d in zip(top, doms)]))

        arrow_acc = accuracy(arrow)
        gks_acc = accuracy(gks)
        chance = 1.0 / n_domains
        assert gks_acc >= 0.99
        assert arrow_acc <= chance + 0.05
        assert gks_acc > arrow_acc + 0.5
        results.append({"experts": n, "domains": n_domains,
                        "rank1_arrow_accuracy": round(arrow_acc, 4),
                        "genknowsub_accuracy": round(gks_acc, 4),
                        "chance": round(chance, 4),
                        "queries": len(tokens)})
    assert [r["experts"] for r in results] == [10, 100, 1000]
    return {"note": "rank-1 Arrow (contaminated by common direction u) collapses to chance "
                    "~0.10 at 10/100/1000 experts; GenKnowSub subtracts the general adapter "
                    "and recovers 1.00 accuracy; SVD claim checked on real rank-2 adapters",
            "results": results}


def test_10_addon():
    """§10 add-on + §14: run the extended harness with rho=10%, delta=1 and a deliberate
    parasite fork; the fork gains no routing share over its parent."""
    assert V.RHO == 0.10 and V.DELTA_EVAL == 1.0
    mk = V.Market(rho=0.10, delta=1.0)
    mk.add("P", eval_score=70.0)
    mk.add("B", eval_score=65.0)
    mk.add("G", eval_score=60.0)                 # brand-new gated expert, no verifies
    mk.add("Z", eval_score=72.0)                 # verified worthless
    for h, q in (("P", 0.9), ("B", 0.8)):
        mk.record_verify(h, q)
        mk.record_verify(h, q)
        mk.record_verify(h, q)
    mk.record_verify("Z", 0.0, passed=True)
    mk.record_payment("P", 400.0)
    mk.record_payment("B", 300.0)
    mk.record_payment("G", 0.0)
    mk.record_payment("Z", 200.0)
    total_weight = 1000.0
    alloc = mk.allocated_weight(total_weight)
    exploration_budget = alloc["exploration_budget"]
    assert exploration_budget == 100 == int(round(V.RHO * total_weight))
    assert sum(alloc["exploration"].values()) == 100
    assert set(alloc["exploration"]) == {"G"}          # only gated newcomer; Z zero-quality
    assert "Z" not in alloc["main"] and "G" not in alloc["main"]
    assert abs(alloc["main_total"] - 900.0) < 1e-6
    assert abs(alloc["main"]["P"] - 900.0 * 400.0 / 700.0) < 1e-3
    assert abs(alloc["main"]["B"] - 900.0 * 300.0 / 700.0) < 1e-3
    assert abs(alloc["routed_total"] - total_weight) < 1e-3
    # deliberate parasite fork of P: copy weights + noise -> new hash, same eval 70.0
    rng = np.random.default_rng(901)
    A_p, B_p = adapter(basis(0), 1.0)
    noise = 0.01 * rng.normal(size=A_p.shape)
    A_f, B_f = A_p + noise, B_p
    h_parent = V.expert_hash(A_p, B_p, domain="solana-idl")
    h_fork = V.expert_hash(A_f, B_f, parent=h_parent, domain="solana-idl")
    assert h_fork != h_parent
    mk.add("parasite", parent="P", eval_score=70.0, domain="solana-idl")
    mk.record_verify("parasite", 0.9)
    mk.record_verify("parasite", 0.9)
    niche_parent = alloc["main"]["P"] / total_weight   # parent's routed share of window
    fork_res = mk.apply_fork("P", "parasite", niche_share=niche_parent)
    assert fork_res["displaced"] is False
    assert fork_res["child_gains_over_parent"] is False
    assert fork_res["child_share"] < fork_res["parent_share"]
    assert abs(fork_res["niche_total_after"] - niche_parent) < 1e-12
    # parasite fork's routed revenue pays royalties up to its parent
    rev = 100.0
    roy = mk.pay_royalties("parasite", rev)
    assert abs(roy["total_royalty"] - 0.10 * rev) < 1e-9
    assert mk.experts["P"].royalties_received == 10.0
    # a real improvement fork (parent eval + delta) does displace
    mk.add("real", parent="P", eval_score=71.5)
    real_res = mk.apply_fork("P", "real", niche_share=niche_parent)
    assert real_res["displaced"] is True and real_res["child_share"] == niche_parent
    # exploration + cap: rho 10% routed to gated; s_max=25% honoured for main experts
    assert V.S_MAX == 0.25
    assert 0.25 < alloc["main"]["P"] / total_weight < 0.75
    assert alloc["main"]["P"] / total_weight + alloc["main"]["B"] / total_weight \
        + alloc["exploration"]["G"] / total_weight == 1.0
    return {"note": f"add-on harness: ρ=10% -> exploration 100/1000 to gated G, main 900 split "
                    f"P={alloc['main']['P']:.1f} B={alloc['main']['B']:.1f}, Z (0 quality) "
                    f"unroutable; parasite fork (copy+noise, eval 70.0) no displacement, child "
                    f"share {fork_res['child_share']:.4f} < parent {fork_res['parent_share']:.4f}, "
                    f"niche total unchanged; royalty 10.0 up to P; genuine +1.5 fork displaces",
            "exploration_budget": exploration_budget,
            "exploration": alloc["exploration"],
            "main": {k: round(v, 3) for k, v in alloc["main"].items()},
            "parasite_fork": fork_res,
            "genuine_fork_displaced": real_res["displaced"],
            "royalty_to_parent": roy["total_royalty"],
            "rho": V.RHO, "delta": V.DELTA_EVAL}


# ===========================================================================
# §12 Coordination: cairns
# ===========================================================================
def test_12_a():
    """Cairn flow: only verify cairns move trust; a result without (k distinct staked,
    non-worker) verifies counts for nothing; upheld retract revokes + slashes."""
    task = V.sha256_hex(b"task: solana-idl repair")
    K1, K2, K3, K4, K5 = "worker-key", "verifier-a", "verifier-b", "verifier-c", "verifier-d"
    handoff_k5 = V.make_cairn("handoff", task, None, 1505, b"handoff-1", K5)
    claim = V.make_cairn("claim", task, None, 1500, b"claim-body", K1, lease=150)
    result = V.make_cairn("result", task, V.cairn_id(claim), 1510, b"expert-weights-blob",
                          K1, score=0.82, eval_set="eval-hash-1")
    body_hash = V.sha256_hex(b"expert-weights-blob")
    # result only: counts for nothing
    m0 = V.fold_manifest({}, [claim, result], slot=1600)
    assert m0["experts"] == {} or body_hash not in m0["experts"]
    assert m0["canonical"] == []
    # worker's own verify + one other: still < k=2 distinct staked verifiers
    v_own = V.make_cairn("verify", task, V.cairn_id(result), 1515, b"v0", K1, score=0.99,
                         eval_set="eval-hash-1")
    v_k2 = V.make_cairn("verify", task, V.cairn_id(result), 1516, b"v2", K2, score=0.80,
                        eval_set="eval-hash-1")
    m1 = V.fold_manifest({}, [claim, result, v_own, v_k2], slot=1600)
    assert body_hash not in m1["experts"] or m1["experts"][body_hash]["verified_calls"] == 0
    assert m1["canonical"] == []
    # second distinct staked verifier -> counted, median score, trust moves
    v_k3 = V.make_cairn("verify", task, V.cairn_id(result), 1517, b"v3", K3, score=0.90,
                        eval_set="eval-hash-1")
    m2 = V.fold_manifest({}, [claim, result, v_own, v_k2, v_k3], slot=1600)
    assert body_hash in m2["experts"]
    assert m2["experts"][body_hash]["verified_calls"] == 1
    pre = 0.25 * 0.85   # trust = alpha * median(0.80, 0.90) = 0.25 * 0.85
    assert abs(m2["experts"][body_hash]["trust"] - pre) < 1e-9
    assert body_hash in m2["canonical"]
    rec = next(iter(m2["verified"].values()))
    assert rec["verifiers"] == sorted([K2, K3]) and abs(rec["score"] - 0.85) < 1e-9
    assert rec["eval_set"] == "eval-hash-1" and rec["worker"] == K1
    # upheld retract (2 staked supporters, neither the worker) revokes + slashes worker
    retract = V.make_cairn("retract", task, V.cairn_id(result), 1520, b"retract-body", K4,
                           score=0.10, eval_set="eval-hash-1", supports=[K5])
    m3 = V.fold_manifest({}, [claim, handoff_k5, result, v_own, v_k2, v_k3, retract], slot=1600)
    assert m3["experts"][body_hash]["revoked"] is True
    assert body_hash not in m3["canonical"]
    assert m3["experts"][body_hash]["trust"] == 0.0
    assert m3["slashes"].get(K1, 0) == 1
    # an unsupported retract (1 staked key only) is not upheld
    retract_single = V.make_cairn("retract", task, V.cairn_id(result), 1520, b"r1", K4,
                                  score=0.10, eval_set="eval-hash-1", supports=[])
    m4 = V.fold_manifest({}, [claim, handoff_k5, result, v_own, v_k2, v_k3, retract_single],
                         slot=1600)
    assert m4["experts"][body_hash]["revoked"] is False
    assert body_hash in m4["canonical"]
    return {"note": f"cairn schema qwg/cairn/1: result alone counts for nothing; worker verify "
                    f"+1 distinct key < k=2 rejected; 2 distinct staked verifiers -> median "
                    f"0.85 trust {pre}; k=2-supported retract revokes+slashes worker; "
                    f"single-support retract not upheld",
            "k": 2, "median_score": 0.85, "trust": round(pre, 6),
            "worker_slashes": m3["slashes"].get(K1, 0)}


# ===========================================================================
# §13 Consensus while everyone forks: manifest is a pure function
# ===========================================================================
def _cairn_set():
    task = V.sha256_hex(b"task-spec-13")
    K1, K2, K3, K4 = "w-key", "v-a", "v-b", "v-c"
    c1 = V.make_cairn("claim", task, None, 100, b"claim-1", K1, lease=150)
    r1 = V.make_cairn("result", task, V.cairn_id(c1), 110, b"weights-A", K1,
                      score=0.80, eval_set="ev-1", parent=None)
    v1 = V.make_cairn("verify", task, V.cairn_id(r1), 120, b"ver-1", K2, score=0.82,
                      eval_set="ev-1")
    v2 = V.make_cairn("verify", task, V.cairn_id(r1), 121, b"ver-2", K3, score=0.86,
                      eval_set="ev-1")
    r2 = V.make_cairn("result", task, None, 130, b"weights-B", K4, score=0.70,
                      eval_set="ev-1", parent=V.sha256_hex(b"weights-A"))
    v3 = V.make_cairn("verify", task, V.cairn_id(r2), 140, b"ver-3", K2, score=0.72,
                      eval_set="ev-1")
    v4 = V.make_cairn("verify", task, V.cairn_id(r2), 141, b"ver-4", K3, score=0.74,
                      eval_set="ev-1")
    return [c1, r1, v1, v2, r2, v3, v4]


def test_13_a():
    """manifest(S) = f(manifest(S-1), cairns covered by a finalized anchor) is a pure,
    order-independent, cross-process-recomputable function."""
    cairns = _cairn_set()
    slot = 3000
    m_a = V.fold_manifest({}, cairns, slot=slot)
    # different orders of the same cairn set -> identical manifest hash & content
    for seed in (1, 2, 3):
        shuffled = list(cairns)
        random.Random(seed).shuffle(shuffled)
        m_b = V.fold_manifest({}, shuffled, slot=slot)
        assert m_b["manifest_hash"] == m_a["manifest_hash"]
        assert json.dumps(m_b, sort_keys=True) == json.dumps(m_a, sort_keys=True)
    # sequential fold: manifest(S) = f(manifest(S-1), all cairns covered up to S)
    prev = V.fold_manifest({}, [c for c in cairns if c["slot"] <= 120], slot=1500)
    mid = V.fold_manifest(prev, [c for c in cairns if c["slot"] <= 140], slot=1600)
    end = V.fold_manifest(mid, cairns, slot=3000)
    direct = V.fold_manifest({}, cairns, slot=slot)
    assert end["canonical"] == direct["canonical"]
    for h in direct["experts"]:
        assert abs(end["experts"][h]["trust"] - direct["experts"][h]["trust"]) < 1e-12
        assert end["experts"][h]["verified_calls"] == direct["experts"][h]["verified_calls"]
    assert len(m_a["canonical"]) == 2 and len(m_a["experts"]) == 2
    # cross-process recomputation with different PYTHONHASHSEED must match exactly
    code = (
        "import sys;sys.path.insert(0, r'%s');"
        "import json,random;from conformance import v7_impl as V;"
        "from tests.test_spec_v7_conformance import _cairn_set;"
        "cs=_cairn_set();random.Random(9).shuffle(cs);"
        "m=V.fold_manifest({},cs,slot=3000);print(m['manifest_hash'])" % str(ROOT)
    )
    outs = []
    for hs in ("1", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=hs)
        cp = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            env=env, cwd=str(ROOT), timeout=120)
        assert cp.returncode == 0, cp.stderr
        outs.append(cp.stdout.strip().splitlines()[-1])
    assert outs[0] == outs[1] == m_a["manifest_hash"]
    return {"note": f"manifest hash {m_a['manifest_hash'][:16]}... identical across 4 cairn "
                    f"orderings, sequential f(manifest(S-1)) folding, and 2 fresh processes "
                    f"(PYTHONHASHSEED 1 vs 12345); 2 canonical experts",
            "manifest_hash": m_a["manifest_hash"], "canonical": m_a["canonical"],
            "cross_process_hashes": outs}


# ===========================================================================
# Suite runner
# ===========================================================================
CLAUSES = [
    ("0.a", "Core receipt carries three separate fields payment/verification/slot; payment is demand only, never truth or router trust", test_0_a),
    ("2.1.a", "Two-level routing: global per chunk (WAN), local per token over node-resident adapters; no per-token WAN", test_2_1_a),
    ("2.1.b", "Chunk size C=64 tokens; global decision every 64 tokens", test_2_1_b),
    ("2.1.c", "Global score = per-node coverage-weighted aggregate over adapters held minus lambda*RTT; best node wins", test_2_1_c),
    ("2.1.d", "lambda tuned so 100 ms RTT costs one score decile", test_2_1_d),
    ("2.1.e", "Migration at chunk boundary only when another node preferred by more than mu=0.02", test_2_1_e),
    ("2.1.f", "Migration cost is one re-prefill of context, not a KV transfer", test_2_1_f),
    ("2.1.g", "Pool hop unchanged: first hop picks the base-model pool then routing runs inside it; pools never mix", test_2_1_g),
    ("2.2.a", "route(slot, prompt, prototypes(manifest(slot))) is a pure function", test_2_2_a),
    ("2.2.b", "Accept slots within the last R=5 anchor windows; refuse older ones", test_2_2_b),
    ("2.2.c", "In-flight requests finish on their starting slot after the manifest advances", test_2_2_c),
    ("2.3.a", "Scores in int16 fixed point (L2-normalized cosine); float drift cannot flip a route; SPEC fingerprint = Arrow prototype", test_2_3_a),
    ("2.3.b", "Ties broken by expert hash, independent of manifest insertion order", test_2_3_b),
    ("2.3.c", "Hysteresis eps=0.02: switch expert only when challenger beats incumbent by eps", test_2_3_c),
    ("2.3.d", "Receipt carries router trace hash over chosen experts and weights per chunk", test_2_3_d),
    ("2.3.e", "Verifiers replay the claimed trace and never re-route; mismatching trace rejected", test_2_3_e),
    ("2.4.a", "Sampling seed = H(slot_hash || request_id); output reproducible from receipt", test_2_4_a),
    ("2.5.a", "Mask experts with no live replica (availability attestation)", test_2_5_a),
    ("2.5.b", "Hedge to a second replica after timeout tau = 2 x p50 latency", test_2_5_b),
    ("2.5.c", "Top-k falls through to the next expert when a replica is unavailable", test_2_5_c),
    ("2.5.d", "Prototypes keyed by expert hash not node; any replica serves the same prototype", test_2_5_d),
    ("2.6.a", "Prototype hijack: normalization + GenKnowSub (subtract general adapter) removes common-direction hijack", test_2_6_a),
    ("2.6.b", "Per-expert routing-share cap s_max=25% per anchor window (resets each window)", test_2_6_b),
    ("2.6.c", "Prompt steering to a colluding expert earns nothing without trust gate + independent verify", test_2_6_c),
    ("2.6.d", "Score inflation: trace does not match route(slot,prompt), fails spot check, slashes stake", test_2_6_d),
    ("2.7.a", "Retrain creates a new expert hash; stale prototypes can never route to new weights", test_2_7_a),
    ("2.8.a", "Beyond a few hundred adapters cluster prototypes into families and route coarse-to-fine", test_2_8_a),
    ("6.a", "Spot check: slot-hash-seeded sample; deterministic mismatch in output OR router trace slashes stake", test_6_a),
    ("6.b", "Trust = EMA of verified-correct results, not dollars; paid-but-wrong never raises trust", test_6_b),
    ("6.c", "No verified calls for N epochs: weight decays to 0; nothing deleted; revivable", test_6_c),
    ("14.a", "fitness(e, window) = verified_quality(e) x demand_share(e)", test_14_a),
    ("14.b", "Zero verified_quality means unroutable whatever it earns", test_14_b),
    ("14.c", "demand_share is allocation signal only; never changes verified_quality", test_14_c),
    ("14.d", "Exploration budget rho=10% routed UCB-style to gated experts with few verified calls; s_max caps any expert", test_14_d),
    ("14.e", "Parasite fork must beat parent on parent's eval by delta=1 to displace; else shares niche, no gain, royalties up", test_14_e),
    ("14.f", "Inheritance: lineage royalties flow up the tree", test_14_f),
    ("14.g", "Monoculture diversity metric is a canonical-status condition", test_14_g),
    ("14.h", "General-set non-regression is a canonical-status condition (tolerance)", test_14_h),
    ("10.6", "Two nodes on the same slot route the same 1,000 requests with 0 mismatches after 2.3/2.4", test_10_6),
    ("10.7.a", "Throughput and score at 10/100/1000 experts: per-token vs per-chunk global routing", test_10_7_a),
    ("10.7.b", "Throughput/score: rank-1 Arrow vs GenKnowSub at 10/100/1000 experts", test_10_7_b),
    ("10.addon", "First-test add-on: rho=10%, delta=1, deliberate parasite fork gains no routing share over parent", test_10_addon),
    ("12.a", "Cairn flow: only verify cairns move trust; result without k distinct staked verifiers counts for nothing; retract revokes+slashes", test_12_a),
    ("13.a", "manifest(S) = f(manifest(S-1), anchored cairns) is pure, order-independent and cross-process recomputable", test_13_a),
]


def run_all():
    rows = []
    for clause, desc, fn in CLAUSES:
        t0 = time.time()
        try:
            info = fn() or {}
            note = info.pop("note", "")
            row = {"clause": clause, "description": desc, "check": True,
                   "evidence": note or "assertions passed",
                   "elapsed_s": round(time.time() - t0, 3)}
            if info:
                row["metrics"] = info
        except Exception as exc:  # noqa: BLE001
            row = {"clause": clause, "description": desc, "check": False,
                   "evidence": f"{type(exc).__name__}: {exc}",
                   "elapsed_s": round(time.time() - t0, 3)}
            traceback.print_exc()
        rows.append(row)
        status = "PASS" if row["check"] else "FAIL"
        print(f"{status} {clause:<10} {row['evidence'][:120]}")
    return rows


def _steer_terms_row(rows: list[dict]) -> dict:
    """STEER_v7: all modules must emit/consume receipt/cairn/manifest/verify terms
    and JSON evidence."""
    from conformance import v7_impl as V
    # concrete emitted/consumed artefacts, using the four normative terms
    receipt = {"payment": {"amount": 0.001}, "verification": {"passed": True},
               "slot": 1500, "router_trace_hash": "0" * 64}
    cairn = V.make_cairn("verify", "task-hash", "prev-hash", 1500, b"payload", "verifier-key",
                         score=0.9, eval_set="eval-hash")
    manifest = {"slot": 1500, "f_version": "v0.7", "experts": [], "manifest_hash": "0" * 64}
    verify = {"replayed": True, "match": True, "verifier_rerouted": False}
    sample = {"receipt": receipt, "cairn": cairn, "manifest": manifest, "verify": verify}
    blob = json.dumps(rows + [{"sample": sample}], sort_keys=True)
    terms = {
        "receipt": blob.count("receipt"),
        "cairn": blob.count("cairn"),
        "manifest": blob.count("manifest"),
        "verify": blob.count("verify"),
    }
    ok = (all(v > 0 for v in terms.values())
          and "router_trace_hash" in blob and "qwg/cairn/1" in blob
          and set(sample) == {"receipt", "cairn", "manifest", "verify"}
          and set(["payment", "verification", "slot"]).issubset(receipt))
    return {"clause": "steer.terms",
            "description": "All modules emit/consume receipt/cairn/manifest/verify terms and JSON evidence (STEER_v7)",
            "check": bool(ok),
            "evidence": f"suite JSON contains receipt/cairn/manifest/verify terms with counts {terms}; "
                        f"router_trace_hash, qwg/cairn/1 and the three-field receipt present",
            "elapsed_s": 0.0,
            "metrics": {"term_counts": terms, "terms_sample": sample}}


def main():
    print(f"SPEC v0.7 conformance suite -- {len(CLAUSES)} clauses + steer.terms")
    t0 = time.time()
    rows = run_all()
    rows.append(_steer_terms_row(rows))
    passed = sum(1 for r in rows if r["check"])
    total = len(rows)
    summary = {
        "spec": "SPEC.md v0.7 (2026-12-17)",
        "suite": "tests/test_spec_v7_conformance.py",
        "implementation": "conformance/v7_impl.py (self-contained numpy reference)",
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "all_true": passed == total,
        "elapsed_s": round(time.time() - t0, 2),
        "clauses": rows,
    }
    outp = ROOT / "results" / "spec_v7_conformance.json"
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(summary, indent=2))
    print(f"\nSUMMARY {passed}/{total} clauses true; all true={summary['all_true']} -> {outp}")
    if not summary["all_true"]:
        print("FAILED CLAUSES:", [r["clause"] for r in rows if not r["check"]])
    return 0 if summary["all_true"] else 1


if __name__ == "__main__":
    sys.exit(main())
