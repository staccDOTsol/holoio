"""Unit/sim tests for SPEC v0.7 §2.1-2.8 WAN router (w27).

Run:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_router_wan -v
"""
from __future__ import annotations

import hashlib
import math
import time
import unittest
from dataclasses import replace
from unittest import mock

import numpy as np

from swarm import router_wan as rw
from swarm.router_wan import (
    CHUNK_TOKENS,
    DECILE_I16,
    EPS_I16,
    INT16_MAX,
    MU_I16,
    GenKnowSubHook,
    Manifest,
    NodeSpec,
    Prompt,
    RouterConfig,
    ShareState,
    SlotPinnedRouter,
    StaleSlotError,
    anchor_window,
    arrow_prototype_i16,
    accepts_slot,
    bench_per_chunk,
    bench_per_token,
    fingerprint,
    hedge_plan,
    latency_penalty_i16,
    make_expert,
    make_prompt,
    pick_pool,
    prototypes,
    quantize_vector,
    replay_trace,
    route,
    router_trace_hash,
    run_same_slot_mismatch_benchmark,
    run_scale_benchmark,
    sampling_seed,
    select_live_expert,
    select_replica,
    spot_check,
    synthetic_expert_bank,
    synthetic_prompts,
    two_hop_route,
    verify_trace_consistency,
    verify_trace_replay,
)


def unit(v):
    a = np.asarray(v, dtype=np.float64)
    return a / np.linalg.norm(a)


def expert_dirs(expert_hash, layer_dirs, **kw):
    """Prototypes from a list of layer direction vectors."""
    return make_expert(expert_hash, np.stack([unit(d) for d in layer_dirs], axis=0), **kw)


def single_node_manifest(experts, slot=1, slot_hash="slot-hash-1", rtt=20.0, pool="base"):
    hashes = sorted(experts)
    nodes = {"n1": NodeSpec("n1", rtt, frozenset(hashes))}
    return Manifest(slot, slot_hash, pool, dict(experts), nodes)


def default_prompt(tokens_by_layer, request_id="req-1"):
    """tokens_by_layer: list over L of list over T of direction vectors."""
    L = len(tokens_by_layer)
    T = len(tokens_by_layer[0])
    D = len(tokens_by_layer[0][0])
    arr = np.zeros((L, T, D), dtype=np.float64)
    for l in range(L):
        for t in range(T):
            arr[l, t] = np.asarray(tokens_by_layer[l][t], dtype=np.float64)
    return make_prompt(arr, request_id=request_id)


class TestFingerprintAndFixedPoint(unittest.TestCase):
    def test_arrow_fingerprint_rank1_and_normalization(self):
        rng = np.random.default_rng(7)
        D = 16
        v = unit(rng.standard_normal(D))
        u = unit(rng.standard_normal(D))
        A = v[None, :]
        B = u[:, None]
        p = fingerprint(A, B)
        self.assertAlmostEqual(abs(float(p @ v)), 1.0, places=6)

        # A huge adapter magnitude must normalise away (prototype hijack defence).
        q_small = quantize_vector(np.eye(D)[0])
        q_huge = quantize_vector(np.eye(D)[0] * 1e9)
        np.testing.assert_array_equal(q_small, q_huge)
        e_small = make_expert("a", np.stack([np.eye(D)[0], np.eye(D)[1]]))
        e_huge = make_expert("a", np.stack([np.eye(D)[0] * 1e9, np.eye(D)[1] * 1e9]))
        np.testing.assert_array_equal(e_small.prototypes, e_huge.prototypes)
        self.assertEqual(INT16_MAX, 32767)

    def test_genknowsub_hook_subtracts_general_update(self):
        rng = np.random.default_rng(11)
        D = 12
        vg = unit(rng.standard_normal(D))
        ug = unit(rng.standard_normal(D))
        ve = unit(rng.standard_normal(D))
        ue = unit(rng.standard_normal(D))
        Ag = 2.0 * vg[None, :]
        Bg = 2.0 * ug[:, None]
        Ae = np.vstack([2.0 * vg[None, :], ve[None, :]])
        Be = np.hstack([2.0 * ug[:, None], ue[:, None]])
        hook = GenKnowSubHook(Ag, Bg)
        delta = hook.delta(Ae, Be)
        expected = Be @ Ae - Bg @ Ag
        np.testing.assert_allclose(delta, expected)
        # raw Arrow picks the common general direction, GKS picks the unique one.
        raw = arrow_prototype_i16(Ae, Be).astype(np.float64)
        gks = hook.prototype(Ae, Be).astype(np.float64)
        self.assertGreater(abs(raw @ vg) / INT16_MAX, 0.99)
        self.assertGreater(abs(gks @ ve) / INT16_MAX, 0.99)
        self.assertLess(abs(gks @ vg) / INT16_MAX, 0.1)

    def test_latency_lambda_one_decile_per_100ms(self):
        self.assertEqual(DECILE_I16, int(round(0.1 * INT16_MAX)))
        self.assertEqual(latency_penalty_i16(100.0), DECILE_I16)
        self.assertEqual(latency_penalty_i16(0.0), 0)
        self.assertEqual(latency_penalty_i16(200.0), 2 * DECILE_I16)
        # 20 ms to 120 ms is exactly one score decile of penalty difference.
        self.assertEqual(
            latency_penalty_i16(120.0) - latency_penalty_i16(20.0), DECILE_I16
        )


