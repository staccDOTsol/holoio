"""Tests for swarm/router.py (SPEC §2, §6). NumPy only.

Run with:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_swarm_router -v
"""

from __future__ import annotations

import json
import unittest

import numpy as np

from swarm.router import (
    ArrowRouter,
    Expert,
    RidgeClassifier,
    TwoHopRouter,
    apply_lora_grouped,
    apply_lora_sequential,
    arrow_prototypes,
    fingerprint,
    fingerprint_genknowsub,
    make_synthetic_slot_problem,
    refactor_matrix,
    run_synthetic_benchmark,
    subtract_general_update,
)


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64)
    return v / np.linalg.norm(v)


def _rank1_layers(layer_vecs: dict[int, np.ndarray], d_out: int = 3) -> dict:
    """Build layers whose fingerprint at each layer equals layer_vecs[layer]."""
    layers = {}
    for layer, v in layer_vecs.items():
        v = _unit(v)
        A = v[None, :]  # [1, d]
        B = np.arange(1, d_out + 1, dtype=np.float64)[:, None]  # [d_out, 1]
        layers[layer] = (A, B)
    return layers


class TestFingerprint(unittest.TestCase):
    def test_fingerprint_matches_direct_top_right_singular_vector(self):
        rng = np.random.default_rng(7)
        # Include rank > d_in and rank > d_out to exercise reduced QR/SVD.
        shapes = [(4, 12, 6), (7, 12, 5), (5, 8, 12), (4, 10, 10), (9, 6, 4)]
        for r, d_in, d_out in shapes:
            with self.subTest(r=r, d_in=d_in, d_out=d_out):
                A = rng.normal(size=(r, d_in))
                B = rng.normal(size=(d_out, r))
                v = fingerprint(A, B)
                self.assertEqual(v.shape, (d_in,))
                self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=12)
                _, _, Vh = np.linalg.svd(B @ A, full_matrices=False)
                # SVD sign is arbitrary; compare |dot|.
                self.assertAlmostEqual(abs(float(v @ Vh[0])), 1.0, places=10)

    def test_fingerprint_sign_does_not_matter_for_scores(self):
        rng = np.random.default_rng(11)
        A = rng.normal(size=(3, 8))
        B = rng.normal(size=(5, 3))
        v1 = fingerprint(A, B)
        v2 = fingerprint(-A, B)
        x = rng.normal(size=8)
        self.assertAlmostEqual(abs(float(x @ v1)), abs(float(x @ v2)), places=12)

    def test_fingerprint_validates_shapes(self):
        with self.assertRaises(ValueError):
            fingerprint(np.ones((3, 4)), np.ones((2, 4)))  # rank mismatch (3 vs 4? A rows=3, B cols=4)
        with self.assertRaises(ValueError):
            fingerprint(np.ones((3, 4, 1)), np.ones((2, 3, 1)))
        with self.assertRaises(ValueError):
            fingerprint(np.ones((3, 4)) * np.nan, np.ones((2, 3)))

    def test_refactor_matrix_preserves_subtracted_update(self):
        rng = np.random.default_rng(13)
        W = rng.normal(size=(6, 9))
        A, B = refactor_matrix(W)
        self.assertEqual(A.shape, (6, 9))
        self.assertEqual(B.shape, (6, 6))
        self.assertTrue(np.allclose(B @ A, W, atol=1e-10))
        A2, B2 = refactor_matrix(W, rank=3)
        self.assertEqual(A2.shape, (3, 9))
        self.assertEqual(B2.shape, (6, 3))


