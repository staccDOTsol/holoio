"""Unit tests for SPEC section 8 anti-collapse diversity metrics + gate.

Run: python -m unittest tests.test_swarm_diversity -v
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.diversity import (  # noqa: E402
    DEFAULT_THRESHOLDS,
    POOL_CONFIGS,
    duplicate_rate,
    effective_rank,
    embed_texts,
    generate_corpus,
    measure_pool,
    ngram_coverage,
    ngram_novelty,
    pairwise_cosine_stats,
    semantic_entropy,
    should_train,
    simulate_collapse,
)

RESULTS_JSON = ROOT / "results" / "collapse_sim.json"


DIVERSE_TEXTS = [
    "validator report cluster slot status ok mint verifies receipt canonical lamports",
    "validator report cluster slot status ok oracle finalizes proof ephemeral bytes",
    "validator report cluster slot status ok relayer routes manifest signed slots",
    "validator report cluster slot status ok indexer audits checkpoint anchored nodes",
    "validator report cluster slot status ok keeper batches instruction sharded keys",
    "validator report cluster slot status ok sequencer commits lineage frozen proofs",
    "validator report cluster slot status ok escrow settles epoch rented hashes",
    "validator report cluster slot status ok delegate mirrors signature writable bytes",
]

EXTERNAL_TEXTS = [
    "validator report cluster slot status ok mint finalizes receipt canonical lamports",
    "validator report cluster slot status ok oracle routes proof ephemeral bytes",
    "validator report cluster slot status ok relayer audits manifest signed slots",
    "validator report cluster slot status ok indexer batches checkpoint anchored nodes",
    "validator report cluster slot status ok keeper commits instruction sharded keys",
    "validator report cluster slot status ok sequencer verifies lineage frozen proofs",
    "validator report cluster slot status ok escrow settles epoch rented hashes",
    "validator report cluster slot status ok delegate mirrors signature writable bytes",
]


class TestEmbeddingMetrics(unittest.TestCase):
    def test_hash_embedding_deterministic_and_normalized(self):
        a = embed_texts(["validator finalizes receipt", "oracle routes proof"])
        b = embed_texts(["validator finalizes receipt", "oracle routes proof"])
        self.assertEqual(a.shape, (2, 256))
        np.testing.assert_allclose(a, b, rtol=0, atol=0)
        norms = np.linalg.norm(a, axis=1)
        np.testing.assert_allclose(norms, [1.0, 1.0], atol=1e-6)
        # Different texts produce different embeddings.
        self.assertLess(float(np.dot(a[0], a[1])), 0.99)

    def test_duplicates_collapse_metrics(self):
        texts = ["validator report cluster slot status ok"] * 6
        emb = embed_texts(texts)
        cos = pairwise_cosine_stats(emb)
        self.assertAlmostEqual(cos["mean_pairwise_cosine"], 1.0, places=5)
        self.assertAlmostEqual(cos["max_pairwise_cosine"], 1.0, places=5)
        self.assertAlmostEqual(effective_rank(emb), 1.0, places=4)
        self.assertAlmostEqual(semantic_entropy(emb), 0.0, places=5)
        self.assertAlmostEqual(duplicate_rate(texts, emb), 5.0 / 6.0, places=5)

    def test_diverse_texts_have_higher_diversity(self):
        emb = embed_texts(DIVERSE_TEXTS)
        cos = pairwise_cosine_stats(emb)
        self.assertLess(cos["mean_pairwise_cosine"], 0.80)
        self.assertGreater(effective_rank(emb), 2.0)
        self.assertGreater(semantic_entropy(emb), 0.45)
        self.assertLess(duplicate_rate(DIVERSE_TEXTS, emb), 0.30)
        dup_emb = embed_texts([DIVERSE_TEXTS[0]] * len(DIVERSE_TEXTS))
        self.assertGreater(effective_rank(emb), effective_rank(dup_emb) * 1.5)
        self.assertGreater(semantic_entropy(emb), semantic_entropy(dup_emb) + 0.25)

    def test_near_duplicate_detection(self):
        emb = np.stack([
            np.array([1.0, 0.0, 0.0]),
            np.array([0.999, 0.001, 0.0]),
            np.array([0.0, 1.0, 0.0]),
        ])
        emb = emb / np.linalg.norm(emb, axis=1, keepdims=True)
        rate = duplicate_rate(["alpha beta", "alpha beta", "gamma delta"], emb, cosine_threshold=0.97)
        self.assertAlmostEqual(rate, 1.0 / 3.0, places=6)


class TestNgramNovelty(unittest.TestCase):
    def test_batch_matching_external_has_zero_novelty(self):
        batch = EXTERNAL_TEXTS[:4]
        self.assertEqual(ngram_novelty(batch, EXTERNAL_TEXTS, 2), 0.0)
        self.assertEqual(ngram_novelty(batch, EXTERNAL_TEXTS, 3), 0.0)

    def test_unseen_ngrams_have_high_novelty(self):
        batch = [
            "quantum badger juggles tungsten lanterns beside crimson obelisks",
            "nebula ferret polishes cobalt violins under amber waterfalls",
        ]
        bi = ngram_novelty(batch, EXTERNAL_TEXTS, 2)
        tri = ngram_novelty(batch, EXTERNAL_TEXTS, 3)
        self.assertEqual(bi, 1.0)
        self.assertEqual(tri, 1.0)

    def test_novelty_drops_for_collapsed_boilerplate(self):
        collapsed = [POOL_CONFIGS["solana-idl"]["boilerplate"]] * 8
        self.assertLess(ngram_novelty(collapsed, EXTERNAL_TEXTS, 2), 0.20)
        self.assertLess(ngram_novelty(collapsed, EXTERNAL_TEXTS, 3), 0.20)
        self.assertGreater(ngram_novelty(DIVERSE_TEXTS, EXTERNAL_TEXTS, 2), 0.20)
        self.assertGreater(ngram_novelty(DIVERSE_TEXTS, EXTERNAL_TEXTS, 3), 0.40)
        # External coverage is the dual view: diverse batch covers more external n-grams.
        self.assertGreater(
            ngram_coverage(EXTERNAL_TEXTS, DIVERSE_TEXTS, 2),
            ngram_coverage(EXTERNAL_TEXTS, collapsed, 2),
        )

    def test_empty_batch_novelty_zero(self):
        self.assertEqual(ngram_novelty([], EXTERNAL_TEXTS, 2), 0.0)
        self.assertEqual(ngram_coverage([], DIVERSE_TEXTS, 2), 0.0)


class TestMeasurePoolAndGate(unittest.TestCase):
    def setUp(self):
        self.external = list(EXTERNAL_TEXTS)
        self.diverse_metrics = measure_pool(DIVERSE_TEXTS, self.external)
        self.collapsed_metrics = measure_pool(
            ["validator report cluster slot status ok"] * len(DIVERSE_TEXTS),
            self.external,
        )
        self.external_stats = measure_pool(self.external, self.external)

    def test_measure_pool_has_required_metric_fields(self):
        required = {
            "n", "mean_pairwise_cosine", "effective_rank", "semantic_entropy",
            "duplicate_rate", "bigram_novelty", "trigram_novelty",
        }
        self.assertTrue(required.issubset(self.diverse_metrics.keys()))
        self.assertEqual(self.diverse_metrics["n"], len(DIVERSE_TEXTS))
        self.assertTrue(0.0 <= self.diverse_metrics["semantic_entropy"] <= 1.0)
        self.assertTrue(0.0 <= self.diverse_metrics["duplicate_rate"] <= 1.0)
        self.assertTrue(0.0 <= self.diverse_metrics["bigram_novelty"] <= 1.0)
        self.assertTrue(0.0 <= self.diverse_metrics["trigram_novelty"] <= 1.0)

    def test_gate_allows_diverse_batch(self):
        decision, reason = should_train(self.diverse_metrics, self.external_stats, DEFAULT_THRESHOLDS)
        self.assertTrue(decision, msg=reason)
        self.assertTrue(reason.startswith("passed:"), reason)

    def test_gate_blocks_collapsed_batch_with_reasons(self):
        decision, reason = should_train(self.collapsed_metrics, self.external_stats, DEFAULT_THRESHOLDS)
        self.assertFalse(decision)
        self.assertTrue(reason.startswith("blocked:"), reason)
        for token in ("mean_pairwise_cosine", "duplicate_rate", "effective_rank", "bigram_novelty"):
            self.assertIn(token, reason)

    def test_gate_accepts_raw_text_batch_with_external_texts(self):
        decision, reason = should_train(
            DIVERSE_TEXTS, self.external_stats, DEFAULT_THRESHOLDS, external_texts=self.external
        )
        self.assertTrue(decision, msg=reason)
        collapsed = ["validator report cluster slot status ok"] * len(DIVERSE_TEXTS)
        decision2, reason2 = should_train(
            collapsed, self.external_stats, DEFAULT_THRESHOLDS, external_texts=self.external
        )
        self.assertFalse(decision2)
        self.assertIn("blocked", reason2)

    def test_gate_top_level_flags_trigger_stop_training(self):
        # Absolute-threshold-only config that diverse batch passes; collapse must still fail.
        relaxed = dict(DEFAULT_THRESHOLDS)
        relaxed["min_effective_rank_ratio"] = 0.0
        relaxed["min_semantic_entropy_ratio"] = 0.0
        ok, _ = should_train(self.diverse_metrics, self.external_stats, relaxed)
        self.assertTrue(ok)
        # One failing check is sufficient.
        strict = dict(DEFAULT_THRESHOLDS)
        strict["max_mean_cosine"] = self.diverse_metrics["mean_pairwise_cosine"] - 0.01
        ok2, reason2 = should_train(self.diverse_metrics, self.external_stats, strict)
        self.assertFalse(ok2)
        self.assertIn("mean_pairwise_cosine", reason2)

    def test_relative_rank_ratio_gate_can_fire(self):
        strict = dict(DEFAULT_THRESHOLDS)
        strict["min_effective_rank_ratio"] = 100.0
        decision, reason = should_train(self.diverse_metrics, self.external_stats, strict)
        self.assertFalse(decision)
        self.assertIn("effective_rank_norm", reason)

    def test_relative_entropy_ratio_gate_can_fire(self):
        strict = dict(DEFAULT_THRESHOLDS)
        strict["min_semantic_entropy_ratio"] = 2.5
        metrics = dict(self.diverse_metrics)
        metrics["semantic_entropy"] = 1.0
        external = dict(self.external_stats)
        external["semantic_entropy"] = 1.0
        decision, reason = should_train(metrics, external, strict)
        self.assertFalse(decision)
        self.assertIn("semantic_entropy", reason)


class TestCollapseSimulation(unittest.TestCase):
    def test_simulation_all_checks_true(self):
        result = simulate_collapse(seed=42)
        self.assertTrue(result["all_checks"], msg=json.dumps(result["checks"], indent=2))
        self.assertEqual(set(result["pools"].keys()), set(POOL_CONFIGS.keys()))
        for name, pool in result["pools"].items():
            self.assertTrue(pool["all_checks"], msg=f"{name}: {pool['checks']}")
            self.assertIsNotNone(pool["trigger_round"])
            # Echo rounds have a clear downward trajectory of diversity.
            initial = pool["rounds"][0]
            final_echo = pool["rounds"][-2]
            injected = pool["rounds"][-1]
            self.assertTrue(initial["train_allowed"])
            self.assertFalse(final_echo["train_allowed"])
            self.assertTrue(injected["train_allowed"])
            self.assertGreater(
                final_echo["metrics"]["mean_pairwise_cosine"],
                initial["metrics"]["mean_pairwise_cosine"],
            )
            self.assertLess(
                final_echo["metrics"]["effective_rank"],
                initial["metrics"]["effective_rank"],
            )
            self.assertLess(
                final_echo["metrics"]["semantic_entropy"],
                initial["metrics"]["semantic_entropy"],
            )
            self.assertGreater(
                final_echo["metrics"]["duplicate_rate"],
                initial["metrics"]["duplicate_rate"],
            )
            self.assertLess(
                injected["metrics"]["mean_pairwise_cosine"],
                final_echo["metrics"]["mean_pairwise_cosine"],
            )
            self.assertGreater(
                injected["metrics"]["effective_rank"],
                final_echo["metrics"]["effective_rank"],
            )

    def test_simulation_is_deterministic(self):
        a = simulate_collapse(seed=123, pool_names=["solana-idl"], n_agents=8, echo_rounds=5)
        b = simulate_collapse(seed=123, pool_names=["solana-idl"], n_agents=8, echo_rounds=5)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_generate_corpus_unique(self):
        rng = np.random.default_rng(7)
        texts = generate_corpus(POOL_CONFIGS["solana-idl"], 25, rng)
        self.assertEqual(len(texts), 25)
        self.assertEqual(len(set(texts)), 25)
        self.assertTrue(all(t.startswith(POOL_CONFIGS["solana-idl"]["boilerplate"]) for t in texts))

    def test_unknown_pool_raises(self):
        with self.assertRaises(KeyError):
            simulate_collapse(pool_names=["does-not-exist"])

    def test_results_json_artifact_all_checks_true(self):
        self.assertTrue(RESULTS_JSON.exists(), f"missing {RESULTS_JSON}; run scripts/collapse_sim.py")
        data = json.loads(RESULTS_JSON.read_text())
        self.assertTrue(data["all_checks"])
        self.assertTrue(data["checks"])
        for key, val in data["checks"].items():
            self.assertTrue(val, msg=f"check failed: {key}")
        for name, pool in data["pools"].items():
            self.assertTrue(pool["all_checks"], msg=name)
            self.assertEqual(len(pool["rounds"]), 8)  # initial + 6 echo + injected
            self.assertEqual(pool["rounds"][0]["phase"], "initial")
            self.assertEqual(pool["rounds"][-1]["phase"], "injected")


if __name__ == "__main__":
    unittest.main(verbosity=2)