class TestTwoLevelRouting(unittest.TestCase):
    def test_global_node_choice_and_rtt_penalty(self):
        e = expert_dirs("e0", [[1.0, 0.0, 0.0, 0.0]])
        nodes = {
            "n-slow": NodeSpec("n-slow", 120.0, frozenset(["e0"])),
            "n-fast": NodeSpec("n-fast", 20.0, frozenset(["e0"])),
        }
        m = Manifest(1, "slot-hash-1", "base", {"e0": e}, nodes)
        snap = prototypes(m)
        prompt = default_prompt([[[1.0, 0.0, 0.0, 0.0]]])
        r = route(1, prompt, snap)
        self.assertEqual(r.nodes, ("n-fast",))
        scores = {nid: (sc, pen, net) for nid, sc, pen, net in r.trace[0].node_scores}
        self.assertEqual(scores["n-slow"][1] - scores["n-fast"][1], DECILE_I16)
        self.assertGreater(scores["n-fast"][2], scores["n-slow"][2])

        # Reverse RTT and equal prototypes -> other node wins.
        nodes2 = {
            "n-slow": NodeSpec("n-slow", 30.0, frozenset(["e0"])),
            "n-fast": NodeSpec("n-fast", 90.0, frozenset(["e0"])),
        }
        m2 = Manifest(1, "slot-hash-1", "base", {"e0": e}, nodes2)
        r2 = route(1, prompt, prototypes(m2))
        self.assertEqual(r2.nodes, ("n-slow",))

    def test_coverage_weighting_prefers_full_coverage(self):
        # Node partial holds the best expert only (coverage 1/2); node full
        # holds both e0 and e1.  Coverage weighting uses held/total fraction.
        e0 = expert_dirs("e0", [[1.0, 0.0]])
        e1 = expert_dirs("e1", [[1.0, 0.0]])
        nodes = {
            "partial": NodeSpec("partial", 20.0, frozenset(["e0"])),
            "full": NodeSpec("full", 20.0, frozenset(["e0", "e1"])),
        }
        m = Manifest(1, "sh", "base", {"e0": e0, "e1": e1}, nodes)
        prompt = default_prompt([[[1.0, 0.0]]])
        r = route(1, prompt, prototypes(m))
        scores = {nid: sc for nid, sc, pen, net in r.trace[0].node_scores}
        self.assertGreater(scores["full"], scores["partial"])
        self.assertEqual(r.nodes, ("full",))

    def test_local_routing_resident_only_and_hysteresis_and_tiebreak(self):
        # Two experts on node n1; e3 is in manifest on n2 only.  Prompt chosen
        # so n1 wins globally, then local routing must never pick e3.
        e1 = expert_dirs("e1", [[1.0, 0.0, 0.0]])
        e2 = expert_dirs("e2", [[0.0, 1.0, 0.0]])
        e3 = expert_dirs("e3", [[0.0, 0.0, 1.0]])
        nodes = {
            "n1": NodeSpec("n1", 10.0, frozenset(["e1", "e2"])),
            "n2": NodeSpec("n2", 100.0, frozenset(["e3"])),
        }
        m = Manifest(1, "sh", "base", {"e1": e1, "e2": e2, "e3": e3}, nodes)
        snap = prototypes(m)
        # token0 -> e1 strongly; token1 -> e2 only epsilon above e1 -> stay e1;
        # token2 -> e2 much stronger -> switch to e2.
        t0 = [1.0, 0.0, 0.0]
        t1 = [0.70, 0.71, 0.0]
        t2 = [0.10, 0.995, 0.0]
        prompt = default_prompt([[t0, t1, t2]])
        r = route(1, prompt, snap)
        self.assertEqual(r.nodes, ("n1",))
        c = r.trace[0].choices
        self.assertEqual(len(c), 3)
        self.assertEqual(c[0].experts[0], "e1")
        self.assertEqual(c[1].experts[0], "e1")   # hysteresis holds incumbent
        self.assertEqual(c[2].experts[0], "e2")   # clear challenger switches
        self.assertNotIn("e3", [h for ch in c for h in ch.experts])
        for ch in c:
            self.assertEqual(sum(ch.weights_i16), INT16_MAX)
            self.assertEqual(len(ch.experts), len(ch.weights_i16))
        self.assertEqual(EPS_I16, int(round(0.02 * INT16_MAX)))

        # Tie broken by expert hash (lexicographically smaller wins).
        same = np.stack([unit([1.0, 0.0]), unit([1.0, 0.0])])
        ea = make_expert("hash_a", same)
        eb = make_expert("hash_b", same)
        m_tie = single_node_manifest({"hash_b": eb, "hash_a": ea})
        r_tie = route(1, default_prompt([[[1.0, 0.0]]]), prototypes(m_tie))
        self.assertEqual(r_tie.trace[0].choices[0].experts[0], "hash_a")

    def test_migration_at_chunk_boundary_reprefill_no_kv_transfer(self):
        eA = expert_dirs("eA", [[1.0, 0.0]])
        eB = expert_dirs("eB", [[0.0, 1.0]])
        nodes = {
            "nA": NodeSpec("nA", 20.0, frozenset(["eA"])),
            "nB": NodeSpec("nB", 20.0, frozenset(["eB"])),
        }
        m = Manifest(1, "sh", "base", {"eA": eA, "eB": eB}, nodes)
        cfg = RouterConfig(chunk_size=4)
        snap = prototypes(m, cfg)
        # 12 tokens = 3 chunks of 4: first 4 align nA, next 8 align nB so the
        # cumulative prefix crosses the mu margin at chunk 2 only.
        A = [1.0, 0.0]
        B = [0.0, 1.0]
        prompt = default_prompt([[A] * 4 + [B] * 8])
        r = route(1, prompt, snap, config=cfg)
        self.assertEqual(r.nodes, ("nA", "nA", "nB"))
        self.assertEqual(r.migrations, 1)
        self.assertEqual(r.re_prefills, 1)
        self.assertFalse(r.kv_transfer)
        self.assertEqual([c.migrated for c in r.trace], [False, False, True])
        self.assertEqual([c.re_prefill for c in r.trace], [False, False, True])
        self.assertEqual(MU_I16, int(round(0.02 * INT16_MAX)))

        # Per-request global mode picks one node and never migrates.
        cfg_req = RouterConfig(chunk_size=4, global_mode="request")
        r_req = route(1, prompt, prototypes(m, cfg_req), config=cfg_req)
        self.assertEqual(len(set(r_req.nodes)), 1)
        self.assertEqual(r_req.migrations, 0)

    def test_pool_hop_then_route_inside_pool(self):
        eA = expert_dirs("a0", [[1.0, 0.0]])
        eB = expert_dirs("b0", [[0.0, 1.0]])
        snapA = prototypes(single_node_manifest({"a0": eA}, pool="poolA"))
        snapB = prototypes(single_node_manifest({"b0": eB}, pool="poolB"))
        pools = {"poolA": snapA, "poolB": snapB}
        prompt = default_prompt([[[0.0, 1.0]]], request_id="pool-req")
        name, scores = pick_pool(prompt, pools)
        self.assertEqual(name, "poolB")
        self.assertGreater(scores["poolB"], scores["poolA"])
        r = two_hop_route(1, prompt, pools)
        self.assertEqual(r.pool, "poolB")
        self.assertIn("b0", [ch.experts[0] for c in r.trace for ch in c.choices])
        self.assertIsNotNone(r.pool_hop_scores)
        # Explicit prompt pool hint pins the first hop.
        prompt_hint = make_prompt(prompt.layers, "pool-hint", pool="poolA")
        r_hint = two_hop_route(1, prompt_hint, pools)
        self.assertEqual(r_hint.pool, "poolA")