class TestGenKnowSub(unittest.TestCase):
    def _problem(self):
        rng = np.random.default_rng(19)
        d, C = 16, 3
        dirs = np.linalg.qr(rng.normal(size=(d, 2)))[0].T  # two orthonormal rows
        p, g = dirs[0], dirs[1]
        u1 = np.array([1.0, 0.0, 0.0])
        u2 = _unit(np.array([0.0, 1.0, -1.0]))
        raw = rng.normal(size=d)
        v2 = raw - np.dot(raw, p) * p
        v2 = v2 / np.linalg.norm(v2)
        A_task = np.vstack([p, v2])
        B_task = np.stack([u1 * 3.0, u2 * 0.4], axis=1)
        ug = np.ones(C) / np.sqrt(C)
        A_gen = g[None, :]
        B_gen = (ug * 10.0)[:, None]
        A_spec = np.vstack([A_task, A_gen])
        B_spec = np.hstack([B_task, B_gen])
        return p, g, A_spec, B_spec, A_gen, B_gen

    def test_subtraction_removes_general_component(self):
        p, g, A_spec, B_spec, A_gen, B_gen = self._problem()
        raw = fingerprint(A_spec, B_spec)
        clean = fingerprint_genknowsub(A_spec, B_spec, A_gen, B_gen)
        self.assertGreater(abs(float(raw @ g)), 0.85)
        self.assertGreater(abs(float(clean @ p)), 0.99)

        A_sub, B_sub = subtract_general_update(A_spec, B_spec, A_gen, B_gen)
        expected = B_spec @ A_spec - B_gen @ A_gen
        self.assertTrue(np.allclose(B_sub @ A_sub, expected, atol=1e-10))
        # Low-rank refactor goes back through the same QR/SVD fingerprint.
        self.assertAlmostEqual(abs(float(fingerprint(A_sub, B_sub) @ clean)), 1.0, places=10)

    def test_arrow_prototypes_supports_per_layer_gks(self):
        p, g, A_spec, B_spec, A_gen, B_gen = self._problem()
        layers = {0: (A_spec, B_spec), 1: (A_spec, B_spec)}
        gen = {0: (A_gen, B_gen), 1: (A_gen, B_gen)}
        raw_p = arrow_prototypes(layers)
        clean_p = arrow_prototypes(layers, general_layers=gen)
        self.assertEqual(set(raw_p), {0, 1})
        self.assertGreater(abs(float(raw_p[0] @ g)), 0.85)
        self.assertGreater(abs(float(clean_p[0] @ p)), 0.99)
        # alpha=0 must equal raw prototypes.
        zero_sub = arrow_prototypes(layers, general_layers=gen, alpha=0.0)
        self.assertAlmostEqual(abs(float(zero_sub[0] @ raw_p[0])), 1.0, places=10)

    def test_gks_requires_general_layers(self):
        p, g, A_spec, B_spec, A_gen, B_gen = self._problem()
        expert = Expert("x", {0: (A_spec, B_spec)})
        with self.assertRaises(ValueError):
            ArrowRouter([expert], gks=True)
        with self.assertRaises(KeyError):
            ArrowRouter([expert], gks=True, general_layers={1: (A_gen, B_gen)})


