"""Tests for SPEC v0.7 §14 + §6 market fitness (swarm/fitness.py).

Run:  python -m unittest tests.test_swarm_fitness -v
"""
from __future__ import annotations

import json
import math
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.fitness import (  # noqa: E402
    F_VERSION,
    SCHEMA_CAIRN,
    SCHEMA_MANIFEST,
    EvalSet,
    FitnessParams,
    Market,
    behavior_from_hash,
    cairn_hash,
    canonical_json,
    cosine_distance,
    mock_slot_hash,
    perturb_behavior,
    pow_ok,
    seal_cairn,
    sha256_hex,
    solve_pow,
)

NICHE = ("ftl", "base-qwen")
NICHE_KEY = "ftl/base-qwen"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def setup_market(params: FitnessParams | None = None, n_verifiers: int = 5, **kw) -> tuple[Market, list[str]]:
    m = Market(params=params, **kw)
    pubs = []
    for i in range(n_verifiers):
        pk = f"vk{i}"
        res = m.bond_verifier(pk, 100.0, owner=f"owner:{pk}", slot=1)
        assert res["accepted"], res
        pubs.append(pk)
    return m, pubs


def full_verify(
    m: Market,
    expert: str,
    slot: int = 100,
    score: float | dict | None = None,
    rounds: int = 1,
    slot_step: int = 5,
    attest: bool = True,
) -> None:
    """Run ``rounds`` verification rounds (result + k assigned verifies each)."""
    for r in range(rounds):
        res = m.verify_round(expert, slot + r * slot_step, scores=score)
        assert res["assigned"] and all(v["accepted"] for v in res["verifies"]), res
    if attest:
        m.attest(expert, "node-a")
        m.attest(expert, "node-b")


def expert_entry(manifest: dict, expert_hash: str) -> dict:
    for e in manifest["experts"]:
        if e["expert_hash"] == expert_hash:
            return e
    raise KeyError(expert_hash)


# --------------------------------------------------------------------------- #
# 1. core formula + hard payment/truth separation
# --------------------------------------------------------------------------- #
class TestFitnessCore(unittest.TestCase):
    def test_fitness_formula_quality_times_demand_share(self):
        m, _ = setup_market()
        m.register_expert("E1", *NICHE, "owner:e1", eval_score=90)
        full_verify(m, "E1", 100)
        q = m.verified_quality("E1")
        # k=2 assigned verifiers -> two EMA updates from zero
        self.assertAlmostEqual(q, (1.0 - 0.75 ** 2) * 90 / 100.0, places=9)
        self.assertGreater(q, 0.0)

        m.record_paid_routed("E1", 4000.0, 0)
        ds = m.demand_share("E1", 0)
        self.assertEqual(ds, 1.0)
        self.assertAlmostEqual(m.fitness("E1", 0), q * ds, places=12)
        self.assertAlmostEqual(m.fitness("E1", 0), q, places=12)

        # second expert in the same niche splits demand_share
        m.register_expert("E2", *NICHE, "owner:e2", eval_score=90)
        full_verify(m, "E2", 100)
        m.record_paid_routed("E2", 1000.0, 0)
        self.assertAlmostEqual(m.demand_share("E1", 0), 4000.0 / 5000.0, places=12)
        self.assertAlmostEqual(m.demand_share("E2", 0), 1000.0 / 5000.0, places=12)
        self.assertAlmostEqual(
            m.fitness("E1", 0), m.verified_quality("E1") * m.demand_share("E1", 0), places=12
        )
        # windows are separate
        self.assertEqual(m.demand_share("E1", 1), 0.0)
        self.assertEqual(m.fitness("E1", 1), 0.0)

    def test_payment_never_changes_verified_quality(self):
        m, pubs = setup_market()
        m.register_expert("E1", *NICHE, "owner:e1", eval_score=90)
        full_verify(m, "E1", 100)
        q0 = m.verified_quality("E1")
        trust0 = m.experts["E1"].trust_points
        calls0 = m.experts["E1"].verified_calls

        # huge paid routed weight: allocation only
        for w in range(6):
            m.record_paid_routed("E1", 10_000_000.0, w)
        self.assertEqual(m.verified_quality("E1"), q0)
        self.assertEqual(m.experts["E1"].trust_points, trust0)
        self.assertEqual(m.experts["E1"].verified_calls, calls0)

        # receipt with a payment and no verification: trust unchanged
        r1 = m.record_receipt(
            {
                "schema": "holoio/receipt/1",
                "expert": "E1",
                "window": 0,
                "slot": 150,
                "payment": {"amount": 5_000_000.0, "payer": "buyer:whale"},
                "verification": None,
            }
        )
        self.assertEqual(r1["payment_recorded"], 5_000_000.0)
        self.assertFalse(r1["verify_accepted"])
        self.assertEqual(m.verified_quality("E1"), q0)

        # receipt with a bogus "verification" blob claiming 100 points: ignored
        r2 = m.record_receipt(
            {
                "schema": "holoio/receipt/1",
                "expert": "E1",
                "window": 0,
                "slot": 150,
                "payment": {"amount": 1.0, "payer": "buyer:whale"},
                "verification": {"kind": "verify", "score": {"value": 100.0, "eval_set": "x"}},
            }
        )
        self.assertFalse(r2["verify_accepted"])
        self.assertEqual(r2["verify_reason"], "not_cairn")
        self.assertEqual(m.verified_quality("E1"), q0)

        # receipt referencing a real verify cairn is ingested on the cairn's
        # merits (truth), never on the payment field
        m.register_expert("E2", *NICHE, "owner:e2", eval_score=90)
        rh = m.post_result("E2", 100)
        assigned = m.assign_verifiers(100, "E2")
        cairn = seal_cairn(
            {
                "schema": SCHEMA_CAIRN,
                "kind": "verify",
                "task": "E2",
                "prev": rh,
                "slot": 100,
                "body": sha256_hex("real-payload"),
                "score": {"value": 80.0, "eval_set": m.rotation.current_eval_set(100)},
                "expert": "E2",
                "pubkey": assigned[0],
            },
            m.p.pow_bits_staked,
        )
        r3 = m.record_receipt(
            {
                "schema": "holoio/receipt/1",
                "expert": "E2",
                "window": 1,
                "payment": {"amount": 9_999.0, "payer": "buyer"},
                "verification": cairn,
            }
        )
        self.assertTrue(r3["verify_accepted"])
        self.assertAlmostEqual(m.verified_quality("E2"), 0.25 * 0.80, places=9)
        # E1 untouched
        self.assertEqual(m.verified_quality("E1"), q0)

    def test_zero_verified_quality_unroutable_whatever_it_earns(self):
        m, _ = setup_market()
        m.register_expert("Earn", *NICHE, "owner:earn", eval_score=95)
        # result cairn alone (no verify) counts for nothing and moves no trust
        rh = m.post_result("Earn", 100)
        self.assertTrue(rh)
        self.assertEqual(m.verified_quality("Earn"), 0.0)
        m.record_paid_routed("Earn", 1_000_000.0, 0)
        self.assertEqual(m.demand_share("Earn", 0), 1.0)
        self.assertEqual(m.fitness("Earn", 0), 0.0)
        man = m.build_manifest(200)
        entry = expert_entry(man, "Earn")
        self.assertFalse(entry["canonical"])
        self.assertIn("verify_quorum_not_met", entry["reasons"])
        self.assertFalse(m.is_routable("Earn", 200))
        rep = m.route(0, 200)
        self.assertNotIn("Earn", rep["routed"])
        self.assertEqual(rep["unrouted_total"], 1.0)  # whole niche budget unrouted

        # a verify scoring 0 leaves trust at zero -> still unroutable
        assigned = m.assign_verifiers(100, "Earn")
        for pk in assigned:
            m.post_verify("Earn", rh, 0.0, pk, slot=100)
        self.assertEqual(m.verified_quality("Earn"), 0.0)
        m.attest("Earn", "node-a")
        m.attest("Earn", "node-b")
        self.assertFalse(m.is_routable("Earn", 200))
        self.assertNotIn("Earn", m.route(1, 200)["routed"])