class TestSlotPinningAndReplay(unittest.TestCase):
    def _build_router(self):
        cfg = RouterConfig(anchor_window_slots=100, r_windows=5)
        e50 = expert_dirs("e50", [[1.0, 0.0]])
        e150 = expert_dirs("e150", [[1.0, 0.0]])
        e750 = expert_dirs("e750", [[0.0, 1.0]])
        m50 = single_node_manifest({"e50": e50}, slot=50, slot_hash="slot50")
        m150 = single_node_manifest({"e150": e150}, slot=150, slot_hash="slot150")
        m750 = single_node_manifest({"e750": e750}, slot=750, slot_hash="slot750")
        return SlotPinnedRouter([m50, m150, m750], cfg)

    def test_slot_window_accept_refuse_and_inflight_start_slot(self):
        router = self._build_router()
        cfg = router.config
        self.assertEqual(anchor_window(150, 100), 1)
        # current slot 650 -> window 6; slot 150 (window 1) is 5 windows old: ok
        self.assertTrue(accepts_slot(150, 650, cfg))
        # slot 50 (window 0) is 6 windows old: refused
        self.assertFalse(accepts_slot(50, 650, cfg))
        # future slot refused
        self.assertFalse(accepts_slot(750, 650, cfg))

        prompt = default_prompt([[[1.0, 0.0]]], request_id="r-slot")
        r150 = router.route_request(150, prompt, current_slot=650)
        self.assertEqual(r150.slot, 150)
        self.assertIn("e150", [ch.experts[0] for c in r150.trace for ch in c.choices])
        with self.assertRaises(StaleSlotError):
            router.route_request(50, prompt, current_slot=650)
        with self.assertRaises(StaleSlotError):
            router.route_request(750, prompt, current_slot=650)

        # In-flight request starts on slot 150 and finishes there even after the
        # node advances well beyond R windows and has a newer manifest at 750.
        router.start_request("inflight-1", 150, prompt, current_slot=650)
        # New request for old slot at advanced current slot is refused.
        with self.assertRaises(StaleSlotError):
            router.route_request(150, prompt, current_slot=850)
        finished = router.finish_request("inflight-1", current_slot=850)
        self.assertEqual(finished.slot, 150)
        self.assertEqual(finished.trace_hash, r150.trace_hash)
        self.assertIn("e150", [ch.experts[0] for c in finished.trace for ch in c.choices])
        self.assertNotIn("e750", [ch.experts[0] for c in finished.trace for ch in c.choices])

        # New current-slot request uses the newer manifest.
        prompt_b = default_prompt([[[0.0, 1.0]]], request_id="r-new")
        r750 = router.route_request(750, prompt_b, current_slot=850)
        self.assertEqual(r750.slot, 750)
        self.assertIn("e750", [ch.experts[0] for c in r750.trace for ch in c.choices])

    def test_route_is_pure_and_sampling_seed(self):
        e = expert_dirs("e0", [[1.0, 0.0]])
        snap = prototypes(single_node_manifest({"e0": e}, slot=10, slot_hash="abc"))
        prompt = default_prompt([[[1.0, 0.0]]], request_id="request-42")
        r1 = route(10, prompt, snap)
        r2 = route(10, prompt, snap, current_slot=10)
        self.assertEqual(r1.trace_hash, r2.trace_hash)
        self.assertEqual(r1.trace, r2.trace)
        expected_seed = hashlib.sha256(b"abc||request-42").hexdigest()
        self.assertEqual(r1.sampling_seed, expected_seed)
        self.assertEqual(r1.sampling_seed, sampling_seed("abc", "request-42"))
        prompt2 = default_prompt([[[1.0, 0.0]]], request_id="request-43")
        self.assertNotEqual(route(10, prompt2, snap).sampling_seed, expected_seed)
        # Different slot_hash changes the seed too.
        snap2 = prototypes(single_node_manifest({"e0": e}, slot=10, slot_hash="def"))
        self.assertNotEqual(route(10, prompt, snap2).sampling_seed, expected_seed)

    def test_trace_hash_replay_and_score_inflation_detection(self):
        e0 = expert_dirs("e0", [[1.0, 0.0], [0.0, 1.0]])
        e1 = expert_dirs("e1", [[0.0, 1.0], [1.0, 0.0]])
        m = single_node_manifest({"e0": e0, "e1": e1})
        snap = prototypes(m)
        prompt = default_prompt([
            [[1.0, 0.0], [0.0, 1.0]],
            [[0.0, 1.0], [1.0, 0.0]],
        ], request_id="trace-req")
        r = route(1, prompt, snap)
        self.assertTrue(verify_trace_replay(r))
        self.assertTrue(verify_trace_consistency(r)["ok"])
        rep = replay_trace(r.trace)
        self.assertTrue(rep["valid"])
        self.assertEqual(rep["trace_hash"], r.trace_hash)
        self.assertEqual(spot_check(1, prompt, snap, r.trace_hash)["ok"], True)

        # Verifier replay must not re-route or touch the scoring code path.
        with mock.patch.object(rw, "route", side_effect=RuntimeError("no reroute")):
            rep2 = replay_trace(r.trace)
            self.assertTrue(rep2["valid"])
            self.assertTrue(verify_trace_replay(r))

        # Tamper weights while keeping claimed trace hash -> internal mismatch.
        c0 = r.trace[0]
        ch0 = c0.choices[0]
        bad_w = (ch0.weights_i16[0] - 1,) + ch0.weights_i16[1:]
        bad_ch = replace(ch0, weights_i16=bad_w)
        bad_choices = (bad_ch,) + c0.choices[1:]
        bad_c0 = replace(c0, choices=bad_choices)
        bad_trace = (bad_c0,) + r.trace[1:]
        forged_result = replace(r, trace=bad_trace)
        self.assertFalse(verify_trace_replay(forged_result))
        self.assertFalse(verify_trace_consistency(forged_result)["ok"])

        # Score inflation with a self-consistent forged trace hash is still
        # caught by spot_check recomputing route(slot, prompt, prototypes).
        nid, sc, pen, net = c0.node_scores[0]
        inflated_scores = ((nid, sc + 5000, pen, net + 5000),) + c0.node_scores[1:]
        inf_c0 = replace(c0, node_scores=inflated_scores)
        inf_trace = (inf_c0,) + r.trace[1:]
        inf_hash = router_trace_hash(inf_trace)
        self.assertNotEqual(inf_hash, r.trace_hash)
        self.assertTrue(verify_trace_consistency(
            replace(r, trace=inf_trace, trace_hash=inf_hash)
        )["ok"])
        chk = spot_check(1, prompt, snap, inf_hash)
        self.assertFalse(chk["ok"])
        self.assertTrue(chk["mismatch"])
        self.assertEqual(chk["reason"], "router_trace_mismatch")


