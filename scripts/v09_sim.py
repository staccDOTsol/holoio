#!/usr/bin/env python3
"""SPEC v0.9 §2.9 items 7-13 simulation.

Produces results/v09_sim.json with every check true.  Self-contained: no
network, no disk writes except the JSON result file.
"""
from __future__ import annotations

import itertools
import json
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.bribe_v09 import (  # noqa: E402
    ANCHOR_WINDOW_SLOTS,
    AUDIT_RATE_DEFAULT,
    CHALLENGE_WINDOW_W,
    COMMITTEE_N,
    COMMITTEE_T,
    D,
    FEE_REF_WINDOW_SLOTS,
    KAPPA,
    PINNED_KERNEL_ID,
    WEIGHT_TOLERANCE_INT16,
    CommitteeVRF,
    ConflictGraph,
    FeeRecord,
    OnChainStakeProgram,
    PinnedReferenceKernel,
    ReplayRequest,
    SignedReceipt,
    SigningKey,
    StakeLedger,
    apply_tolerance_noise,
    build_anchor_batch,
    catch_probability,
    check_inclusion,
    check_withdrawal,
    combine_beacon_seed,
    compute_stake_requirement,
    derive_beacon,
    evaluate_domain_listing,
    make_honest_trace,
    median_fee_ref,
    min_withdrawal_cooldown,
    mock_slot_hash,
    owner_node,
    prove_withholding,
    sign_receipt,
    simulate_catch_times,
    simulate_honest_node,
    slash_covering_verifier,
    slot_hash_seed,
    trace_cbor,
    trace_hash,
    verify_trace_replay,
)

OUT = ROOT / "results" / "v09_sim.json"


def _receipt(node_key: SigningKey, node_id: str, receipt_id: str, served_slot: int,
             fee_sol: float, domain: str = "solana-idl") -> SignedReceipt:
    rec = SignedReceipt(
        receipt_id=receipt_id,
        node_id=node_id,
        domain=domain,
        served_slot=served_slot,
        fee_sol=fee_sol,
        trace_hash="0" * 64,
        request_id=f"req-{receipt_id}",
        pool="pool-solana-idl",
    )
    return sign_receipt(rec, node_key)


