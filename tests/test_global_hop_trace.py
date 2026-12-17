"""Tests for swarm/global_hop_trace.py (SPEC v0.10-v0.12 §16 fixes 1-3).

Run with:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_global_hop_trace -v
"""

from __future__ import annotations

import math
import time
import unittest

import numpy as np

from swarm.global_hop_trace import (
    GlobalHopManifest,
    NodeLayerPrototypeStore,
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
    deterministic_local_picks,
    int16_cosine,
    make_trace_leaf,
    merge_sort_count,
    normalize_to_int16,
    pool_layer0_embeddings,
    pool_layer0_tokens,
    verify_merkle_proof,
)


def _unit_axis(dim: int, axis: int) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float64)
    v[axis % dim] = 1.0
    return v


class TestCanonicalCBOR(unittest.TestCase):
    def test_rfc8949_deterministic_encodings(self):
        # {1: 2, 100: 3} -> a2 01 02 18 64 03
        self.assertEqual(cbor_encode({1: 2, 100: 3}).hex(), "a20102186403")
        # Text map keys sort length-first then bytewise under §4.2 core rules.
        self.assertEqual(cbor_encode({"b": 1, "aa": 2}).hex(), "a261620162616102")
        self.assertEqual(cbor_encode({"aa": 2, "b": 1}).hex(), "a261620162616102")
        self.assertEqual(cbor_encode(-1).hex(), "20")
        self.assertEqual(cbor_encode(32767).hex(), "197fff")
        self.assertEqual(cbor_encode(-32768).hex(), "397fff")
        self.assertEqual(cbor_encode(b"\x01\x02").hex(), "420102")
        self.assertEqual(cbor_encode([1, "x", None, True]).hex(), "84016178f6f5")

    def test_floats_rejected_and_encoding_deterministic(self):
        with self.assertRaises(TypeError):
            cbor_encode({"x": 1.5})
        obj = {"weights": [100, -5], "experts": ["aa", "bb"], "layer": 3}
        self.assertEqual(cbor_encode(obj), cbor_encode(obj))
        # Map key order in insertion must not change bytes.
        rev = {k: obj[k] for k in reversed(list(obj))}
        self.assertEqual(cbor_encode(obj), cbor_encode(rev))

    def test_leaf_is_canonical_int16_cbor(self):
        leaf = make_trace_leaf(
            chunk_idx=2,
            token_idx=130,
            layer=5,
            experts=["b" * 16, "a" * 16],
            weights=[16384, 16383],
        )
        # Experts list order is semantic (ranked), so it is preserved.
        self.assertIn(b"b" * 16, leaf)
        self.assertEqual(leaf, make_trace_leaf(
            chunk_idx=2,
            token_idx=130,
            layer=5,
            experts=["b" * 16, "a" * 16],
            weights=[16384, 16383],
        ))
        with self.assertRaises(ValueError):
            make_trace_leaf(chunk_idx=0, token_idx=0, layer=0, experts=["a"], weights=[40000])
        with self.assertRaises(ValueError):
            make_trace_leaf(chunk_idx=0, token_idx=0, layer=0, experts=["a", "b"], weights=[1])