class TestChurnAdversarialRetrainScale(unittest.TestCase):
    def test_churn_mask_no_live_replica_and_topk_fallthrough(self):
        e1 = expert_dirs("e1", [[1.0, 0.0]])
        e2 = expert_dirs("e2", [[0.0, 1.0]])
        nodes = {
            # e1 is held but not live (no availability attestation) -> masked.
            "n1": NodeSpec("n1", 10.0, frozenset(["e1", "e2"]),
                           live=frozenset(["e2"])),
        }
        m = Manifest(1, "sh", "base", {"e1": e1, "e2": e2}, nodes)
        snap = prototypes(m)
        prompt = default_prompt([[[1.0, 0.0]]])
        r = route(1, prompt, snap)
        self.assertNotIn("e1", [h for ch in r.trace[0].choices for h in ch.experts])
        self.assertEqual(r.trace[0].choices[0].experts[0], "e2")
        # Explicit top-k fallthrough from dead e1 to next live expert.
        self.assertEqual(select_live_expert(snap, ("e1", "e2")), "e2")
        self.assertEqual(select_live_expert(snap, ("e1", "e2"), failed_experts=("e2",)), None)

    def test_churn_hedge_tau_2p50_second_replica_and_hash_keyed_prototypes(self):
        e1 = expert_dirs("e1", [[1.0, 0.0]])
        e2 = expert_dirs("e2", [[0.0, 1.0]])
        nodes = {
            "n1": NodeSpec("n1", 10.0, frozenset(["e1"])),
            "n2": NodeSpec("n2", 30.0, frozenset(["e1"])),
        }
        m = Manifest(1, "sh", "base", {"e1": e1}, nodes)
        snap = prototypes(m)
        plan = hedge_plan(snap, "e1", p50_ms=10.0)
        self.assertEqual(plan.primary, "n1")
        self.assertEqual(plan.secondary, "n2")
        self.assertEqual(plan.tau_ms, 20.0)
        self.assertEqual(select_replica(plan, primary_latency_ms=5.0),
                         ("n1", False, False))
        # Timeout beyond tau=2*p50 hedges to the second replica.
        self.assertEqual(select_replica(plan, primary_latency_ms=25.0),
                         ("n2", True, False))
        self.assertEqual(select_replica(plan, failed_nodes=("n1",)),
                         ("n2", True, False))
        self.assertEqual(select_replica(plan, failed_nodes=("n1", "n2")),
                         (None, True, True))

        # Prototypes belong to the expert hash, not the node: moving the sole
        # live replica to another node keeps the expert routable under same hash.
        nodes_moved = {
            "n1": NodeSpec("n1", 10.0, frozenset(["e1"]), live=frozenset()),
            "n2": NodeSpec("n2", 30.0, frozenset(["e1"])),
        }
        snap_moved = prototypes(Manifest(1, "sh", "base", {"e1": e1}, nodes_moved))
        np.testing.assert_array_equal(
            snap.experts["e1"].prototypes, snap_moved.experts["e1"].prototypes
        )
        prompt = default_prompt([[[1.0, 0.0]]])
        r = route(1, prompt, snap_moved)
        self.assertEqual(r.nodes, ("n2",))
        self.assertEqual(r.trace[0].choices[0].experts[0], "e1")

    def test_adversarial_trust_gate_gks_and_share_cap(self):
        # Unverified/trust-zero experts gated out entirely.
        hijack = expert_dirs("hijack", [[1.0, 0.0]], verified=False)
        zero_trust = expert_dirs("zero", [[1.0, 0.0]], trust=0.0)
        good = expert_dirs("good", [[0.0, 1.0]])
        m = single_node_manifest({"hijack": hijack, "zero": zero_trust, "good": good})
        snap = prototypes(m)
        self.assertNotIn("hijack", snap.experts)
        self.assertNotIn("zero", snap.experts)
        prompt = default_prompt([[[1.0, 0.0]]], request_id="adv")
        r = route(1, prompt, snap)
        self.assertIn("good", [ch.experts[0] for c in r.trace for ch in c.choices])

        # Synthetic common-direction hijack: raw Arrow fails, GenKnowSub wins.
        hashes, common, arrow, gks, unique, _ = synthetic_expert_bank(8, seed=9)
        reqs = synthetic_prompts(unique, common, n_requests=4, tokens_per_request=64, seed=10)
        arrow_score = bench_per_token(reqs, arrow)["score"]
        gks_score = bench_per_token(reqs, gks)["score"]
        self.assertGreater(gks_score, arrow_score + 0.25)
        self.assertGreater(gks_score, 0.8)

        # Per-expert routing-share cap s_max=25% per anchor window.
        experts = {
            "e0": expert_dirs("e0", [[1.0, 0.0, 0.0, 0.0]]),
            "e1": expert_dirs("e1", [[0.0, 1.0, 0.0, 0.0]]),
            "e2": expert_dirs("e2", [[0.0, 0.0, 1.0, 0.0]]),
            "e3": expert_dirs("e3", [[0.0, 0.0, 0.0, 1.0]]),
        }
        m_cap = single_node_manifest(experts)
        cfg_cap = RouterConfig(anchor_window_slots=1, top_k=2)
        snap_cap = prototypes(m_cap, cfg_cap)
        tokens = np.tile(np.array([1.0, 0.0, 0.0, 0.0]), (64, 1))
        prompt_cap = make_prompt(tokens[None, :, :], "cap-req")
        init_state = ShareState(window=1, counts=(), total=0)
        r_cap = route(1, prompt_cap, snap_cap, config=cfg_cap, share_state=init_state)
        self.assertIsNotNone(r_cap.share_state)
        counts = r_cap.share_state.as_dict()
        total = r_cap.share_state.total
        self.assertEqual(total, 64)
        self.assertEqual(sum(counts.values()), 64)
        self.assertLessEqual(max(counts.values()) / total, 0.25 + 1e-9)
        self.assertEqual(max(counts.values()), 16)

        # New anchor window resets stale share state.
        stale_state = ShareState(window=0, counts=(("e0", 100),), total=100)
        r_new = route(1, prompt_cap, snap_cap, config=cfg_cap, share_state=stale_state)
        self.assertEqual(r_new.share_state.window, 1)
        self.assertEqual(r_new.share_state.total, 64)

    def test_retrain_new_hash_isolates_stale_prototypes(self):
        old = expert_dirs("h1", [[1.0, 0.0]], parent=None)
        new = expert_dirs("h2", [[0.0, 1.0]], parent="h1", retrained_from="h1")
        m1 = single_node_manifest({"h1": old}, slot=1, slot_hash="s1")
        # New manifest: node only holds the retrained expert hash h2.
        m2 = single_node_manifest({"h2": new}, slot=2, slot_hash="s2")
        snap2 = prototypes(m2)
        self.assertIn("h2", snap2.experts)
        self.assertNotIn("h1", snap2.experts)
        self.assertNotEqual(
            snap2.experts["h2"].prototypes.tobytes(),
            prototypes(m1).experts["h1"].prototypes.tobytes(),
        )
        # Prompt matching stale old direction still routes only to new hash on
        # the new slot: a stale prototype keyed h1 can never select h2 weights.
        prompt = default_prompt([[[1.0, 0.0]]])
        r2 = route(2, prompt, snap2)
        chosen = {h for ch in r2.trace[0].choices for h in ch.experts}
        self.assertNotIn("h1", chosen)
        self.assertIn("h2", chosen)
        self.assertEqual(snap2.experts["h2"].parent, "h1")

    def test_scale_coarse_to_fine_families(self):
        rng = np.random.default_rng(202)
        L, D, n_fam, per_fam = 1, 48, 8, 75
        n_total = n_fam * per_fam
        centers = []
        for _ in range(n_fam):
            centers.append(unit(rng.standard_normal(D)))
        experts = {}
        true_family = {}
        idx = 0
        for fi, c in enumerate(centers):
            for j in range(per_fam):
                vec = unit(c + 0.03 * rng.standard_normal(D))
                h = f"f{fi}_e{j:03d}"
                experts[h] = expert_dirs(h, [vec], domain=f"fam{fi}")
                true_family[h] = fi
                idx += 1
        nodes = {"n1": NodeSpec("n1", 20.0, frozenset(experts))}
        m = Manifest(1, "scale-slot", "base", experts, nodes)
        cfg = RouterConfig(coarse_threshold=200, max_families=n_fam,
                           coarse_top_families=1)
        snap = prototypes(m, cfg)
        self.assertTrue(snap.coarse_to_fine)
        self.assertGreater(len(snap.families), 1)
        self.assertLessEqual(len(snap.families), n_fam)
        all_fam_hashes = [h for fam in snap.families for h in fam]
        self.assertEqual(len(all_fam_hashes), n_total)
        self.assertEqual(len(set(all_fam_hashes)), n_total)

        target_family = 3
        # deterministic prompt aligned to family 3 center with a small noise
        # direction matching one expert so local route has a clear winner.
        fam_members = [h for h, fi in true_family.items() if fi == target_family]
        members_sorted = sorted(fam_members)
        # choose text matching first member's prototype direction
        pv = snap.experts[members_sorted[0]].prototypes[0].astype(np.float64) / INT16_MAX
        prompt = make_prompt(pv[None, None, :], "scale-req")
        r_coarse = route(1, prompt, snap, config=cfg)
        self.assertTrue(r_coarse.coarse_to_fine)
        self.assertLessEqual(r_coarse.trace[0].candidates_scored, per_fam * 2)
        self.assertGreater(r_coarse.trace[0].candidates_scored, 0)

        cfg_full = replace(cfg, use_coarse_to_fine=False)
        r_full = route(1, prompt, snap, config=cfg_full)
        self.assertEqual(r_full.trace[0].candidates_scored, n_total)
        self.assertEqual(
            r_coarse.trace[0].choices[0].experts[0],
            r_full.trace[0].choices[0].experts[0],
        )
        self.assertEqual(
            true_family[r_coarse.trace[0].choices[0].experts[0]], target_family
        )
        # Small manifests stay exact (no coarse families below threshold).
        small = single_node_manifest({h: experts[h] for h in sorted(experts)[:10]})
        self.assertFalse(prototypes(small, cfg).coarse_to_fine)