class TestArrowScoringAndRouting(unittest.TestCase):
    def setUp(self):
        self.d = 5
        self.experts = [
            Expert("e0", _rank1_layers({0: np.array([1, 0, 0, 0, 0], dtype=float)})),
            Expert("e1", _rank1_layers({0: np.array([0, 1, 0, 0, 0], dtype=float)})),
            Expert("e2", _rank1_layers({0: np.array([0, 0, 1, 0, 0], dtype=float)})),
        ]

    def test_scores_topk_and_softmax(self):
        router = ArrowRouter(self.experts, top_k=2, temperature=1.0)
        x = np.array([3.0, 1.0, 0.0, 0.0, 0.0])
        scores = router.score_layer(x, 0)
        self.assertEqual(set(scores), {"e0", "e1", "e2"})
        self.assertAlmostEqual(scores["e0"], 3.0)
        self.assertAlmostEqual(scores["e1"], 1.0)
        self.assertAlmostEqual(scores["e2"], 0.0)

        dec = router.route_layer(x, 0)
        self.assertEqual(dec.expert_ids, ("e0", "e1"))
        self.assertAlmostEqual(float(np.sum(dec.weights)), 1.0, places=12)
        expected = np.exp([3.0, 1.0]) / np.sum(np.exp([3.0, 1.0]))
        self.assertTrue(np.allclose(dec.weights, expected, atol=1e-12))
        self.assertTrue(np.allclose(dec.scores, [3.0, 1.0], atol=1e-12))

        dense = router.route_weights(x, 0)
        self.assertTrue(np.allclose(dense, [expected[0], expected[1], 0.0], atol=1e-12))

    def test_abs_score_makes_routing_sign_invariant(self):
        router = ArrowRouter(self.experts, top_k=2)
        x = np.array([-3.0, 1.0, 0.0, 0.0, 0.0])
        dec = router.route_layer(x, 0)
        self.assertEqual(dec.expert_ids, ("e0", "e1"))
        self.assertTrue(np.allclose(dec.weights, [np.exp(3) / (np.exp(3) + np.exp(1)),
                                                  np.exp(1) / (np.exp(3) + np.exp(1))]))

    def test_temperature_controls_sharpness(self):
        x = np.array([3.0, 1.0, 0.0, 0.0, 0.0])
        sharp = ArrowRouter(self.experts, top_k=2, temperature=0.5).route_layer(x, 0)
        soft = ArrowRouter(self.experts, top_k=2, temperature=2.0).route_layer(x, 0)
        self.assertGreater(float(sharp.weights[0]), float(soft.weights[0]))
        self.assertAlmostEqual(float(np.sum(soft.weights)), 1.0, places=12)

    def test_topk_larger_than_experts_returns_all(self):
        router = ArrowRouter(self.experts, top_k=10)
        dec = router.route_layer(np.array([1.0, 1.0, 0.0, 0.0, 0.0]), 0)
        self.assertEqual(len(dec.expert_ids), 3)
        self.assertEqual(set(dec.expert_ids), {"e0", "e1", "e2"})
        self.assertAlmostEqual(float(np.sum(dec.weights)), 1.0, places=12)

    def test_per_layer_prototypes_route_independently(self):
        A = Expert("A", _rank1_layers({
            0: np.array([1, 0, 0, 0, 0], dtype=float),
            1: np.array([0, 1, 0, 0, 0], dtype=float),
        }))
        B = Expert("B", _rank1_layers({
            0: np.array([0, 1, 0, 0, 0], dtype=float),
            1: np.array([1, 0, 0, 0, 0], dtype=float),
        }))
        router = ArrowRouter([A, B], top_k=1)
        e0 = np.array([1.0, 0.0, 0.0, 0.0, 0.0])
        decs = router.route_layers({0: e0, 1: e0})
        self.assertEqual(decs[0].expert_ids, ("A",))
        self.assertEqual(decs[1].expert_ids, ("B",))
        agg = router.aggregate_weights(decs)
        self.assertAlmostEqual(agg["A"], 0.5)
        self.assertAlmostEqual(agg["B"], 0.5)

        with self.assertRaises(KeyError):
            router.route_layer(e0, 9)
        with self.assertRaises(ValueError):
            router.route_layer(np.ones(4), 0)


