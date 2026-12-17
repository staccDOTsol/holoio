#!/usr/bin/env python3
"""Offline scale-checkpoint-challenge simulation for SPEC v0.10-v0.12.

Covers:
  * §16 fix 4: manifest checkpoints every M windows, O(M*K) bootstrap replay
  * §16 fix 5: VRF-sampled weight challenges at rate q = 1/H
  * §2.9.5: paid open challenger with beta slash split
  * §2.9.12: recomputable conflict graph + stake-weighted sampling
  * §10 item 6: two clients + two nodes, 1000 requests, zero mismatches

Writes results/scale_sim.json with ``all_checks`` and every assertion.
This is an OFFLINE deterministic simulation and never counts as a live gate.
"""

from __future__ import annotations

import copy
import json
import math
import platform
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.scale_ckpt_challenge import (  # noqa: E402
    ALLOWED_CONFLICT_SOURCES,
    CHECKPOINT_SCHEMA,
    DEFAULT_H,
    GENESIS_PREV,
    ChallengeError,
    CheckpointStore,
    ConflictGraphCache,
    ConflictGraphError,
    GlobalClientA,
    GlobalClientB,
    LocalNodeA,
    LocalNodeB,
    ManifestCheckpointError,
    MockCheckpointAnchorChain,
    MockStakeFundingChain,
    OpenChallengeSystem,
    WeightChallengeSampler,
    beacon_seed,
    bootstrap_from_checkpoint,
    build_conflict_graph,
    build_checkpoint,
    cbor_encode,
    compute_reference_trace,
    detection_probability,
    eligible_verifiers,
    expected_challenges_per_window,
    generate_checkpoints,
    graph_distances,
    make_anchored_receipt,
    make_cairn,
    make_scale_workload,
    make_synthetic_manifest,
    merkle_proof,
    merkle_root,
    open_trace_leaf,
    replica_ids,
    replay_from_genesis,
    required_windows_for_detection,
    run_two_client_two_node_check,
    sample_verifier,
    sha256_hex,
    split_slash,
    verify_checkpoint_record,
    verify_merkle_proof,
)


def checkpoint_section() -> tuple[bool, dict]:
    M = 20
    K = 10
    num_windows = 400
    workload = make_scale_workload(num_windows, K, seed=42)
    gen = generate_checkpoints(workload, M, anchor_lag_slots=1)
    chain = gen["chain"]
    store = gen["store"]
    checkpoints = gen["checkpoints"]

    expected_windows = [w for w in range(num_windows) if (w + 1) % M == 0]
    prev_ok = True
    prev = GENESIS_PREV
    anchor_checks_ok = True
    for entry in checkpoints:
        record = entry["checkpoint"]
        verify_checkpoint_record(record)
        prev_ok = prev_ok and (record["prev_checkpoint_hash"] == prev)
        anchor_checks_ok = anchor_checks_ok and chain.verify_anchor(entry["anchor"])
        prev = record["checkpoint_hash"]
    checkpoint_interval_ok = (
        [cp["window"] for cp in checkpoints] == expected_windows
        and prev_ok
        and anchor_checks_ok
    )

    target = 398  # 19 windows after the latest checkpoint at window 379
    finalized_slot = workload[target]["slot"]
    boot = bootstrap_from_checkpoint(
        workload,
        chain,
        store,
        target_window=target,
        finalized_slot=finalized_slot,
        M=M,
        K_bound=K,
        verify_equivalence=True,
    )

    # Finality check: one slot before the cp379 anchor, the latest finalized
    # checkpoint is the one at window 359 (anchored at slot 3600).
    unfinalized = bootstrap_from_checkpoint(
        workload,
        chain,
        store,
        target_window=target,
        finalized_slot=3799,
        M=M,
        K_bound=K,
        verify_equivalence=False,
    )
    unfinalized_not_used = (
        unfinalized["checkpoint_used"]
        and unfinalized["checkpoint_window"] == 359
        and boot["checkpoint_window"] == 379
    )

    # Tamper rejection checks.
    tamper_record_rejected = False
    cp = checkpoints[0]["checkpoint"]
    bad = copy.deepcopy(cp)
    bad["manifest_hash"] = sha256_hex("tampered")
    try:
        verify_checkpoint_record(bad)
    except ManifestCheckpointError:
        tamper_record_rejected = True
    tamper_store_rejected = False
    test_store = CheckpointStore()
    state0 = replay_from_genesis(workload, cp["window"])["state"]
    test_store.publish(cp, state0)
    test_store._states[cp["state_hash"]]["counters"]["claim"] = 999999
    try:
        test_store.load(cp)
    except ManifestCheckpointError:
        tamper_store_rejected = True

    checks = {
        "16.4.checkpoint_interval_M": checkpoint_interval_ok,
        "16.4.checkpoint_chain_linked": prev_ok,
        "16.4.anchors_valid_and_finalized": anchor_checks_ok,
        "16.4.replay_bounded_by_M_times_K": boot["within_bound"]
        and boot["replayed_cairns"] <= M * K,
        "16.4.state_equals_full_replay": boot["equivalent_state"]
        and boot["equivalent_state_hash"]
        and boot["equivalent_manifest_hash"],
        "16.4.latest_finalized_only": unfinalized_not_used,
        "16.4.tampered_checkpoint_rejected": tamper_record_rejected
        and tamper_store_rejected,
    }
    evidence = {
        "M": M,
        "K": K,
        "num_windows": num_windows,
        "total_cairns": gen["total_cairns"],
        "checkpoints_anchored": len(checkpoints),
        "checkpoint_windows": [cp_["window"] for cp_ in checkpoints],
        "checkpoint_hashes": [
            cp_["checkpoint"]["checkpoint_hash"] for cp_ in checkpoints[:3]
        ],
        "last_checkpoint_hashes": [
            cp_["checkpoint"]["checkpoint_hash"] for cp_ in checkpoints[-3:]
        ],
        "target_window": target,
        "finalized_slot": finalized_slot,
        "checkpoint_used": boot["checkpoint_used"],
        "checkpoint_window": boot["checkpoint_window"],
        "checkpoint_anchor_slot": boot["checkpoint_anchor_slot"],
        "replayed_windows": boot["replayed_windows"],
        "replayed_cairns": boot["replayed_cairns"],
        "replay_bound_MK": boot["replay_bound_MK"],
        "within_bound": boot["within_bound"],
        "genesis_windows": boot["genesis_windows"],
        "genesis_cairns": boot["genesis_cairns"],
        "reduction_factor": boot["reduction_factor"],
        "equivalent_state_hash": boot["equivalent_state_hash"],
        "equivalent_manifest_hash": boot["equivalent_manifest_hash"],
        "equivalent_state": boot["equivalent_state"],
        "state_hash": boot["state_hash"],
        "manifest_hash": boot["manifest_hash"],
        "unfinalized_fallback_checkpoint_window": unfinalized["checkpoint_window"],
        "unfinalized_fallback_replayed_cairns": unfinalized["replayed_cairns"],
        "tamper_record_rejected": tamper_record_rejected,
        "tamper_store_rejected": tamper_store_rejected,
        "final_state_canonical_experts": len(
            gen["final_state"]["canonical"]
        ),
    }
    return all(checks.values()), {"checks": checks, **evidence}


