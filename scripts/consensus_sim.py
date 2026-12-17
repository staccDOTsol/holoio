#!/usr/bin/env python3
"""Full lifecycle simulation for SPEC v3 section 13 (consensus).

Writes results/consensus_sim.json with every assertion recorded true.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from swarm.consensus import (  # noqa: E402
    Anchor,
    AnchorError,
    ConsensusError,
    ConsensusNode,
    ConsensusParams,
    MockAnchorRelay,
    MockGraph,
    MockSolanaFinalizedStore,
    ServingTrust,
    canonical_hash,
    canonical_json,
    challenge_seed,
    expected_logit_hash,
    keypair,
    make_attestation_challenge,
    make_cairn,
    merkle_root,
    payload_hash,
    verify_receipt,
)

WIN = 4500  # 30 minutes at 400ms slots
W = 150
K = 2
M = 2
ANCHOR_W1 = 8999
ANCHOR_W2 = 13499
ANCHOR_W3 = 17999
F2_ACTIVATION = 16200
FINAL_SLOT = 18000


def ah(label: str) -> str:
    return payload_hash("adapter:" + label)


def bh(label: str) -> str:
    return payload_hash("base:" + label)


def main() -> int:
    seeds = [
        "worker",
        "va",
        "vb",
        "vc",
        "vd",
        "bad1",
        "bad2",
        "ret",
        "s1",
        "s2",
        "s3",
        "n1",
        "n2",
        "n3",
        "node_good",
        "node_bad",
        "old_node",
        "new_node",
    ]
    priv = {}
    pub = {}
    for s in seeds:
        p, u = keypair(s)
        priv[s] = p
        pub[s] = u

    domains = {
        "solana-idl": {
            "bar": 0.80,
            "eval_set_hash": "eval-idl-v1",
            "general_baseline": 0.85,
            "anti_collapse_tolerance": 0.02,
        }
    }
    stakes = {pub[s]: 100 for s in seeds}
    params_f1 = ConsensusParams(
        k=K,
        W=W,
        m=M,
        domains=domains,
        genesis_stakes=stakes,
        anchor_window_slots=WIN,
        anchor_window_minutes=30,
        slot_ms=400,
        reference_kernel="cpu-ref-v1",
        retract_supporters=K,
        slash_fraction=1.0,
        f_version="f1",
    )
    params_f2 = params_f1.with_fork("f2", F2_ACTIVATION)

    store = MockSolanaFinalizedStore()
    graph = MockGraph()
    relay = MockAnchorRelay(store, WIN)
    timeline = []
    ctr = {"n": 0}

    def body(label: str) -> str:
        ctr["n"] += 1
        return payload_hash(f"payload:{label}:{ctr['n']}")

    def score(value: float, tol: float = 0.01, esh: str = "eval-idl-v1"):
        return {
            "value": round(float(value), 6),
            "tolerance": float(tol),
            "eval_set_hash": esh,
        }

    def log(event: str, **kw):
        timeline.append({"event": event, **kw})

    def post_result(
        worker,
        slot,
        adapter_hash,
        *,
        parent=None,
        pool="pool-a",
        base="base-a",
        private=False,
        general=0.86,
        value=0.85,
        tol=0.01,
        fp=(0.12, 0.34, 0.56, 0.78),
        task,
        prev=None,
    ):
        art = {
            "adapter_hash": adapter_hash,
            "parent": parent,
            "base_hash": bh(base),
            "pool": pool,
            "domain": "solana-idl",
            "private": private,
            "general_score": float(general),
            "router_fingerprint": list(fp),
        }
        c = make_cairn(
            priv[worker],
            kind="result",
            task=task,
            prev=prev or task,
            slot=slot,
            body=body("result:" + adapter_hash),
            score=score(value, tol),
            artifact=art,
        )
        graph.post(c)
        return c, art

    def post_verify(verifier, result, slot, value, task, tol=0.01):
        c = make_cairn(
            priv[verifier],
            kind="verify",
            task=task,
            prev=result.hash,
            slot=slot,
            body=body("verify:" + verifier),
            score=score(value, tol),
        )
        graph.post(c)
        return c

    def post_attest(node, result, slot, adapter_hash, result_slot, task):
        ch = make_attestation_challenge(
            adapter_hash, result_slot, params_f1.reference_kernel, tested_slot=slot
        )
        c = make_cairn(
            priv[node],
            kind="attest",
            task=task,
            prev=result.hash,
            slot=slot,
            body=body("attest:" + node),
            challenge=ch,
        )
        graph.post(c)
        return c

    def post_retract(who, result, slot, value, task, prev=None):
        c = make_cairn(
            priv[who],
            kind="retract",
            task=task,
            prev=prev or result.hash,
            target=result.hash,
            slot=slot,
            body=body("retract:" + who),
            score=score(value),
            reason="re-eval mismatch",
        )
        graph.post(c)
        return c

    # ------------------------------------------------------------------
    # Window 0: base adapter claim/result/verifies/attestations posted,
    #           but the relay MISSES the 30-min anchor. Everything rolls over.
    # ------------------------------------------------------------------
    task_base = payload_hash("task:base-adapter")
    A = ah("base-adapter-v1")
    claim = make_cairn(
        priv["worker"],
        kind="claim",
        task=task_base,
        prev=task_base,
        slot=4380,
        body=body("claim"),
        lease=200,
    )
    graph.post(claim)
    res_a, _ = post_result(
        "worker", 4400, A, value=0.85, general=0.86, task=task_base,
        prev=claim.hash,
    )
    post_verify("va", res_a, 4410, 0.85, task_base)
    post_verify("vb", res_a, 4420, 0.85, task_base)
    post_attest("n1", res_a, 4430, A, 4400, task_base)
    post_attest("n2", res_a, 4440, A, 4400, task_base)
    log(
        "window0_posted_missed_anchor",
        slot=4499,
        adapter=A,
        result_cairn=res_a.hash,
        task=task_base,
    )

    # ------------------------------------------------------------------
    # Window 1 (anchor at 8999): covers rolled-over base events, plus
    #   - retrain child B of A (higher score -> routing shifts, parent stays)
    #   - scoreless/private? no; result W near the anchor -> pending at 8999,
    #     promoted at its W deadline 9050.
    # ------------------------------------------------------------------
    task_child = payload_hash("task:retrain-child")
    B = ah("base-adapter-retrain-v2")
    res_b, _ = post_result(
        "worker", 8800, B, parent=A, value=0.90, general=0.86, task=task_child
    )
    post_verify("va", res_b, 8810, 0.90, task_child)
    post_verify("vb", res_b, 8820, 0.90, task_child)
    post_attest("n1", res_b, 8830, B, 8800, task_child)
    post_attest("n2", res_b, 8840, B, 8800, task_child)

    task_w = payload_hash("task:windowed")
    WG = ah("windowed-adapter")
    res_w, _ = post_result(
        "worker", 8900, WG, value=0.84, general=0.86, task=task_w
    )
    post_verify("va", res_w, 8905, 0.84, task_w)
    post_verify("vb", res_w, 8910, 0.84, task_w)
    post_attest("n1", res_w, 8915, WG, 8900, task_w)
    post_attest("n2", res_w, 8920, WG, 8900, task_w)

    store.set_head(ANCHOR_W1)
    anchor1 = relay.write_anchor(ANCHOR_W1, graph)
    store.finalize(ANCHOR_W1)
    log(
        "window1_anchor",
        slot=ANCHOR_W1,
        window=anchor1.window,
        leaves=len(anchor1.leaves),
        merkle_root=anchor1.merkle_root,
        note="window0 anchor was missed; rolled-over cairns included",
    )

    # ------------------------------------------------------------------
    # Window 2 (anchor at 13499):
    #   - bad expert with colluding verifiers inside W -> retract + k other
    #     staked verifiers -> slash bad verifiers + drop expert
    #   - new base model on a new pool branch
    #   - private fork (excluded)
    #   - late retract against final base A (ignored after W)
    # ------------------------------------------------------------------
    task_bad = payload_hash("task:bad-expert")
    BAD = ah("bad-expert")
    BAD_SLOT = 13100
    res_bad, _ = post_result(
        "worker", BAD_SLOT, BAD, value=0.95, general=0.86, task=task_bad
    )
    post_verify("bad1", res_bad, BAD_SLOT + 10, 0.95, task_bad)
    post_verify("bad2", res_bad, BAD_SLOT + 20, 0.95, task_bad)
    post_attest("n1", res_bad, BAD_SLOT + 30, BAD, BAD_SLOT, task_bad)
    post_attest("n2", res_bad, BAD_SLOT + 40, BAD, BAD_SLOT, task_bad)
    r0 = post_retract("ret", res_bad, BAD_SLOT + 50, 0.40, task_bad)
    post_retract("s1", res_bad, BAD_SLOT + 60, 0.40, task_bad, prev=r0.hash)
    post_retract("s2", res_bad, BAD_SLOT + 70, 0.40, task_bad, prev=r0.hash)

    task_base_b = payload_hash("task:new-base-model")
    X = ah("base-model-b-adapter")
    res_x, _ = post_result(
        "worker",
        13120,
        X,
        pool="pool-b",
        base="base-b",
        value=0.87,
        general=0.86,
        task=task_base_b,
    )
    post_verify("va", res_x, 13130, 0.87, task_base_b)
    post_verify("vb", res_x, 13140, 0.87, task_base_b)
    post_attest("n1", res_x, 13150, X, 13120, task_base_b)
    post_attest("n2", res_x, 13160, X, 13120, task_base_b)

    task_priv = payload_hash("task:private-fork")
    PRIV = ah("private-fork")
    res_priv, _ = post_result(
        "worker", 13190, PRIV, private=True, value=0.99, general=0.86, task=task_priv
    )
    post_verify("va", res_priv, 13192, 0.99, task_priv)
    post_verify("vb", res_priv, 13194, 0.99, task_priv)
    post_attest("n1", res_priv, 13196, PRIV, 13190, task_priv)
    post_attest("n2", res_priv, 13198, PRIV, 13190, task_priv)

    # Late retract against base A (result slot 4400, W ended 4550): final.
    task_late = payload_hash("task:late-retract")
    late_res = make_cairn(
        priv["worker"],
        kind="retract",
        task=task_late,
        prev=res_a.hash,
        target=res_a.hash,
        slot=13200,
        body=body("late-retract"),
        score=score(0.40),
        reason="after W",
    )
    graph.post(late_res)
    for who, sl in (("s1", 13210), ("s2", 13220)):
        graph.post(
            make_cairn(
                priv[who],
                kind="retract",
                task=task_late,
                prev=res_a.hash,
                target=res_a.hash,
                slot=sl,
                body=body("late-retract-" + who),
                score=score(0.40),
                reason="after W",
            )
        )

    store.set_head(ANCHOR_W2)
    anchor2 = relay.write_anchor(ANCHOR_W2, graph)
    store.finalize(ANCHOR_W2)
    log(
        "window2_anchor",
        slot=ANCHOR_W2,
        window=anchor2.window,
        leaves=len(anchor2.leaves),
        merkle_root=anchor2.merkle_root,
    )

    # ------------------------------------------------------------------
    # Window 3 (anchor at 17999):
    #   - rule fork f2 activated at 16200 (old node still computes f1)
    #   - borderline anti-collapse expert: passes f1, rejected by f2
    # ------------------------------------------------------------------
    task_border = payload_hash("task:borderline")
    BORDER = ah("borderline-general")
    res_border, _ = post_result(
        "worker", 17000, BORDER, value=0.86, general=0.83, task=task_border
    )
    post_verify("va", res_border, 17010, 0.86, task_border)
    post_verify("vb", res_border, 17020, 0.86, task_border)
    post_attest("n1", res_border, 17030, BORDER, 17000, task_border)
    post_attest("n2", res_border, 17040, BORDER, 17000, task_border)

    store.set_head(ANCHOR_W3)
    anchor3 = relay.write_anchor(ANCHOR_W3, graph)
    store.finalize(ANCHOR_W3)
    store.set_head(FINAL_SLOT)
    store.finalize(FINAL_SLOT)
    log(
        "window3_anchor",
        slot=ANCHOR_W3,
        window=anchor3.window,
        leaves=len(anchor3.leaves),
        merkle_root=anchor3.merkle_root,
    )

    # ------------------------------------------------------------------
    # Build nodes / manifests
    # ------------------------------------------------------------------
    old_node = ConsensusNode(
        params_f1,
        graph.cairns.values(),
        relay.anchors,
        finalized_slot=FINAL_SLOT,
        name="old-f1",
    )
    new_node = ConsensusNode(
        params_f2,
        graph.cairns.values(),
        relay.anchors,
        finalized_slot=FINAL_SLOT,
        name="new-f2",
    )

    m_old_final = old_node.manifest_at(FINAL_SLOT)
    m_new_final = new_node.manifest_at(FINAL_SLOT)
    m_old_8999 = old_node.manifest_at(ANCHOR_W1)
    m_old_9050 = old_node.manifest_at(9050)
    m_old_13500 = old_node.manifest_at(ANCHOR_W2 + 1)
    m_new_pre = new_node.manifest_at(F2_ACTIVATION - 1)
    m_old_pre = old_node.manifest_at(F2_ACTIVATION - 1)
    m_old_act = old_node.manifest_at(F2_ACTIVATION)
    m_new_act = new_node.manifest_at(F2_ACTIVATION)

    assertions = {}

    def record(name: str, cond: bool, detail=None):
        assertions[name] = bool(cond)
        if detail is not None:
            log("assertion", name=name, ok=bool(cond), detail=detail)

    # 1. Two independent nodes recompute identical manifest + hash.
    node_a = ConsensusNode(
        params_f1,
        [copy.deepcopy(c) for c in graph.cairns.values()],
        [copy.deepcopy(a) for a in relay.anchors],
        finalized_slot=FINAL_SLOT,
        name="independent-a",
    )
    node_b = ConsensusNode(
        params_f1,
        [copy.deepcopy(c) for c in reversed(list(graph.cairns.values()))],
        [copy.deepcopy(a) for a in reversed(list(relay.anchors))],
        finalized_slot=FINAL_SLOT,
        name="independent-b",
    )
    ma = node_a.manifest_at(FINAL_SLOT)
    mb = node_b.manifest_at(FINAL_SLOT)
    record(
        "two_independent_nodes_recompute_identical_manifest",
        canonical_json(ma) == canonical_json(mb)
        and ma["manifest_hash"] == mb["manifest_hash"],
        {"manifest_hash": ma["manifest_hash"]},
    )
    body_wo_hash = {k: v for k, v in m_old_final.items() if k != "manifest_hash"}
    record(
        "manifest_hash_is_canonical_sha256",
        canonical_hash(body_wo_hash) == m_old_final["manifest_hash"],
        {"manifest_hash": m_old_final["manifest_hash"]},
    )
    record(
        "manifest_carries_slot_and_f_version",
        m_old_final["slot"] == FINAL_SLOT
        and m_old_final["f_version"] == "f1"
        and m_new_final["f_version"] == "f2",
        {"old": [m_old_final["slot"], m_old_final["f_version"]],
         "new": [m_new_final["slot"], m_new_final["f_version"]]},
    )

    # 2. Anchors: once per window; missed window rolled over; cutoff; merkle.
    duplicate_rejected = False
    try:
        relay.write_anchor(ANCHOR_W3 - 1, graph)
    except AnchorError:
        duplicate_rejected = True
    record("anchor_once_per_30min_window", duplicate_rejected)
    record(
        "missed_window_rolls_to_next_anchor",
        anchor1.window == 1
        and res_a.hash in anchor1.leaves
        and len(relay.anchors) == 3,
        {"anchor1_window": anchor1.window, "rolled_result": res_a.hash},
    )
    record(
        "anchor_merkle_root_covers_leaves",
        all(a.merkle_root == merkle_root(a.leaves) for a in relay.anchors),
    )
    early = ConsensusNode(
        params_f1, graph.cairns.values(), relay.anchors, finalized_slot=8998
    )
    m_early = early.manifest_at(9000)
    record(
        "finalized_slot_cutoff_excludes_unfinalized_anchor",
        A in m_old_final["experts"] and A not in m_early["experts"],
        {"finalized_8998_experts": sorted(m_early["experts"])},
    )
    tampered_root = Anchor(
        window=anchor1.window,
        slot=anchor1.slot,
        merkle_root="00" * 32,
        leaves=anchor1.leaves,
        memo=anchor1.memo,
    )
    tampered_node = ConsensusNode(
        params_f1,
        graph.cairns.values(),
        [tampered_root],
        finalized_slot=FINAL_SLOT,
    )
    record(
        "tampered_anchor_merkle_root_rejected",
        tampered_node.manifest_at(FINAL_SLOT)["experts"] == {},
    )

    # 3. Canonicality check on base A and child B.
    meta_a = m_old_final["experts"].get(A, {})
    meta_b = m_old_final["experts"].get(B, {})
    meta_x = m_old_final["experts"].get(X, {})
    record(
        "canonical_result_requires_k2_distinct_staked_nonworker_verifiers",
        bool(meta_a)
        and len(meta_a["verifiers"]) >= K
        and len(set(meta_a["verifiers"])) == 2
        and pub["worker"] not in meta_a["verifiers"]
        and all(m_old_final["stakes"].get(k, 0) > 0 for k in meta_a["verifiers"]),
        {"verifiers": meta_a.get("verifiers")},
    )
    record(
        "median_score_over_domain_bar",
        meta_a.get("median_score", 0) >= 0.80
        and meta_b.get("median_score", 0) >= 0.80,
        {"A": meta_a.get("median_score"), "B": meta_b.get("median_score")},
    )
    record(
        "nondeterministic_eval_tolerance_band_and_median",
        meta_a.get("median_score") == 0.85
        and meta_a.get("eval_set_hash") == "eval-idl-v1"
        and meta_a.get("trust") == 0.85,
        {"median_score": meta_a.get("median_score"),
         "eval_set_hash": meta_a.get("eval_set_hash")},
    )
    record(
        "challenge_window_W_150_slots",
        res_w.hash in m_old_8999["pending"]
        and WG not in m_old_8999["experts"]
        and WG in m_old_9050["experts"]
        and WG in m_old_final["experts"],
        {"pending_at_8999": res_w.hash in m_old_8999["pending"],
         "canonical_at_9050": WG in m_old_9050["experts"],
         "deadline": 8900 + W},
    )
    att_keys = sorted([pub["n1"], pub["n2"]])
    seed_a = challenge_seed(A, 4400)
    exp_logit_a = expected_logit_hash(A, seed_a, params_f1.reference_kernel)
    record(
        "availability_m2_attestations_plus_section7_logit_challenge",
        meta_a.get("availability_attestations") == att_keys
        and meta_a.get("logit_hash") == exp_logit_a,
        {"attestations": meta_a.get("availability_attestations"),
         "logit_hash": meta_a.get("logit_hash")},
    )
    record(
        "anti_collapse_tolerance_f1_vs_general_set",
        meta_a.get("general_score") == 0.86,
        {"general_score": meta_a.get("general_score")},
    )
    record(
        "anti_collapse_rule_fork_f2_rejects_borderline",
        BORDER in m_old_final["experts"]
        and BORDER not in m_new_final["experts"]
        and any(
            v.get("reason") == "anti_collapse_fail"
            and v.get("artifact_hash") == BORDER
            for v in m_new_final["rejected"].values()
        ),
        {"old_includes": BORDER in m_old_final["experts"],
         "new_includes": BORDER in m_new_final["experts"]},
    )

    # 4. Forks: retrain lineage + routing; new base pool; private excluded.
    record(
        "retrain_new_hash_parent_lineage_kept_and_routing_shifted",
        meta_b.get("parent") == A
        and meta_b.get("lineage") == [A]
        and A in m_old_final["pools"]["pool-a"]["experts"]
        and B in m_old_final["pools"]["pool-a"]["experts"]
        and m_old_final["pools"]["pool-a"]["routing"]["solana-idl"] == B,
        {"B_parent": meta_b.get("parent"), "B_lineage": meta_b.get("lineage"),
         "routing": m_old_final["pools"]["pool-a"]["routing"]},
    )
    record(
        "new_base_model_new_pool_branch_pools_never_mix",
        set(m_old_final["pools"].keys()) == {"pool-a", "pool-b"}
        and m_old_final["pools"]["pool-a"]["base_hash"] == bh("base-a")
        and m_old_final["pools"]["pool-b"]["base_hash"] == bh("base-b")
        and m_old_final["pools"]["pool-a"]["experts"].count(X) == 0
        and m_old_final["pools"]["pool-b"]["experts"] == [X]
        and m_old_final["pools"]["pool-b"]["routing"]["solana-idl"] == X,
        {"pools": {k: {"base": v["base_hash"], "experts": v["experts"]}
                   for k, v in m_old_final["pools"].items()}},
    )
    record(
        "private_fork_excluded_from_manifest",
        PRIV not in m_old_final["experts"]
        and PRIV not in canonical_json(m_old_final["pools"])
        and PRIV not in canonical_json(m_old_final["pending"])
        and PRIV not in canonical_json(m_old_final["rejected"]),
    )

    # 5. Dispute: retract within W + k other staked verifiers -> slash + drop.
    rec_bad = next(
        (
            v
            for v in m_old_13500["rejected"].values()
            if v.get("artifact_hash") == BAD
        ),
        {},
    )
    record(
        "retract_within_W_and_k_other_staked_verifiers_slashes_and_drops",
        BAD not in m_old_13500["experts"]
        and rec_bad.get("reason") == "retract_upheld"
        and m_old_13500["stakes"][pub["bad1"]] == 0
        and m_old_13500["stakes"][pub["bad2"]] == 0
        and m_old_13500["slashed"].get(pub["bad1"]) == 100
        and m_old_13500["slashed"].get(pub["bad2"]) == 100
        and all(m_old_13500["stakes"][pub[k]] == 100 for k in ("ret", "s1", "s2")),
        {"rejected": rec_bad,
         "bad1_stake": m_old_13500["stakes"][pub["bad1"]],
         "bad2_stake": m_old_13500["stakes"][pub["bad2"]]},
    )
    record(
        "retract_after_W_is_final_and_ignored",
        A in m_old_13500["experts"]
        and A in m_old_final["experts"]
        and m_old_final["stakes"][pub["va"]] == 100
        and m_old_final["stakes"][pub["vb"]] == 100
        and not any(
            v.get("artifact_hash") == A for v in m_old_final["rejected"].values()
        ),
    )

    # 6. Rule fork f2 activates at named slot.
    record(
        "rule_fork_before_activation_nodes_agree_on_f1",
        m_old_pre["f_version"] == "f1"
        and m_new_pre["f_version"] == "f1"
        and m_old_pre["manifest_hash"] == m_new_pre["manifest_hash"],
        {"hash_before": m_old_pre["manifest_hash"]},
    )
    record(
        "rule_fork_f2_activates_at_named_slot_nodes_split",
        m_old_act["f_version"] == "f1"
        and m_new_act["f_version"] == "f2"
        and m_old_act["manifest_hash"] != m_new_act["manifest_hash"]
        and old_node.manifest_at(FINAL_SLOT)["f_version"] == "f1"
        and new_node.manifest_at(FINAL_SLOT)["f_version"] == "f2",
        {"activation_slot": F2_ACTIVATION,
         "old_hash": m_old_act["manifest_hash"],
         "new_hash": m_new_act["manifest_hash"]},
    )

    # 7. Serving honesty: every receipt names manifest slot + f version.
    receipt_pinned = old_node.serve(
        A,
        request_id="req-pinned-old-slot",
        node_key=pub["old_node"],
        pinned_slot=ANCHOR_W1,
        payment={"mode": "x402", "amount": 1},
        verification={"mode": "schema-checker", "passed": True},
    )
    receipt_old_final = old_node.serve(
        BORDER,
        request_id="req-f1-final",
        node_key=pub["old_node"],
        pinned_slot=FINAL_SLOT,
    )
    receipt_new_final = new_node.serve(
        A,
        request_id="req-f2-final",
        node_key=pub["new_node"],
        pinned_slot=FINAL_SLOT,
    )
    new_rejects_borderline = False
    try:
        new_node.serve(
            BORDER,
            request_id="req-f2-borderline",
            node_key=pub["new_node"],
            pinned_slot=FINAL_SLOT,
        )
    except ConsensusError:
        new_rejects_borderline = True
    record(
        "every_receipt_names_manifest_slot_and_f_version",
        receipt_pinned["manifest_slot"] == ANCHOR_W1
        and receipt_pinned["f_version"] == "f1"
        and receipt_old_final["manifest_slot"] == FINAL_SLOT
        and receipt_old_final["f_version"] == "f1"
        and receipt_new_final["manifest_slot"] == FINAL_SLOT
        and receipt_new_final["f_version"] == "f2"
        and verify_receipt(receipt_pinned, old_node.manifest_at(ANCHOR_W1))
        and verify_receipt(receipt_old_final, old_node.manifest_at(FINAL_SLOT))
        and verify_receipt(receipt_new_final, new_node.manifest_at(FINAL_SLOT))
        and new_rejects_borderline,
        {"pinned": {k: receipt_pinned[k] for k in
                    ("manifest_slot", "f_version", "expert_hash", "manifest_hash")},
         "old_final": {k: receipt_old_final[k] for k in
                       ("manifest_slot", "f_version", "expert_hash")},
         "new_final": {k: receipt_new_final[k] for k in
                       ("manifest_slot", "f_version", "expert_hash")}},
    )
    record(
        "pinned_older_slot_served_by_node_still_on_old_manifest",
        old_node.manifest_at(ANCHOR_W1)["f_version"] == "f1"
        and A in old_node.manifest_at(ANCHOR_W1)["experts"]
        and receipt_pinned["manifest_hash"]
        != old_node.manifest_at(FINAL_SLOT)["manifest_hash"],
        {"pinned_hash": receipt_pinned["manifest_hash"],
         "final_hash": old_node.manifest_at(FINAL_SLOT)["manifest_hash"]},
    )

    # 8. Section-7 challenge stub: mismatched weights fail + lose trust.
    trust = ServingTrust(reference_kernel=params_f1.reference_kernel)
    good_res = trust.check_challenge(pub["node_good"], A, A, slot=ANCHOR_W1)
    bad_res = trust.check_challenge(
        pub["node_bad"], A, ah("mismatched-weights"), slot=ANCHOR_W1
    )
    record(
        "mismatched_weights_fail_section7_challenge_and_lose_trust",
        good_res["ok"] is True
        and bad_res["ok"] is False
        and trust.trust_of(pub["node_good"]) == 1.0
        and trust.trust_of(pub["node_bad"]) == 0.0
        and good_res["got_logit_hash"] == good_res["expected_logit_hash"]
        and bad_res["got_logit_hash"] != bad_res["expected_logit_hash"],
        {"good_trust": trust.trust_of(pub["node_good"]),
         "bad_trust": trust.trust_of(pub["node_bad"])},
    )

    all_assertions = all(assertions.values()) and bool(assertions)

    summary = {
        "spec": "SPEC v3 section 13 — consensus while everyone forks",
        "first_test_params": {
            "k": K,
            "W_slots": W,
            "m": M,
            "anchor_window_minutes": 30,
            "anchor_window_slots": WIN,
            "slot_ms": 400,
        },
        "params": params_f1.as_dict(),
        "rule_fork": {"new_version": "f2", "activates_at_slot": F2_ACTIVATION},
        "people_keys": {name: pub[name] for name in sorted(pub)},
        "final_slot": FINAL_SLOT,
        "manifests": {
            "f1_final": {
                "slot": m_old_final["slot"],
                "f_version": m_old_final["f_version"],
                "manifest_hash": m_old_final["manifest_hash"],
                "experts": sorted(m_old_final["experts"].keys()),
                "pools": {
                    k: {
                        "base_hash": v["base_hash"],
                        "experts": v["experts"],
                        "routing": v["routing"],
                    }
                    for k, v in m_old_final["pools"].items()
                },
                "stakes": m_old_final["stakes"],
                "slashed": m_old_final["slashed"],
            },
            "f2_final": {
                "slot": m_new_final["slot"],
                "f_version": m_new_final["f_version"],
                "manifest_hash": m_new_final["manifest_hash"],
                "experts": sorted(m_new_final["experts"].keys()),
                "pools": {
                    k: {
                        "base_hash": v["base_hash"],
                        "experts": v["experts"],
                        "routing": v["routing"],
                    }
                    for k, v in m_new_final["pools"].items()
                },
                "stakes": m_new_final["stakes"],
                "slashed": m_new_final["slashed"],
            },
            "f1_at_8999": {
                "slot": m_old_8999["slot"],
                "manifest_hash": m_old_8999["manifest_hash"],
                "experts": sorted(m_old_8999["experts"].keys()),
                "pending": sorted(m_old_8999["pending"].keys()),
            },
            "f1_at_13500": {
                "slot": m_old_13500["slot"],
                "manifest_hash": m_old_13500["manifest_hash"],
                "experts": sorted(m_old_13500["experts"].keys()),
                "rejected": m_old_13500["rejected"],
            },
            "before_rule_fork_16199": {
                "old_f_version": m_old_pre["f_version"],
                "new_f_version": m_new_pre["f_version"],
                "same_hash": m_old_pre["manifest_hash"] == m_new_pre["manifest_hash"],
                "manifest_hash": m_old_pre["manifest_hash"],
            },
            "at_rule_fork_16200": {
                "old_f_version": m_old_act["f_version"],
                "new_f_version": m_new_act["f_version"],
                "old_hash": m_old_act["manifest_hash"],
                "new_hash": m_new_act["manifest_hash"],
            },
        },
        "anchors": [a.to_dict() for a in relay.anchors],
        "serving": {
            "pinned_old_slot_receipt": receipt_pinned,
            "f1_final_receipt": receipt_old_final,
            "f2_final_receipt": receipt_new_final,
            "section7_challenges": trust.history,
            "node_trust": trust.trust,
        },
        "assertions": assertions,
        "assertions_total": len(assertions),
        "assertions_passed": sum(1 for v in assertions.values() if v),
        "all_assertions": all_assertions,
        "timeline": timeline,
    }
    out = ROOT / "results" / "consensus_sim.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(f"wrote {out}")
    print(
        f"assertions: {summary['assertions_passed']}/{summary['assertions_total']} "
        f"all_assertions={all_assertions}"
    )
    if not all_assertions:
        for k, v in assertions.items():
            if not v:
                print("FAILED:", k)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