class TestGatingAndTrust(unittest.TestCase):
    def _experts(self):
        v = np.array([1.0, 0.0, 0.0, 0.0])
        w = np.array([0.0, 1.0, 0.0, 0.0])
        return [
            Expert("good", _rank1_layers({0: v}), verified=True, trust=1.0),
            Expert("unverified", _rank1_layers({0: w}), verified=False, trust=1.0),
        ]

    def test_unverified_expert_gated_out_entirely(self):
        experts = self._experts()
        router = ArrowRouter(experts, top_k=2)
        self.assertEqual(router.active_ids, ("good",))
        self.assertEqual(router.gated_ids, ("unverified",))
        self.assertEqual(router.prototypes[0].shape, (1, 4))

        # Even the perfectly matching direction of the unverified expert is invisible.
        x = np.array([0.0, 1.0, 0.0, 0.0])
        scores = router.score_layer(x, 0)
        self.assertEqual(set(scores), {"good"})
        self.assertNotIn("unverified", scores)

        dec = router.route_layer(x, 0)
        self.assertEqual(dec.expert_ids, ("good",))
        self.assertNotIn("unverified", dec.as_dict())

        dense = router.route_weights(x, 0)
        self.assertEqual(dense.shape, (1,))
        self.assertAlmostEqual(float(np.sum(dense)), 1.0)

        # Asking for the gated expert explicitly still drops it.
        with self.assertRaises(ValueError):
            router.route_layer(x, 0, candidates=["unverified"])
        dec2 = router.route_layer(x, 0, candidates=["unverified", "good"])
        self.assertEqual(dec2.expert_ids, ("good",))

    def test_all_unverified_means_no_routing(self):
        only_bad = [Expert("bad", _rank1_layers({0: np.array([1.0, 0, 0, 0])}), verified=False)]
        router = ArrowRouter(only_bad)
        self.assertEqual(router.active_ids, ())
        self.assertEqual(router.gated_ids, ("bad",))
        with self.assertRaises(RuntimeError):
            router.route_layer(np.array([1.0, 0, 0, 0]), 0)

    def test_trust_weighting_is_separate_after_gating(self):
        v = np.array([1.0, 0.0, 0.0, 0.0])
        experts = [
            Expert("low", _rank1_layers({0: v}), verified=True, trust=0.2),
            Expert("high", _rank1_layers({0: v}), verified=True, trust=1.0),
            Expert("unverified_high", _rank1_layers({0: v}), verified=False, trust=10.0),
        ]
        x = np.array([1.0, 0.0, 0.0, 0.0])

        off = ArrowRouter(experts, top_k=2, use_trust=False)
        self.assertEqual(off.gated_ids, ("unverified_high",))
        dec_off = off.route_layer(x, 0)
        self.assertEqual(dec_off.expert_ids, ("low", "high"))  # stable tie order
        self.assertTrue(np.allclose(dec_off.weights, [0.5, 0.5], atol=1e-12))

        on = ArrowRouter(experts, top_k=2, use_trust=True)
        dec_on = on.route_layer(x, 0)
        self.assertEqual(dec_on.expert_ids, ("high", "low"))
        expected = np.exp([1.0, 0.2]) / np.sum(np.exp([1.0, 0.2]))
        self.assertTrue(np.allclose(dec_on.weights, expected, atol=1e-12))
        self.assertGreater(float(dec_on.weights[0]), float(dec_on.weights[1]))
        self.assertNotIn("unverified_high", dec_on.as_dict())

        # top_k=1: trust changes the selected expert, unverified still gone.
        top1_off = ArrowRouter(experts, top_k=1, use_trust=False).route_layer(x, 0)
        top1_on = ArrowRouter(experts, top_k=1, use_trust=True).route_layer(x, 0)
        self.assertEqual(top1_off.expert_ids, ("low",))
        self.assertEqual(top1_on.expert_ids, ("high",))

    def test_trust_vector_alignment(self):
        experts = [
            Expert("b", _rank1_layers({0: np.array([1.0, 0, 0, 0])}), trust=0.5),
            Expert("a", _rank1_layers({0: np.array([0, 1.0, 0, 0])}), trust=2.0),
        ]
        router = ArrowRouter(experts, use_trust=True)
        self.assertEqual(router.active_ids, ("b", "a"))
        self.assertTrue(np.allclose(router.trust_vector, [0.5, 2.0]))