def vrf_section() -> tuple[bool, dict]:
    E, m, H = 1000, 2, 100
    ids = replica_ids(E, m)
    sampler = WeightChallengeSampler(H=H)
    slot_hash = sha256_hex("scale-sim-finalized-slot-314159265")
    windows_sampled = 100
    counts = []
    for w in range(windows_sampled):
        res = sampler.sample(beacon_seed(slot_hash, w), ids)
        counts.append(res["count"])
    total = sum(counts)
    trials = windows_sampled * len(ids)
    baseline_total = windows_sampled * E * m
    expected_per_window = expected_challenges_per_window(E, m, H)
    expected_total = windows_sampled * expected_per_window
    mean_per_window = total / windows_sampled
    empirical_rate = total / trials
    max_per_window = max(counts)
    min_per_window = min(counts)
    reduction_vs_all = baseline_total / max(total, 1)

    # Per-replica ~once per H windows and probability ever challenged in H.
    per_replica_reps = 1000
    hit_counts = []
    ever = 0
    for r in range(per_replica_reps):
        rid = f"rate-replica-{r:04d}"
        hits = sum(
            1
            for w in range(H)
            if sampler.is_challenged(beacon_seed("slot-replica-rate", w), rid)
        )
        hit_counts.append(hits)
        ever += 1 if hits else 0
    mean_hits_in_H = sum(hit_counts) / per_replica_reps
    ever_fraction = ever / per_replica_reps

    # Detection of a fake replica over n windows.
    curve_n = [50, 100, 200, 400, 1000]
    curve = []
    empirical_reps = 2000
    max_curve_error = 0.0
    for n in curve_n:
        seeds = [beacon_seed("slot-catch-curve", w) for w in range(n)]
        caught = 0
        for r in range(empirical_reps):
            rid = f"fake-replica-{r:04d}"
            if any(sampler.is_challenged(seed, rid) for seed in seeds):
                caught += 1
        observed = caught / empirical_reps
        formula = detection_probability(0.01, n)
        error = abs(observed - formula)
        max_curve_error = max(max_curve_error, error)
        curve.append(
            {
                "n_windows": n,
                "formula": round(formula, 6),
                "observed": round(observed, 6),
                "abs_error": round(error, 6),
                "empirical_replicas": empirical_reps,
            }
        )

    # Mean windows until first challenge ~ H = 1/q.
    caught = 0
    total_windows = 0
    max_windows = 2000
    seeds_long = [beacon_seed("slot-catch-mean", w) for w in range(max_windows)]
    for r in range(1000):
        rid = f"fake-until-{r:04d}"
        for w, seed in enumerate(seeds_long):
            if sampler.is_challenged(seed, rid):
                caught += 1
                total_windows += w + 1
                break
    mean_detect_windows = total_windows / max(caught, 1)

    checks = {
        "16.5.q_equals_1_over_H": sampler.q == Fraction(1, H)
        and abs(sampler.q_float - 0.01) < 1e-12,
        "16.5.expected_load_E_m_over_H": abs(expected_per_window - 20.0) < 1e-9,
        "16.5.observed_mean_near_20": abs(mean_per_window - 20.0) < 2.0,
        "16.5.total_far_below_all_replica_baseline": total < 0.02 * baseline_total
        and reduction_vs_all > 50.0,
        "16.5.per_replica_once_per_H": abs(mean_hits_in_H - 1.0) < 0.1,
        "16.5.per_replica_ever_matches_curve": abs(
            ever_fraction - detection_probability(1.0 / H, H)
        ) < 0.05,
        "16.5.detection_formula": abs(
            detection_probability(0.01, 100) - (1 - 0.99**100)
        )
        < 1e-12
        and required_windows_for_detection(0.01, 0.99) == 459,
        "16.5.empirical_detection_matches_curve": max_curve_error < 0.025,
        "16.5.mean_detect_windows_near_H": abs(mean_detect_windows - H) < 15.0,
    }
    evidence = {
        "E": E,
        "m": m,
        "H": H,
        "q": sampler.q_float,
        "q_rational": f"{sampler.q.numerator}/{sampler.q.denominator}",
        "DEFAULT_H": DEFAULT_H,
        "replicas_per_window": E * m,
        "all_replicas_challenged_baseline_per_window": E * m,
        "windows_sampled": windows_sampled,
        "total_replica_window_trials": trials,
        "expected_challenges_per_window": expected_per_window,
        "observed_mean_per_window": round(mean_per_window, 6),
        "observed_total_challenges": total,
        "expected_total_challenges": expected_total,
        "min_per_window": min_per_window,
        "max_per_window": max_per_window,
        "empirical_rate": round(empirical_rate, 6),
        "baseline_all_challenges_total": baseline_total,
        "reduction_vs_all_challenge_baseline": round(reduction_vs_all, 3),
        "per_replica_mean_challenges_in_H": round(mean_hits_in_H, 6),
        "per_replica_ever_challenged_fraction_in_H": round(ever_fraction, 6),
        "per_replica_formula_in_H": round(
            detection_probability(1.0 / H, H), 6
        ),
        "detection_curve": curve,
        "max_curve_abs_error": round(max_curve_error, 6),
        "mean_windows_until_challenge": round(mean_detect_windows, 3),
        "replicas_caught_within_2000_windows": caught,
        "note": "Total O(E*m/H) per window: 20/window at E=1000,m=2,H=100 vs 2000/window if all replicas were challenged.",
    }
    return all(checks.values()), {"checks": checks, **evidence}