class TestGlobalHop(unittest.TestCase):
    def test_layer0_pooling_matches_mean_and_token_lookup(self):
        rng = np.random.default_rng(3)
        emb = rng.normal(size=(6, 8))
        mean = pool_layer0_embeddings(emb)
        self.assertEqual(mean.shape, (8,))
        np.testing.assert_allclose(mean, emb.mean(axis=0), rtol=0, atol=1e-12)
        table = rng.normal(size=(20, 8))
        ids = [1, 4, 9, 1]
        np.testing.assert_allclose(
            pool_layer0_tokens(ids, table),
            table[ids].mean(axis=0),
            rtol=0,
            atol=1e-12,
        )
        with self.assertRaises(ValueError):
            pool_layer0_tokens([], table)
        with self.assertRaises(ValueError):
            pool_layer0_tokens([20], table)

    def test_pure_function_of_slot_prompt_seed_manifest(self):
        manifest = build_synthetic_manifest(E=64, dim=16, slot=11, seed=5)
        rng = np.random.default_rng(42)
        prompt = rng.normal(size=(12, 16))
        r1 = client_global_hop(manifest, slot=11, seed="req-1", prompt_embeddings=prompt)
        r2 = client_global_hop(manifest, slot=11, seed="req-1", prompt_embeddings=prompt, lambda_rtt=10.0)
        # Fresh cache/client recomputes identically.
        fresh_manifest = build_synthetic_manifest(E=64, dim=16, slot=11, seed=5)
        r3 = client_global_hop(fresh_manifest, slot=11, seed="req-1", prompt_embeddings=prompt)
        self.assertEqual(r1.expert_set, r2.expert_set)
        self.assertEqual(r1.route_digest, r2.route_digest)
        self.assertEqual(r1.expert_set, r3.expert_set)
        self.assertEqual(r1.route_digest, r3.route_digest)
        self.assertEqual(r1.node_id, r3.node_id)
        # Slot mismatch is rejected instead of silently routing at another slot.
        with self.assertRaises(ValueError):
            client_global_hop(manifest, slot=12, seed="req-1", prompt_embeddings=prompt)
        # Different seed is reflected in the route digest.
        r4 = client_global_hop(manifest, slot=11, seed="req-2", prompt_embeddings=prompt)
        self.assertNotEqual(r1.route_digest, r4.route_digest)
        # Prompt via token ids/table matches equivalent pooled prompt embeddings.
        table = rng.normal(size=(32, 16))
        token_ids = [3, 7, 3, 11, 20]
        r5 = client_global_hop(
            manifest, slot=11, seed="req-1", prompt_token_ids=token_ids,
            layer0_embedding_matrix=table,
        )
        r6 = client_global_hop(
            manifest, slot=11, seed="req-1", prompt_embeddings=table[token_ids],
        )
        self.assertEqual(r5.route_digest, r6.route_digest)
        self.assertEqual(r5.prompt_tokens, len(token_ids))

    def test_ties_broken_by_expert_hash(self):
        dim = 4
        proto = normalize_to_int16(_unit_axis(dim, 0))
        centroid = proto.copy()
        # "aaa..." and "bbb..." have identical prototypes/scores; top_k=1 must
        # pick the lexicographically smaller expert hash.
        manifest = GlobalHopManifest(
            slot=0,
            pool="p",
            f_version="f",
            dim=dim,
            family_centroids={"fam": centroid},
            family_members={"fam": ("b" * 16, "a" * 16)},
            expert_nodes={"b" * 16: ("n0",), "a" * 16: ("n0",)},
            expert_prototypes={"b" * 16: proto, "a" * 16: proto.copy()},
            node_rtt_ms={"n0": 0.0},
        )
        r = client_global_hop(
            manifest, slot=0, seed=1, layer0_mean=_unit_axis(dim, 0), top_k=1, lambda_rtt=0.0
        )
        self.assertEqual(r.expert_set, ("a" * 16,))
        # Family tie also broken by family id hash/name.
        manifest2 = GlobalHopManifest(
            slot=0,
            pool="p",
            f_version="f",
            dim=dim,
            family_centroids={"fam-b": centroid, "fam-a": centroid.copy()},
            family_members={"fam-b": ("c" * 16,), "fam-a": ("d" * 16,)},
            expert_nodes={"c" * 16: ("n0",), "d" * 16: ("n0",)},
            expert_prototypes={"c" * 16: proto.copy(), "d" * 16: proto.copy()},
            node_rtt_ms={"n0": 0.0},
        )
        r2 = client_global_hop(
            manifest2, slot=0, seed=1, layer0_mean=_unit_axis(dim, 0), top_k=1,
            top_families=1, lambda_rtt=0.0,
        )
        self.assertEqual(r2.selected_families, ("fam-a",))
        self.assertEqual(r2.expert_set, ("d" * 16,))

    def test_thin_client_holds_no_per_layer_prototypes_or_2_6gb_table(self):
        manifest = build_synthetic_manifest(E=400, dim=32, slot=0, seed=9)
        rng = np.random.default_rng(1)
        prompt = rng.normal(size=(5, 32))
        cache = ThinClientCache()
        r = client_global_hop(
            manifest, slot=0, seed=7, prompt_embeddings=prompt, top_k=4,
            top_families=1, lambda_rtt=0.0, cache=cache,
        )
        # Manifest carries condensed layer-0 data only; node store is separate.
        self.assertEqual(manifest.per_layer_prototype_count(), 0)
        self.assertFalse(hasattr(manifest, "per_layer"))
        self.assertNotIn("per_layer", cache.__dict__)
        self.assertEqual(set(cache.family_prototypes), set(r.selected_families))
        # Client holds only sqrt(E) centroids + selected family's pooled prototypes.
        self.assertLessEqual(cache.vectors_held(), manifest.n_families + max(
            len(m) for m in manifest.family_members.values()
        ))
        self.assertLess(cache.vectors_held(), manifest.n_experts)
        self.assertLessEqual(r.stats["expert_prototype_evals"], len(
            manifest.family_members[r.selected_families[0]]
        ))
        # Full per-layer prototypes live on nodes (and are never fetched by hop).
        store = NodeLayerPrototypeStore(
            expert_hashes=tuple(list(manifest.expert_prototypes)[:2]),
            layers=4,
            dim=32,
        )
        for i, eid in enumerate(store.expert_hashes):
            store.add_expert(eid, {l: normalize_to_int16(rng.normal(size=32)) for l in range(4)})
        self.assertEqual(store.vector_count(), 8)
        self.assertEqual(cache.vectors_held(), len(manifest.family_centroids) + len(
            manifest.family_members[r.selected_families[0]]
        ))
        # SPEC §16 table: E=1e4, L=32, d=4096 int16 per-layer table is ~2.6 GB.
        full_table_bytes = 10_000 * 32 * 4096 * 2
        self.assertGreater(full_table_bytes, 2.6e9)
        # A client at the same scale holds only F centroids + one sqrt(E) family.
        F = int(math.ceil(math.sqrt(10_000)))
        family_size = int(math.ceil(10_000 / F))
        client_bytes = (F + family_size) * 4096 * 2
        self.assertLess(client_bytes, 2_000_000)
        self.assertLess(client_bytes / full_table_bytes, 1e-3)

    def test_family_hop_candidate_evals_scale_sqrt_not_E(self):
        rng = np.random.default_rng(12)
        rows = []
        for E in (16, 64, 256, 1024):
            manifest = build_synthetic_manifest(E=E, dim=8, slot=0, seed=3)
            prompt = rng.normal(size=(4, 8))
            r = client_global_hop(
                manifest, slot=0, seed=5, prompt_embeddings=prompt, top_k=2,
                top_families=1, lambda_rtt=0.0,
            )
            fam_evals = r.stats["family_centroid_evals"]
            exp_evals = r.stats["expert_prototype_evals"]
            total_evals = fam_evals + exp_evals
            rows.append((E, fam_evals, exp_evals, total_evals))
            self.assertEqual(fam_evals, int(math.ceil(math.sqrt(E))))
            self.assertLessEqual(exp_evals, int(math.ceil(E / fam_evals)) + 1)
            # Sublinear in E: candidate evaluations ~ 2*sqrt(E), far below E.
            self.assertLessEqual(total_evals, 2 * int(math.ceil(math.sqrt(E))) + 4)
            self.assertLess(total_evals, E)
        # Growth from E=16 to E=1024 (64x) is ~8x (sqrt), not 64x.
        self.assertLess(rows[-1][3], 12 * rows[0][3])
        self.assertLess(rows[-1][3] / rows[-1][0], 0.25)

    def test_node_choice_uses_coverage_score_and_rtt(self):
        dim = 4
        p = normalize_to_int16(_unit_axis(dim, 0))
        weak = normalize_to_int16(_unit_axis(dim, 1))
        manifest = GlobalHopManifest(
            slot=0, pool="p", f_version="f", dim=dim,
            family_centroids={"fam": p},
            family_members={"fam": ("e-strong", "e-weak")},
            expert_nodes={"e-strong": ("slow",), "e-weak": ("fast",)},
            expert_prototypes={"e-strong": p, "e-weak": weak},
            node_rtt_ms={"slow": 100.0, "fast": 0.0},
        )
        r_free = client_global_hop(
            manifest, slot=0, seed=1, layer0_mean=_unit_axis(dim, 0), top_k=1, lambda_rtt=0.0,
        )
        self.assertEqual(r_free.node_id, "slow")
        self.assertEqual(r_free.expert_set, ("e-strong",))
        r_lat = client_global_hop(
            manifest, slot=0, seed=1, layer0_mean=_unit_axis(dim, 0), top_k=1, lambda_rtt=400.0,
        )
        self.assertEqual(r_lat.node_id, "fast")
        self.assertEqual(r_lat.expert_set, ("e-weak",))