# --------------------------------------------------------------------------- #
# 2. trust EMA from verify cairns only
# --------------------------------------------------------------------------- #
class TestTrustCairns(unittest.TestCase):
    def test_trust_ema_only_from_verify_cairns(self):
        m, pubs = setup_market()
        m.register_expert("E1", *NICHE, "owner:e1", eval_score=90)
        rh = m.post_result("E1", 100)
        self.assertEqual(m.verified_quality("E1"), 0.0)
        assigned = m.assign_verifiers(100, "E1")
        self.assertEqual(len(assigned), 2)

        # legacy vouch / tip posts never count
        for legacy in (
            {"kind": "vouch", "vouched": "E1", "score": {"value": 100.0}},
            {"kind": "tip", "to": "E1", "amount": 500},
            {"schema": "qwg/cairn/0", "kind": "verify", "task": "E1", "prev": rh, "slot": 100, "body": "x",
             "score": {"value": 100.0, "eval_set": m.rotation.current_eval_set(100)}, "pubkey": pubs[0]},
        ):
            res = m.ingest_cairn(legacy)
            self.assertFalse(res["accepted"])
            self.assertEqual(res["reason"], "not_cairn")
        self.assertEqual(m.verified_quality("E1"), 0.0)

        # a valid but inert claim/handoff cairn moves no trust
        claim = seal_cairn(
            {"schema": SCHEMA_CAIRN, "kind": "claim", "task": "E1", "prev": "", "slot": 100,
             "body": sha256_hex("claim"), "pubkey": pubs[0]},
            m.p.pow_bits_staked,
        )
        self.assertTrue(m.ingest_cairn(claim)["accepted"])
        self.assertEqual(m.verified_quality("E1"), 0.0)

        # verify #1 (pubkey A): EMA from 0
        r1 = m.post_verify("E1", rh, 80.0, assigned[0], slot=100)
        self.assertTrue(r1["accepted"])
        q1 = m.verified_quality("E1")
        self.assertAlmostEqual(q1, 0.25 * 0.80, places=9)
        # verify #2 (pubkey B, different value): EMA update
        r2 = m.post_verify("E1", rh, 60.0, assigned[1], slot=101)
        self.assertTrue(r2["accepted"])
        q2 = m.verified_quality("E1")
        self.assertAlmostEqual(q2, 0.75 * q1 + 0.25 * 0.60, places=9)
        self.assertEqual(m.experts["E1"].verified_calls, 2)

        # median 70 == bar -> canonical once attested
        m.attest("E1", "node-a")
        m.attest("E1", "node-b")
        man = m.build_manifest(200)
        self.assertIn("E1", man["canonical"])
        self.assertAlmostEqual(expert_entry(man, "E1")["median_verify_score"], 70.0)

        # non-assigned staked verifier is rejected
        other = [p for p in pubs if p not in assigned]
        if other:
            res = m.post_verify("E1", rh, 100.0, other[0], slot=102)
            self.assertFalse(res["accepted"])
            self.assertEqual(res["reason"], "not_assigned")

        # duplicate verify cairn rejected
        dup = m.post_verify("E1", rh, 80.0, assigned[0], slot=100)
        self.assertEqual(dup["reason"], "duplicate")

    def test_failing_verify_blocks_bar(self):
        m, _ = setup_market()
        m.register_expert("Low", *NICHE, "owner:low", eval_score=40)
        full_verify(m, "Low", 100, score=40.0, rounds=2)
        self.assertGreater(m.verified_quality("Low"), 0.0)
        man = m.build_manifest(200)
        entry = expert_entry(man, "Low")
        self.assertFalse(entry["canonical"])
        self.assertIn("score_below_bar", entry["reasons"])
        self.assertNotIn("Low", man["canonical"])