class TestTwoHopRouter(unittest.TestCase):
    def test_hop1_pool_and_bucket_then_arrow_inside(self):
        d = 8
        rng = np.random.default_rng(101)
        basis = np.eye(d)[:4]
        specs = [
            ("e00", "pool0", "bucket0", basis[0]),
            ("e01", "pool0", "bucket1", basis[1]),
            ("e10", "pool1", "bucket0", basis[2]),
            ("e11", "pool1", "bucket1", basis[3]),
        ]
        experts = [
            Expert(eid, _rank1_layers({0: v, 1: v}), pool=pool, domain=bucket)
            for eid, pool, bucket, v in specs
        ]
        # One unverified duplicate matching e00's pool/bucket; must never win.
        experts.append(
            Expert("unverified", _rank1_layers({0: basis[0], 1: basis[0]}),
                   verified=False, pool="pool0", domain="bucket0", trust=5.0)
        )
        arrow = ArrowRouter(experts, top_k=1)
        two = TwoHopRouter(arrow)

        train_X, train_pools, train_buckets = [], [], []
        for eid, pool, bucket, v in specs:
            for _ in range(80):
                train_X.append(v + 0.2 * rng.normal(size=d))
                train_pools.append(pool)
                train_buckets.append(bucket)
        two.fit_request_classifiers(
            np.asarray(train_X), train_pools, train_buckets, alpha=0.01
        )

        correct = 0
        total = 0
        for eid, pool, bucket, v in specs:
            for _ in range(25):
                x = v + 0.2 * rng.normal(size=d)
                dec = two.route_layer(x, x, layer=0)
                total += 1
                if (dec.pool == pool and dec.bucket == bucket
                        and dec.candidates == (eid,)
                        and dec.expert_ids == (eid,)
                        and not dec.fallback):
                    correct += 1
        self.assertEqual(correct, total)
        self.assertEqual(two.arrow.gated_ids, ("unverified",))

        # route_layers applies the same hop-1 candidate set per layer.
        x = basis[0] + 0.05 * rng.normal(size=d)
        decs = two.route_layers(x, {0: x, 1: basis[0]})
        self.assertEqual(set(decs), {0, 1})
        self.assertEqual(decs[0].candidates, ("e00",))
        self.assertEqual(decs[1].expert_ids, ("e00",))

    def test_empty_bucket_falls_back_to_pool_not_unverified(self):
        v = np.array([1.0, 0.0, 0.0, 0.0])
        good = Expert("good", _rank1_layers({0: v}), verified=True, pool="p0", domain="b0")
        bad = Expert("bad", _rank1_layers({0: v}), verified=False, pool="p0", domain="b0")
        arrow = ArrowRouter([good, bad])
        two = TwoHopRouter(arrow)
        # Train classifiers to predict a bucket with no experts: pool p0, bucket b9.
        X = np.vstack([v, v, v])
        two.fit_request_classifiers(X, ["p0", "p0", "p0"], ["b9", "b9", "b9"])
        dec = two.route_layer(v, v, layer=0)
        self.assertEqual(dec.pool, "p0")
        self.assertEqual(dec.bucket, "b9")
        self.assertTrue(dec.fallback)
        self.assertEqual(dec.candidates, ("good",))
        self.assertEqual(dec.expert_ids, ("good",))

    def test_two_hop_requires_fitted_classifiers(self):
        v = np.array([1.0, 0.0, 0.0, 0.0])
        arrow = ArrowRouter([Expert("good", _rank1_layers({0: v}), pool="p", domain="b")])
        two = TwoHopRouter(arrow)
        with self.assertRaises(RuntimeError):
            two.route_layer(v, v, layer=0)

    def test_ridge_classifier_simple_separation(self):
        rng = np.random.default_rng(3)
        X = np.vstack([rng.normal(loc=-2, size=(30, 2)),
                       rng.normal(loc=2, size=(30, 2))])
        y = ["a"] * 30 + ["b"] * 30
        clf = RidgeClassifier(alpha=0.1).fit(X, y)
        self.assertEqual(clf.predict(np.array([[-2.0, -2.0], [2.0, 2.0]])), ["a", "b"])
        self.assertEqual(clf.predict_one(np.array([2.0, 2.0])), "b")


