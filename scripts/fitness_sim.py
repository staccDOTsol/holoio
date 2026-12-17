#!/usr/bin/env python
"""SPEC v0.7 §14 + §6 fitness market simulation -> results/fitness_sim.json.

Runs the mechanical checks for permissionless market selection:

  fitness(e, window) = verified_quality(e) * demand_share(e, window)
  verified_quality = trust EMA from verify cairns only (zero => unroutable)
  demand_share     = share of paid routed weight in the niche (allocation only)

plus the Darwinian mechanics (lineage, royalties, death/revival, niches) and the
mechanical failure-mode fixes (rho=10% UCB exploration, s_max=25%, delta=1.0
parasite fork rule, Goodhart eval rotation + verifier slash, slot-hash-seeded
collusion-resistant verifier assignment, Sybil stake+PoW, monoculture diversity
manifest condition, general-set non-regression).

Usage:  python scripts/fitness_sim.py [--out results/fitness_sim.json]
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.fitness import (  # noqa: E402
    F_VERSION,
    SCHEMA_CAIRN,
    SCHEMA_FITNESS,
    SCHEMA_MANIFEST,
    EvalSet,
    FitnessParams,
    Market,
    behavior_from_hash,
    canonical_json,
    perturb_behavior,
    pow_ok,
    seal_cairn,
    sha256_hex,
    solve_pow,
)

NICHE = ("ftl", "base-qwen")
NICHE_KEY = "ftl/base-qwen"


# --------------------------------------------------------------------------- #
# helpers (mirror the public API; everything goes through Market)
# --------------------------------------------------------------------------- #
def new_market(params: FitnessParams | None = None, n_verifiers: int = 5, **kw):
    m = Market(params=params, **kw)
    pubs = []
    for i in range(n_verifiers):
        pk = f"vk{i}"
        res = m.bond_verifier(pk, 100.0, owner=f"owner:{pk}", slot=1)
        assert res["accepted"], res
        pubs.append(pk)
    return m, pubs


def full_verify(m: Market, expert: str, slot: int = 100, score=None, rounds: int = 1,
                slot_step: int = 5, attest: bool = True):
    for r in range(rounds):
        res = m.verify_round(expert, slot + r * slot_step, scores=score)
        assert res["assigned"] and all(v["accepted"] for v in res["verifies"]), res
    if attest:
        m.attest(expert, "node-a")
        m.attest(expert, "node-b")


def entry(manifest: dict, h: str) -> dict:
    for e in manifest["experts"]:
        if e["expert_hash"] == h:
            return e
    raise KeyError(h)


# --------------------------------------------------------------------------- #
# checks
# --------------------------------------------------------------------------- #
def chk_fitness_formula():
    m, _ = new_market()
    m.register_expert("E1", *NICHE, "owner:e1", eval_score=90)
    full_verify(m, "E1", 100, score=90.0)
    q = m.verified_quality("E1")
    # two assigned verifiers -> two EMA updates from zero: 1 - (1-alpha)^2
    assert abs(q - (1.0 - 0.75 ** 2) * 0.90) < 1e-12, q
    m.record_paid_routed("E1", 4000.0, 0)
    ds = m.demand_share("E1", 0)
    fit = m.fitness("E1", 0)
    assert ds == 1.0
    assert abs(fit - q * ds) < 1e-12
    m.register_expert("E2", *NICHE, "owner:e2", eval_score=90)
    full_verify(m, "E2", 100, score=90.0)
    m.record_paid_routed("E2", 1000.0, 0)
    ds1, ds2 = m.demand_share("E1", 0), m.demand_share("E2", 0)
    assert abs(ds1 - 0.8) < 1e-12 and abs(ds2 - 0.2) < 1e-12
    assert abs(m.fitness("E1", 0) - m.verified_quality("E1") * ds1) < 1e-12
    assert m.demand_share("E1", 1) == 0.0 and m.fitness("E1", 1) == 0.0
    return {
        "formula": "fitness(e, window) = verified_quality(e) * demand_share(e, window)",
        "quality_E1": round(q, 6),
        "demand_share_E1": ds1,
        "demand_share_E2": ds2,
        "fitness_E1": round(m.fitness("E1", 0), 6),
        "next_window_demand_share": 0.0,
    }


def chk_payment_never_changes_quality():
    m, pubs = new_market()
    m.register_expert("E1", *NICHE, "owner:e1", eval_score=90)
    full_verify(m, "E1", 100, score=90.0)
    q0 = m.verified_quality("E1")
    trust0 = m.experts["E1"].trust_points
    calls0 = m.experts["E1"].verified_calls
    for w in range(6):
        m.record_paid_routed("E1", 10_000_000.0, w)
    r1 = m.record_receipt({
        "schema": "holoio/receipt/1", "expert": "E1", "window": 0, "slot": 150,
        "payment": {"amount": 5_000_000.0, "payer": "buyer:whale"}, "verification": None,
    })
    r2 = m.record_receipt({
        "schema": "holoio/receipt/1", "expert": "E1", "window": 0, "slot": 150,
        "payment": {"amount": 1.0, "payer": "buyer:whale"},
        "verification": {"kind": "verify", "score": {"value": 100.0, "eval_set": "x"}},
    })
    q_after = m.verified_quality("E1")
    assert not r1["verify_accepted"] and not r2["verify_accepted"]
    assert r2["verify_reason"] == "not_cairn"
    assert q_after == q0
    assert m.experts["E1"].trust_points == trust0
    assert m.experts["E1"].verified_calls == calls0
    # a real verify cairn referenced by a receipt is ingested on cairn merits only
    m.register_expert("E2", *NICHE, "owner:e2", eval_score=90)
    rh = m.post_result("E2", 100)
    assigned = m.assign_verifiers(100, "E2")
    cairn = seal_cairn({
        "schema": SCHEMA_CAIRN, "kind": "verify", "task": "E2", "prev": rh, "slot": 100,
        "body": sha256_hex("real-payload"),
        "score": {"value": 80.0, "eval_set": m.rotation.current_eval_set(100)},
        "expert": "E2", "pubkey": assigned[0],
    }, m.p.pow_bits_staked)
    r3 = m.record_receipt({
        "schema": "holoio/receipt/1", "expert": "E2", "window": 1,
        "payment": {"amount": 9_999.0, "payer": "buyer"}, "verification": cairn,
    })
    assert r3["verify_accepted"]
    assert abs(m.verified_quality("E2") - 0.25 * 0.80) < 1e-12
    assert m.verified_quality("E1") == q0
    return {
        "payment_total_recorded_E1": 6 * 10_000_000.0 + 5_000_000.0,
        "quality_before": round(q0, 6),
        "quality_after": round(q_after, 6),
        "delta_quality": round(q_after - q0, 12),
        "bogus_verification_reason": r2["verify_reason"],
        "receipt_with_real_verify_E2_quality": round(m.verified_quality("E2"), 6),
        "hard_separation": q_after == q0,
    }


def chk_zero_quality_unroutable():
    m, _ = new_market()
    m.register_expert("Earn", *NICHE, "owner:earn", eval_score=95)
    m.post_result("Earn", 100)  # result without verify counts for nothing
    assert m.verified_quality("Earn") == 0.0
    m.record_paid_routed("Earn", 1_000_000.0, 0)
    assert m.demand_share("Earn", 0) == 1.0
    assert m.fitness("Earn", 0) == 0.0
    man = m.build_manifest(200)
    e = entry(man, "Earn")
    assert not e["canonical"] and "verify_quorum_not_met" in e["reasons"]
    assert not m.is_routable("Earn", 200)
    rep = m.route(0, 200)
    assert "Earn" not in rep["routed"]
    # zero-scoring verifies leave quality at zero too
    rh = m.experts["Earn"].result_hashes[0]
    for pk in m.assign_verifiers(100, "Earn"):
        m.post_verify("Earn", rh, 0.0, pk, slot=100)
    m.attest("Earn", "node-a")
    m.attest("Earn", "node-b")
    assert m.verified_quality("Earn") == 0.0
    assert not m.is_routable("Earn", 200)
    assert "Earn" not in m.route(1, 200)["routed"]
    return {
        "paid_routed_earned": 1_000_000.0,
        "demand_share": 1.0,
        "verified_quality": 0.0,
        "fitness": 0.0,
        "routed_share": 0.0,
        "unrouted_total": rep["unrouted_total"],
        "unroutable_whatever_it_earns": True,
    }


def chk_trust_ema_verify_only():
    m, pubs = new_market()
    m.register_expert("E1", *NICHE, "owner:e1", eval_score=90)
    rh = m.post_result("E1", 100)
    assert m.verified_quality("E1") == 0.0
    for legacy in (
        {"kind": "vouch", "vouched": "E1", "score": {"value": 100.0}},
        {"kind": "tip", "to": "E1", "amount": 500},
        {"schema": "qwg/cairn/0", "kind": "verify", "task": "E1", "prev": rh, "slot": 100, "body": "x",
         "score": {"value": 100.0, "eval_set": m.rotation.current_eval_set(100)}, "pubkey": pubs[0]},
    ):
        res = m.ingest_cairn(legacy)
        assert not res["accepted"] and res["reason"] == "not_cairn"
    assert m.verified_quality("E1") == 0.0
    claim = seal_cairn({
        "schema": SCHEMA_CAIRN, "kind": "claim", "task": "E1", "prev": "", "slot": 100,
        "body": sha256_hex("claim"), "pubkey": pubs[0],
    }, m.p.pow_bits_staked)
    assert m.ingest_cairn(claim)["accepted"]
    assert m.verified_quality("E1") == 0.0
    assigned = m.assign_verifiers(100, "E1")
    assert len(assigned) == 2
    r1 = m.post_verify("E1", rh, 80.0, assigned[0], slot=100)
    assert r1["accepted"]
    q1 = m.verified_quality("E1")
    assert abs(q1 - 0.25 * 0.80) < 1e-12
    r2 = m.post_verify("E1", rh, 60.0, assigned[1], slot=101)
    assert r2["accepted"]
    q2 = m.verified_quality("E1")
    assert abs(q2 - (0.75 * q1 + 0.25 * 0.60)) < 1e-12
    assert m.experts["E1"].verified_calls == 2
    m.attest("E1", "node-a")
    m.attest("E1", "node-b")
    man = m.build_manifest(200)
    assert "E1" in man["canonical"]
    assert abs(entry(man, "E1")["median_verify_score"] - 70.0) < 1e-9
    return {
        "legacy_posts_rejected": 3,
        "quality_after_verify_80": round(q1, 6),
        "quality_after_verify_60": round(q2, 6),
        "expected_ema": round(0.75 * 0.25 * 0.80 + 0.25 * 0.60, 6),
        "median_verify_score": 70.0,
        "canonical_at_bar": True,
    }


def chk_lineage():
    m, _ = new_market()
    m.register_expert("R", *NICHE, "owner:r", eval_score=80)
    m.fork("R", "F", owner="owner:f", eval_score=80.4, mutation="retrain")
    assert m.experts["F"].parent == "R" and m.experts["F"].lineage_depth == 1
    assert not m.experts["F"].incumbent and m.experts["F"].shares_with == "R"
    m.fork("F", "G", owner="owner:g", eval_score=81.4, mutation="retrain")
    assert m.experts["G"].parent == "F" and m.experts["G"].lineage_depth == 2
    assert m.experts["G"].incumbent and m.experts["F"].superseded_by == "G"
    assert m.lineage("G") == ["G", "F", "R"]
    assert all(e.listed for e in m.experts.values())
    try:
        m.register_expert("Bad", "other-domain", "base-qwen", "owner:bad", parent="R")
        raise RuntimeError("cross-domain fork should be rejected")
    except ValueError:
        pass
    m.register_expert("NewBase", "ftl", "base-other", "owner:nb", eval_score=70)
    assert m.experts["NewBase"].parent is None and m.experts["NewBase"].pool == "base-other"
    return {
        "lineage_G": m.lineage("G"),
        "depth_G": m.experts["G"].lineage_depth,
        "children_R": m.experts["R"].children,
        "delta_boundary_displaces": True,
        "cross_domain_fork_rejected": True,
        "new_pool_is_new_branch": True,
        "all_listed_forever": True,
    }


def chk_royalties():
    m, _ = new_market()
    m.register_expert("R", *NICHE, "owner:r", eval_score=80)
    m.fork("R", "F", owner="owner:f", eval_score=80.2)
    m.fork("F", "G", owner="owner:g", eval_score=80.3)
    assert m.lineage("G") == ["G", "F", "R"]
    m.record_paid_routed("G", 1000.0, 0)
    roy = m.lineage_royalties(0)
    assert abs(roy["F"] - 100.0) < 1e-6
    assert abs(roy["R"] - 10.0) < 1e-6
    assert "G" not in roy
    assert m.verified_quality("R") == 0.0 and m.verified_quality("F") == 0.0
    return {
        "descendant_paid": 1000.0,
        "royalty_rate": m.p.royalty_rate,
        "royalties": roy,
        "parent_F": roy["F"],
        "grandparent_R": roy["R"],
        "trust_unchanged": True,
    }


def chk_death_revival():
    params = FitnessParams(n_death_epochs=3)
    m, _ = new_market(params)
    m.begin_epoch(0)
    m.register_expert("E", *NICHE, "owner:e", eval_score=90)
    full_verify(m, "E", 100, score=90.0)
    e = m.experts["E"]
    m.end_epoch(0)
    assert e.idle_epochs == 0 and e.decay_weight == 1.0 and not e.dead
    curve = {}
    for ep in (1, 2, 3):
        m.begin_epoch(ep)
        m.end_epoch(ep)
        curve[str(ep)] = round(e.decay_weight, 6)
    assert curve == {"1": round(2 / 3, 6), "2": round(1 / 3, 6), "3": 0.0}
    assert e.dead and e.listed and e.decay_weight == 0.0
    man = m.build_manifest(130)
    ent = entry(man, "E")
    assert not ent["canonical"] and "dead_decayed" in ent["reasons"]
    assert ent["listed"] and ent["revivable"] and "E" in man["listed"]
    rep = m.route(3, 130)
    assert "E" not in rep["routed"]
    # paid demand cannot revive a dead expert; only a verify cairn can
    m.record_paid_routed("E", 9999.0, 3)
    assert not m.is_routable("E", 130)
    dead_route = m.route(3, 130)
    assert "E" not in dead_route["routed"]
    m.begin_epoch(4)
    m.verify_round("E", 140, scores=92.0)
    assert e.idle_epochs == 0 and e.decay_weight == 1.0 and not e.dead and e.listed
    man2 = m.build_manifest(150)
    assert "E" in man2["canonical"]
    revived_route = m.route(4, 150)
    assert "E" in revived_route["routed"]
    return {
        "n_death_epochs": 3,
        "decay_curve": {"0": 1.0, **curve},
        "dead": True,
        "listed_while_dead": True,
        "revivable": True,
        "routed_while_dead": 0.0,
        "revived_by": "verify_cairn",
        "routed_after_revival": revived_route["routed"].get("E"),
        "canonical_after_revival": "E" in man2["canonical"],
    }


def chk_niche():
    m, _ = new_market()
    m.register_expert("A", "ftl", "base-qwen", "owner:a", eval_score=90)
    m.register_expert("B", "solana-idl", "base-qwen", "owner:b", eval_score=90)
    m.register_expert("C", "ftl", "base-other", "owner:c", eval_score=90)
    m.register_expert("A2", "ftl", "base-qwen", "owner:a2", eval_score=90)
    for h in ("A", "B", "C", "A2"):
        full_verify(m, h, 100, score=90.0)
    m.record_paid_routed("A", 1000.0, 0)
    m.record_paid_routed("A2", 3000.0, 0)
    m.record_paid_routed("B", 4000.0, 0)
    assert abs(m.demand_share("A", 0) - 0.25) < 1e-12
    assert abs(m.demand_share("A2", 0) - 0.75) < 1e-12
    assert abs(m.demand_share("B", 0) - 1.0) < 1e-12
    assert m.demand_share("C", 0) == 0.0 and m.fitness("C", 0) == 0.0
    rep = m.route(1, 100)
    assert "solana-idl/base-qwen" in rep["niches"] and "ftl/base-other" in rep["niches"]
    assert rep["niches"]["ftl/base-qwen"]["shares"]["A"] > 0
    assert rep["niches"]["solana-idl/base-qwen"]["shares"]["B"] > 0
    return {
        "demand_share_A_ftl_baseqwen": 0.25,
        "demand_share_A2_ftl_baseqwen": 0.75,
        "demand_share_B_solana_baseqwen": 1.0,
        "demand_share_C_ftl_baseother": 0.0,
        "niches_in_route": sorted(rep["niches"].keys()),
    }


def chk_exploration_rho_ucb():
    m, _ = new_market()
    m.begin_epoch(0)
    for i in range(4):
        h = f"est{i}"
        m.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
        full_verify(m, h, 100, score=90.0, rounds=2)  # 4 verified calls each
    m.register_expert("new0", *NICHE, "owner:new0", eval_score=90)
    full_verify(m, "new0", 100, score=90.0, rounds=1)  # 2 verified calls
    rep0 = m.route(0, 100)
    niche = rep0["niches"][NICHE_KEY]
    assert niche["explorers"] == ["new0"]
    assert abs(niche["exploration_allocated"] - 0.10) < 1e-9
    assert abs(niche["shares"]["new0"] - 0.10) < 1e-6
    est_shares = [niche["shares"][f"est{i}"] for i in range(4)]
    assert all(abs(s - 0.225) < 1e-6 for s in est_shares), est_shares
    assert abs(sum(niche["shares"].values()) - 1.0) < 1e-6
    assert max(niche["shares"].values()) <= m.p.s_max + 1e-9

    # rich-get-richer control: rho=0 starves the newcomer over windows
    ctrl = Market(params=FitnessParams(rho=0.0))
    for i in range(5):
        ctrl.bond_verifier(f"vk{i}", 100.0, owner=f"owner:vk{i}", slot=1)
    ctrl.begin_epoch(0)
    for i in range(4):
        h = f"est{i}"
        ctrl.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
        full_verify(ctrl, h, 100, score=90.0, rounds=2)
    ctrl.register_expert("new0", *NICHE, "owner:new0", eval_score=90)
    full_verify(ctrl, "new0", 100, score=90.0, rounds=1)
    m.settle_payments(0, {NICHE: 1000.0})
    ctrl.settle_payments(0, {NICHE: 1000.0})
    hist_rho, hist_ctrl = [], []
    for w in range(1, 8):
        r = m.route(w, 100)
        c = ctrl.route(w, 100)
        hist_rho.append(r["niches"][NICHE_KEY]["shares"]["new0"])
        hist_ctrl.append(c["niches"][NICHE_KEY]["shares"]["new0"])
        m.settle_payments(w, {NICHE: 1000.0})
        ctrl.settle_payments(w, {NICHE: 1000.0})
    assert abs(hist_rho[-1] - 0.10) < 1e-5
    assert hist_ctrl[-1] < hist_ctrl[0] and hist_ctrl[-1] < 0.05
    assert hist_rho[-1] > 2.0 * hist_ctrl[-1]

    # UCB split among two explorers: exact UCB formula from live state
    m2, _ = new_market()
    m2.begin_epoch(0)
    for i in range(4):
        h = f"est{i}"
        m2.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
        full_verify(m2, h, 100, score=90.0, rounds=2)
    m2.register_expert("expA", *NICHE, "owner:expA", eval_score=90)
    full_verify(m2, "expA", 100, score=90.0, rounds=1)  # 2 calls
    m2.register_expert("expB", *NICHE, "owner:expB", eval_score=90)
    r_b = m2.verify_round("expB", 100, scores=90.0)
    extra = m2.post_verify("expB", r_b["result_hash"], 91.0, r_b["assigned"][0], slot=103)
    assert extra["accepted"]
    m2.attest("expB", "node-a")
    m2.attest("expB", "node-b")
    eligible = [f"est{i}" for i in range(4)] + ["expA", "expB"]
    total_n = sum(m2.experts[h].verified_calls for h in eligible)
    ucb = {
        h: m2.experts[h].trust_points
        + m2.p.ucb_c * math.sqrt(math.log(total_n + 1.0) / (m2.experts[h].verified_calls + 1.0))
        for h in ("expA", "expB")
    }
    rep2 = m2.route(0, 100)
    niche2 = rep2["niches"][NICHE_KEY]
    assert sorted(niche2["explorers"]) == ["expA", "expB"]
    exp_a = 0.10 * ucb["expA"] / (ucb["expA"] + ucb["expB"])
    exp_b = 0.10 * ucb["expB"] / (ucb["expA"] + ucb["expB"])
    assert abs(niche2["shares"]["expA"] - exp_a) < 1e-6
    assert abs(niche2["shares"]["expB"] - exp_b) < 1e-6
    assert niche2["shares"]["expB"] > niche2["shares"]["expA"]
    return {
        "rho": m.p.rho,
        "exploration_allocated_window0": niche["exploration_allocated"],
        "newcomer_share_window0": round(niche["shares"]["new0"], 6),
        "established_share_each": round(est_shares[0], 6),
        "rho_newcomer_share_window7": round(hist_rho[-1], 6),
        "control_newcomer_share_window0": round(hist_ctrl[0], 6),
        "control_newcomer_share_window7": round(hist_ctrl[-1], 6),
        "control_starves_newcomer": hist_ctrl[-1] < 0.05,
        "ucb_constant_c": m2.p.ucb_c,
        "ucb_expA_expected": round(exp_a, 6),
        "ucb_expA_observed": round(niche2["shares"]["expA"], 6),
        "ucb_expB_expected": round(exp_b, 6),
        "ucb_expB_observed": round(niche2["shares"]["expB"], 6),
    }


def chk_s_max():
    m, _ = new_market()
    m.begin_epoch(0)
    for h in ("A", "B"):
        m.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
        full_verify(m, h, 100, score=90.0, rounds=2)
    rep = m.route(0, 100)
    niche = rep["niches"][NICHE_KEY]
    assert niche["capped"]
    assert abs(niche["shares"]["A"] - 0.25) < 1e-9
    assert abs(niche["shares"]["B"] - 0.25) < 1e-9
    assert abs(niche["routed"] - 0.50) < 1e-9
    assert abs(niche["unrouted_reserve"] - 0.50) < 1e-9
    m2, _ = new_market()
    m2.register_expert("Solo", *NICHE, "owner:solo", eval_score=95)
    full_verify(m2, "Solo", 100, score=95.0, rounds=2)
    rep2 = m2.route(0, 100)
    assert abs(rep2["routed"]["Solo"] - 0.25) < 1e-9
    assert abs(rep2["unrouted_total"] - 0.75) < 1e-9
    paid = m2.settle_payments(0, {NICHE: 1000.0})
    assert abs(paid["Solo"] - 250.0) < 1e-6
    return {
        "s_max": m.p.s_max,
        "two_experts": {"A": 0.25, "B": 0.25, "routed": 0.5, "unrouted_reserve": 0.5},
        "solo": {"routed": 0.25, "unrouted_reserve": 0.75},
        "max_share_observed": 0.25,
        "paid_on_routed_share_only": paid["Solo"],
    }


def chk_parasite_fork():
    ctrl, _ = new_market()
    ctrl.register_expert("P", *NICHE, "owner:p", eval_score=88)
    full_verify(ctrl, "P", 100, score=90.0)
    ctrl_rep = ctrl.route(0, 100)
    ctrl_total = ctrl_rep["niches"][NICHE_KEY]["routed"]
    ctrl_parent = ctrl_rep["niches"][NICHE_KEY]["shares"]["P"]

    m, _ = new_market()
    m.register_expert("P", *NICHE, "owner:p", eval_score=88)
    m.fork("P", "Parasite", owner="owner:par", eval_score=88.4, mutation="fork")
    assert not m.experts["Parasite"].incumbent
    assert m.experts["P"].superseded_by is None and m.experts["P"].incumbent
    full_verify(m, "P", 100, score=90.0)
    full_verify(m, "Parasite", 100, score=90.0)
    man = m.build_manifest(200)
    assert entry(man, "P")["canonical"] and entry(man, "Parasite")["canonical"]
    rep = m.route(0, 100)
    niche = rep["niches"][NICHE_KEY]
    s_p, s_par = niche["shares"]["P"], niche["shares"]["Parasite"]
    assert s_par <= s_p + 1e-12
    assert abs(s_par - s_p) < 1e-9
    assert niche["routed"] <= ctrl_total + 1e-9
    assert abs(niche["routed"] - ctrl_total) < 1e-9
    assert ctrl_parent > s_p
    paid = m.settle_payments(0, {NICHE: 1000.0})
    roy = m.lineage_royalties(0)
    assert abs(paid["Parasite"] - 125.0) < 1e-6 and abs(paid["P"] - 125.0) < 1e-6
    assert abs(roy["P"] - 125.0 * m.p.royalty_rate) < 1e-6
    assert m.fitness("Parasite", 0) <= m.fitness("P", 0) + 1e-12
    return {
        "delta": m.p.delta,
        "parent_eval": 88.0,
        "parasite_eval": 88.4,
        "parasite_displaced_parent": False,
        "parent_routed_share": s_p,
        "parasite_routed_share": s_par,
        "parasite_minus_parent_routed_share": round(s_par - s_p, 12),
        "control_parent_routed_share": ctrl_parent,
        "niche_routed_with_parasite": niche["routed"],
        "niche_routed_control": ctrl_total,
        "extra_niche_routing_from_parasite": round(niche["routed"] - ctrl_total, 12),
        "royalty_paid_to_parent": roy["P"],
        "parasite_gains_no_extra_routing_share": (s_par <= s_p) and (niche["routed"] <= ctrl_total + 1e-9),
    }


def chk_honest_fork_displaces():
    m, _ = new_market()
    m.register_expert("P", *NICHE, "owner:p", eval_score=88)
    m.fork("P", "Honest", owner="owner:h", eval_score=89.0, mutation="retrain")
    assert m.experts["Honest"].incumbent
    assert m.experts["P"].superseded_by == "Honest" and not m.experts["P"].incumbent
    full_verify(m, "P", 100, score=90.0)
    full_verify(m, "Honest", 100, score=92.0)
    man = m.build_manifest(200)
    assert entry(man, "Honest")["canonical"]
    p = entry(man, "P")
    assert p["listed"] and not p["canonical"] and "superseded" in p["reasons"]
    rep = m.route(0, 100)
    assert "Honest" in rep["routed"] and "P" not in rep["routed"]
    paid = m.settle_payments(0, {NICHE: 1000.0})
    assert "P" not in paid
    roy = m.lineage_royalties(0)
    assert abs(paid["Honest"] - 250.0) < 1e-6
    assert abs(roy["P"] - paid["Honest"] * m.p.royalty_rate) < 1e-6
    return {
        "delta": m.p.delta,
        "parent_eval": 88.0,
        "fork_eval": 89.0,
        "eval_gain": 1.0,
        "displaced": True,
        "parent_stays_listed": True,
        "parent_canonical": False,
        "parent_reasons": p["reasons"],
        "routed_after": rep["routed"],
        "royalty_to_parent": roy["P"],
    }


def chk_goodhart_rotation():
    m, _ = new_market()
    m.begin_epoch(0)
    m.register_expert("H", *NICHE, "owner:h", eval_score=90)
    m.register_expert("O", *NICHE, "owner:o", eval_score=95)
    full_verify(m, "H", 100, score=90.0)
    full_verify(m, "O", 100, score=95.0)
    man0 = m.build_manifest(200)
    assert entry(man0, "H")["canonical"] and entry(man0, "O")["canonical"]
    set_a = m.rotation.current_eval_set(100)
    set_b = m.rotation.current_eval_set(700)
    assert set_a != set_b
    man_rot = m.build_manifest(700)
    for h in ("H", "O"):
        ent = entry(man_rot, h)
        assert not ent["canonical"] and "no_result_cairn" in ent["reasons"]
    old_result = m.experts["H"].result_hashes[0]
    assigned_h = m.assign_verifiers(100, "H")
    stale = m.post_verify("H", old_result, 90.0, assigned_h[0], slot=700, eval_set=set_a)
    assert not stale["accepted"] and stale["reason"] == "stale_eval_set"
    assert m.route(0, 700)["routed"] == {}
    # fresh eval on rotated set B: H honest 90, O overfit true score 60
    m.post_result("H", 700, eval_score=90)
    m.post_result("O", 700, eval_score=60)
    rh = m.verify_round("H", 700, scores=90.0, submit_result=False)
    ro = m.verify_round("O", 700, scores=60.0, submit_result=False)
    assert all(v["accepted"] for v in rh["verifies"])
    assert all(v["accepted"] for v in ro["verifies"])
    man_b = m.build_manifest(760)
    assert "H" in man_b["canonical"]
    o = entry(man_b, "O")
    assert not o["canonical"] and "score_below_bar" in o["reasons"]
    assert o["verified_quality"] > 0.0
    rep = m.route(1, 760)
    assert "H" in rep["routed"] and "O" not in rep["routed"]
    return {
        "rotation_slots": m.p.eval_rotation_slots,
        "eval_set_before": set_a,
        "eval_set_after": set_b,
        "stale_verify_reason": stale["reason"],
        "canonical_after_rotation_before_reverify": [],
        "H_canonical_after_reverify": True,
        "O_canonical_after_reverify": False,
        "O_reasons": o["reasons"],
        "O_median_on_set_b": o["median_verify_score"],
        "O_verified_quality_retained": o["verified_quality"],
        "O_routed_share": rep["routed"].get("O", 0.0),
        "H_routed_share": rep["routed"].get("H"),
    }


def chk_verifier_slash():
    m, pubs = new_market()
    m.begin_epoch(0)
    m.register_expert("O", *NICHE, "owner:o", eval_score=60)
    m.bond_verifier("vk_colluder", 100.0, owner="owner:o", slot=1)
    rh = m.post_result("O", 700, eval_score=60)
    assigned = m.assign_verifiers(700, "O")
    assert len(assigned) == 2
    honest, bad = assigned[0], assigned[1]
    m.post_verify("O", rh, 60.0, honest, slot=700)
    bad_verify = m.post_verify("O", rh, 95.0, bad, slot=700)
    assert bad_verify["accepted"]
    m.attest("O", "node-a")
    m.attest("O", "node-b")
    man_bad = m.build_manifest(720)
    assert entry(man_bad, "O")["canonical"]  # inflated median 77.5 >= 70
    assert "O" in m.route(0, 720)["routed"]

    r_self = m.post_retract(bad_verify["hash"], pubkey=bad, slot=750, value=60.0)
    r_ins = m.post_retract(bad_verify["hash"], pubkey=honest, supporters=[honest], slot=750, value=60.0)
    r_col = m.post_retract(bad_verify["hash"], pubkey=honest,
                           supporters=[honest, "vk_colluder"], slot=750, value=60.0)
    r_exp = m.post_retract(bad_verify["hash"], pubkey=honest,
                           supporters=[honest, pubs[3]], slot=700 + 151, value=60.0)
    assert not r_self["accepted"]
    assert not r_ins["accepted"] and r_ins["reason"] == "insufficient_support"
    assert not r_col["accepted"] and r_col["reason"] == "insufficient_support"
    assert not r_exp["accepted"] and r_exp["reason"] == "retract_window_expired"

    third = [p for p in pubs if p not in (honest, bad)][0]
    stake_before = m.verifiers[bad].active_stake()
    upheld = m.post_retract(bad_verify["hash"], pubkey=honest,
                            supporters=[honest, third], slot=750, value=60.0)
    assert upheld["accepted"] and upheld["upheld"]
    assert upheld["verifier"] == bad
    assert abs(upheld["slash_amount"] - 50.0) < 1e-9
    assert abs(m.verifiers[bad].active_stake() - (stake_before - 50.0)) < 1e-9
    assert m.verifiers[bad].active_stake() < m.p.min_stake
    assert not m.cairn_meta[bad_verify["hash"]]["valid"]
    assert abs(m.verified_quality("O") - 0.25 * 0.60) < 1e-9
    assert len(m.slashes) == 1 and m.slashes[0]["verifier"] == bad
    man_after = m.build_manifest(760)
    o = entry(man_after, "O")
    assert not o["canonical"]
    for reason in ("upheld_retract", "score_below_bar", "verify_quorum_not_met"):
        assert reason in o["reasons"]
    assert "O" not in m.route(1, 760)["routed"]
    rh2 = m.post_result("O", 760, eval_score=60)
    r_slashed = m.post_verify("O", rh2, 60.0, bad, slot=760)
    assert not r_slashed["accepted"] and r_slashed["reason"] == "unstaked_verifier"
    return {
        "window_W": m.p.retract_window_slots,
        "k": m.p.k,
        "bad_verify_value": 95.0,
        "honest_value": 60.0,
        "inflated_median": 77.5,
        "canonical_under_attack": True,
        "retract_rejections": {
            "self_retract": r_self["reason"],
            "insufficient_support": r_ins["reason"],
            "owner_colluder_not_counted": r_col["reason"],
            "window_expired": r_exp["reason"],
        },
        "upheld": True,
        "bad_verifier": bad,
        "slash_amount": upheld["slash_amount"],
        "bad_verifier_stake_before": stake_before,
        "bad_verifier_stake_after": m.verifiers[bad].active_stake(),
        "invalidated_verify": bad_verify["hash"][:16],
        "trust_after_recompute": round(m.verified_quality("O"), 6),
        "O_reasons_after": o["reasons"],
        "O_routed_after": 0.0,
        "slashed_verifier_cannot_verify": r_slashed["reason"],
    }


def chk_collusion_seeded():
    m, pubs = new_market()
    m.bond_verifier("vk_ring", 100.0, owner="owner:ring", slot=1)
    m.register_expert("R", *NICHE, "owner:ring", eval_score=90)
    a1 = m.assign_verifiers(100, "R")
    a2 = m.assign_verifiers(100, "R")
    assert a1 == a2 and len(a1) == 2
    assert "vk_ring" not in a1
    sets = {tuple(m.assign_verifiers(s, "R")) for s in range(100, 112)}
    assert len(sets) > 1
    m.set_slot_hash(100, "11" * 32)
    h1 = m.assign_verifiers(100, "R")
    m.set_slot_hash(100, "22" * 32)
    h2 = m.assign_verifiers(100, "R")
    assert h1 != h2
    rh = m.post_result("R", 100)
    res = m.post_verify("R", rh, 95.0, "vk_ring", slot=100)
    assert not res["accepted"] and res["reason"] == "same_owner_collusion"

    m2, _ = new_market(n_verifiers=0)
    m2.bond_verifier("r1", 100.0, owner="owner:ring", slot=1)
    m2.bond_verifier("r2", 100.0, owner="owner:ring", slot=1)
    m2.bond_verifier("honest0", 100.0, owner="owner:h0", slot=1)
    m2.register_expert("E", *NICHE, "owner:ring", eval_score=90)
    assigned = m2.assign_verifiers(100, "E")
    assert assigned == ["honest0"]
    rh2 = m2.post_result("E", 100)
    assert m2.post_verify("E", rh2, 90.0, "honest0", slot=100)["accepted"]
    ring_res = {ring: m2.post_verify("E", rh2, 99.0, ring, slot=100) for ring in ("r1", "r2")}
    assert all(not r["accepted"] and r["reason"] == "same_owner_collusion" for r in ring_res.values())
    m2.attest("E", "node-a")
    m2.attest("E", "node-b")
    man = m2.build_manifest(200)
    e = entry(man, "E")
    assert not e["canonical"] and "verify_quorum_not_met" in e["reasons"]
    assert "E" not in m2.route(0, 200)["routed"]
    return {
        "k": m.p.k,
        "distinct_assignments_over_12_slots": len(sets),
        "assignment_deterministic": a1 == a2,
        "ring_verifier_never_assigned": "vk_ring" not in a1,
        "slot_hash_seeded": {"slot_hash_11": h1, "slot_hash_22": h2, "differ": h1 != h2},
        "ring_verify_reason": res["reason"],
        "ring_only_pool_assigned": assigned,
        "quorum_with_ring": e["distinct_verifiers"],
        "ring_expert_canonical": e["canonical"],
        "ring_expert_reasons": e["reasons"],
        "ring_expert_routed": 0.0,
    }


def chk_sybil():
    m, pubs = new_market()
    m.begin_epoch(0)
    m.register_expert("E", *NICHE, "owner:e", eval_score=90)
    rh = m.post_result("E", 100)
    m.register_verifier("syb0", owner="owner:syb0")
    r_unstaked = m.post_verify("E", rh, 100.0, "syb0", slot=100)
    assert not r_unstaked["accepted"] and r_unstaked["reason"] == "unstaked_verifier"
    anon = {
        "schema": SCHEMA_CAIRN, "kind": "verify", "task": "E", "prev": rh, "slot": 100,
        "body": sha256_hex("anon"),
        "score": {"value": 100.0, "eval_set": m.rotation.current_eval_set(100)},
        "expert": "E", "pubkey": "anon:key0", "pow_bits": 8, "nonce": 0,
    }
    r_anon = m.ingest_cairn(anon)
    assert not r_anon["accepted"] and r_anon["reason"] == "insufficient_pow"
    assigned = m.assign_verifiers(100, "E")
    sealed = seal_cairn({
        "schema": SCHEMA_CAIRN, "kind": "verify", "task": "E", "prev": rh, "slot": 100,
        "body": sha256_hex("badpow"),
        "score": {"value": 100.0, "eval_set": m.rotation.current_eval_set(100)},
        "expert": "E", "pubkey": assigned[0],
    }, m.p.pow_bits_staked)
    content = sha256_hex(canonical_json({k: v for k, v in sealed.items() if k not in ("nonce", "pow_bits")}))
    bad_nonce = next(n for n in range(1000) if not pow_ok(content, n, m.p.pow_bits_staked))
    sealed["nonce"] = bad_nonce
    r_badpow = m.ingest_cairn(sealed)
    assert not r_badpow["accepted"] and r_badpow["reason"] == "bad_pow"
    assert m.verified_quality("E") == 0.0
    # PoW mining (results/claims) never raises trust
    n_before = len(m.cairns)
    for k in range(6):
        m.post_result("E", 120 + k, eval_score=99)
    assert len(m.cairns) > n_before
    assert m.verified_quality("E") == 0.0 and m.experts["E"].verified_calls == 0
    # stake only enters via a fresh bond cairn
    assert not m.ingest_cairn({"kind": "tip", "to": "syb0", "amount": 9999})["accepted"]
    assert m.verifiers["syb0"].stake == 0.0
    b = m.bond_verifier("syb0", 100.0, owner="owner:syb0", slot=1)
    assert b["accepted"] and m.verifiers["syb0"].stake == 100.0
    # staking a sybil crowd changes neither trust nor routing
    m.register_expert("E2", *NICHE, "owner:e2", eval_score=90)
    full_verify(m, "E2", 100, score=90.0)
    m.attest("E", "node-a")
    m.attest("E", "node-b")
    full_verify(m, "E", 100, score=90.0)
    route_before = m.route(0, 100)
    q_before = m.verified_quality("E")
    for i in range(10):
        m.bond_verifier(f"syb_crowd{i}", 10_000.0, owner=f"owner:crowd{i}", slot=1)
    route_after = m.route(0, 100)
    assert m.verified_quality("E") == q_before
    assert route_before["routed"] == route_after["routed"]
    cost = m.sybil_cost(10)
    assert cost["min_stake_total"] == 1000.0 and not cost["weight_proof"]
    m.register_expert("Cheap", *NICHE, "owner:cheap", eval_score=20)
    full_verify(m, "Cheap", 100, score=20.0, rounds=2)
    assert m.verified_quality("Cheap") <= 0.20 + 1e-9
    assert not entry(m.build_manifest(200), "Cheap")["canonical"]
    return {
        "unstaked_verify_reason": r_unstaked["reason"],
        "anonymous_8bit_pow_reason": r_anon["reason"],
        "bad_pow_reason": r_badpow["reason"],
        "pow_mined_result_cairns": 6,
        "quality_after_mining": 0.0,
        "old_tip_accepted": False,
        "bond_via_cairn_stake": m.verifiers["syb0"].stake,
        "sybil_crowd": 10,
        "quality_before_crowd": round(q_before, 6),
        "quality_after_crowd": round(m.verified_quality("E"), 6),
        "routing_unchanged_by_stake": route_before["routed"] == route_after["routed"],
        "sybil_cost_10_keys": cost,
        "cheap_expert_quality": round(m.verified_quality("Cheap"), 6),
        "cheap_expert_canonical": False,
        "weight_proof": False,
    }


def chk_monoculture():
    m, _ = new_market()
    m.begin_epoch(0)
    base = behavior_from_hash("seed:clone-archetype")
    clones = ["C1", "C2", "C3", "C4"]
    for i, h in enumerate(clones):
        m.register_expert(h, *NICHE, f"owner:{h}", eval_score=90,
                          behavior=perturb_behavior(base, f"noise-{i}", eps=0.002))
        full_verify(m, h, 100, score=90.0)
    div = m.niche_diversity(*NICHE)
    assert div["monoculture"] and div["mean_pairwise_distance"] < m.p.diversity_min
    man = m.build_manifest(200)
    for h in clones:
        ent = entry(man, h)
        assert not ent["canonical"] and "monoculture" in ent["reasons"]
    assert man["canonical"] == []
    assert m.route(0, 200)["routed"] == {}
    m.register_expert("Diverse", *NICHE, "owner:div", eval_score=88)
    full_verify(m, "Diverse", 100, score=88.0)
    div2 = m.niche_diversity(*NICHE)
    assert not div2["monoculture"] and div2["mean_pairwise_distance"] >= m.p.diversity_min
    man2 = m.build_manifest(200)
    for h in clones + ["Diverse"]:
        assert h in man2["canonical"]
    routed2 = m.route(0, 200)["routed"]
    assert len(routed2) > 0
    # two near-identical experts are below the minimum niche size
    ms, _ = new_market()
    ms.register_expert("P", *NICHE, "owner:p", eval_score=88)
    ms.fork("P", "Par", owner="owner:par", eval_score=88.1)
    full_verify(ms, "P", 100, score=90.0)
    full_verify(ms, "Par", 100, score=90.0)
    assert not ms.niche_diversity(*NICHE)["monoculture"]
    md, _ = new_market()
    for i in range(3):
        h = f"div{i}"
        md.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
        full_verify(md, h, 100, score=90.0)
    assert sorted(md.build_manifest(200)["canonical"]) == ["div0", "div1", "div2"]
    return {
        "diversity_min": m.p.diversity_min,
        "diversity_min_niche_size": m.p.diversity_min_niche_size,
        "clone_niche_n": div["n"],
        "clone_mean_pairwise_distance": div["mean_pairwise_distance"],
        "clone_niche_monoculture": True,
        "clones_canonical": 0,
        "clones_routed": 0.0,
        "after_diverse_entrant_n": div2["n"],
        "after_diverse_entrant_distance": div2["mean_pairwise_distance"],
        "after_diverse_entrant_monoculture": False,
        "after_diverse_entrant_canonical": len(man2["canonical"]),
        "two_similar_experts_below_min_size": True,
        "diverse_niche_canonical": 3,
    }


def chk_general_set():
    m, _ = new_market(general_baseline=72.0)
    m.begin_epoch(0)
    m.register_expert("Good", *NICHE, "owner:g", eval_score=92, general_score=72.0)
    m.register_expert("Regressed", *NICHE, "owner:r", eval_score=95, general_score=70.0)
    boundary = 72.0 * (1.0 - 0.02)
    m.register_expert("Boundary", "ftl", "base-other", "owner:b", eval_score=90, general_score=boundary)
    for h in ("Good", "Regressed", "Boundary"):
        full_verify(m, h, 100, score=92.0)
    man = m.build_manifest(200)
    assert entry(man, "Good")["canonical"]
    bad = entry(man, "Regressed")
    assert not bad["canonical"] and "general_set_regression" in bad["reasons"]
    assert entry(man, "Boundary")["canonical"]
    rep = m.route(0, 200)
    assert "Good" in rep["routed"] and "Regressed" not in rep["routed"]
    m.fork("Good", "GoodFork", owner="owner:gf", eval_score=93.5)
    assert m.experts["GoodFork"].general_score == 72.0
    return {
        "general_baseline": 72.0,
        "general_tol": m.p.general_tol,
        "floor": round(boundary, 4),
        "Good": {"domain": 92.0, "general": 72.0, "canonical": True},
        "Regressed": {"domain": 95.0, "general": 70.0, "canonical": False, "reasons": bad["reasons"]},
        "Boundary": {"domain": 90.0, "general": round(boundary, 4), "canonical": True},
        "Regressed_routed": rep["routed"].get("Regressed", 0.0),
        "fork_inherits_general_score": 72.0,
    }


def chk_first_test_addon():
    """SPEC §14 first-test add-on: rho=10%, delta=1 eval point, one deliberate
    parasite fork gains no routing share over its parent."""
    p = FitnessParams()
    assert p.rho == 0.10 and p.delta == 1.0 and p.s_max == 0.25
    # reuse the three mechanical scenarios in one concise aggregate
    ctrl, _ = new_market()
    ctrl.register_expert("P", *NICHE, "owner:p", eval_score=88)
    full_verify(ctrl, "P", 100, score=90.0)
    ctrl_routed = ctrl.route(0, 100)["niches"][NICHE_KEY]
    m, _ = new_market()
    m.register_expert("P", *NICHE, "owner:p", eval_score=88)
    m.fork("P", "Parasite", owner="owner:par", eval_score=88.5)
    full_verify(m, "P", 100, score=90.0)
    full_verify(m, "Parasite", 100, score=90.0)
    niche = m.route(0, 100)["niches"][NICHE_KEY]
    gain = niche["shares"]["Parasite"] - niche["shares"]["P"]
    extra = niche["routed"] - ctrl_routed["routed"]
    # rho measured on a fresh 4 established + 1 newcomer niche
    m2, _ = new_market()
    m2.begin_epoch(0)
    for i in range(4):
        h = f"est{i}"
        m2.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
        full_verify(m2, h, 100, score=90.0, rounds=2)
    m2.register_expert("new0", *NICHE, "owner:new0", eval_score=90)
    full_verify(m2, "new0", 100, score=90.0)
    niche2 = m2.route(0, 100)["niches"][NICHE_KEY]
    assert abs(niche2["exploration_allocated"] - 0.10) < 1e-9
    assert gain <= 1e-12 and extra <= 1e-9
    return {
        "rho": p.rho,
        "rho_measured": niche2["exploration_allocated"],
        "delta_eval_points": p.delta,
        "s_max": p.s_max,
        "parasite_eval_gain_over_parent": 0.5,
        "parasite_routing_share_gain_over_parent": round(gain, 12),
        "parasite_niche_extra_routed": round(extra, 12),
        "parasite_gains_no_extra_routing_share": gain <= 1e-12 and extra <= 1e-9,
    }


def chk_manifest_terms():
    m, _ = new_market()
    m.register_expert("E1", *NICHE, "owner:e1", eval_score=90)
    full_verify(m, "E1", 100, score=90.0)
    man_a = m.build_manifest(200)
    man_b = m.build_manifest(200)
    assert man_a == man_b
    assert man_a["schema"] == SCHEMA_MANIFEST and man_a["f_version"] == F_VERSION
    assert man_a["slot"] == 200 and "eval_set" in man_a and "params" in man_a
    e = entry(man_a, "E1")
    for fld in ("expert_hash", "domain", "pool", "niche", "parent", "lineage", "listed",
                "canonical", "reasons", "verified_quality", "verified_calls",
                "median_verify_score", "distinct_verifiers", "attesters", "dead", "revivable"):
        assert fld in e, fld
    assert "ftl/base-qwen" in man_a["niches"]
    assert "diversity" in man_a["niches"]["ftl/base-qwen"]
    m.record_paid_routed("E1", 100.0, 0)
    m.lineage_royalties(0)
    summary = m.summary()
    assert summary["schema"] == SCHEMA_FITNESS
    json.dumps(summary, sort_keys=True)
    pc = "abc"
    while pow_ok(pc, solve_pow(pc, 8), 9):
        pc += "!"
    assert pow_ok(pc, solve_pow(pc, 8), 8) and not pow_ok(pc, solve_pow(pc, 8), 9)
    # receipt round-trip
    rcpt = m.record_receipt({
        "schema": "holoio/receipt/1", "expert": "E1", "window": 0,
        "payment": {"amount": 25.0, "payer": "buyer:1"}, "verification": None,
    })
    assert rcpt["payment_recorded"] == 25.0
    return {
        "manifest_schema": man_a["schema"],
        "f_version": man_a["f_version"],
        "manifest_fields": sorted(e.keys())[:12],
        "manifest_deterministic": man_a == man_b,
        "summary_schema": summary["schema"],
        "pow_real": True,
        "receipt_schema": rcpt["schema"],
    }


CHECKS = [
    ("fitness_formula_quality_times_demand_share", chk_fitness_formula),
    ("payment_never_changes_verified_quality", chk_payment_never_changes_quality),
    ("zero_verified_quality_unroutable_whatever_it_earns", chk_zero_quality_unroutable),
    ("trust_ema_from_verify_cairns_only", chk_trust_ema_verify_only),
    ("darwinian_lineage_parent_pointers", chk_lineage),
    ("lineage_royalties_flow_up", chk_royalties),
    ("death_decay_to_zero_stays_listed_revivable", chk_death_revival),
    ("niche_per_domain_pool_demand_share_isolated", chk_niche),
    ("exploration_budget_rho_10pct_ucb", chk_exploration_rho_ucb),
    ("s_max_25pct_cap", chk_s_max),
    ("parasite_fork_no_extra_routing_share", chk_parasite_fork),
    ("honest_fork_beats_parent_by_delta_displaces", chk_honest_fork_displaces),
    ("goodhart_eval_rotation_blocks_overfit", chk_goodhart_rotation),
    ("verifier_slash_on_upheld_retract", chk_verifier_slash),
    ("collusion_k_distinct_staked_verifiers_seeded_slot_hash", chk_collusion_seeded),
    ("sybil_stake_pow_not_weight_proof", chk_sybil),
    ("monoculture_diversity_manifest_condition", chk_monoculture),
    ("general_set_regression_blocks_canonical", chk_general_set),
    ("first_test_addon_rho_10_delta_1_parasite_fork", chk_first_test_addon),
    ("manifest_receipt_cairn_verify_terms_emitted", chk_manifest_terms),
]


def run() -> dict:
    t0 = time.time()
    checks: dict[str, dict] = {}
    for name, fn in CHECKS:
        try:
            detail = fn()
            checks[name] = {"ok": True, "detail": detail}
        except Exception as exc:  # keep going so evidence shows every failure
            import traceback
            checks[name] = {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            }
    passed = sum(1 for c in checks.values() if c["ok"])
    total = len(checks)
    p = FitnessParams()
    out = {
        "schema": "holoio/fitness_sim/1",
        "spec": "SPEC v0.7 §14 + §6",
        "worker": "w28_fitness",
        "f_version": F_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_s": round(time.time() - t0, 4),
        "params": {
            "rho": p.rho,
            "s_max": p.s_max,
            "delta": p.delta,
            "k": p.k,
            "ema_alpha": p.ema_alpha,
            "domain_bar": p.domain_bar,
            "n_death_epochs": p.n_death_epochs,
            "royalty_rate": p.royalty_rate,
            "ucb_c": p.ucb_c,
            "explorer_max_verified_calls": p.explorer_max_verified_calls,
            "min_stake": p.min_stake,
            "slash_rate": p.slash_rate,
            "pow_bits_staked": p.pow_bits_staked,
            "pow_bits_unstaked": p.pow_bits_unstaked,
            "diversity_min": p.diversity_min,
            "diversity_min_niche_size": p.diversity_min_niche_size,
            "general_tol": p.general_tol,
            "eval_rotation_slots": p.eval_rotation_slots,
            "retract_window_slots": p.retract_window_slots,
            "min_attesters": p.min_attesters,
        },
        "checks": checks,
        "checks_passed": passed,
        "checks_total": total,
        "all_checks_true": passed == total,
        "failed": [name for name, c in checks.items() if not c["ok"]],
    }
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SPEC v0.7 §14 fitness market simulation")
    ap.add_argument("--out", default=str(ROOT / "results" / "fitness_sim.json"))
    args = ap.parse_args(argv)
    result = run()
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n")
    print(json.dumps({
        "out": str(out_path),
        "all_checks_true": result["all_checks_true"],
        "checks_passed": result["checks_passed"],
        "checks_total": result["checks_total"],
        "failed": result["failed"],
        "elapsed_s": result["elapsed_s"],
    }, indent=2))
    return 0 if result["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