# --------------------------------------------------------------------------- #
# 3. Darwinian mechanics: lineage, royalties
# --------------------------------------------------------------------------- #
class TestDarwinian(unittest.TestCase):
    def test_lineage_parent_pointers(self):
        m, _ = setup_market()
        m.register_expert("R", *NICHE, "owner:r", eval_score=80)
        m.fork("R", "F", owner="owner:f", eval_score=80.4, mutation="retrain")
        self.assertEqual(m.experts["F"].parent, "R")
        self.assertEqual(m.experts["F"].lineage_depth, 1)
        self.assertFalse(m.experts["F"].incumbent)  # 0.4 < delta 1.0 shares niche
        self.assertEqual(m.experts["F"].shares_with, "R")
        self.assertIn("F", m.experts["R"].children)
        self.assertEqual(m.lineage("F"), ["F", "R"])
        # delta boundary: exactly +1.0 displaces
        m.fork("F", "G", owner="owner:g", eval_score=81.4, mutation="retrain")
        self.assertEqual(m.experts["G"].parent, "F")
        self.assertEqual(m.experts["G"].lineage_depth, 2)
        self.assertTrue(m.experts["G"].incumbent)  # F+1.0 = 81.4 >= 80.4 + 1.0
        self.assertEqual(m.experts["F"].superseded_by, "G")
        self.assertEqual(m.lineage("G"), ["G", "F", "R"])
        # every expert stays listed forever (nothing deleted)
        self.assertTrue(all(e.listed for e in m.experts.values()))
        # forks must stay in the parent niche; new base model = new pool no parent
        with self.assertRaises(ValueError):
            m.register_expert("Bad", "other-domain", "base-qwen", "owner:bad", parent="R")
        with self.assertRaises(ValueError):
            m.register_expert("Bad2", *NICHE, "owner:bad", parent="missing-parent")
        m.register_expert("NewBase", "ftl", "base-other", "owner:nb", eval_score=70)
        self.assertIsNone(m.experts["NewBase"].parent)
        self.assertEqual(m.experts["NewBase"].pool, "base-other")
        self.assertTrue(m.experts["NewBase"].incumbent)

    def test_lineage_royalties_flow_up(self):
        m, _ = setup_market()
        m.register_expert("R", *NICHE, "owner:r", eval_score=80)
        m.fork("R", "F", owner="owner:f", eval_score=80.2)   # non-displacing
        m.fork("F", "G", owner="owner:g", eval_score=80.3)   # shares root R's slot
        self.assertEqual(m.lineage("G"), ["G", "F", "R"])
        m.record_paid_routed("G", 1000.0, 0)
        roy = m.lineage_royalties(0)
        self.assertAlmostEqual(roy["F"], 100.0, places=6)   # 10% to parent
        self.assertAlmostEqual(roy["R"], 10.0, places=6)    # 1% to grandparent
        self.assertNotIn("G", roy)
        # royalties are not routed weight and never touch trust
        self.assertEqual(m.verified_quality("R"), 0.0)
        self.assertEqual(m.verified_quality("F"), 0.0)
        self.assertEqual(m.paid_weight[0]["G"], 1000.0)

    def test_death_decay_to_zero_stays_listed_revivable(self):
        params = FitnessParams(n_death_epochs=3)
        m, _ = setup_market(params)
        m.begin_epoch(0)
        m.register_expert("E", *NICHE, "owner:e", eval_score=90)
        full_verify(m, "E", 100)
        self.assertIn("E", m.build_manifest(120)["canonical"])

        e = m.experts["E"]
        m.end_epoch(0)
        self.assertEqual(e.idle_epochs, 0)
        self.assertEqual(e.decay_weight, 1.0)
        self.assertFalse(e.dead)

        expected = {1: 2.0 / 3.0, 2: 1.0 / 3.0, 3: 0.0}
        for ep in (1, 2, 3):
            m.begin_epoch(ep)
            out = m.end_epoch(ep)
            self.assertAlmostEqual(e.decay_weight, expected[ep], places=9)
            self.assertEqual(out["E"]["listed"], True)
        self.assertTrue(e.dead)
        self.assertTrue(e.listed)
        self.assertEqual(e.decay_weight, 0.0)

        # dead: weight 0, not routed, not canonical, but still listed/revivable
        man = m.build_manifest(130)  # same eval rotation window as slot 100
        entry = expert_entry(man, "E")
        self.assertFalse(entry["canonical"])
        self.assertIn("dead_decayed", entry["reasons"])
        self.assertTrue(entry["listed"])
        self.assertTrue(entry["revivable"])
        self.assertIn("E", man["listed"])
        rep = m.route(3, 130)
        self.assertNotIn("E", rep["routed"])
        self.assertEqual(rep["unrouted_total"], 1.0)
        # even paid demand cannot route a dead expert
        m.record_paid_routed("E", 9999.0, 3)
        self.assertEqual(m.fitness("E", 3), m.verified_quality("E") * 1.0)
        self.assertFalse(m.is_routable("E", 130))

        # a new verify cairn revives it
        m.begin_epoch(4)
        m.verify_round("E", 140, scores=92.0)
        self.assertEqual(e.idle_epochs, 0)
        self.assertEqual(e.decay_weight, 1.0)
        self.assertFalse(e.dead)
        self.assertTrue(e.listed)
        man2 = m.build_manifest(150)
        self.assertIn("E", man2["canonical"])
        self.assertIn("E", m.route(4, 150)["routed"])
        self.assertTrue(m.is_routable("E", 150))
        # lineage / hash identity never changed by death+revival
        self.assertEqual(e.expert_hash, "E")

    def test_niche_is_per_domain_and_pool(self):
        m, _ = setup_market()
        m.register_expert("A", "ftl", "base-qwen", "owner:a", eval_score=90)
        m.register_expert("B", "solana-idl", "base-qwen", "owner:b", eval_score=90)
        m.register_expert("C", "ftl", "base-other", "owner:c", eval_score=90)
        m.register_expert("A2", "ftl", "base-qwen", "owner:a2", eval_score=90)
        for h in ("A", "B", "C", "A2"):
            full_verify(m, h, 100)
        m.record_paid_routed("A", 1000.0, 0)
        m.record_paid_routed("A2", 3000.0, 0)
        m.record_paid_routed("B", 4000.0, 0)
        self.assertAlmostEqual(m.demand_share("A", 0), 0.25)   # same domain+pool
        self.assertAlmostEqual(m.demand_share("A2", 0), 0.75)
        self.assertAlmostEqual(m.demand_share("B", 0), 1.0)    # different domain
        self.assertAlmostEqual(m.demand_share("C", 0), 0.0)    # different pool, no pay
        self.assertEqual(m.fitness("C", 0), 0.0)
        # routing is per niche: B and C do not share A's budget
        rep = m.route(1, 100)
        self.assertIn("solana-idl/base-qwen", rep["niches"])
        self.assertIn("ftl/base-other", rep["niches"])
        self.assertGreater(rep["niches"]["ftl/base-qwen"]["shares"]["A"], 0.0)
        self.assertGreater(rep["niches"]["solana-idl/base-qwen"]["shares"]["B"], 0.0)