class TestBatchedGroupedApplication(unittest.TestCase):
    def test_grouped_matches_sequential_random(self):
        rng = np.random.default_rng(202)
        N, d_in, d_out, E = 37, 7, 4, 5
        ranks = [1, 2, 3, 4, 2]
        X = rng.normal(size=(N, d_in))
        A_list = [rng.normal(size=(r, d_in)) for r in ranks]
        B_list = [rng.normal(size=(d_out, r)) for r in ranks]
        base_out = rng.normal(size=(N, d_out))

        # Sparse top-k-like weights: some rows zero, some experts unused.
        weights = np.zeros((N, E))
        for n in range(N):
            if n % 11 == 0:
                continue  # all-zero row
            k = 1 + (n % 3)
            ids = rng.choice(E, size=min(k, E), replace=False)
            w = rng.uniform(0.1, 1.0, size=len(ids))
            w = w / w.sum()
            weights[n, ids] = w
        weights[:, 4] = 0.0  # expert 4 intentionally unused

        out_grouped = apply_lora_grouped(X, weights, A_list, B_list, base_out=base_out)
        out_seq = apply_lora_sequential(X, weights, A_list, B_list, base_out=base_out)
        self.assertTrue(np.allclose(out_grouped, out_seq, atol=1e-11, rtol=1e-11))
        self.assertTrue(np.allclose(base_out, base_out))  # input not mutated check below
        # Manual per-expert formula for an independent correctness check.
        manual = base_out.copy()
        for e in range(E):
            manual += weights[:, e, None] * ((X @ A_list[e].T) @ B_list[e].T)
        self.assertTrue(np.allclose(out_grouped, manual, atol=1e-11))

        # No base_out: output is pure delta.
        out_only = apply_lora_grouped(X, weights, A_list, B_list)
        out_seq_only = apply_lora_sequential(X, weights, A_list, B_list)
        self.assertTrue(np.allclose(out_only, out_seq_only, atol=1e-11))
        self.assertTrue(np.allclose(out_only + base_out, out_grouped, atol=1e-11))

        # Zero weights (with base_out) return an unchanged copy.
        zero = apply_lora_grouped(X, np.zeros((N, E)), A_list, B_list, base_out=base_out)
        self.assertTrue(np.allclose(zero, base_out))
        self.assertIsNot(zero, base_out)

    def test_grouped_does_not_mutate_base_out(self):
        rng = np.random.default_rng(203)
        X = rng.normal(size=(4, 3))
        base = rng.normal(size=(4, 2))
        original = base.copy()
        A = [rng.normal(size=(2, 3))]
        B = [rng.normal(size=(2, 2))]
        _ = apply_lora_grouped(X, np.ones((4, 1)), A, B, base_out=base)
        self.assertTrue(np.allclose(base, original))

    def test_grouped_validates_shapes(self):
        X = np.ones((3, 4))
        W = np.ones((3, 2))
        A = [np.ones((2, 4)), np.ones((1, 4))]
        B = [np.ones((5, 2)), np.ones((5, 1))]
        with self.assertRaises(ValueError):
            apply_lora_grouped(X, np.ones((3, 3)), A, B)
        with self.assertRaises(ValueError):
            apply_lora_grouped(X, W, A, [np.ones((5, 2))])
        with self.assertRaises(ValueError):
            apply_lora_grouped(X, W, A, B, base_out=np.ones((2, 5)))
        with self.assertRaises(ValueError):
            apply_lora_grouped(X, W, [np.ones((2, 5)), np.ones((1, 4))], B)
        with self.assertRaises(ValueError):
            apply_lora_grouped(X, np.ones((3, 0)), [], [])

    def test_router_apply_batched_matches_sequential_per_token(self):
        rng = np.random.default_rng(204)
        d, d_out = 6, 3
        experts = []
        for e in range(4):
            A = rng.normal(size=(2, d))
            B = rng.normal(size=(d_out, 2))
            experts.append(Expert(f"e{e}", {0: (A, B)}))
        # Add an unverified expert whose factors must never be applied.
        A_bad = rng.normal(size=(2, d)) * 100.0
        B_bad = rng.normal(size=(d_out, 2)) * 100.0
        experts.append(Expert("bad", {0: (A_bad, B_bad)}, verified=False))
        X = rng.normal(size=(25, d))
        base_out = rng.normal(size=(25, d_out))

        for use_trust in (False, True):
            for top_k in (1, 2):
                experts_t = [
                    Expert(ex.id, ex.layers, verified=ex.verified,
                           trust=(0.3 if ex.id == "e2" else 1.0))
                    for ex in experts
                ]
                router = ArrowRouter(
                    experts_t, top_k=top_k, use_trust=use_trust, temperature=0.7
                )
                out, W, decs = router.apply_batched(X, layer=0, base_out=base_out)
                self.assertEqual(W.shape, (len(X), 4))  # unverified excluded
                self.assertTrue(np.allclose(W.sum(axis=1), 1.0, atol=1e-12))
                self.assertEqual(len(decs), len(X))

                active = list(router.active_ids)
                A_list = [router.experts[eid].layers[0][0] for eid in active]
                B_list = [router.experts[eid].layers[0][1] for eid in active]
                out_seq = apply_lora_sequential(X, W, A_list, B_list, base_out=base_out)
                self.assertTrue(np.allclose(out, out_seq, atol=1e-10))

                # Independent per-token sequential loop from RouteDecisions.
                manual = base_out.copy()
                for n, dec in enumerate(decs):
                    self.assertNotIn("bad", dec.expert_ids)
                    for eid, w in zip(dec.expert_ids, dec.weights):
                        A, B = router.experts[eid].layers[0]
                        manual[n] += float(w) * (B @ (A @ X[n]))
                self.assertTrue(np.allclose(out, manual, atol=1e-10))