def challenger_section() -> tuple[bool, dict]:
    manifest = make_synthetic_manifest(314159265)
    request = {
        "request_id": "req-paid-0001",
        "prompt": "offline paid challenger replay mismatch leaf",
        "seed": 42,
    }
    trace = compute_reference_trace(manifest, request, "node-a")
    honest_receipt = make_anchored_receipt(
        trace,
        request,
        node="node-a",
        owner="owner-node-a",
        anchor_slot=1000,
        slash_amount=1000,
    )
    fake_leaves = [bytearray(leaf) for leaf in trace["leaves"]]
    bad_body = copy.deepcopy(trace["leaf_bodies"][2])
    bad_body["experts"][0] = "f" * 64
    bad_body["weights"][0] = (int(bad_body["weights"][0]) + 1) % 32768
    fake_leaves[2] = bytearray(cbor_encode(bad_body))
    fake_root = merkle_root(fake_leaves)
    fake_receipt = copy.deepcopy(honest_receipt)
    fake_receipt["trace_root"] = fake_root
    proof_2 = merkle_proof(fake_leaves, 2)
    proof_0 = merkle_proof(fake_leaves, 0)
    opened_2 = bytes(fake_leaves[2])
    opened_0 = bytes(fake_leaves[0])

    def make_system(*, beta=0.5, receipt=None, W=150, bond_required=0, stake=1000):
        system = OpenChallengeSystem(
            {manifest["slot"]: manifest},
            W=W,
            beta=beta,
            bond_required=bond_required,
        )
        system.register_node("node-a", stake, owner="owner-node-a")
        system.register_receipt(receipt or fake_receipt)
        return system

    # Honest receipt: replay matches root and all leaves; challenge rejected.
    replay = compute_reference_trace(manifest, request, "node-a")
    honest_replay_matches = (
        replay["root"] == honest_receipt["trace_root"]
        and replay["leaves"] == trace["leaves"]
    )
    honest_system = make_system(receipt=honest_receipt)
    honest_opened = open_trace_leaf(trace, 1)
    honest_res = honest_system.post_challenge(
        "honest-challenger",
        "req-paid-0001",
        1,
        bytes.fromhex(honest_opened["leaf_hex"]),
        honest_opened["proof"],
        current_slot=1000,
        bond=25,
    )
    honest_rejected = (
        honest_res["upheld"] is False
        and honest_res["reason"] == "no_mismatch"
        and honest_res["slash"] == 0
        and honest_system.stakes["node-a"] == 1000
        and honest_res["bond_burned"] == 25
    )

    # Wrong leaf rejected, then actual mismatching leaf upheld with 50/50 split.
    system = make_system()
    wrong_leaf = system.post_challenge(
        "challenger-1",
        "req-paid-0001",
        0,
        opened_0,
        proof_0,
        current_slot=1050,
        bond=10,
    )
    wrong_leaf_rejected = (
        wrong_leaf["upheld"] is False
        and wrong_leaf["reason"] == "no_mismatch"
        and system.stakes["node-a"] == 1000
        and "req-paid-0001" not in system.resolved
    )
    upheld = system.post_challenge(
        "challenger-1",
        "req-paid-0001",
        2,
        opened_2,
        proof_2,
        current_slot=1050,
        bond=10,
    )
    second = system.post_challenge(
        "challenger-2",
        "req-paid-0001",
        2,
        opened_2,
        proof_2,
        current_slot=1050,
        bond=5,
    )
    split_default_ok = (
        upheld["upheld"] is True
        and upheld["slash"] == 1000
        and upheld["challenger_bounty"] == 500
        and upheld["burn"] == 500
        and upheld["beta"] == 0.5
        and upheld["challenger_bounty"] + upheld["burn"] == upheld["slash"]
        and upheld["node_stake_before"] == 1000
        and upheld["node_stake_after"] == 0
        and system.stakes["node-a"] == 0
        and system.balances["bounties_paid"] == 500
        and system.challenger_balances["challenger-1"] == 500
    )
    first_upheld_only = (
        second["upheld"] is False
        and second["reason"] == "already_resolved"
        and system.challenger_balances["challenger-2"] == 0
        and len(system.payouts) == 1
        and len(system.resolved) == 1
        and second["bond_burned"] == 5
    )
    bond_behavior_ok = (
        wrong_leaf["bond_burned"] == 10
        and upheld["bond_returned"] == 10
        and upheld["bond_burned"] == 0
    )
    replay_mismatch_leaf_required = (
        wrong_leaf_rejected and upheld["upheld"] is True
        and upheld["opened_leaf_hex"] != upheld["replay_expected_leaf_hex"]
    )

    # Custom beta + partial slash.
    sys_quarter = make_system(beta=0.25)
    quarter_res = sys_quarter.post_challenge(
        "c25",
        "req-paid-0001",
        2,
        opened_2,
        proof_2,
        current_slot=1000,
        slash_amount=400,
    )
    custom_beta_ok = (
        quarter_res["upheld"] is True
        and quarter_res["slash"] == 400
        and quarter_res["challenger_bounty"] == 100
        and quarter_res["burn"] == 300
        and quarter_res["beta"] == 0.25
        and sys_quarter.stakes["node-a"] == 600
    )

    # Invalid challenge matrix.
    rejections: dict[str, str] = {}
    sys_inv = make_system(bond_required=10)
    cases = [
        (
            "unknown_receipt",
            dict(challenger="c", receipt_id="missing", leaf_index=2, opened_leaf=opened_2, leaf_proof=proof_2, current_slot=1000, bond=10),
        ),
        (
            "receipt_not_yet_anchored",
            dict(challenger="c", receipt_id="req-paid-0001", leaf_index=2, opened_leaf=opened_2, leaf_proof=proof_2, current_slot=999, bond=10),
        ),
        (
            "outside_challenge_window",
            dict(challenger="c", receipt_id="req-paid-0001", leaf_index=2, opened_leaf=opened_2, leaf_proof=proof_2, current_slot=1151, bond=10),
        ),
        (
            "self_challenge",
            dict(challenger="node-a", receipt_id="req-paid-0001", leaf_index=2, opened_leaf=opened_2, leaf_proof=proof_2, current_slot=1000, bond=10),
        ),
        (
            "owner_self_challenge",
            dict(challenger="owner-node-a", receipt_id="req-paid-0001", leaf_index=2, opened_leaf=opened_2, leaf_proof=proof_2, current_slot=1000, bond=10),
        ),
        (
            "missing_opened_leaf",
            dict(challenger="c", receipt_id="req-paid-0001", leaf_index=2, opened_leaf=None, leaf_proof=proof_2, current_slot=1000, bond=10),
        ),
        (
            "leaf_index_out_of_range",
            dict(challenger="c", receipt_id="req-paid-0001", leaf_index=999, opened_leaf=opened_2, leaf_proof=proof_2, current_slot=1000, bond=10),
        ),
    ]
    cases.extend(
        [
            (
                "invalid_leaf_proof",
                dict(challenger="c", receipt_id="req-paid-0001", leaf_index=2, opened_leaf=opened_2, leaf_proof=["00" * 32] * len(proof_2), current_slot=1000, bond=10),
            ),
            (
                "invalid_bond",
                dict(challenger="c", receipt_id="req-paid-0001", leaf_index=2, opened_leaf=opened_2, leaf_proof=proof_2, current_slot=1000, bond=-1),
            ),
            (
                "insufficient_bond",
                dict(challenger="c", receipt_id="req-paid-0001", leaf_index=2, opened_leaf=opened_2, leaf_proof=proof_2, current_slot=1000, bond=5),
            ),
        ]
    )
    all_rejected_ok = True
    for label, kwargs in cases:
        res = sys_inv.post_challenge(**kwargs)
        reason = res["reason"]
        rejections[label] = reason
        expected_reason = "self_challenge" if label == "owner_self_challenge" else label
        if res["upheld"] or reason != expected_reason:
            all_rejected_ok = False
    if sys_inv.stakes["node-a"] != 1000 or sys_inv.balances["bounties_paid"] != 0:
        all_rejected_ok = False
    # Slash exceeding stake is rejected.
    big = copy.deepcopy(fake_receipt)
    big["slash_amount"] = 2000
    sys_big = make_system(receipt=big, stake=1000)
    big_res = sys_big.post_challenge(
        "c", "req-paid-0001", 2, opened_2, proof_2, current_slot=1000
    )
    rejections["slash_exceeds_stake"] = big_res["reason"]
    slash_guard_ok = (
        big_res["upheld"] is False
        and big_res["reason"] == "slash_exceeds_stake"
        and sys_big.stakes["node-a"] == 1000
    )

    split_examples = {
        "default_0.5": split_slash(1000, 0.5),
        "quarter_0.25": split_slash(1000, 0.25),
        "zero": split_slash(1000, 0),
        "one": split_slash(1000, 1),
        "odd_1001_default": split_slash(1001, Fraction(1, 2)),
    }
    checks = {
        "2.9.5.replay_matches_honest_receipt": honest_replay_matches,
        "2.9.5.honest_receipt_no_mismatch_rejected": honest_rejected,
        "2.9.5.default_beta_50_50_payout_split": split_default_ok
        and split_examples["default_0.5"]["challenger_bounty"] == 500
        and split_examples["default_0.5"]["burn"] == 500,
        "2.9.5.slash_conserved": all(
            ex["challenger_bounty"] + ex["burn"] == ex["slash"]
            for ex in split_examples.values()
        ),
        "2.9.5.first_upheld_challenger_only": first_upheld_only,
        "2.9.5.replay_mismatch_leaf_required": replay_mismatch_leaf_required,
        "2.9.5.custom_beta_split": custom_beta_ok,
        "2.9.5.bond_returned_upheld_burned_frivolous": bond_behavior_ok,
        "2.9.5.invalid_challenges_rejected": all_rejected_ok and slash_guard_ok,
    }
    evidence = {
        "W": 150,
        "receipt_id": "req-paid-0001",
        "request_id": request["request_id"],
        "manifest_slot": manifest["slot"],
        "anchor_slot": 1000,
        "leaf_count": len(trace["leaves"]),
        "honest_receipt_root": honest_receipt["trace_root"],
        "fake_receipt_root": fake_root,
        "tampered_leaf_index": 2,
        "tampered_leaf_hex": opened_2.hex(),
        "replay_expected_leaf_hex": upheld.get("replay_expected_leaf_hex"),
        "honest_challenge": {
            "upheld": honest_res["upheld"],
            "reason": honest_res["reason"],
            "bond_burned": honest_res["bond_burned"],
            "node_stake_after": honest_system.stakes["node-a"],
        },
        "wrong_leaf_challenge": {
            "upheld": wrong_leaf["upheld"],
            "reason": wrong_leaf["reason"],
            "bond_burned": wrong_leaf["bond_burned"],
        },
        "upheld_default": {
            "upheld": upheld["upheld"],
            "slash": upheld["slash"],
            "beta": upheld["beta"],
            "challenger_bounty": upheld["challenger_bounty"],
            "burn": upheld["burn"],
            "bond_posted": upheld["bond_posted"],
            "bond_returned": upheld["bond_returned"],
            "node_stake_before": upheld["node_stake_before"],
            "node_stake_after": upheld["node_stake_after"],
        },
        "second_challenger": {
            "upheld": second["upheld"],
            "reason": second["reason"],
            "bond_burned": second["bond_burned"],
        },
        "custom_beta_quarter": {
            "slash": quarter_res["slash"],
            "challenger_bounty": quarter_res["challenger_bounty"],
            "burn": quarter_res["burn"],
            "beta": quarter_res["beta"],
            "node_stake_after": quarter_res["node_stake_after"],
        },
        "split_examples": split_examples,
        "rejected_reasons": rejections,
        "balances_after_default_upheld_and_second": {
            "burned": system.balances["burned"],
            "bounties_paid": system.balances["bounties_paid"],
            "bonds_burned": system.balances["bonds_burned"],
            "challenger_balances": dict(system.challenger_balances),
            "payouts": system.payouts,
        },
    }
    return all(checks.values()), {"checks": checks, **evidence}