def main() -> int:
    checks: dict[str, bool] = {}

    # ---------------- item 7: beacon ----------------
    anchor_slot = 1_000_000
    target_slot = anchor_slot + D
    deadline_slot = anchor_slot + 2 * D
    slot_hashes = {
        anchor_slot: mock_slot_hash(anchor_slot, b"v09-sim"),
        target_slot: mock_slot_hash(target_slot, b"v09-sim"),
        target_slot + 1: mock_slot_hash(target_slot + 1, b"v09-sim"),
    }
    vrf = CommitteeVRF()
    subset_outputs = {
        vrf.output_from_members(slot_hash_seed(slot_hashes[target_slot]), subset)
        for subset in itertools.combinations(range(COMMITTEE_N), COMMITTEE_T)
    }
    committee_reveals = vrf.reveals([0, 2, 4])
    beacon = derive_beacon(
        anchor_slot, slot_hashes, committee_reveals, committee_vrf=vrf, p_audit=0.01
    )
    pending_blocked = False
    try:
        derive_beacon(
            anchor_slot,
            slot_hashes,
            vrf.reveals([0, 1]),
            now_slot=deadline_slot - 1,
            committee_vrf=vrf,
        )
    except Exception:
        pending_blocked = True
    fallback = derive_beacon(
        anchor_slot,
        slot_hashes,
        vrf.reveals([0, 1]),
        now_slot=deadline_slot,
        committee_vrf=vrf,
        p_audit=0.01,
    )
    checks["beacon_uses_slot_hash_at_anchor_plus_D"] = (
        beacon.target_slot == anchor_slot + D
        and beacon.slot_hash == slot_hashes[target_slot]
        and beacon.slot_seed == slot_hash_seed(slot_hashes[target_slot])
    )
    checks["beacon_committee_t_n_3_5_any_t_suffices"] = (
        len(subset_outputs) == 1
        and COMMITTEE_T == 3
        and COMMITTEE_N == 5
        and beacon.reveals_count == 3
        and beacon.vrf_output == next(iter(subset_outputs))
    )
    checks["beacon_seed_combines_slot_hash_and_vrf"] = (
        beacon.seed == combine_beacon_seed(slot_hashes[target_slot], beacon.vrf_output)
        and beacon.p_audit_effective == 0.01
    )
    checks["beacon_pending_before_deadline_with_lt_t_shares"] = pending_blocked
    checks["beacon_stall_past_2D_fallback_slot_hash_and_double_p_audit"] = (
        fallback.status == "fallback"
        and fallback.seed == slot_hash_seed(slot_hashes[target_slot])
        and fallback.vrf_output is None
        and fallback.p_audit_configured == 0.01
        and fallback.p_audit_effective == 0.02
    )

    # ---------------- item 8: stake sizing ----------------
    anchor = 5_000_000
    records = [
        FeeRecord("f1", "solana-idl", 0.001, anchor - 500, anchor - 400),
        FeeRecord("f2", "solana-idl", 0.002, anchor - 400, anchor - 300),
        FeeRecord("f3", "solana-idl", 0.003, anchor - 300, anchor - 200),
        FeeRecord("f4", "solana-idl", 0.100, anchor - 200, anchor - 100),
        FeeRecord("f5", "solana-idl", 9.000, anchor - FEE_REF_WINDOW_SLOTS - 1,
                  anchor - FEE_REF_WINDOW_SLOTS - 1),  # too old, excluded
        FeeRecord("f6", "solana-idl", 9.000, anchor - 50, None, anchored=False),  # excluded
    ]
    fee_ref = median_fee_ref(records, "solana-idl", anchor)
    req1 = compute_stake_requirement(
        records, "solana-idl", anchor, p_audit=0.01, concurrent_request_slots=1
    )
    req3 = compute_stake_requirement(
        records, "solana-idl", anchor, p_audit=0.01, concurrent_request_slots=3
    )
    listing_no_fee = evaluate_domain_listing([], "empty-domain", anchor, p_audit=0.01)
    listing_no_p = evaluate_domain_listing(records, "solana-idl", anchor, p_audit=None)
    listing_ok = evaluate_domain_listing(records, "solana-idl", anchor, p_audit=0.01)
    stake_program = OnChainStakeProgram()
    stake_program.set_stake("node-a", 10.0, anchor - 10)
    stake_program.set_stake("node-a", 25.0, anchor)
    stake_program.set_stake("node-a", 99.0, anchor + 1)  # after anchor, ignored
    stake_check = stake_program.meets_requirement("node-a", req1)
    checks["stake_fee_ref_median_7d_anchored_receipts"] = (
        fee_ref == 0.0025 and req1.fee_ref_sol == 0.0025
    )
    checks["stake_kappa_50_cap_and_2x_per_concurrent_slot"] = (
        req1.kappa == 50.0
        and abs(req1.kickback_cap_sol - 50 * 0.0025) < 1e-12
        and abs(req1.required_stake_sol - 0.125 / 0.01 * 2) < 1e-9
        and abs(req3.required_stake_sol - 3 * req1.required_stake_sol) < 1e-9
    )
    checks["stake_domain_refused_without_fee_ref_and_p_audit"] = (
        not listing_no_fee["listed"]
        and listing_no_fee["missing"] == ["fee_ref"]
        and not listing_no_p["listed"]
        and listing_no_p["missing"] == ["p_audit"]
        and listing_ok["listed"]
    )
    checks["stake_valued_sol_at_anchor_via_onchain_stake_program"] = (
        stake_program.stake_at("node-a", anchor) == 25.0
        and stake_check["meets"]
    )

    # ---------------- item 9: lockup ----------------
    min_cd = min_withdrawal_cooldown()
    cooldown_below = check_withdrawal(anchor, anchor + 363, 363)
    cooldown_locked = check_withdrawal(anchor, anchor + 363, min_cd)
    cooldown_ok = check_withdrawal(anchor, anchor + min_cd, min_cd)
    checks["lockup_cooldown_ge_W_plus_2D_plus_one_anchor_window"] = (
        min_cd == CHALLENGE_WINDOW_W + 2 * D + ANCHOR_WINDOW_SLOTS == 364
        and not cooldown_below["allowed"]
        and cooldown_below["reason"] == "cooldown_below_min"
        and not cooldown_locked["allowed"]
        and cooldown_locked["reason"] == "locked"
        and cooldown_ok["allowed"]
    )

    # ---------------- item 10: inclusion / withholding ----------------
    node_key = SigningKey("v09-sim-node-a")
    served = 2_000_000
    anchored_receipt = _receipt(node_key, "node-a", "r-anchored", served, 0.002)
    batch_ok = build_anchor_batch(served + ANCHOR_WINDOW_SLOTS, [anchored_receipt])
    inc_ok = check_inclusion(anchored_receipt, [batch_ok])
    batch_late = build_anchor_batch(served + ANCHOR_WINDOW_SLOTS + 1, [anchored_receipt])
    inc_late = check_inclusion(anchored_receipt, [batch_late])
    withheld_receipt = _receipt(node_key, "node-b", "r-withheld", served, 0.004)
    wh_ledger = StakeLedger({"node-b": 25.0})
    wh_early = prove_withholding(
        withheld_receipt, [], served + ANCHOR_WINDOW_SLOTS, ledger=wh_ledger
    )
    wh = prove_withholding(
        withheld_receipt, [], served + ANCHOR_WINDOW_SLOTS + 1, ledger=wh_ledger
    )
    checks["inclusion_receipt_valid_only_if_anchored_within_one_window"] = (
        batch_ok.verify()
        and inc_ok["valid"]
        and inc_ok["anchor_slot"] == served + ANCHOR_WINDOW_SLOTS
        and not inc_late["valid"]
        and inc_late["reason"] == "anchored_late"
    )
    checks["withholding_signed_unanchored_slashes_node_and_forfeits_fee"] = (
        not wh_early["withholding"]
        and wh["withholding"]
        and wh["slashed"]
        and wh["fee_forfeited_sol"] == 0.004
        and wh_ledger.stake("node-b") == 0.0
        and wh_ledger.trust("node-b") == 0.0
        and wh_ledger.forfeited_fee_sol == 0.004
    )

    # ---------------- item 11: canonical CBOR trace + replay ----------------
    request = ReplayRequest(
        f_version="f1",
        slot=9000,
        request_id="req-v09-sim",
        pool="pool-solana-idl",
        node_set=("node-a",),
        candidate_experts=("exp-a", "exp-b", "exp-c"),
        top_k=2,
    )
    kernel = PinnedReferenceKernel()
    honest_trace = make_honest_trace(request, kernel)
    shuffled_trace = dict(reversed(list(honest_trace.items())))
    honest_noisy = apply_tolerance_noise(
        honest_trace, "v09-sim-noise", max_delta=WEIGHT_TOLERANCE_INT16
    )
    replay_honest = verify_trace_replay(request, honest_noisy, kernel=kernel)
    cheat_trace = make_honest_trace(request, kernel)
    layer0 = cheat_trace["chunks"][0]["layers"][0]
    alternative = [e for e in request.candidate_experts if e not in layer0["experts"]][0]
    layer0["experts"] = [alternative, layer0["experts"][0]]
    layer0["weights"] = [20000, 12767]
    replay_cheat = verify_trace_replay(request, cheat_trace, kernel=kernel)
    checks["trace_canonical_cbor_rfc8949_4_2_deterministic_hash"] = (
        trace_cbor(shuffled_trace) == trace_cbor(honest_trace)
        and len(trace_hash(honest_trace)) == 64
        and trace_hash(honest_trace) != trace_hash(cheat_trace)
    )
    checks["replay_uses_pinned_reference_kernel"] = (
        replay_honest["kernel_id"] == PINNED_KERNEL_ID
        and replay_honest["match"]
        and not replay_honest["slashable"]
    )
    checks["replay_tolerance_band_noise_no_slash"] = (
        honest_noisy != honest_trace
        and not replay_honest["slashable"]
    )
    checks["replay_mismatch_counts_only_if_reproduced_on_pinned_kernel"] = (
        replay_cheat["match"] is False
        and replay_cheat["slashable"]
        and replay_cheat["reference_reruns_agree"]
        and replay_cheat["reason"] == "mismatch_reproduced_on_pinned_reference_kernel"
    )

    # ---------------- item 12: verifier conflict graph ----------------
    g = ConflictGraph()
    g.declare_key("N", "owner-node", 100.0, funding_paths=["fund/wallet-1/tx-0"])
    g.declare_key("N_alt", "owner-node", 50.0)
    g.declare_key("E_key", "owner-expert", 50.0)
    g.declare_key("cosigner", "owner-c", 50.0)
    g.declare_key("funded", "owner-f", 50.0, funding_paths=["fund/wallet-1/tx-2"])
    g.declare_key("repeat", "owner-r", 50.0)
    g.declare_key("chain1", "owner-x1", 50.0)
    g.declare_key("chain2", "owner-x2", 50.0)
    g.declare_key("indep1", "owner-i1", 10.0)
    g.declare_key("indep2", "owner-i2", 30.0)
    g.declare_key("indep3", "owner-i3", 60.0)
    g.add_cosign(["N", "cosigner"])
    g.record_verify("repeat", "N")
    g.record_verify("N", "repeat")
    g.add_cosign(["N", "chain1"])
    g.add_cosign(["chain1", "chain2"])
    eligible = g.eligible_verifiers("N", "owner-expert")
    forbidden = {"N", "N_alt", "E_key", "cosigner", "funded", "repeat"}
    sampled = [g.sample_verifier("N", "owner-expert", f"sim-seed-{i}") for i in range(3000)]
    counts = {k: 0 for k in eligible}
    for s in sampled:
        counts[s["verifier"]] += 1
    cover_ledger = StakeLedger({"verifier-1": 20.0})
    cover_not_reproduced = slash_covering_verifier(
        cover_ledger, "verifier-1", "r-1", mismatch_reproduced_on_pinned_kernel=False
    )
    cover_slash = slash_covering_verifier(
        cover_ledger, "verifier-1", "r-1",
        mismatch_reproduced_on_pinned_kernel=True, retract_upheld_by=2, k_required=2,
    )
    # Add enough independent stake keys for a meaningful weighted distribution.
    g2 = ConflictGraph()
    g2.declare_key("N2", "owner-node", 100.0)
    g2.declare_key("v1", "o1", 10.0)
    g2.declare_key("v2", "o2", 30.0)
    g2.declare_key("v3", "o3", 60.0)
    counts2 = {"v1": 0, "v2": 0, "v3": 0}
    for i in range(3000):
        counts2[g2.sample_verifier("N2", "owner-exp", f"w-{i}")["verifier"]] += 1
    share_ok = all(abs(counts2[k] / 3000 - w) < 0.05 for k, w in
                   (("v1", 0.10), ("v2", 0.30), ("v3", 0.60)))
    checks["conflict_graph_owner_declaration_edges"] = (
        g.distance("N", "cosigner") == 1
        and g.distance("N", "funded") == 1
        and g.distance("N", "repeat") == 1
        and g.distance("N", "chain2") == 2
        and g.distance("N", owner_node("owner-node")) == 1
    )
    checks["conflict_graph_distance_ge_2_from_node_and_expert_owner"] = (
        set(eligible) == {"chain2", "indep1", "indep2", "indep3"}
        and not (set(eligible) & forbidden)
        and all(s["verifier"] in set(eligible) for s in sampled)
        and all(s["distance_key"] != 1 for s in sampled)
    )
    checks["conflict_graph_stake_weighted_verifier_sampling"] = (
        share_ok and sum(counts.values()) == 3000
    )
    checks["conflict_graph_covering_mismatch_slashes_verifier"] = (
        not cover_not_reproduced["slashed"]
        and cover_slash["slashed"]
        and cover_ledger.stake("verifier-1") == 0.0
        and cover_ledger.trust("verifier-1") == 0.0
    )

    # ---------------- item 13: audit confidence + item 8 sim ----------------
    formula_checks = {
        "N0": catch_probability(0.05, 0.01, 0) == 0.0,
        "N1000": abs(catch_probability(0.05, 0.01, 1000) - 0.393545177159905) < 1e-12,
        "N9200_ge_0.989": catch_probability(0.05, 0.01, 9200) >= 0.989,
        "N9200_le_0.991": catch_probability(0.05, 0.01, 9200) <= 0.991,
    }
    catch_sim = simulate_catch_times(
        seeds=200, c=0.05, p=0.01, max_calls=20000, seed_prefix="v09-sim-item8"
    )
    honest_sim = simulate_honest_node(
        seeds=200, p_audit=0.01, calls_per_seed=5000, disputes_per_seed=3,
        seed_prefix="v09-sim-honest",
    )
    h1000 = catch_sim["by_horizon"]["1000"]
    h9200 = catch_sim["by_horizon"]["9200"]
    checks["audit_confidence_formula_1_minus_1_minus_cp_pow_N"] = all(formula_checks.values())
    checks["item8_catch_time_distribution_ge_100_seeds"] = (
        catch_sim["seeds"] >= 100
        and catch_sim["seeds"] == 200
        and len(catch_sim["catch_times"]) == 200
        and catch_sim["caught"] + catch_sim["censored"] == 200
        and catch_sim["distribution"]["median"] is not None
        and abs(h1000["empirical_catch_fraction"] - h1000["formula_catch_probability"]) < 0.10
        and abs(h9200["empirical_catch_fraction"] - h9200["formula_catch_probability"]) < 0.03
    )
    checks["item8_honest_node_disputes_tolerance_noise_zero_slashes"] = (
        honest_sim["slashes"] == 0
        and honest_sim["honest_zero_slashes"]
        and honest_sim["disputes_filed"] > 0
        and honest_sim["disputes_rejected"] == honest_sim["disputes_filed"]
        and honest_sim["audits_run"] > 0
        and honest_sim["tolerance_band_noise_events"] > 0
    )

    all_true = all(bool(v) for v in checks.values())
    result: dict[str, Any] = {
        "worker": "w33_v09_tighten",
        "spec": "SPEC v0.9 §2.9 items 7-13",
        "module": "swarm/bribe_v09.py",
        "tests": "tests/test_bribe_v09.py",
        "params": {
            "D": D,
            "committee_t": COMMITTEE_T,
            "committee_n": COMMITTEE_N,
            "kappa": KAPPA,
            "p_audit_default": AUDIT_RATE_DEFAULT,
            "W": CHALLENGE_WINDOW_W,
            "anchor_window_slots": ANCHOR_WINDOW_SLOTS,
            "fee_ref_window_days": 7,
            "fee_ref_window_slots": FEE_REF_WINDOW_SLOTS,
            "weight_tolerance_int16": WEIGHT_TOLERANCE_INT16,
            "pinned_kernel_id": PINNED_KERNEL_ID,
        },
        "checks": checks,
        "all_checks_true": all_true,
        "beacon": {
            "anchor_slot": anchor_slot,
            "target_slot": target_slot,
            "deadline_slot": deadline_slot,
            "committee": beacon.to_dict(),
            "fallback": fallback.to_dict(),
            "any_t_of_5_outputs_identical": len(subset_outputs) == 1,
        },
        "stake": {
            "anchor_slot": anchor,
            "fee_ref_sol": fee_ref,
            "requirement_1_slot": req1.to_dict(),
            "requirement_3_slots": req3.to_dict(),
            "listing_refused_no_fee": listing_no_fee,
            "listing_refused_no_p_audit": listing_no_p,
            "listing_ok": listing_ok,
            "onchain_stake_check": stake_check,
            "min_withdrawal_cooldown_slots": min_cd,
            "cooldown_checks": {
                "below_min": cooldown_below,
                "locked": cooldown_locked,
                "allowed": cooldown_ok,
            },
        },
        "inclusion_withholding": {
            "served_slot": served,
            "inclusion_ok": inc_ok,
            "inclusion_late": inc_late,
            "withholding_early": wh_early,
            "withholding_proof": wh,
            "ledger": wh_ledger.snapshot(),
        },
        "trace": {
            "honest_trace_hash": trace_hash(honest_trace),
            "noisy_trace_hash": trace_hash(honest_noisy),
            "cheat_trace_hash": trace_hash(cheat_trace),
            "cbor_hex_prefix": trace_cbor(honest_trace)[:32].hex(),
            "replay_honest": replay_honest,
            "replay_cheat": replay_cheat,
            "pinned_kernel_id": PINNED_KERNEL_ID,
        },
        "conflict_graph": {
            "eligible_for_node_N": eligible,
            "forbidden_excluded": sorted(forbidden),
            "distance_N_to_chain2": g.distance("N", "chain2"),
            "weighted_sampling_counts": counts2,
            "weighted_sampling_fractions": {k: round(v / 3000, 4) for k, v in counts2.items()},
            "covering_mismatch_not_reproduced": cover_not_reproduced,
            "covering_mismatch_slash": cover_slash,
            "ledger": cover_ledger.snapshot(),
        },
        "audit_confidence": {
            "formula_checks": formula_checks,
            "formula_at_1000": catch_probability(0.05, 0.01, 1000),
            "formula_at_9200": catch_probability(0.05, 0.01, 9200),
            "item8_cheating": catch_sim,
            "item8_honest": honest_sim,
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")
    print(f"checks: {sum(1 for v in checks.values() if v)}/{len(checks)} true")
    if not all_true:
        for k, v in checks.items():
            if not v:
                print(f"FAILED CHECK: {k}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