class TestBenchmarks(unittest.TestCase):
    def test_same_slot_1000_requests_zero_mismatch(self):
        res = run_same_slot_mismatch_benchmark(n_requests=1000)
        self.assertEqual(res["requests"], 1000)
        self.assertEqual(res["mismatches"], 0)
        self.assertEqual(res["trace_mismatches"], 0)
        self.assertEqual(res["seed_mismatches"], 0)
        self.assertGreater(res["requests_per_s"], 0)

    def test_scale_benchmark_10_100_1000_both_modes_arrow_vs_gks(self):
        rows = run_scale_benchmark(
            expert_counts=(10, 100, 1000),
            n_requests=2,
            tokens_per_request=128,
        )
        self.assertEqual([r["experts"] for r in rows], [10, 100, 1000])
        for row in rows:
            modes = row["modes"]
            for key in (
                "per_token_arrow", "per_chunk_arrow",
                "per_token_genknowsub", "per_chunk_genknowsub",
            ):
                self.assertIn(key, modes)
                self.assertGreater(modes[key]["throughput_tokens_per_s"], 0)
                self.assertGreaterEqual(modes[key]["score"], 0.0)
                self.assertLessEqual(modes[key]["score"], 1.0)
            self.assertGreater(
                modes["per_token_genknowsub"]["score"],
                modes["per_token_arrow"]["score"],
            )
            self.assertGreater(
                modes["per_chunk_genknowsub"]["score"],
                modes["per_chunk_arrow"]["score"],
            )
        # Throughput should improve chunking at 1000 experts (6 req x 128 tok).
        big = {r["experts"]: r for r in rows}[1000]["modes"]
        self.assertGreater(
            big["per_chunk_genknowsub"]["throughput_tokens_per_s"],
            big["per_token_genknowsub"]["throughput_tokens_per_s"],
        )


if __name__ == "__main__":
    unittest.main()