def conflict_graph_section() -> tuple[bool, dict]:
    regs = {
        "node": {"declared_owner": "org-1", "stake_account": "acct-node"},
        "same_owner": {"declared_owner": "org-1", "stake_account": "acct-so"},
        "co1": {"declared_owner": "org-co1", "stake_account": "acct-co1"},
        "co2": {"declared_owner": "org-co2", "stake_account": "acct-co2"},
        "dist2": {"declared_owner": "org-d2", "stake_account": "acct-d2"},
        "fund1": {"declared_owner": "org-f1", "stake_account": "acct-f1"},
        "fund2": {"declared_owner": "org-f2", "stake_account": "acct-f2"},
        "fund3": {"declared_owner": "org-f3", "stake_account": "acct-f3"},
        "expert_owner": {
            "declared_owner": "org-owner",
            "stake_account": "acct-owner",
        },
        "owner_peer": {
            "declared_owner": "org-owner",
            "stake_account": "acct-peer",
        },
        "owner_signer": {
            "declared_owner": "org-os",
            "stake_account": "acct-os",
        },
        "owner_funder": {
            "declared_owner": "org-of",
            "stake_account": "acct-of",
        },
        "dist2_owner": {
            "declared_owner": "org-d2o",
            "stake_account": "acct-d2o",
        },
        "far_a": {"declared_owner": "org-fa", "stake_account": "acct-fa"},
        "far_b": {"declared_owner": "org-fb", "stake_account": "acct-fb"},
    }
    cairns = [
        make_cairn("verify", 1, 10, "co1", {"r": "x"}, signers=["co1", "co2"]),
        make_cairn(
            "verify", 1, 11, "same_owner", {"r": "y"},
            signers=["same_owner", "dist2"],
        ),
        make_cairn(
            "verify", 1, 12, "expert_owner", {"r": "z"},
            signers=["expert_owner", "owner_signer"],
        ),
        make_cairn(
            "verify", 1, 13, "owner_peer", {"r": "w"},
            signers=["owner_peer", "dist2_owner"],
        ),
    ]
    transfers = [
        {"stake_account": "acct-node", "source": "funder-X", "slot": 1},
        {"stake_account": "acct-f1", "source": "funder-X", "slot": 1},
        {"stake_account": "acct-so", "source": "funder-SO", "slot": 1},
        {"stake_account": "acct-co1", "source": "funder-C1", "slot": 1},
        {"stake_account": "acct-co2", "source": "funder-C2", "slot": 1},
        {"stake_account": "acct-d2", "source": "funder-D2", "slot": 1},
        {"stake_account": "acct-f2", "source": "funder-Z", "slot": 1},
        {"stake_account": "acct-f3", "source": "funder-Z", "slot": 1},
        {"stake_account": "acct-owner", "source": "funder-O", "slot": 1},
        {"stake_account": "acct-peer", "source": "funder-P", "slot": 1},
        {"stake_account": "acct-os", "source": "funder-OS", "slot": 1},
        {"stake_account": "acct-of", "source": "funder-O", "slot": 1},
        {"stake_account": "acct-d2o", "source": "funder-D2O", "slot": 1},
        {"stake_account": "acct-fa", "source": "funder-FA", "slot": 1},
        {"stake_account": "acct-fb", "source": "funder-FB", "slot": 1},
    ]
    chain = MockStakeFundingChain(transfers)
    anchor_slot = 100
    graph = build_conflict_graph(regs, cairns, chain, anchor_slot)
    stakes = {
        "node": 1000,
        "same_owner": 100,
        "co1": 100,
        "co2": 100,
        "dist2": 600,
        "fund1": 100,
        "fund2": 100,
        "fund3": 100,
        "expert_owner": 1000,
        "owner_peer": 100,
        "owner_signer": 100,
        "owner_funder": 100,
        "dist2_owner": 100,
        "far_a": 100,
        "far_b": 300,
    }
    allowed_only = all(
        set(graph.edge_sources(*edge)) <= set(ALLOWED_CONFLICT_SOURCES)
        for edge in graph.edges
    )
    provenance = graph.provenance_dict()
    same_owner_edge = graph.has_edge("node", "same_owner") and graph.edge_sources(
        "node", "same_owner"
    ) == ("declared_owner",)
    co_signer_edge = graph.has_edge("co1", "co2") and graph.edge_sources(
        "co1", "co2"
    ) == ("co_signer",)
    funder_edge = graph.has_edge("fund2", "fund3") and graph.edge_sources(
        "fund2", "fund3"
    ) == ("funding_source",)

    # Behavioural repeated verification must not create edges.
    behavioural = [
        ("far_a", "far_b"),
        ("far_a", "node"),
        ("co1", "far_a"),
        ("node", "expert_owner"),
    ] * 1000
    g_beh = build_conflict_graph(
        regs,
        cairns,
        chain,
        anchor_slot,
        behavioural_edges=behavioural,
        verification_history=[{"verifier": "far_a", "worker": "far_b"}] * 500,
    )
    behavioural_excluded = (
        g_beh.edges == graph.edges
        and g_beh.edge_hash() == graph.edge_hash()
        and not g_beh.has_edge("far_a", "far_b")
        and not g_beh.has_edge("far_a", "node")
        and g_beh.to_dict()["behavioural_edges_included"] is False
    )

    # Reproducibility from inputs (shuffle regs/cairns/transfers).
    g_repro = build_conflict_graph(
        dict(reversed(list(regs.items()))),
        list(reversed(cairns)),
        MockStakeFundingChain(list(reversed(transfers))),
        anchor_slot,
    )
    reproducible = (
        g_repro.edge_hash() == graph.edge_hash()
        and g_repro.edges == graph.edges
        and g_repro.provenance_dict() == provenance
        and g_repro.to_dict() == graph.to_dict()
    )
    # Same edges from registration-cairn form.
    reg_cairns = [
        make_cairn(
            "key_register", 0, 1, key,
            {
                "declared_owner": val["declared_owner"],
                "stake_account": val["stake_account"],
                "stake_amount": 1000,
            },
        )
        for key, val in regs.items()
    ]
    g_regcairn = build_conflict_graph(reg_cairns, cairns, chain, anchor_slot)
    reproducible = reproducible and g_regcairn.edge_hash() == graph.edge_hash()

    # Funding source is read at the anchor slot, not later.
    regs2 = {
        "a": {"declared_owner": "oa", "stake_account": "acct-a"},
        "b": {"declared_owner": "ob", "stake_account": "acct-b"},
    }
    chain2 = MockStakeFundingChain(
        [
            {"stake_account": "acct-a", "source": "funder-old", "slot": 10},
            {"stake_account": "acct-b", "source": "funder-old", "slot": 5},
            {"stake_account": "acct-a", "source": "funder-new", "slot": 30},
        ]
    )
    early = build_conflict_graph(regs2, [], chain2, 20)
    late = build_conflict_graph(regs2, [], chain2, 35)
    funding_anchor_ok = (
        early.has_edge("a", "b")
        and not late.has_edge("a", "b")
        and chain2.funding_source_at("acct-a", 20) == "funder-old"
        and chain2.funding_source_at("acct-a", 35) == "funder-new"
    )

    # Distance >= 2 from node and expert owner; stake-weighted sampling.
    d_node = graph_distances(graph, "node")
    d_owner = graph_distances(graph, "expert_owner")
    eligible = eligible_verifiers(graph, stakes, "node", "expert_owner")
    excluded_expected = {
        "node", "expert_owner", "same_owner", "fund1",
        "owner_peer", "owner_signer", "owner_funder",
    }
    eligible_expected = {
        "co1", "co2", "dist2", "fund2", "fund3", "dist2_owner", "far_a", "far_b",
    }
    distance_ok = set(eligible) == eligible_expected and set(eligible).isdisjoint(
        excluded_expected
    )
    for key in eligible:
        if d_node.get(key, 10**9) < 2 or d_owner.get(key, 10**9) < 2:
            distance_ok = False
    sampled = [
        sample_verifier(graph, stakes, "node", "expert_owner", f"sim-seed-{i}")
        for i in range(3000)
    ]
    sampling_excludes_conflicts = set(sampled).isdisjoint(excluded_expected) and set(
        sampled
    ) <= eligible_expected
    # Dist2 boundary is eligible from node (distance exactly 2) but not if
    # distance 1 from owner.
    dist2_eligible_boundary = (
        d_node.get("dist2") == 2 and "dist2" in eligible
    )

    # Stake-weighted frequencies with clean 100/300/600 weights.
    graph_w = build_conflict_graph(
        {
            "node": {"declared_owner": "o-n", "stake_account": "a-n"},
            "expert_owner": {"declared_owner": "o-o", "stake_account": "a-o"},
            "w1": {"declared_owner": "o-1", "stake_account": "a-1"},
            "w2": {"declared_owner": "o-2", "stake_account": "a-2"},
            "w3": {"declared_owner": "o-3", "stake_account": "a-3"},
        },
        [],
        MockStakeFundingChain([]),
        10,
    )
    stakes_w = {
        "node": 1000, "expert_owner": 1000,
        "w1": 100, "w2": 300, "w3": 600,
    }
    picks = Counter(
        sample_verifier(graph_w, stakes_w, "node", "expert_owner", f"w-{i}")
        for i in range(6000)
    )
    freqs = {k: picks[k] / 6000 for k in ("w1", "w2", "w3")}
    stake_weighted_ok = (
        abs(freqs["w1"] - 0.10) < 0.025
        and abs(freqs["w2"] - 0.30) < 0.025
        and abs(freqs["w3"] - 0.60) < 0.025
        and sum(picks.values()) == 6000
    )
    stakes_zero = dict(stakes_w)
    stakes_zero["w1"] = 0
    zero_never = all(
        sample_verifier(graph_w, stakes_zero, "node", "expert_owner", f"z-{i}")
        != "w1"
        for i in range(1000)
    )
    no_eligible_raises = False
    graph_small = build_conflict_graph(
        {
            "node": {"declared_owner": "o1", "stake_account": "a0"},
            "mate": {"declared_owner": "o1", "stake_account": "a1"},
            "owner": {"declared_owner": "o2", "stake_account": "a2"},
            "peer": {"declared_owner": "o2", "stake_account": "a3"},
        },
        [],
        MockStakeFundingChain([]),
        10,
    )
    try:
        sample_verifier(
            graph_small,
            {k: 100 for k in ("node", "mate", "owner", "peer")},
            "node",
            "owner",
            "seed",
        )
    except ConflictGraphError:
        no_eligible_raises = True

    cache = ConflictGraphCache()
    cache_key = ("window", 7, anchor_slot)
    c1 = cache.get(cache_key, lambda: graph)
    c2 = cache.get(cache_key, lambda: graph)
    c3 = cache.get(("window", 8, anchor_slot), lambda: graph)
    cache_ok = c1 is c2 and c3 is graph and cache.builds == 2

    checks = {
        "2.9.12.only_allowed_recomputable_sources": allowed_only,
        "2.9.12.same_owner_edge": same_owner_edge,
        "2.9.12.co_signer_edge": co_signer_edge,
        "2.9.12.funding_source_edge": funder_edge,
        "2.9.12.behavioural_edges_excluded": behavioural_excluded,
        "2.9.12.edge_set_reproducible_from_inputs": reproducible,
        "2.9.12.funding_source_read_at_anchor_slot": funding_anchor_ok,
        "2.9.12.distance_ge_2_from_node_and_owner": distance_ok,
        "2.9.12.conflicting_keys_excluded_from_sampling": sampling_excludes_conflicts,
        "2.9.12.stake_weighted_sampling": stake_weighted_ok,
        "2.9.12.zero_stake_never_sampled": zero_never,
        "2.9.12.no_eligible_verifier_rejected": no_eligible_raises,
        "2.9.12.cache_per_window": cache_ok,
    }
    evidence = {
        "anchor_slot": anchor_slot,
        "allowed_sources": list(ALLOWED_CONFLICT_SOURCES),
        "vertices": list(graph.vertices),
        "edges": [[a, b] for a, b in graph.edges],
        "provenance": provenance,
        "edge_hash": graph.edge_hash(),
        "reproducible_edge_hash": g_repro.edge_hash(),
        "behavioural_edges_included": False,
        "behavioural_attempts_ignored": g_beh.ignored_behavioural_edges,
        "funding_reads_count": len(graph.to_dict()["funding_reads"]),
        "node_distances": d_node,
        "owner_distances": d_owner,
        "eligible_verifiers": eligible,
        "excluded_expected": sorted(excluded_expected),
        "sampled_3000_distinct": sorted(set(sampled)),
        "sampling_excluded_conflicts": sampling_excludes_conflicts,
        "dist2_boundary_eligible": dist2_eligible_boundary,
        "stake_weight_probe": {
            "stakes": stakes_w,
            "draws": 6000,
            "counts": dict(picks),
            "frequencies": {k: round(v, 4) for k, v in freqs.items()},
            "expected_frequencies": {"w1": 0.10, "w2": 0.30, "w3": 0.60},
        },
        "zero_stake_never_sampled": zero_never,
        "funding_anchor_probe": {
            "early_anchor_slot": 20,
            "early_edge": early.has_edge("a", "b"),
            "late_anchor_slot": 35,
            "late_edge": late.has_edge("a", "b"),
        },
    }
    return all(checks.values()), {"checks": checks, **evidence}