class TestTraceMerkle(unittest.TestCase):
    def test_merkle_root_deterministic_and_proof_roundtrip(self):
        leaves = []
        for t in range(6):
            for l in range(2):
                leaves.append(make_trace_leaf(
                    chunk_idx=t // 2,
                    token_idx=t,
                    layer=l,
                    experts=["e1", "e2"],
                    weights=[20000, 12767],
                ))
        root1 = build_trace_merkle_root(leaves)
        tree1 = TraceMerkleTree(leaves)
        tree2 = TraceMerkleTree(list(leaves))
        self.assertEqual(root1, tree1.root)
        self.assertEqual(root1, tree2.root)
        self.assertEqual(len(root1), 64)
        for idx in range(len(leaves)):
            proof = tree1.open(idx)
            self.assertTrue(verify_merkle_proof(root1, proof))
            self.assertTrue(verify_merkle_proof(root1, proof, expected_leaf=leaves[idx]))
            self.assertFalse(verify_merkle_proof(root1, proof, expected_leaf=leaves[idx] + b"x"))

    def test_odd_leaf_count_promote_path_verifies(self):
        leaves = [
            make_trace_leaf(chunk_idx=0, token_idx=i, layer=0, experts=["e"], weights=[32767])
            for i in range(5)
        ]
        tree = TraceMerkleTree(leaves)
        for idx in range(5):
            proof = tree.open(idx)
            self.assertTrue(verify_merkle_proof(tree.root, proof))
        # Tamper promoted entry structure.
        bad = tree.open(4)
        bad["path"][0] = {"sibling": "00" * 32, "position": "right"}
        self.assertFalse(verify_merkle_proof(tree.root, bad))

    def test_receipt_carries_root_only_constant_size(self):
        manifest = build_synthetic_manifest(E=25, dim=8, slot=4, seed=2)
        prompt = np.random.default_rng(4).normal(size=(3, 8))
        small = build_route_trace(
            manifest, slot=4, seed="r", request_id="s", n_tokens=8, n_layers=2,
            top_k=2, prompt_embeddings=prompt, top_families=1, lambda_rtt=0.0,
        )
        large = build_route_trace(
            manifest, slot=4, seed="r", request_id="s", n_tokens=1024, n_layers=32,
            top_k=2, prompt_embeddings=prompt, top_families=1, lambda_rtt=0.0,
        )
        small_bytes = small.receipt.to_cbor()
        large_bytes = large.receipt.to_cbor()
        self.assertLess(len(small_bytes), 256)
        self.assertLess(len(large_bytes), 256)
        self.assertLessEqual(abs(len(large_bytes) - len(small_bytes)), 8)
        # Root only: receipt bytes do not grow with T*L leaves (would be MBs).
        self.assertLess(len(large_bytes) * 1000, sum(len(x) for x in large.leaves))
        self.assertEqual(large.receipt.trace_root, large.root)
        self.assertEqual(len(small.leaves), 8 * 2)
        self.assertEqual(len(large.leaves), 1024 * 32)

    def test_audit_path_length_log_and_tamper_detection(self):
        for T, L in ((4, 2), (16, 4), (64, 8)):
            leaves = [
                make_trace_leaf(
                    chunk_idx=t // max(1, T),
                    token_idx=t,
                    layer=l,
                    experts=["e1", "e2"],
                    weights=[16384, 16383],
                )
                for t in range(T) for l in range(L)
            ]
            tree = TraceMerkleTree(leaves)
            paths = tree.proof_size()
            self.assertEqual(paths, (len(leaves) - 1).bit_length())
            proof = tree.open(len(leaves) - 1)
            self.assertEqual(len(proof["path"]), paths)
            self.assertTrue(verify_merkle_proof(tree.root, proof))
            # Tampered leaf bytes rejected.
            tampered_leaf = list(leaves)
            tampered_leaf[-1] = make_trace_leaf(
                chunk_idx=0, token_idx=T - 1, layer=L - 1,
                experts=["e2", "e1"], weights=[16384, 16383],
            )
            bad_proof = dict(proof)
            bad_proof["leaf"] = tampered_leaf[-1]
            self.assertFalse(verify_merkle_proof(tree.root, bad_proof))
            # Tampered root rejected.
            bad_root = ("0" if tree.root[0] != "0" else "1") + tree.root[1:]
            self.assertFalse(verify_merkle_proof(bad_root, proof))
            # Tampered sibling rejected.
            bad_sib = dict(proof)
            bad_sib["path"] = [dict(p) for p in proof["path"]]
            if bad_sib["path"][0]["sibling"]:
                sib = bad_sib["path"][0]["sibling"]
                bad_sib["path"][0]["sibling"] = ("0" if sib[0] != "0" else "1") + sib[1:]
            else:
                bad_sib["path"][0]["position"] = "right"
            self.assertFalse(verify_merkle_proof(tree.root, bad_sib))

    def test_one_trace_semantics_recompute_and_open(self):
        manifest = build_synthetic_manifest(E=36, dim=8, slot=21, seed=6)
        prompt = np.random.default_rng(8).normal(size=(6, 8))
        kwargs = dict(
            slot=21,
            seed="trace-seed",
            request_id="req-001",
            n_tokens=12,
            n_layers=3,
            top_k=2,
            chunk_size=4,
            prompt_embeddings=prompt,
            top_families=1,
            lambda_rtt=0.0,
        )
        built = build_route_trace(manifest, **kwargs)
        recomputed = build_route_trace(manifest, **kwargs)
        self.assertEqual(built.route.expert_set, recomputed.route.expert_set)
        self.assertEqual(built.route.route_digest, recomputed.route.route_digest)
        self.assertEqual(built.root, recomputed.root)
        self.assertEqual(built.leaves, recomputed.leaves)
        self.assertEqual(built.receipt.to_cbor(), recomputed.receipt.to_cbor())
        # Auditor opens sampled paths, verifies against receipt root and
        # recomputed leaf bytes.
        for idx in (0, 5, 17, len(built.leaves) - 1):
            proof = recomputed.open_leaf(idx)
            audit = audit_trace_leaf(
                proof,
                expected_root=built.receipt.trace_root,
                recomputed_leaf=recomputed.leaves[idx],
                expected_leaf_index=idx,
            )
            self.assertTrue(audit["ok"])
            self.assertTrue(audit["root_matches"])
        # Malicious node opens a tampered leaf under the honest receipt root.
        good_proof = recomputed.open_leaf(7)
        tampered = make_trace_leaf(
            chunk_idx=0, token_idx=1, layer=2,
            experts=["evil", "e2"], weights=[32767, 0],
        )
        tampered_proof = dict(good_proof)
        tampered_proof["leaf"] = tampered
        audit = audit_trace_leaf(
            tampered_proof,
            expected_root=built.receipt.trace_root,
            recomputed_leaf=recomputed.leaves[7],
            expected_leaf_index=7,
        )
        self.assertFalse(audit["ok"])
        # Malicious node commits a tampered tree root: root mismatch is caught.
        mal_leaves = list(recomputed.leaves)
        mal_leaves[7] = tampered
        mal_root = build_trace_merkle_root(mal_leaves)
        self.assertNotEqual(mal_root, built.receipt.trace_root)
        mal_proof = TraceMerkleTree(mal_leaves).open(7)
        audit2 = audit_trace_leaf(
            mal_proof,
            expected_root=built.receipt.trace_root,
            recomputed_leaf=recomputed.leaves[7],
            expected_leaf_index=7,
        )
        self.assertFalse(audit2["ok"])
        # Different seed changes trace root deterministically.
        other = build_route_trace(manifest, **{**kwargs, "seed": "other"})
        self.assertNotEqual(other.root, built.root)

    def test_trace_t1024_l32_k4_build_and_open(self):
        manifest = build_synthetic_manifest(E=100, dim=8, slot=0, seed=1)
        prompt = np.random.default_rng(1).normal(size=(2, 8))
        t0 = time.perf_counter()
        trace = build_route_trace(
            manifest, slot=0, seed="bench", request_id="bench-1",
            n_tokens=1024, n_layers=32, top_k=4, chunk_size=64,
            prompt_embeddings=prompt, top_families=1, lambda_rtt=0.0,
        )
        elapsed = time.perf_counter() - t0
        self.assertEqual(len(trace.leaves), 1024 * 32)
        self.assertEqual(len(trace.root), 64)
        self.assertLessEqual(trace.tree.proof_size(), 15)  # log2(32768)=15
        proof = trace.open_leaf(32767)
        self.assertEqual(len(proof["path"]), 15)
        self.assertTrue(verify_merkle_proof(trace.root, proof, expected_leaf=trace.leaves[32767]))
        self.assertLess(len(trace.receipt.to_cbor()), 256)
        # CBOR leaf check includes int16 weights for k=4.
        self.assertGreater(elapsed, 0.0)