class TestSyntheticSlotBenchmark(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_synthetic_benchmark()

    def test_benchmark_is_json_serializable_and_complete(self):
        text = json.dumps(self.result)
        self.assertIsInstance(text, str)
        self.assertEqual(self.result["kind"], "synthetic-slot-benchmark")
        cfg = self.result["config"]
        self.assertGreaterEqual(cfg["n_adapters"], 2)
        self.assertEqual(cfg["n_adapters"], 4)
        # Held-out later slots strictly after training slots.
        self.assertGreater(cfg["test_slot_range"][0], cfg["train_slot_range"][1])
        for key in ("base", "arrow", "arrow_gks"):
            self.assertIn(key, self.result["accuracy"])

    def test_base_vs_arrow_vs_gks_accuracies(self):
        acc = self.result["accuracy"]
        route = self.result["routing_accuracy_top1"]
        # Deterministic measured expectations from the synthetic benchmark.
        self.assertLess(acc["base"], 0.5)
        self.assertGreater(acc["arrow_gks"], 0.95)
        self.assertGreater(acc["arrow_gks"], acc["arrow"] + 0.15)
        self.assertGreater(acc["arrow_gks"], acc["base"] + 0.5)
        self.assertGreater(route["arrow_gks"], 0.95)
        self.assertGreater(route["arrow_gks"], route["arrow"] + 0.25)
        # GenKnowSub cleans up prototype contamination.
        diag = self.result["prototype_diagnostics"]
        self.assertGreater(diag["raw_mean_offdiag_abs_cos"], 0.8)
        self.assertLess(diag["gks_mean_offdiag_abs_cos"], 0.15)

    def test_gating_ablation_never_selects_unverified(self):
        g = self.result["gating_ablation"]
        self.assertEqual(g["n_gated_out"], 1)
        self.assertEqual(g["gated_ids"], ["unverified-adversary"])
        self.assertEqual(g["unverified_selected_count"], 0)
        self.assertTrue(g["same_as_arrow_gks"])
        self.assertAlmostEqual(
            g["accuracy_with_unverified_present"],
            self.result["accuracy"]["arrow_gks"],
            places=12,
        )

    def test_trust_extension_benchmarked_separately_after_gating(self):
        t = self.result["trust_ablation_after_gating"]
        self.assertIn("low-trust-noisy", t["experts"])
        self.assertGreater(t["trust_on_accuracy"], t["trust_off_accuracy"] + 0.05)
        self.assertGreater(t["trust_off_route_accuracy"],
                           t["trust_on_route_accuracy"] - 1.0)  # sanity
        self.assertGreater(t["trust_on_route_accuracy"], t["trust_off_route_accuracy"])
        self.assertGreater(t["low_trust_selected_off"], 0)
        self.assertEqual(t["low_trust_selected_on"], 0)

    def test_topk2_softmax_benchmark_also_recovers_with_gks(self):
        problem = make_synthetic_slot_problem()
        experts_by_id = {e.id: e for e in problem["experts"]}

        def eval_router(gks: bool) -> tuple[float, float]:
            router = ArrowRouter(
                problem["experts"],
                general_layers=problem["general_layers"],
                gks=gks,
                top_k=2,
                temperature=1.0,
            )
            correct = 0
            route_correct = 0
            test = problem["test"]
            for item in test:
                dec = router.route_layer(item["x"], 1)
                self.assertAlmostEqual(float(np.sum(dec.weights)), 1.0, places=12)
                self.assertEqual(len(dec.expert_ids), 2)
                logits = problem["W_base"] @ item["x"]
                for eid, w in zip(dec.expert_ids, dec.weights):
                    A, B = experts_by_id[eid].layers[1]
                    logits = logits + float(w) * (B @ (A @ item["x"]))
                if int(np.argmax(logits)) == int(item["y"]):
                    correct += 1
                top_domain = experts_by_id[dec.expert_ids[0]].meta["domain_index"]
                if top_domain == item["y"]:
                    route_correct += 1
            return correct / len(test), route_correct / len(test)

        arrow_acc, arrow_route = eval_router(gks=False)
        gks_acc, gks_route = eval_router(gks=True)
        self.assertGreater(gks_acc, 0.95)
        self.assertGreater(gks_acc, arrow_acc + 0.15)
        self.assertGreater(gks_route, arrow_route + 0.25)


if __name__ == "__main__":
    unittest.main()