def two_clients_nodes_section() -> tuple[bool, dict]:
    slot = 314159265
    manifest = make_synthetic_manifest(
        slot,
        num_pools=2,
        experts_per_pool=16,
        families_per_pool=2,
        d=24,
        layers=4,
        tokens=4,
        k=2,
        global_top_k=4,
        seed=1701,
    )
    result = run_two_client_two_node_check(
        num_requests=1000,
        slot=slot,
        seed=1701,
        manifest=manifest,
    )
    checks = {
        "10.6.global_hop_zero_mismatches": result["global_hop_mismatches"] == 0
        and result["pool_mismatches"] == 0
        and result["centroid_mismatches"] == 0,
        "10.6.local_arrow_zero_mismatches": result["local_arrow_mismatches"] == 0,
        "10.6.trace_roots_zero_mismatches": result["trace_root_mismatches"] == 0,
        "10.6.reference_replay_zero_mismatches": result["reference_mismatches"] == 0,
        "10.6.deterministic_repeat": result["deterministic_repeat_ok"],
        "10.6.requests_1000": result["requests"] == 1000,
    }
    return all(checks.values()), {"checks": checks, **result}


def main() -> int:
    sections: dict[str, dict] = {}
    checks: dict[str, bool] = {}
    for name, fn in (
        ("manifest_checkpoints", checkpoint_section),
        ("vrf_weight_challenges", vrf_section),
        ("paid_open_challenger", challenger_section),
        ("recomputable_conflict_graph", conflict_graph_section),
        ("two_clients_two_nodes", two_clients_nodes_section),
    ):
        ok, payload = fn()
        sections[name] = payload
        subchecks = payload.pop("checks")
        for k, v in subchecks.items():
            checks[k] = bool(v)

    all_checks = all(checks.values())
    evidence = {
        "worker": "w36_scale_ckpt_challenge",
        "spec": "SPEC v0.10-v0.12 §16 fixes 4-5, §2.9.5, §2.9.12, §10 item 6",
        "kind": "offline_deterministic_simulation",
        "offline_sim": True,
        "live_gate": False,
        "live_gate_note": (
            "Offline simulation evidence only; never counts as a live gate. "
            "No network, chain or live node was exercised."
        ),
        "python": platform.python_version(),
        "algorithm": "HoloIO swarm scale/checkpoint/challenge/conflict-graph sim",
        "all_checks": all_checks,
        "checks": checks,
        "check_count": len(checks),
        "checks_passed": sum(1 for v in checks.values() if v),
        "sections": sections,
    }
    out_path = ROOT / "results" / "scale_sim.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(evidence, indent=2) + "\n")
    print(f"wrote {out_path}")
    print(
        f"checks: {evidence['checks_passed']}/{evidence['check_count']} "
        f"all_checks={all_checks}"
    )
    if not all_checks:
        failed = [k for k, v in checks.items() if not v]
        print("FAILED CHECKS:", failed)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