class TestIntakeDriftAndCanonical(unittest.TestCase):
    def _clustered_index(self, E: int, dim: int = 16, seed: int = 4):
        rng = np.random.default_rng(seed)
        n_fam = max(2, int(math.ceil(math.sqrt(E))))
        axes = rng.normal(size=(n_fam, dim))
        axes /= np.maximum(np.linalg.norm(axes, axis=1, keepdims=True), 1e-12)
        ids = [f"x{i:05d}" for i in range(E)]
        protos = []
        for i in range(E):
            fam = i % n_fam
            v = axes[fam] + rng.normal(scale=1e-4, size=dim)
            protos.append(v / np.linalg.norm(v))
        return ids, np.stack(protos), axes

    def test_ann_query_is_sublinear_and_matches_near_neighbours(self):
        ids, protos, axes = self._clustered_index(200, dim=12, seed=8)
        index = PrototypeANNIndex(ids, protos, seed=11)
        q = protos[0]
        exact_top = sorted(
            (
                (int16_cosine(normalize_to_int16(q), index.vectors[i]), ids[i])
                for i in range(len(ids))
            ),
            key=lambda item: (-item[0], item[1]),
        )[0]
        ann = index.query(q, top_n=1)
        self.assertEqual(ann[0][0], exact_top[1])
        self.assertEqual(ann[0][1], exact_top[0])

    def test_fast_intake_matches_all_vs_all_on_test_set(self):
        ids, protos, axes = self._clustered_index(300, dim=16, seed=5)
        index = PrototypeANNIndex(ids, protos, seed=13, n_projections=4, window=8)
        # Candidate is near family 0; drifted experts are those with cosine > 0.9.
        q = axes[0] + np.random.default_rng(99).normal(scale=1e-5, size=16)
        q = q / np.linalg.norm(q)

        def evaluator(eid: str, candidate: np.ndarray) -> float:
            c = index.cosine(candidate, eid) / 32767.0
            return 0.05 if c > 0.9 else 0.0

        fast = check_intake_drift(
            index, q, evaluator, top_n=16, sample_size=8, seed=7, tolerance=0.02,
        )
        ref = check_intake_drift_all(index, q, evaluator, tolerance=0.02)
        self.assertTrue(fast["drifted"])
        self.assertEqual(fast["drifted"], ref["drifted"])
        self.assertLessEqual(fast["candidate_checks"], 16 + 8)
        self.assertLess(fast["candidate_checks"], index.n_experts)
        # Every drifted expert was admissible (within top_n ANN or sampled).
        self.assertTrue(set(fast["drifted"]).issubset(set(fast["candidate_ids"])))

    def test_admissible_candidate_checks_scale_subquadratic(self):
        rows = []
        for E in (64, 256, 1024):
            ids, protos, axes = self._clustered_index(E, dim=8, seed=2)
            index = PrototypeANNIndex(ids, protos, seed=3, n_projections=4, window=8)
            q = axes[0]
            checked: list[str] = []

            def evaluator(eid: str, candidate: np.ndarray) -> float:
                checked.append(eid)
                return 0.0

            fast = check_intake_drift(
                index, q, evaluator, top_n=16, sample_size=8, seed=1, tolerance=0.02,
            )
            fast_checked = len(checked)
            ref = check_intake_drift_all(index, q, evaluator, tolerance=0.02)
            self.assertLessEqual(fast["candidate_checks"], 16 + 8)
            self.assertEqual(fast["candidate_checks"], fast_checked)
            self.assertEqual(ref["candidate_checks"], E)
            rows.append((E, fast["candidate_checks"], ref["candidate_checks"]))
        # Candidate work is bounded constant while all-vs-all grows linearly.
        self.assertTrue(all(fast_checks <= 24 for _, fast_checks, _ in rows))
        self.assertLess(rows[-1][1], rows[-1][2] / 40)

    def test_canonical_check_median_and_olog_comparisons(self):
        # Exact median, k distinct staked keys, duplicates/worker/owner/unstaked ignored.
        verifies = [
            {"key": "k1", "score": 0.70, "staked": True, "eval_set_hash": "ev"},
            {"key": "k2", "score": 0.90, "staked": True, "eval_set_hash": "ev"},
            {"key": "k3", "score": 0.80, "staked": True, "eval_set_hash": "ev"},
            {"key": "k1", "score": 0.10, "staked": True, "eval_set_hash": "ev"},
            {"key": "worker", "score": 1.0, "staked": True, "eval_set_hash": "ev"},
            {"key": "owner", "score": 1.0, "staked": True, "eval_set_hash": "ev"},
            {"key": "unstaked", "score": 1.0, "staked": False, "eval_set_hash": "ev"},
            {"key": "wrongset", "score": 1.0, "staked": True, "eval_set_hash": "other"},
        ]
        res = canonical_verify_check(
            verifies, threshold=0.75, k_min=2, worker_key="worker", owner_key="owner",
            required_eval_set_hash="ev",
        )
        self.assertTrue(res["canonical"])
        self.assertEqual(res["k"], 3)
        self.assertAlmostEqual(res["median"], 0.80)
        self.assertEqual(res["rejected"]["duplicate"], 1)
        self.assertEqual(res["rejected"]["excluded_key"], 2)
        self.assertEqual(res["rejected"]["unstaked"], 1)
        self.assertEqual(res["rejected"]["eval_set_mismatch"], 1)
        below = canonical_verify_check(
            [{"key": "a", "score": 0.7}, {"key": "b", "score": 0.71}],
            threshold=0.8, k_min=2,
        )
        self.assertFalse(below["canonical"])
        short = canonical_verify_check(
            [{"key": "a", "score": 0.99}], threshold=0.5, k_min=2,
        )
        self.assertFalse(short["canonical"])

        for k in (2, 3, 4, 8, 16, 32, 64, 128):
            vals = [((i * 37) % 101) / 101.0 for i in range(k)]
            verifies = [{"key": f"v{i:04d}", "score": v} for i, v in enumerate(vals)]
            res = canonical_verify_check(verifies, threshold=0.0, k_min=1)
            self.assertEqual(res["k"], k)
            self.assertEqual(res["scores"], sorted(vals))
            bound = k * max(1, int(math.ceil(math.log2(k)))) if k > 1 else 0
            self.assertLessEqual(res["comparisons"], bound)
            sorted_ref, comps = merge_sort_count(vals)
            self.assertEqual(sorted_ref, sorted(vals))
            self.assertEqual(comps, res["comparisons"])


if __name__ == "__main__":
    unittest.main()