# --------------------------------------------------------------------------- #
# 4. failure-mode fixes
# --------------------------------------------------------------------------- #
class TestFailureModes(unittest.TestCase):
    def test_exploration_budget_rho_ucb(self):
        m, _ = setup_market()
        m.begin_epoch(0)
        for i in range(4):
            h = f"est{i}"
            m.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
            full_verify(m, h, 100, score=90.0, rounds=2)  # 4 verified calls each
        m.register_expert("new0", *NICHE, "owner:new0", eval_score=90)
        full_verify(m, "new0", 100, score=90.0, rounds=1)  # 2 verified calls
        self.assertTrue(all(m.experts[h].verified_calls == 4 for h in ("est0", "est1", "est2", "est3")))
        self.assertEqual(m.experts["new0"].verified_calls, 2)

        rep0 = m.route(0, 100)
        niche = rep0["niches"][NICHE_KEY]
        self.assertEqual(niche["explorers"], ["new0"])
        self.assertAlmostEqual(niche["exploration_allocated"], 0.10, places=9)
        # sole explorer gets the whole rho budget, exploit pool goes to the rest
        self.assertAlmostEqual(niche["shares"]["new0"], 0.10, places=6)
        for i in range(4):
            self.assertAlmostEqual(niche["shares"][f"est{i}"], 0.225, places=6)
        self.assertAlmostEqual(sum(niche["shares"].values()), 1.0, places=6)
        self.assertLessEqual(max(niche["shares"].values()), m.p.s_max + 1e-9)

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

        # 8 windows with paid demand settled by routed shares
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
        self.assertAlmostEqual(hist_rho[-1], 0.10, places=5)  # exploration floor holds
        self.assertLess(hist_ctrl[-1], hist_ctrl[0])          # control shrinks
        self.assertLess(hist_ctrl[-1], 0.05)
        self.assertGreater(hist_rho[-1], 2.0 * hist_ctrl[-1])

        # UCB-style split among two explorers: exact formula check
        m2, _ = setup_market()
        m2.begin_epoch(0)
        for i in range(4):
            h = f"est{i}"
            m2.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
            full_verify(m2, h, 100, score=90.0, rounds=2)  # 4 calls
        m2.register_expert("expA", *NICHE, "owner:expA", eval_score=90)
        full_verify(m2, "expA", 100, score=90.0, rounds=1)  # 2 calls
        m2.register_expert("expB", *NICHE, "owner:expB", eval_score=90)
        r_b = m2.verify_round("expB", 100, scores=90.0)
        res_extra = m2.post_verify("expB", r_b["result_hash"], 91.0, r_b["assigned"][0], slot=103)
        self.assertTrue(res_extra["accepted"])
        m2.attest("expB", "node-a")
        m2.attest("expB", "node-b")
        self.assertEqual(m2.experts["expA"].verified_calls, 2)
        self.assertEqual(m2.experts["expB"].verified_calls, 3)
        eligible = [f"est{i}" for i in range(4)] + ["expA", "expB"]
        total_n = sum(m2.experts[h].verified_calls for h in eligible)
        ucb = {}
        for h in ("expA", "expB"):
            e = m2.experts[h]
            ucb[h] = e.trust_points + m2.p.ucb_c * math.sqrt(
                math.log(total_n + 1.0) / (e.verified_calls + 1.0)
            )
        rep2 = m2.route(0, 100)
        niche2 = rep2["niches"][NICHE_KEY]
        self.assertEqual(sorted(niche2["explorers"]), ["expA", "expB"])
        self.assertAlmostEqual(niche2["exploration_allocated"], 0.10, places=9)
        pa = 0.10 * ucb["expA"] / (ucb["expA"] + ucb["expB"])
        pb = 0.10 * ucb["expB"] / (ucb["expA"] + ucb["expB"])
        self.assertAlmostEqual(niche2["shares"]["expA"], pa, places=6)
        self.assertAlmostEqual(niche2["shares"]["expB"], pb, places=6)
        self.assertGreater(niche2["shares"]["expB"], niche2["shares"]["expA"])

    def test_s_max_25pct_cap(self):
        m, _ = setup_market()
        m.begin_epoch(0)
        for h in ("A", "B"):
            m.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
            full_verify(m, h, 100, score=90.0, rounds=2)
        rep = m.route(0, 100)
        niche = rep["niches"][NICHE_KEY]
        self.assertTrue(niche["capped"])
        for h in ("A", "B"):
            self.assertAlmostEqual(niche["shares"][h], 0.25, places=9)
            self.assertLessEqual(niche["shares"][h], m.p.s_max + 1e-12)
        self.assertAlmostEqual(niche["routed"], 0.50, places=9)
        self.assertAlmostEqual(niche["unrouted_reserve"], 0.50, places=9)
        self.assertEqual(rep["unrouted_total"], 0.5)

        # single dominant expert: prototype-hijack cap leaves 75% unrouted
        m2, _ = setup_market()
        m2.register_expert("Solo", *NICHE, "owner:solo", eval_score=95)
        full_verify(m2, "Solo", 100, score=95.0, rounds=2)
        rep2 = m2.route(0, 100)
        self.assertAlmostEqual(rep2["routed"]["Solo"], 0.25, places=9)
        self.assertAlmostEqual(rep2["unrouted_total"], 0.75, places=9)
        # paying only the routed share: no payment for the 75% reserve
        paid = m2.settle_payments(0, {NICHE: 1000.0})
        self.assertAlmostEqual(paid["Solo"], 250.0, places=6)

    def test_parasite_fork_no_extra_routing_share(self):
        # control: parent alone
        ctrl, _ = setup_market()
        ctrl.register_expert("P", *NICHE, "owner:p", eval_score=88)
        full_verify(ctrl, "P", 100, score=90.0, rounds=1)
        ctrl_rep = ctrl.route(0, 100)
        ctrl_total = ctrl_rep["niches"][NICHE_KEY]["routed"]
        ctrl_parent = ctrl_rep["niches"][NICHE_KEY]["shares"]["P"]

        m, _ = setup_market()
        m.register_expert("P", *NICHE, "owner:p", eval_score=88)
        m.fork("P", "Parasite", owner="owner:par", eval_score=88.4, mutation="fork")  # +0.4 < delta 1.0
        self.assertFalse(m.experts["Parasite"].incumbent)
        self.assertIsNone(m.experts["P"].superseded_by)
        self.assertTrue(m.experts["P"].incumbent)
        full_verify(m, "P", 100, score=90.0, rounds=1)
        full_verify(m, "Parasite", 100, score=90.0, rounds=1)
        man = m.build_manifest(200)
        self.assertTrue(expert_entry(man, "P")["canonical"])
        self.assertTrue(expert_entry(man, "Parasite")["canonical"])

        rep = m.route(0, 100)
        niche = rep["niches"][NICHE_KEY]
        s_p = niche["shares"]["P"]
        s_par = niche["shares"]["Parasite"]
        # parasite gains no extra routing share over its parent
        self.assertLessEqual(s_par, s_p + 1e-12)
        self.assertAlmostEqual(s_par, s_p, places=9)
        # total niche routed weight unchanged vs control (no extra share)
        self.assertLessEqual(niche["routed"], ctrl_total + 1e-9)
        self.assertAlmostEqual(niche["routed"], ctrl_total, places=9)
        self.assertGreater(ctrl_parent, s_p)  # parent alone had the whole slot
        # pays: royalties flow up from parasite to parent
        paid = m.settle_payments(0, {NICHE: 1000.0})
        roy = m.lineage_royalties(0)
        self.assertAlmostEqual(paid["Parasite"], 125.0, places=6)
        self.assertAlmostEqual(paid["P"], 125.0, places=6)
        self.assertGreater(roy.get("P", 0.0), 0.0)
        self.assertAlmostEqual(roy["P"], 125.0 * m.p.royalty_rate, places=6)
        # parasite fitness never exceeds parent's
        self.assertLessEqual(m.fitness("Parasite", 0), m.fitness("P", 0) + 1e-12)
        # devious variant: identical eval copy (delta 0) also non-displacing
        cf = m.fork("P", "Copy2", owner="owner:copy2", eval_score=88.0)
        self.assertFalse(cf.incumbent)
        self.assertEqual(cf.shares_with, "P")

    def test_honest_fork_beats_parent_by_delta_displaces(self):
        m, _ = setup_market()
        m.register_expert("P", *NICHE, "owner:p", eval_score=88)
        m.fork("P", "Honest", owner="owner:h", eval_score=89.0, mutation="retrain")  # delta == 1.0
        self.assertTrue(m.experts["Honest"].incumbent)
        self.assertEqual(m.experts["P"].superseded_by, "Honest")
        self.assertFalse(m.experts["P"].incumbent)
        full_verify(m, "P", 100, score=90.0, rounds=1)
        full_verify(m, "Honest", 100, score=92.0, rounds=1)
        man = m.build_manifest(200)
        self.assertTrue(expert_entry(man, "Honest")["canonical"])
        p_entry = expert_entry(man, "P")
        self.assertTrue(p_entry["listed"])
        self.assertFalse(p_entry["canonical"])
        self.assertIn("superseded", p_entry["reasons"])
        rep = m.route(0, 100)
        self.assertIn("Honest", rep["routed"])
        self.assertNotIn("P", rep["routed"])
        paid = m.settle_payments(0, {NICHE: 1000.0})
        self.assertNotIn("P", paid)
        roy = m.lineage_royalties(0)
        self.assertAlmostEqual(roy["P"], paid["Honest"] * m.p.royalty_rate, places=6)
        self.assertAlmostEqual(paid["Honest"], 250.0, places=6)

    def test_goodhart_eval_rotation_blocks_overfit(self):
        m, _ = setup_market()
        m.begin_epoch(0)
        m.register_expert("H", *NICHE, "owner:h", eval_score=90)
        m.register_expert("O", *NICHE, "owner:o", eval_score=95)  # overfits eval set A
        full_verify(m, "H", 100, score=90.0, rounds=1)
        full_verify(m, "O", 100, score=95.0, rounds=1)
        man0 = m.build_manifest(200)
        self.assertTrue(expert_entry(man0, "H")["canonical"])
        self.assertTrue(expert_entry(man0, "O")["canonical"])
        set_a = m.rotation.current_eval_set(100)
        self.assertEqual(set_a, "old-faithful@frozen-1000-1150")

        # rotation: slot 700 lands on held-out later slots (set B)
        set_b = m.rotation.current_eval_set(700)
        self.assertNotEqual(set_a, set_b)
        man_rot = m.build_manifest(700)
        for h in ("H", "O"):
            entry = expert_entry(man_rot, h)
            self.assertFalse(entry["canonical"])
            self.assertIn("no_result_cairn", entry["reasons"])
        # stale-eval verify is rejected for canonical counting
        old_result = m.experts["H"].result_hashes[0]
        assigned_h = m.assign_verifiers(100, "H")
        stale = m.post_verify("H", old_result, 90.0, assigned_h[0], slot=700, eval_set=set_a)
        self.assertFalse(stale["accepted"])
        self.assertEqual(stale["reason"], "stale_eval_set")
        self.assertEqual(m.route(0, 700)["routed"], {})

        # fresh eval round on set B: H honest, O's true score is 60 (below bar)
        m.post_result("H", 700, eval_score=90)
        m.post_result("O", 700, eval_score=60)
        res_h = m.verify_round("H", 700, scores=90.0, submit_result=False)
        res_o = m.verify_round("O", 700, scores=60.0, submit_result=False)
        self.assertTrue(all(v["accepted"] for v in res_h["verifies"]))
        self.assertTrue(all(v["accepted"] for v in res_o["verifies"]))
        man_b = m.build_manifest(760)
        self.assertIn("H", man_b["canonical"])
        o_entry = expert_entry(man_b, "O")
        self.assertFalse(o_entry["canonical"])
        self.assertIn("score_below_bar", o_entry["reasons"])
        self.assertGreater(o_entry["verified_quality"], 0.0)  # historical trust stays >0
        rep = m.route(1, 760)
        self.assertIn("H", rep["routed"])
        self.assertNotIn("O", rep["routed"])

    def test_verifier_slash_on_upheld_retract(self):
        m, pubs = setup_market()
        m.begin_epoch(0)
        m.register_expert("O", *NICHE, "owner:o", eval_score=60)
        # colluder verifier under the expert owner (must never count as support)
        m.bond_verifier("vk_colluder", 100.0, owner="owner:o", slot=1)

        rh = m.post_result("O", 700, eval_score=60)
        assigned = m.assign_verifiers(700, "O")
        self.assertEqual(len(assigned), 2)
        honest, bad = assigned[0], assigned[1]
        m.post_verify("O", rh, 60.0, honest, slot=700)
        bad_verify = m.post_verify("O", rh, 95.0, bad, slot=700)
        self.assertTrue(bad_verify["accepted"])
        m.attest("O", "node-a")
        m.attest("O", "node-b")
        # bad verifier pushed median 60..95 to 77.5 >= 70: attack works briefly
        man_bad = m.build_manifest(720)
        self.assertTrue(expert_entry(man_bad, "O")["canonical"])
        self.assertIn("O", m.route(0, 720)["routed"])

        # retract attempts that must fail
        r_self = m.post_retract(bad_verify["hash"], pubkey=bad, slot=750, value=60.0)
        self.assertFalse(r_self["accepted"])
        self.assertIn(r_self["reason"], ("self_retract", "unstaked_verifier"))
        r_ins = m.post_retract(bad_verify["hash"], pubkey=honest, supporters=[honest], slot=750, value=60.0)
        self.assertFalse(r_ins["accepted"])
        self.assertEqual(r_ins["reason"], "insufficient_support")
        r_col = m.post_retract(
            bad_verify["hash"], pubkey=honest, supporters=[honest, "vk_colluder"], slot=750, value=60.0
        )
        self.assertFalse(r_col["accepted"])
        self.assertEqual(r_col["reason"], "insufficient_support")
        r_exp = m.post_retract(bad_verify["hash"], pubkey=honest, supporters=[honest, pubs[3]], slot=700 + 151, value=60.0)
        self.assertFalse(r_exp["accepted"])
        self.assertEqual(r_exp["reason"], "retract_window_expired")

        # upheld retract: k=2 distinct staked verifiers (honest + third party)
        third = [p for p in pubs if p not in (honest, bad)][0]
        stake_before = m.verifiers[bad].active_stake()
        upheld = m.post_retract(
            bad_verify["hash"], pubkey=honest, supporters=[honest, third], slot=750, value=60.0
        )
        self.assertTrue(upheld["accepted"], upheld)
        self.assertTrue(upheld["upheld"])
        self.assertEqual(upheld["verifier"], bad)
        self.assertAlmostEqual(upheld["slash_amount"], 50.0, places=9)
        self.assertAlmostEqual(m.verifiers[bad].active_stake(), stake_before - 50.0, places=9)
        self.assertLess(m.verifiers[bad].active_stake(), m.p.min_stake)
        self.assertFalse(m.cairn_meta[bad_verify["hash"]]["valid"])
        # trust recomputed from remaining valid verify only (60 -> EMA 15 points)
        self.assertAlmostEqual(m.verified_quality("O"), 0.25 * 0.60, places=9)
        self.assertEqual(len(m.slashes), 1)
        self.assertEqual(m.slashes[0]["verifier"], bad)

        # expert drops from the next manifest + routing
        man_after = m.build_manifest(760)
        o = expert_entry(man_after, "O")
        self.assertFalse(o["canonical"])
        for reason in ("upheld_retract", "score_below_bar", "verify_quorum_not_met"):
            self.assertIn(reason, o["reasons"])
        self.assertNotIn("O", m.route(1, 760)["routed"])
        # slashed verifier can no longer verify
        rh2 = m.post_result("O", 760, eval_score=60)
        res = m.post_verify("O", rh2, 60.0, bad, slot=760)
        self.assertFalse(res["accepted"])
        self.assertEqual(res["reason"], "unstaked_verifier")

    def test_collusion_k_distinct_staked_seeded_slot_hash(self):
        m, pubs = setup_market()
        m.bond_verifier("vk_ring", 100.0, owner="owner:ring", slot=1)
        m.register_expert("R", *NICHE, "owner:ring", eval_score=90)

        a1 = m.assign_verifiers(100, "R")
        a2 = m.assign_verifiers(100, "R")
        self.assertEqual(a1, a2)  # deterministic
        self.assertEqual(len(a1), 2)
        self.assertNotIn("vk_ring", a1)  # same-owner key never assigned
        self.assertTrue(set(a1).issubset(set(pubs)))
        # different finalized slots seed different assignments
        sets = {tuple(m.assign_verifiers(s, "R")) for s in range(100, 112)}
        self.assertGreater(len(sets), 1)
        # assignment is seeded from the slot hash itself
        m.set_slot_hash(100, "11" * 32)
        h1 = m.assign_verifiers(100, "R")
        m.set_slot_hash(100, "22" * 32)
        h2 = m.assign_verifiers(100, "R")
        self.assertNotEqual(h1, h2)

        # ring verifier's verify is rejected as same-owner collusion
        rh = m.post_result("R", 100)
        res = m.post_verify("R", rh, 95.0, "vk_ring", slot=100)
        self.assertFalse(res["accepted"])
        self.assertEqual(res["reason"], "same_owner_collusion")

        # ring-only: 2 ring verifiers + 1 independent -> cannot reach k=2
        m2, _ = setup_market(n_verifiers=0)
        m2.bond_verifier("r1", 100.0, owner="owner:ring", slot=1)
        m2.bond_verifier("r2", 100.0, owner="owner:ring", slot=1)
        m2.bond_verifier("honest0", 100.0, owner="owner:h0", slot=1)
        m2.register_expert("E", *NICHE, "owner:ring", eval_score=90)
        assigned = m2.assign_verifiers(100, "E")
        self.assertEqual(assigned, ["honest0"])  # only 1 independent staked verifier
        rh2 = m2.post_result("E", 100)
        r_ok = m2.post_verify("E", rh2, 90.0, "honest0", slot=100)
        self.assertTrue(r_ok["accepted"])
        self.assertGreater(m2.verified_quality("E"), 0.0)
        for ring in ("r1", "r2"):
            rj = m2.post_verify("E", rh2, 99.0, ring, slot=100)
            self.assertFalse(rj["accepted"])
            self.assertEqual(rj["reason"], "same_owner_collusion")
        m2.attest("E", "node-a")
        m2.attest("E", "node-b")
        man = m2.build_manifest(200)
        e = expert_entry(man, "E")
        self.assertFalse(e["canonical"])
        self.assertIn("verify_quorum_not_met", e["reasons"])
        self.assertNotIn("E", man["canonical"])
        self.assertNotIn("E", m2.route(0, 200)["routed"])

    def test_sybil_stake_pow_not_weight_proof(self):
        m, pubs = setup_market()
        m.begin_epoch(0)
        m.register_expert("E", *NICHE, "owner:e", eval_score=90)
        rh = m.post_result("E", 100)

        # 1) unstaked keys cannot verify, even with valid PoW
        m.register_verifier("syb0", owner="owner:syb0")  # registered key, zero stake
        r_unstaked = m.post_verify("E", rh, 100.0, "syb0", slot=100)
        self.assertFalse(r_unstaked["accepted"])
        self.assertEqual(r_unstaked["reason"], "unstaked_verifier")
        self.assertEqual(m.verified_quality("E"), 0.0)

        # 2) unregistered anonymous key needs 20 PoW bits, not 8
        anon_verify = {
            "schema": SCHEMA_CAIRN, "kind": "verify", "task": "E", "prev": rh, "slot": 100,
            "body": sha256_hex("anon"), "score": {"value": 100.0, "eval_set": m.rotation.current_eval_set(100)},
            "expert": "E", "pubkey": "anon:key0", "pow_bits": 8, "nonce": 0,
        }
        r_anon = m.ingest_cairn(anon_verify)
        self.assertFalse(r_anon["accepted"])
        self.assertEqual(r_anon["reason"], "insufficient_pow")

        # 3) bad PoW nonce rejected
        assigned = m.assign_verifiers(100, "E")
        sealed = seal_cairn(
            {
                "schema": SCHEMA_CAIRN, "kind": "verify", "task": "E", "prev": rh, "slot": 100,
                "body": sha256_hex("badpow"), "score": {"value": 100.0, "eval_set": m.rotation.current_eval_set(100)},
                "expert": "E", "pubkey": assigned[0],
            },
            m.p.pow_bits_staked,
        )
        content = sha256_hex(canonical_json({k: v for k, v in sealed.items() if k not in ("nonce", "pow_bits")}))
        bad_nonce = next(n for n in range(1000) if not pow_ok(content, n, m.p.pow_bits_staked))
        sealed["nonce"] = bad_nonce
        r_badpow = m.ingest_cairn(sealed)
        self.assertFalse(r_badpow["accepted"])
        self.assertEqual(r_badpow["reason"], "bad_pow")
        self.assertEqual(m.verified_quality("E"), 0.0)

        # 4) mining/PoW work (results + claims) never raises trust
        payload_before = len(m.cairns)
        for k in range(6):
            m.post_result("E", 120 + k, eval_score=99)
        self.assertGreater(len(m.cairns), payload_before)
        self.assertEqual(m.verified_quality("E"), 0.0)
        self.assertEqual(m.experts["E"].verified_calls, 0)
        self.assertEqual(m.demand_share("E", 0), 0.0)

        # 5) stake only enters via a fresh bond cairn; old tip/vouch ignored
        tip = {"kind": "tip", "to": "syb0", "amount": 9999}
        self.assertFalse(m.ingest_cairn(tip)["accepted"])
        self.assertEqual(m.verifiers["syb0"].stake, 0.0)
        b = m.bond_verifier("syb0", 100.0, owner="owner:syb0", slot=1)
        self.assertTrue(b["accepted"])
        self.assertEqual(m.verifiers["syb0"].stake, 100.0)
        self.assertEqual(len(m.verifiers["syb0"].bonds), 1)

        # 6) staking a crowd of sybils does not change existing trust or routing
        m.register_expert("E2", *NICHE, "owner:e2", eval_score=90)
        full_verify(m, "E2", 100, score=90.0, rounds=1)
        m.attest("E", "node-a")
        m.attest("E", "node-b")
        full_verify(m, "E", 100, score=90.0, rounds=1)
        route_before = m.route(0, 100)
        q_before = m.verified_quality("E")
        sybils = []
        for i in range(10):
            pk = f"syb_crowd{i}"
            m.bond_verifier(pk, 10_000.0, owner=f"owner:crowd{i}", slot=1)
            sybils.append(pk)
        route_after = m.route(0, 100)
        self.assertEqual(m.verified_quality("E"), q_before)
        self.assertEqual(route_before["routed"], route_after["routed"])
        self.assertEqual(m.verifiers[sybils[0]].stake, 10_000.0)
        # sybil cost accounting: stake + PoW is cost, never weight proof
        cost = m.sybil_cost(10)
        self.assertEqual(cost["min_stake_total"], 1000.0)
        self.assertEqual(cost["pow_bits_per_cairn"], 8)
        self.assertFalse(cost["weight_proof"])
        # a low-scoring expert verified by many staked sybils is still capped
        # by the actual verify score (no weight multiplication from identities)
        m.register_expert("Cheap", *NICHE, "owner:cheap", eval_score=20)
        full_verify(m, "Cheap", 100, score=20.0, rounds=2)
        self.assertLessEqual(m.verified_quality("Cheap"), 0.20 + 1e-9)
        self.assertFalse(expert_entry(m.build_manifest(200), "Cheap")["canonical"])

    def test_monoculture_diversity_manifest_condition(self):
        m, _ = setup_market()
        m.begin_epoch(0)
        base = behavior_from_hash("seed:clone-archetype")
        clones = ["C1", "C2", "C3", "C4"]
        for i, h in enumerate(clones):
            m.register_expert(
                h, *NICHE, f"owner:{h}", eval_score=90,
                behavior=perturb_behavior(base, f"noise-{i}", eps=0.002),
            )
            full_verify(m, h, 100, score=90.0, rounds=1)
        div = m.niche_diversity(*NICHE)
        self.assertTrue(div["monoculture"])
        self.assertLess(div["mean_pairwise_distance"], m.p.diversity_min)
        man = m.build_manifest(200)
        for h in clones:
            entry = expert_entry(man, h)
            self.assertFalse(entry["canonical"])
            self.assertIn("monoculture", entry["reasons"])
        self.assertEqual(man["canonical"], [])
        self.assertEqual(m.route(0, 200)["routed"], {})
        self.assertTrue(all(e["listed"] for e in man["experts"]))

        # one diverse entrant lifts the niche diversity above the floor
        m.register_expert("Diverse", *NICHE, "owner:div", eval_score=88)
        full_verify(m, "Diverse", 100, score=88.0, rounds=1)
        div2 = m.niche_diversity(*NICHE)
        self.assertFalse(div2["monoculture"])
        self.assertGreaterEqual(div2["mean_pairwise_distance"], m.p.diversity_min)
        man2 = m.build_manifest(200)
        for h in clones + ["Diverse"]:
            self.assertIn(h, man2["canonical"])
        self.assertGreater(len(m.route(0, 200)["routed"]), 0)
        # two near-identical experts (parent+parasite) are below min niche size
        m_small, _ = setup_market()
        m_small.register_expert("P", *NICHE, "owner:p", eval_score=88)
        m_small.fork("P", "Par", owner="owner:par", eval_score=88.1)
        full_verify(m_small, "P", 100, score=90.0)
        full_verify(m_small, "Par", 100, score=90.0)
        self.assertFalse(m_small.niche_diversity(*NICHE)["monoculture"])
        # a separate diverse niche passes on its own
        m_div, _ = setup_market()
        for i in range(3):
            h = f"div{i}"
            m_div.register_expert(h, *NICHE, f"owner:{h}", eval_score=90)
            full_verify(m_div, h, 100, score=90.0)
        man3 = m_div.build_manifest(200)
        self.assertEqual(sorted(man3["canonical"]), ["div0", "div1", "div2"])

    def test_general_set_regression_blocks_canonical(self):
        m, _ = setup_market(general_baseline=72.0)
        m.begin_epoch(0)
        m.register_expert("Good", *NICHE, "owner:g", eval_score=92, general_score=72.0)
        m.register_expert("Regressed", *NICHE, "owner:r", eval_score=95, general_score=70.0)
        boundary = 72.0 * (1.0 - 0.02)
        m.register_expert("Boundary", "ftl", "base-other", "owner:b", eval_score=90, general_score=boundary)
        for h in ("Good", "Regressed", "Boundary"):
            full_verify(m, h, 100, score=92.0)
        man = m.build_manifest(200)
        self.assertTrue(expert_entry(man, "Good")["canonical"])
        bad = expert_entry(man, "Regressed")
        self.assertFalse(bad["canonical"])
        self.assertIn("general_set_regression", bad["reasons"])
        self.assertTrue(expert_entry(man, "Boundary")["canonical"])  # within 2% tolerance
        rep = m.route(0, 200)
        self.assertIn("Good", rep["routed"])
        self.assertNotIn("Regressed", rep["routed"])
        # fork inherits parent's general score unless overridden
        m.fork("Good", "GoodFork", owner="owner:gf", eval_score=93.5)
        self.assertEqual(m.experts["GoodFork"].general_score, 72.0)


# --------------------------------------------------------------------------- #
# 5. manifest / evidence / sim
# --------------------------------------------------------------------------- #
class TestManifestAndEvidence(unittest.TestCase):
    def test_manifest_is_deterministic_and_emits_terms(self):
        m, _ = setup_market()
        m.register_expert("E1", *NICHE, "owner:e1", eval_score=90)
        full_verify(m, "E1", 100, score=90.0)
        man_a = m.build_manifest(200)
        man_b = m.build_manifest(200)
        self.assertEqual(man_a, man_b)
        self.assertEqual(man_a["schema"], SCHEMA_MANIFEST)
        self.assertEqual(man_a["f_version"], F_VERSION)
        self.assertEqual(man_a["slot"], 200)
        self.assertIn("eval_set", man_a)
        self.assertIn("params", man_a)
        e = expert_entry(man_a, "E1")
        for field in (
            "expert_hash", "domain", "pool", "niche", "parent", "lineage", "listed",
            "canonical", "reasons", "verified_quality", "verified_calls",
            "median_verify_score", "distinct_verifiers", "attesters", "dead", "revivable",
        ):
            self.assertIn(field, e)
        self.assertIn("ftl/base-qwen", man_a["niches"])
        self.assertIn("diversity", man_a["niches"]["ftl/base-qwen"])
        # JSON-serialisable evidence
        m.record_paid_routed("E1", 100.0, 0)
        m.lineage_royalties(0)
        blob = json.dumps(m.summary(), sort_keys=True)
        self.assertIn("verified_quality", blob)
        self.assertIn("holoio/fitness/1", blob)
        # PoW helpers are real
        pc = "abc"
        while pow_ok(pc, solve_pow(pc, 8), 9):
            pc += "!"
        self.assertTrue(pow_ok(pc, solve_pow(pc, 8), 8))
        self.assertFalse(pow_ok(pc, solve_pow(pc, 8), 9))
        self.assertEqual(cosine_distance([1.0, 0.0], [1.0, 0.0]), 0.0)
        self.assertAlmostEqual(cosine_distance([1.0, 0.0], [0.0, 1.0]), 1.0, places=9)

    def test_sim_all_checks_true(self):
        import subprocess

        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "fitness_sim.py")],
            cwd=str(ROOT), capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        path = ROOT / "results" / "fitness_sim.json"
        self.assertTrue(path.exists())
        data = json.loads(path.read_text())
        self.assertEqual(data["schema"], "holoio/fitness_sim/1")
        self.assertTrue(data["all_checks_true"], [c for c in data["checks"].items() if not c[1]["ok"]])
        self.assertGreaterEqual(data["checks_total"], 15)
        self.assertEqual(data["checks_total"], data["checks_passed"])


if __name__ == "__main__":
    unittest.main()
