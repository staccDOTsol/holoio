"""Tests for swarm.scale_ckpt_challenge.

SPEC v0.10-v0.12:
  * §16 fix 4 manifest checkpoints every M windows, O(M*K) bootstrap replay
  * §16 fix 5 VRF-sampled weight challenges at rate q = 1/H
  * §2.9.5 paid open challenger + bounty split beta
  * §2.9.12 recomputable conflict graph + stake-weighted sampling
  * §10 item 6 two clients + two nodes, 1000 requests, zero mismatches

Run with:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_scale_ckpt_challenge -v
"""

from __future__ import annotations

import copy
import json
import math
import sys
import unittest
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
    INT16_SCALE,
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
    TraceError,
    WeightChallengeSampler,
    apply_window,
    beacon_seed,
    bootstrap_from_checkpoint,
    build_checkpoint,
    build_conflict_graph,
    canonical_json,
    cbor_decode,
    cbor_encode,
    compute_reference_trace,
    derive_hidden_states,
    derive_prompt_tokens,
    detection_probability,
    eligible_verifiers,
    expected_challenges_per_window,
    generate_checkpoints,
    graph_distances,
    initial_state,
    make_anchored_receipt,
    make_cairn,
    make_scale_workload,
    make_synthetic_manifest,
    manifest_hash,
    merkle_proof,
    merkle_root,
    open_trace_leaf,
    pool_prompt_embedding,
    replica_ids,
    replay_from_genesis,
    required_windows_for_detection,
    run_two_client_two_node_check,
    sample_verifier,
    sample_weight_challenges,
    sha256_hex,
    split_slash,
    state_hash,
    verify_checkpoint_record,
    verify_merkle_proof,
)


# ---------------------------------------------------------------------------
# CBOR / Merkle helpers
# ---------------------------------------------------------------------------


class TestCborAndMerkle(unittest.TestCase):
    def test_cbor_canonical_deterministic(self):
        a = cbor_encode({"b": [1, -2, "x"], "a": {"k": True}, "c": None})
        b = cbor_encode({"c": None, "a": {"k": True}, "b": [1, -2, "x"]})
        self.assertEqual(a, b)
        self.assertEqual(
            cbor_decode(a), {"a": {"k": True}, "b": [1, -2, "x"], "c": None}
        )
        # field order in the trace schema is canonicalized by key sorting
        trace_a = {"f_version": "f/0.12", "slot": 1, "experts": ["a"]}
        trace_b = {"experts": ["a"], "slot": 1, "f_version": "f/0.12"}
        self.assertEqual(cbor_encode(trace_a), cbor_encode(trace_b))

    def test_merkle_proofs_all_indices_and_tamper(self):
        for n in range(1, 10):
            leaves = [cbor_encode({"i": i, "v": f"leaf-{i}"}) for i in range(n)]
            root = merkle_root(leaves)
            self.assertEqual(len(root), 64)
            self.assertEqual(root, merkle_root(leaves))
            for idx in range(n):
                proof = merkle_proof(leaves, idx)
                self.assertTrue(verify_merkle_proof(root, idx, leaves[idx], proof))
                # wrong index verifies only if hash collision (never)
                if n > 1:
                    other = (idx + 1) % n
                    self.assertFalse(
                        verify_merkle_proof(root, other, leaves[idx], proof)
                    )
                tampered = bytearray(leaves[idx])
                tampered[-1] ^= 0x01
                self.assertFalse(
                    verify_merkle_proof(root, idx, bytes(tampered), proof)
                )
                if proof:
                    bad_proof = list(proof)
                    bad_proof[0] = ("00" * 32)
                    self.assertFalse(
                        verify_merkle_proof(root, idx, leaves[idx], bad_proof)
                    )
            if n > 1:
                changed = list(leaves)
                changed[0] = cbor_encode({"i": 999})
                self.assertNotEqual(root, merkle_root(changed))
        with self.assertRaises(ValueError):
            merkle_root([])
        with self.assertRaises(IndexError):
            merkle_proof([b"a"], 1)

    def test_int16_softmax_weights_sum_and_bounds(self):
        # local Arrow trace weights are int16 and quantized deterministically.
        manifest = make_synthetic_manifest(1234)
        request = {"request_id": "r-0", "prompt": "weight check", "seed": 3}
        trace_a = LocalNodeA().trace(
            manifest, request, GlobalClientA().route(manifest, request["prompt"]), "node-a"
        )
        trace_b = LocalNodeB().trace(
            manifest, request, GlobalClientB().route(manifest, request["prompt"]), "node-b"
        )
        self.assertEqual(trace_a["leaves"], trace_b["leaves"])
        for body in trace_a["leaf_bodies"]:
            weights = body["weights"]
            k = int(manifest["k"])
            self.assertEqual(len(weights) % k, 0)
            for tok in range(len(weights) // k):
                chunk = weights[tok * k : (tok + 1) * k]
                self.assertEqual(sum(chunk), INT16_SCALE)
                self.assertTrue(all(0 <= w <= 32767 for w in chunk))


# ---------------------------------------------------------------------------
# §16 fix 4: manifest checkpoints every M windows
# ---------------------------------------------------------------------------

TEST_WINDOWS = 240
TEST_K = 10
TEST_M = 20


class TestManifestCheckpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.windows = make_scale_workload(TEST_WINDOWS, TEST_K, seed=42)
        cls.gen = generate_checkpoints(
            cls.windows, TEST_M, anchor_lag_slots=1
        )
        cls.chain = cls.gen["chain"]
        cls.store = cls.gen["store"]
        cls.checkpoints = cls.gen["checkpoints"]

    def test_workload_shape(self):
        self.assertEqual(len(self.windows), TEST_WINDOWS)
        for w, win in self.windows.items():
            self.assertEqual(len(win["cairns"]), TEST_K)
            self.assertEqual(win["slot"], w * 10 + TEST_K - 1)
        self.assertEqual(self.gen["total_cairns"], TEST_WINDOWS * TEST_K)
        self.assertGreater(len(self.gen["final_state"]["canonical"]), 100)

    def test_checkpoint_anchored_every_M_windows(self):
        expected_windows = [
            w for w in range(TEST_WINDOWS) if (w + 1) % TEST_M == 0
        ]
        self.assertEqual(
            [cp["window"] for cp in self.checkpoints], expected_windows
        )
        prev = GENESIS_PREV
        for entry in self.checkpoints:
            record = entry["checkpoint"]
            verify_checkpoint_record(record)
            self.assertEqual(record["schema"], CHECKPOINT_SCHEMA)
            self.assertEqual(record["prev_checkpoint_hash"], prev)
            self.assertEqual(record["window"], entry["window"])
            self.assertEqual(record["slot"], self.windows[entry["window"]]["slot"])
            self.assertEqual(entry["anchor_slot"], record["slot"] + 1)
            self.assertTrue(
                self.chain.verify_anchor(entry["anchor"])
            )
            self.assertEqual(
                entry["anchor"]["memo"]["checkpoint_hash"],
                record["checkpoint_hash"],
            )
            prev = record["checkpoint_hash"]
        # Every anchor is distinct and monotonically increasing.
        hashes = [cp["checkpoint"]["checkpoint_hash"] for cp in self.checkpoints]
        self.assertEqual(len(hashes), len(set(hashes)))
        self.assertEqual(len(self.chain.anchors()), len(self.checkpoints))

    def test_bootstrap_equivalence_and_bounded_replay(self):
        target = 238  # 19 windows after the checkpoint at window 219
        finalized_slot = self.windows[target]["slot"]
        result = bootstrap_from_checkpoint(
            self.windows,
            self.chain,
            self.store,
            target_window=target,
            finalized_slot=finalized_slot,
            M=TEST_M,
            K_bound=TEST_K,
        )
        self.assertTrue(result["checkpoint_used"])
        self.assertEqual(result["checkpoint_window"], 219)
        self.assertEqual(result["checkpoint_anchor_slot"], 219 * 10 + 9 + 1)
        self.assertEqual(result["replayed_windows"], 19)
        self.assertEqual(result["replayed_cairns"], 190)
        self.assertEqual(result["replay_bound_MK"], TEST_M * TEST_K)
        self.assertTrue(result["within_bound"])
        self.assertLessEqual(result["replayed_cairns"], TEST_M * TEST_K)
        self.assertLessEqual(result["replayed_windows"], TEST_M)
        self.assertTrue(result["equivalent_state_hash"])
        self.assertTrue(result["equivalent_manifest_hash"])
        self.assertTrue(result["equivalent_state"])
        self.assertEqual(result["genesis_cairns"], 239 * TEST_K)
        self.assertGreater(result["reduction_factor"], 10.0)
        # Verify against an independent full replay from genesis.
        full = replay_from_genesis(self.windows, target)
        self.assertEqual(result["state"], full["state"])
        self.assertEqual(result["state_hash"], full["state_hash"])
        self.assertEqual(result["manifest_hash"], full["manifest_hash"])
        self.assertEqual(full["replayed_cairns"], 239 * TEST_K)

    def test_bootstrap_equivalence_at_checkpoint_and_before_first(self):
        # At a checkpoint boundary: zero replay needed.
        target = 219
        finalized_slot = self.windows[target]["slot"] + 1
        at_cp = bootstrap_from_checkpoint(
            self.windows,
            self.chain,
            self.store,
            target_window=target,
            finalized_slot=finalized_slot,
            M=TEST_M,
            K_bound=TEST_K,
        )
        self.assertTrue(at_cp["checkpoint_used"])
        self.assertEqual(at_cp["checkpoint_window"], 219)
        self.assertEqual(at_cp["replayed_windows"], 0)
        self.assertEqual(at_cp["replayed_cairns"], 0)
        self.assertTrue(at_cp["within_bound"])
        self.assertTrue(at_cp["equivalent_state_hash"])
        self.assertTrue(at_cp["equivalent_manifest_hash"])

        # Before the first checkpoint: falls back to genesis, still < M windows.
        early = bootstrap_from_checkpoint(
            self.windows,
            self.chain,
            self.store,
            target_window=10,
            finalized_slot=finalized_slot,
            M=TEST_M,
            K_bound=TEST_K,
        )
        self.assertFalse(early["checkpoint_used"])
        self.assertEqual(early["replayed_windows"], 11)
        self.assertEqual(early["replayed_cairns"], 11 * TEST_K)
        self.assertTrue(early["within_bound"])
        self.assertTrue(early["equivalent_state_hash"])
        self.assertTrue(early["equivalent_manifest_hash"])

    def test_only_latest_finalized_checkpoint_is_used(self):
        target = 238
        # cp at window 219 anchored at slot 2200; finalized at 2199 -> cp 199
        before = bootstrap_from_checkpoint(
            self.windows,
            self.chain,
            self.store,
            target_window=target,
            finalized_slot=2199,
            M=TEST_M,
            K_bound=TEST_K,
            verify_equivalence=False,
        )
        self.assertTrue(before["checkpoint_used"])
        self.assertEqual(before["checkpoint_window"], 199)
        # At slot 2200 the newer checkpoint at window 219 becomes finalized.
        at = bootstrap_from_checkpoint(
            self.windows,
            self.chain,
            self.store,
            target_window=target,
            finalized_slot=2200,
            M=TEST_M,
            K_bound=TEST_K,
            verify_equivalence=False,
        )
        self.assertEqual(at["checkpoint_window"], 219)
        self.assertEqual(at["replayed_cairns"], 190)
        # set_finalized_slot is honored when finalized_slot arg is omitted.
        self.chain.set_finalized_slot(2199)
        try:
            anchor = self.chain.latest_finalized_checkpoint()
            self.assertEqual(anchor["window"], 199)
        finally:
            self.chain.set_finalized_slot(-1)
        # A checkpoint newer than target_window is never used.
        future = bootstrap_from_checkpoint(
            self.windows,
            self.chain,
            self.store,
            target_window=100,
            finalized_slot=999999,
            M=TEST_M,
            K_bound=TEST_K,
            verify_equivalence=False,
        )
        self.assertFalse(future["checkpoint_used"])
        self.assertEqual(future["replayed_windows"], 101)

    def test_checkpoint_hash_depends_on_state_prev_and_f_version(self):
        state_a = replay_from_genesis(self.windows, 19)["state"]
        state_b = replay_from_genesis(self.windows, 39)["state"]
        cp_a = build_checkpoint(state_a, 19)
        cp_a2 = build_checkpoint(state_a, 19)
        cp_b = build_checkpoint(state_b, 39)
        self.assertEqual(cp_a["checkpoint_hash"], cp_a2["checkpoint_hash"])
        self.assertNotEqual(cp_a["state_hash"], cp_b["state_hash"])
        self.assertNotEqual(cp_a["checkpoint_hash"], cp_b["checkpoint_hash"])
        cp_a_prev = build_checkpoint(
            state_a, 19, prev_checkpoint_hash=sha256_hex("other")
        )
        self.assertNotEqual(cp_a["checkpoint_hash"], cp_a_prev["checkpoint_hash"])
        self.assertNotEqual(cp_a["manifest_hash"], cp_b["manifest_hash"])

    def test_tampered_checkpoint_and_store_rejected(self):
        cp = self.checkpoints[5]["checkpoint"]
        bad = copy.deepcopy(cp)
        bad["manifest_hash"] = sha256_hex("tampered")
        with self.assertRaises(ManifestCheckpointError):
            verify_checkpoint_record(bad)
        store = CheckpointStore()
        store.publish(cp, replay_from_genesis(self.windows, cp["window"])["state"])
        stored = store._states[cp["state_hash"]]  # deliberate tamper
        stored["counters"]["claim"] = 999999
        with self.assertRaises(ManifestCheckpointError):
            store.load(cp)
        # Wrong state for a checkpoint fails publish.
        other_state = replay_from_genesis(self.windows, 0)["state"]
        with self.assertRaises(ManifestCheckpointError):
            store.publish(cp, other_state)
        # Tampered anchor memo / record is rejected.
        chain = MockCheckpointAnchorChain()
        anchor = chain.anchor(cp, 123)
        tampered_anchor = copy.deepcopy(anchor)
        tampered_anchor["memo"]["state_hash"] = "ff" * 32
        with self.assertRaises(ManifestCheckpointError):
            chain.verify_anchor(tampered_anchor)
        # Simulate a corrupted chain anchor selected as latest.
        chain._anchors[0]["memo"]["state_hash"] = "ff" * 32
        try:
            with self.assertRaises(ManifestCheckpointError):
                chain.latest_finalized_checkpoint(123)
        finally:
            chain._anchors[0]["memo"] = copy.deepcopy(anchor["memo"])
        self.assertEqual(chain.latest_finalized_checkpoint(123)["window"], cp["window"])

    def test_state_hash_equal_after_different_apply_order(self):
        state0 = initial_state()
        w0 = self.windows[0]
        s_a = apply_window(state0, 0, w0["slot"], w0["cairns"])
        s_b = apply_window(state0, 0, w0["slot"], list(reversed(w0["cairns"])))
        # f sorts by (slot, hash), so input order does not matter.
        self.assertEqual(state_hash(s_a), state_hash(s_b))
        self.assertEqual(manifest_hash(s_a), manifest_hash(s_b))


# ---------------------------------------------------------------------------
# §16 fix 5: VRF-sampled weight challenges
# ---------------------------------------------------------------------------


class TestWeightChallenges(unittest.TestCase):
    def test_rates_q_and_expected_load(self):
        sampler = WeightChallengeSampler(H=100)
        self.assertEqual(sampler.H, 100)
        self.assertEqual(sampler.q, Fraction(1, 100))
        self.assertAlmostEqual(sampler.q_float, 0.01)
        E, m, H = 1000, 2, 100
        self.assertEqual(len(replica_ids(E, m)), E * m)
        self.assertAlmostEqual(expected_challenges_per_window(E, m, H), 20.0)
        self.assertEqual(E * m, 2000)  # all-replica challenge baseline per window
        self.assertAlmostEqual(
            expected_challenges_per_window(E, m, H) / (E * m), 1.0 / H
        )
        # Default H matches DEFAULT_H.
        self.assertEqual(DEFAULT_H, 100)
        self.assertEqual(WeightChallengeSampler().H, 100)
        with self.assertRaises(ValueError):
            WeightChallengeSampler(H=0)
        with self.assertRaises(ValueError):
            WeightChallengeSampler(q=1.5)
        with self.assertRaises(ValueError):
            expected_challenges_per_window(10, 2, 0)

    def test_sample_counts_total_load_and_determinism(self):
        E, m, H = 1000, 2, 100
        ids = replica_ids(E, m)
        sampler = WeightChallengeSampler(H=H)
        slot_hash = sha256_hex("finalized-slot-314159265")
        counts = []
        challenged_sets = []
        for w in range(100):
            result = sampler.sample(beacon_seed(slot_hash, w), ids)
            counts.append(result["count"])
            challenged_sets.append(tuple(result["challenged"]))
            self.assertEqual(result["count"], len(result["challenged"]))
            # Never anywhere close to 2000/window.
            self.assertLess(result["count"], 80)
            # Each challenged replica appears once.
            self.assertEqual(len(set(result["challenged"])), result["count"])
        total = sum(counts)
        trials = 100 * len(ids)
        expected_total = 100 * (E * m / H)
        mean_per_window = total / 100.0
        empirical_rate = total / trials
        self.assertAlmostEqual(mean_per_window, 20.0, delta=2.0)
        self.assertLess(abs(total - expected_total), 200)
        self.assertLess(abs(empirical_rate - 0.01), 0.002)
        # O(E*m/H): total is far below all-replica baseline 2000 * 100.
        self.assertLess(total, 0.02 * (100 * E * m))
        self.assertGreater(2000 * 100 / max(total, 1), 50.0)
        # Deterministic: same seed+window gives same set, new window changes it.
        again = sampler.sample(beacon_seed(slot_hash, 0), ids)
        self.assertEqual(tuple(again["challenged"]), challenged_sets[0])
        self.assertNotEqual(challenged_sets[0], challenged_sets[1])
        # seed derivation is deterministic and domain-separated.
        self.assertEqual(beacon_seed(slot_hash, 0), beacon_seed(slot_hash, 0))
        self.assertNotEqual(beacon_seed(slot_hash, 0), beacon_seed(slot_hash, 1))
        self.assertNotEqual(
            beacon_seed(slot_hash, 0, domain="a"),
            beacon_seed(slot_hash, 0, domain="b"),
        )

    def test_per_replica_expected_once_per_H_windows(self):
        sampler = WeightChallengeSampler(H=10)
        ids = [f"rep-{i:04d}" for i in range(2000)]
        total_hits = 0
        ever = 0
        for rep in ids:
            hits = 0
            for w in range(10):
                if sampler.is_challenged(beacon_seed("slot-rate", w), rep):
                    hits += 1
            total_hits += hits
            ever += 1 if hits else 0
        # Each replica expected once per H=10 windows.
        self.assertAlmostEqual(total_hits / len(ids), 1.0, delta=0.08)
        # Probability at least one in H windows = 1 - (1 - 1/H)^H ~ 0.6513.
        self.assertAlmostEqual(
            ever / len(ids), detection_probability(1.0 / 10, 10), delta=0.03
        )

    def test_q_bounds(self):
        ids = [f"r{i}" for i in range(1000)]
        all_sampler = WeightChallengeSampler(H=1)
        r_all = all_sampler.sample("seed", ids)
        self.assertEqual(r_all["count"], 1000)
        none_sampler = WeightChallengeSampler(q=Fraction(0, 1))
        self.assertEqual(none_sampler.sample("seed", ids)["count"], 0)
        ten = WeightChallengeSampler(q=0.1)
        total = sum(
            ten.sample(beacon_seed("slot-q", w), ids)["count"] for w in range(20)
        )
        self.assertAlmostEqual(total / (20 * 1000), 0.1, delta=0.02)
        # H derived q == 1/H exactly, floating point q=0.01 gives same rate.
        explicit = WeightChallengeSampler(q=0.01)
        self.assertEqual(explicit.q, Fraction(1, 100))

    def test_detection_probability_formula(self):
        q = 0.01
        self.assertAlmostEqual(detection_probability(q, 100), 1 - 0.99**100, places=12)
        self.assertAlmostEqual(detection_probability(q, 100), 0.6339676587, places=6)
        self.assertAlmostEqual(detection_probability(q, 200), 0.8660203251, places=6)
        self.assertAlmostEqual(detection_probability(q, 500), 0.9934294430, places=6)
        self.assertAlmostEqual(detection_probability(q, 1000), 0.9999568, places=6)
        values = [detection_probability(q, n) for n in (0, 1, 100, 200, 500)]
        self.assertEqual(values, sorted(values))
        # Matches the §2.9.13 catch curve: c=5%, p=1% => 1-(1-0.0005)^9200 ~ 0.99.
        self.assertEqual(
            detection_probability(0.0005, n=9200),
            1 - (1 - 0.0005) ** 9200,
        )
        self.assertAlmostEqual(
            detection_probability(0.0005, 9200), 0.99, delta=0.005
        )
        self.assertEqual(required_windows_for_detection(q, 0.99), 459)
        self.assertEqual(required_windows_for_detection(q, 0.5), 69)
        self.assertEqual(detection_probability(1.0, 1), 1.0)
        self.assertEqual(detection_probability(0.0, 100), 0.0)

    def test_empirical_fake_replica_detection_matches_curve(self):
        sampler = WeightChallengeSampler(H=100)
        slot_hash = sha256_hex("catch-curve-slot")
        reps = 2000
        observed = {}
        for n in (50, 100, 200, 400):
            caught = 0
            seeds = [beacon_seed(slot_hash, w) for w in range(n)]
            for r in range(reps):
                rid = f"fake-replica-{r:04d}"
                if any(sampler.is_challenged(seed, rid) for seed in seeds):
                    caught += 1
            rate = caught / reps
            observed[n] = rate
            self.assertAlmostEqual(
                rate, detection_probability(0.01, n), delta=0.025
            )
        self.assertEqual(list(observed), sorted(observed))
        self.assertEqual(
            list(observed.values()), sorted(observed.values())
        )
        # Mean windows until first challenge ~ 1/q = H = 100.
        caught = 0
        total_windows = 0
        seeds_2000 = [beacon_seed(slot_hash, w) for w in range(2000)]
        for r in range(1000):
            rid = f"fake-until-{r:04d}"
            for w, seed in enumerate(seeds_2000):
                if sampler.is_challenged(seed, rid):
                    caught += 1
                    total_windows += w + 1
                    break
        self.assertEqual(caught, 1000)
        mean_windows = total_windows / caught
        self.assertAlmostEqual(mean_windows, 100.0, delta=15.0)
        # No fake replica is safe once challenged: ticket check is independent
        # of whether the replica behaved in earlier windows.

    def test_sample_weight_challenges_helper(self):
        ids = replica_ids(100, 2)
        out = sample_weight_challenges("slot-hash-1", 7, ids, H=50)
        self.assertEqual(out["window"], 7)
        self.assertEqual(out["H"], 50)
        self.assertAlmostEqual(out["q"], 0.02)
        self.assertEqual(out["replica_count"], 200)
        self.assertAlmostEqual(out["expected"], 4.0)
        self.assertEqual(out["count"], len(out["challenged"]))
        again = sample_weight_challenges("slot-hash-1", 7, list(reversed(ids)), H=50)
        self.assertEqual(out["challenged"], again["challenged"])


# ---------------------------------------------------------------------------
# §2.9.5: paid open challenger
# ---------------------------------------------------------------------------


class TestOpenChallenger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = make_synthetic_manifest(314159265)
        cls.request = {
            "request_id": "req-paid-0001",
            "prompt": "open challenger replay mismatch leaf",
            "seed": 42,
        }
        cls.trace = compute_reference_trace(
            cls.manifest, cls.request, "node-a"
        )
        cls.honest_receipt = make_anchored_receipt(
            cls.trace,
            cls.request,
            node="node-a",
            owner="owner-node-a",
            anchor_slot=1000,
            slash_amount=1000,
        )
        # Build a fake receipt where leaf 2 commits a different expert/weight.
        cls.fake_leaves = [bytearray(leaf) for leaf in cls.trace["leaves"]]
        bad_body = copy.deepcopy(cls.trace["leaf_bodies"][2])
        bad_body["experts"][0] = "f" * 64
        bad_body["weights"][0] = (int(bad_body["weights"][0]) + 1) % 32768
        cls.fake_leaves[2] = bytearray(cbor_encode(bad_body))
        cls.fake_root = merkle_root(cls.fake_leaves)
        cls.fake_receipt = copy.deepcopy(cls.honest_receipt)
        cls.fake_receipt["trace_root"] = cls.fake_root
        cls.fake_proof_2 = merkle_proof(cls.fake_leaves, 2)
        cls.fake_proof_0 = merkle_proof(cls.fake_leaves, 0)

    def make_system(self, *, beta=0.5, receipt=None, W=150, bond_required=0, stake=1000):
        system = OpenChallengeSystem(
            {self.manifest["slot"]: self.manifest},
            W=W,
            beta=beta,
            bond_required=bond_required,
        )
        system.register_node("node-a", stake, owner="owner-node-a")
        system.register_receipt(receipt or self.fake_receipt)
        return system

    def test_split_slash_default_half_and_beta_variants(self):
        default = split_slash(1000)
        self.assertEqual(default["challenger_bounty"], 500)
        self.assertEqual(default["burn"], 500)
        self.assertEqual(default["slash"], 1000)
        self.assertEqual(default["beta"], 0.5)
        self.assertEqual(default["challenger_bounty"] + default["burn"], 1000)
        quarter = split_slash(1000, 0.25)
        self.assertEqual((quarter["challenger_bounty"], quarter["burn"]), (250, 750))
        zero = split_slash(1000, 0)
        self.assertEqual((zero["challenger_bounty"], zero["burn"]), (0, 1000))
        full = split_slash(1000, 1)
        self.assertEqual((full["challenger_bounty"], full["burn"]), (1000, 0))
        odd = split_slash(1001, Fraction(1, 2))
        self.assertEqual((odd["challenger_bounty"], odd["burn"]), (500, 501))
        self.assertEqual(odd["challenger_bounty"] + odd["burn"], 1001)
        with self.assertRaises(ValueError):
            split_slash(1000, 1.5)
        with self.assertRaises(ValueError):
            split_slash(-1)

    def test_honest_receipt_replay_matches_and_challenge_rejected(self):
        replay = compute_reference_trace(
            self.manifest, self.request, "node-a"
        )
        self.assertEqual(replay["leaves"], self.trace["leaves"])
        self.assertEqual(replay["root"], self.honest_receipt["trace_root"])
        opened = open_trace_leaf(self.trace, 1)
        self.assertTrue(
            verify_merkle_proof(
                self.honest_receipt["trace_root"],
                opened["leaf_index"],
                bytes.fromhex(opened["leaf_hex"]),
                opened["proof"],
            )
        )
        system = self.make_system(receipt=self.honest_receipt)
        res = system.post_challenge(
            "honest-challenger",
            "req-paid-0001",
            1,
            bytes.fromhex(opened["leaf_hex"]),
            opened["proof"],
            current_slot=1000,
            bond=25,
        )
        self.assertFalse(res["upheld"])
        self.assertEqual(res["status"], "rejected")
        self.assertEqual(res["reason"], "no_mismatch")
        self.assertEqual(res["slash"], 0)
        self.assertEqual(res["challenger_bounty"], 0)
        self.assertEqual(res["bond_burned"], 25)
        self.assertEqual(system.stakes["node-a"], 1000)
        self.assertEqual(system.balances["burned"], 25)
        self.assertEqual(system.balances["bounties_paid"], 0)
        self.assertNotIn("req-paid-0001", system.resolved)

    def test_fake_receipt_upheld_mismatch_leaf_and_payout_split(self):
        # Wrong (non-mismatching) leaf is rejected: replay mismatch leaf required.
        system = self.make_system()
        wrong = system.post_challenge(
            "challenger-1",
            "req-paid-0001",
            0,
            bytes.fromhex(bytes(self.fake_leaves[0]).hex()),
            self.fake_proof_0,
            current_slot=1050,
            bond=10,
        )
        self.assertFalse(wrong["upheld"])
        self.assertEqual(wrong["reason"], "no_mismatch")
        self.assertEqual(wrong["bond_burned"], 10)
        self.assertEqual(system.stakes["node-a"], 1000)
        self.assertNotIn("req-paid-0001", system.resolved)

        # Opening the actual mismatching leaf with a valid proof upholds.
        opened = bytes(self.fake_leaves[2])
        res = system.post_challenge(
            "challenger-1",
            "req-paid-0001",
            2,
            opened,
            self.fake_proof_2,
            current_slot=1050,
            bond=10,
        )
        self.assertTrue(res["upheld"])
        self.assertEqual(res["status"], "upheld")
        self.assertEqual(res["slash"], 1000)
        self.assertEqual(res["challenger_bounty"], 500)
        self.assertEqual(res["burn"], 500)
        self.assertEqual(res["beta"], 0.5)
        self.assertEqual(res["bond_posted"], 10)
        self.assertEqual(res["bond_returned"], 10)
        self.assertEqual(res["bond_burned"], 0)
        self.assertEqual(res["node_stake_before"], 1000)
        self.assertEqual(res["node_stake_after"], 0)
        self.assertEqual(system.stakes["node-a"], 0)
        self.assertEqual(system.balances["bounties_paid"], 500)
        self.assertEqual(system.balances["burned"], 10 + 500)  # wrong leaf bond + burn
        self.assertEqual(system.challenger_balances["challenger-1"], 500)
        self.assertEqual(system.payouts[-1]["bounty"], 500)
        self.assertEqual(system.payouts[-1]["burn"], 500)
        self.assertEqual(len(system.payouts), 1)
        # Mismatch leaf is required and both opened/expected values recorded.
        self.assertEqual(res["opened_leaf_hex"], opened.hex())
        self.assertNotEqual(res["replay_expected_leaf_hex"], opened.hex())
        # slash = bounty + burn conserved.
        self.assertEqual(res["challenger_bounty"] + res["burn"], res["slash"])

    def test_first_upheld_challenger_only(self):
        system = self.make_system()
        opened = bytes(self.fake_leaves[2])
        first = system.post_challenge(
            "first",
            "req-paid-0001",
            2,
            opened,
            self.fake_proof_2,
            current_slot=1100,
            bond=5,
        )
        self.assertTrue(first["upheld"])
        second = system.post_challenge(
            "second",
            "req-paid-0001",
            2,
            opened,
            self.fake_proof_2,
            current_slot=1100,
            bond=5,
        )
        self.assertFalse(second["upheld"])
        self.assertEqual(second["reason"], "already_resolved")
        self.assertEqual(second["bond_burned"], 5)
        self.assertEqual(system.challenger_balances["first"], 500)
        self.assertEqual(system.challenger_balances["second"], 0)
        self.assertEqual(system.stakes["node-a"], 0)
        self.assertEqual(len(system.payouts), 1)
        self.assertEqual(len(system.resolved), 1)
        self.assertEqual(system.balances["bounties_paid"], 500)
        # second frivolous bond burned, first bond returned
        self.assertEqual(system.balances["bonds_burned"], 5)
        self.assertEqual(system.balances["burned"], 500 + 5)

    def test_custom_beta_split_and_partial_slash(self):
        system = self.make_system(beta=0.25, stake=1000)
        opened = bytes(self.fake_leaves[2])
        res = system.post_challenge(
            "c25",
            "req-paid-0001",
            2,
            opened,
            self.fake_proof_2,
            current_slot=1000,
            slash_amount=400,
        )
        self.assertTrue(res["upheld"])
        self.assertEqual(res["slash"], 400)
        self.assertEqual(res["challenger_bounty"], 100)
        self.assertEqual(res["burn"], 300)
        self.assertEqual(res["beta"], 0.25)
        self.assertEqual(system.stakes["node-a"], 600)
        self.assertEqual(system.challenger_balances["c25"], 100)
        self.assertEqual(system.balances["burned"], 300)

    def test_invalid_challenges_rejected_matrix(self):
        opened = bytes(self.fake_leaves[2])
        # unknown receipt
        system = self.make_system()
        r = system.post_challenge(
            "c", "missing-receipt", 2, opened, self.fake_proof_2, current_slot=1000
        )
        self.assertEqual((r["upheld"], r["reason"]), (False, "unknown_receipt"))
        # not yet anchored
        r = system.post_challenge(
            "c", "req-paid-0001", 2, opened, self.fake_proof_2, current_slot=999
        )
        self.assertEqual(r["reason"], "receipt_not_yet_anchored")
        # outside challenge window (W=150; anchor=1000; last allowed 1150)
        r = system.post_challenge(
            "c", "req-paid-0001", 2, opened, self.fake_proof_2, current_slot=1151
        )
        self.assertEqual(r["reason"], "outside_challenge_window")
        # self challenge by node or owner
        for challenger in ("node-a", "owner-node-a"):
            r = system.post_challenge(
                challenger,
                "req-paid-0001",
                2,
                opened,
                self.fake_proof_2,
                current_slot=1000,
            )
            self.assertEqual((r["upheld"], r["reason"]), (False, "self_challenge"))
        # missing opened leaf
        r = system.post_challenge(
            "c", "req-paid-0001", 2, None, self.fake_proof_2, current_slot=1000
        )
        self.assertEqual(r["reason"], "missing_opened_leaf")
        # leaf index out of range
        r = system.post_challenge(
            "c", "req-paid-0001", 999, opened, self.fake_proof_2, current_slot=1000
        )
        self.assertEqual(r["reason"], "leaf_index_out_of_range")
        # forged proof
        r = system.post_challenge(
            "c",
            "req-paid-0001",
            2,
            opened,
            ["00" * 32] * len(self.fake_proof_2),
            current_slot=1000,
        )
        self.assertEqual(r["reason"], "invalid_leaf_proof")
        # valid proof but wrong leaf (committed leaf 0 equals honest replay)
        r = system.post_challenge(
            "c",
            "req-paid-0001",
            0,
            bytes(self.fake_leaves[0]),
            self.fake_proof_0,
            current_slot=1000,
        )
        self.assertEqual(r["reason"], "no_mismatch")
        # invalid bond
        r = system.post_challenge(
            "c", "req-paid-0001", 2, opened, self.fake_proof_2, current_slot=1000, bond=-1
        )
        self.assertEqual(r["reason"], "invalid_bond")
        # rejected challenges never slash the node or pay a bounty
        self.assertEqual(system.stakes["node-a"], 1000)
        self.assertEqual(system.challenger_balances["c"], 0)
        self.assertEqual(system.balances["bounties_paid"], 0)
        self.assertNotIn("req-paid-0001", system.resolved)

    def test_bond_requirement_and_slash_exceeds_stake_rejected(self):
        system = self.make_system(bond_required=10)
        opened = bytes(self.fake_leaves[2])
        r = system.post_challenge(
            "c", "req-paid-0001", 2, opened, self.fake_proof_2, current_slot=1000, bond=5
        )
        self.assertFalse(r["upheld"])
        self.assertEqual(r["reason"], "insufficient_bond")
        self.assertEqual(r["bond_burned"], 5)
        self.assertEqual(system.stakes["node-a"], 1000)
        # slash larger than stake is rejected and does not resolve the receipt.
        big = copy.deepcopy(self.fake_receipt)
        big["slash_amount"] = 2000
        system2 = self.make_system(receipt=big, stake=1000)
        r2 = system2.post_challenge(
            "c", "req-paid-0001", 2, opened, self.fake_proof_2, current_slot=1000
        )
        self.assertFalse(r2["upheld"])
        self.assertEqual(r2["reason"], "slash_exceeds_stake")
        self.assertEqual(system2.stakes["node-a"], 1000)
        self.assertNotIn("req-paid-0001", system2.resolved)

    def test_valid_challenge_at_exact_window_boundary(self):
        system = self.make_system(W=150)
        opened = bytes(self.fake_leaves[2])
        res = system.post_challenge(
            "c", "req-paid-0001", 2, opened, self.fake_proof_2, current_slot=1150
        )
        self.assertTrue(res["upheld"])
        self.assertEqual(res["slash"], 1000)

    def test_receipt_registration_validation(self):
        system = OpenChallengeSystem({self.manifest["slot"]: self.manifest})
        bad = copy.deepcopy(self.honest_receipt)
        del bad["trace_root"]
        with self.assertRaises(ChallengeError):
            system.register_receipt(bad)
        bad2 = copy.deepcopy(self.honest_receipt)
        bad2["leaf_count"] = 0
        with self.assertRaises(ChallengeError):
            system.register_receipt(bad2)
        system.register_receipt(self.honest_receipt)
        with self.assertRaises(ChallengeError):
            system.register_receipt(self.honest_receipt)


# ---------------------------------------------------------------------------
# §2.9.12: recomputable conflict graph
# ---------------------------------------------------------------------------


class TestConflictGraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.regs = {
            "node": {
                "declared_owner": "org-1",
                "stake_account": "acct-node",
            },
            "same_owner": {
                "declared_owner": "org-1",
                "stake_account": "acct-so",
            },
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
        cls.cairns = [
            make_cairn(
                "verify", 1, 10, "co1", {"result": "x"}, signers=["co1", "co2"]
            ),
            make_cairn(
                "verify",
                1,
                11,
                "same_owner",
                {"result": "y"},
                signers=["same_owner", "dist2"],
            ),
            make_cairn(
                "verify",
                1,
                12,
                "expert_owner",
                {"result": "z"},
                signers=["expert_owner", "owner_signer"],
            ),
            make_cairn(
                "verify",
                1,
                13,
                "owner_peer",
                {"result": "w"},
                signers=["owner_peer", "dist2_owner"],
            ),
        ]
        cls.transfers = [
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
        cls.chain = MockStakeFundingChain(cls.transfers)
        cls.anchor_slot = 100
        cls.graph = build_conflict_graph(
            cls.regs, cls.cairns, cls.chain, cls.anchor_slot
        )
        cls.stakes = {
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

    def test_edges_only_from_allowed_recomputable_sources(self):
        expected_edges = {
            tuple(sorted(("node", "same_owner"))): ("declared_owner",),
            tuple(sorted(("node", "fund1"))): ("funding_source",),
            tuple(sorted(("co1", "co2"))): ("co_signer",),
            tuple(sorted(("fund2", "fund3"))): ("funding_source",),
            tuple(sorted(("same_owner", "dist2"))): ("co_signer",),
            tuple(sorted(("expert_owner", "owner_peer"))): ("declared_owner",),
            tuple(sorted(("expert_owner", "owner_signer"))): ("co_signer",),
            tuple(sorted(("expert_owner", "owner_funder"))): ("funding_source",),
            tuple(sorted(("owner_peer", "dist2_owner"))): ("co_signer",),
        }
        self.assertEqual(set(self.graph.edges), set(expected_edges.keys()))
        for edge, sources in expected_edges.items():
            self.assertEqual(self.graph.edge_sources(*edge), sources)
        for edge in self.graph.edges:
            self.assertTrue(set(self.graph.edge_sources(*edge)) <= set(ALLOWED_CONFLICT_SOURCES))
            self.assertNotEqual(edge[0], edge[1])
        data = self.graph.to_dict()
        self.assertFalse(data["behavioural_edges_included"])
        self.assertEqual(data["allowed_sources"], list(ALLOWED_CONFLICT_SOURCES))
        self.assertEqual(data["anchor_slot"], self.anchor_slot)
        # funding reads recorded at the anchor slot
        self.assertEqual(len(data["funding_reads"]), len(self.regs))
        self.assertTrue(
            all(r["anchor_slot"] == self.anchor_slot for r in data["funding_reads"])
        )
        self.assertEqual(len(self.graph.edge_hash()), 64)

    def test_behavioural_repeated_verification_edges_excluded(self):
        behavioural = [
            ("far_a", "far_b"),
            ("far_a", "node"),
            ("co1", "far_a"),
            ("node", "expert_owner"),
        ] * 100
        history = [
            {"verifier": "far_a", "worker": "far_b", "count": 999},
            {"verifier": "co1", "worker": "far_a", "count": 500},
        ] * 50
        g = build_conflict_graph(
            self.regs,
            self.cairns,
            self.chain,
            self.anchor_slot,
            behavioural_edges=behavioural,
            verification_history=history,
        )
        self.assertEqual(g.edges, self.graph.edges)
        self.assertEqual(g.edge_hash(), self.graph.edge_hash())
        self.assertFalse(g.has_edge("far_a", "far_b"))
        self.assertFalse(g.has_edge("far_a", "node"))
        self.assertFalse(g.has_edge("node", "expert_owner"))
        self.assertGreater(g.ignored_behavioural_edges, 0)
        self.assertFalse(g.to_dict()["behavioural_edges_included"])

    def test_edge_set_reproducible_from_inputs(self):
        shuffled_regs = dict(reversed(list(self.regs.items())))
        shuffled_cairns = list(reversed(self.cairns))
        shuffled_transfers = list(reversed(self.transfers))
        chain2 = MockStakeFundingChain(shuffled_transfers)
        g2 = build_conflict_graph(
            shuffled_regs, shuffled_cairns, chain2, self.anchor_slot
        )
        self.assertEqual(g2.edge_hash(), self.graph.edge_hash())
        self.assertEqual(g2.edges, self.graph.edges)
        self.assertEqual(g2.provenance_dict(), self.graph.provenance_dict())
        self.assertEqual(g2.to_dict(), self.graph.to_dict())
        # Same edge set from registration-cairn list form.
        reg_cairns = [
            make_cairn(
                "key_register",
                0,
                1,
                key,
                {
                    "declared_owner": val["declared_owner"],
                    "stake_account": val["stake_account"],
                    "stake_amount": 1000,
                },
            )
            for key, val in self.regs.items()
        ]
        g3 = build_conflict_graph(
            reg_cairns, self.cairns, self.chain, self.anchor_slot
        )
        self.assertEqual(g3.edges, self.graph.edges)
        self.assertEqual(g3.edge_hash(), self.graph.edge_hash())

    def test_funding_source_read_at_anchor_slot(self):
        regs = {
            "a": {"declared_owner": "oa", "stake_account": "acct-a"},
            "b": {"declared_owner": "ob", "stake_account": "acct-b"},
        }
        chain = MockStakeFundingChain(
            [
                {"stake_account": "acct-a", "source": "funder-old", "slot": 10},
                {"stake_account": "acct-b", "source": "funder-old", "slot": 5},
                {"stake_account": "acct-a", "source": "funder-new", "slot": 30},
            ]
        )
        early = build_conflict_graph(regs, [], chain, 20)
        self.assertTrue(early.has_edge("a", "b"))
        self.assertEqual(early.edge_sources("a", "b"), ("funding_source",))
        late = build_conflict_graph(regs, [], chain, 35)
        self.assertFalse(late.has_edge("a", "b"))
        # At slot 12 the source is funder-old, before the 30 transfer.
        at12 = build_conflict_graph(regs, [], chain, 12)
        self.assertTrue(at12.has_edge("a", "b"))
        # Before any transfer, no funding edge exists.
        before = build_conflict_graph(regs, [], chain, 1)
        self.assertFalse(before.has_edge("a", "b"))
        self.assertEqual(chain.funding_source_at("acct-a", 35), "funder-new")
        self.assertEqual(chain.funding_source_at("acct-a", 20), "funder-old")

    def test_distances_and_eligible_verifiers(self):
        d_node = graph_distances(self.graph, "node")
        d_owner = graph_distances(self.graph, "expert_owner")
        self.assertEqual(d_node["node"], 0)
        self.assertEqual(d_node["same_owner"], 1)
        self.assertEqual(d_node["fund1"], 1)
        self.assertEqual(d_node["dist2"], 2)
        self.assertEqual(d_owner["expert_owner"], 0)
        self.assertEqual(d_owner["owner_peer"], 1)
        self.assertEqual(d_owner["owner_signer"], 1)
        self.assertEqual(d_owner["owner_funder"], 1)
        self.assertEqual(d_owner["dist2_owner"], 2)
        eligible = eligible_verifiers(
            self.graph, self.stakes, "node", "expert_owner"
        )
        excluded = {
            "node",
            "expert_owner",
            "same_owner",
            "fund1",
            "owner_peer",
            "owner_signer",
            "owner_funder",
        }
        self.assertTrue(set(eligible).isdisjoint(excluded))
        expected_eligible = {
            "co1",
            "co2",
            "dist2",
            "fund2",
            "fund3",
            "dist2_owner",
            "far_a",
            "far_b",
        }
        self.assertEqual(set(eligible), expected_eligible)
        # Every eligible key is at distance >= 2 from BOTH node and owner.
        for key in eligible:
            self.assertGreaterEqual(d_node.get(key, 10**9), 2)
            self.assertGreaterEqual(d_owner.get(key, 10**9), 2)
        # Disconnected keys are infinitely far and eligible.
        self.assertNotIn("far_a", d_node)
        self.assertNotIn("far_a", d_owner)
        # Zero-stake keys are never eligible.
        stakes_zero = dict(self.stakes)
        stakes_zero["far_b"] = 0
        eligible_zero = eligible_verifiers(
            self.graph, stakes_zero, "node", "expert_owner"
        )
        self.assertNotIn("far_b", eligible_zero)
        # Sampled verifier is never an excluded key.
        for i in range(500):
            pick = sample_verifier(
                self.graph,
                self.stakes,
                "node",
                "expert_owner",
                f"dist-seed-{i}",
            )
            self.assertIn(pick, expected_eligible)
            self.assertNotIn(pick, excluded)
            self.assertGreaterEqual(d_node.get(pick, 10**9), 2)
            self.assertGreaterEqual(d_owner.get(pick, 10**9), 2)

    def test_stake_weighted_sampling(self):
        graph = build_conflict_graph(
            {
                "node": {"declared_owner": "o-n", "stake_account": "a-n"},
                "expert_owner": {
                    "declared_owner": "o-o",
                    "stake_account": "a-o",
                },
                "w1": {"declared_owner": "o-1", "stake_account": "a-1"},
                "w2": {"declared_owner": "o-2", "stake_account": "a-2"},
                "w3": {"declared_owner": "o-3", "stake_account": "a-3"},
            },
            [],
            MockStakeFundingChain([]),
            10,
        )
        stakes = {
            "node": 1000,
            "expert_owner": 1000,
            "w1": 100,
            "w2": 300,
            "w3": 600,
        }
        picks = Counter()
        for i in range(6000):
            pick = sample_verifier(
                graph, stakes, "node", "expert_owner", f"weight-seed-{i}"
            )
            picks[pick] += 1
        total = 6000
        self.assertEqual(set(picks), {"w1", "w2", "w3"})
        self.assertAlmostEqual(picks["w1"] / total, 0.10, delta=0.025)
        self.assertAlmostEqual(picks["w2"] / total, 0.30, delta=0.025)
        self.assertAlmostEqual(picks["w3"] / total, 0.60, delta=0.025)
        # deterministic draw
        first = sample_verifier(graph, stakes, "node", "expert_owner", "same")
        again = sample_verifier(graph, stakes, "node", "expert_owner", "same")
        self.assertEqual(first, again)
        # draw_index gives deterministic variation
        variants = {
            sample_verifier(
                graph, stakes, "node", "expert_owner", "same", draw_index=d
            )
            for d in range(20)
        }
        self.assertTrue(variants <= {"w1", "w2", "w3"})
        # zero stake never sampled
        stakes["w1"] = 0
        for i in range(500):
            self.assertNotEqual(
                sample_verifier(
                    graph, stakes, "node", "expert_owner", f"zero-{i}"
                ),
                "w1",
            )

    def test_no_eligible_verifier_raises(self):
        regs = {
            "node": {"declared_owner": "org-1", "stake_account": "a0"},
            "mate": {"declared_owner": "org-1", "stake_account": "a1"},
            "owner": {"declared_owner": "org-2", "stake_account": "a2"},
            "peer": {"declared_owner": "org-2", "stake_account": "a3"},
        }
        graph = build_conflict_graph(
            regs, [], MockStakeFundingChain([]), 10
        )
        stakes = {k: 100 for k in regs}
        self.assertEqual(
            eligible_verifiers(graph, stakes, "node", "owner"), []
        )
        with self.assertRaises(ConflictGraphError):
            sample_verifier(graph, stakes, "node", "owner", "seed")
        # Not enough stake also fails.
        self.assertEqual(
            eligible_verifiers(
                graph, {k: 0 for k in regs}, "node", "owner"
            ),
            [],
        )

    def test_cache_per_window(self):
        cache = ConflictGraphCache()
        key = ("window", 42, self.anchor_slot)
        g1 = cache.get(key, lambda: self.graph)
        g2 = cache.get(key, lambda: build_conflict_graph(
            self.regs, self.cairns, self.chain, self.anchor_slot
        ))
        self.assertIs(g1, g2)
        self.assertEqual(cache.builds, 1)
        g3 = cache.get(("window", 43, self.anchor_slot), lambda: self.graph)
        self.assertIs(g3, self.graph)
        self.assertEqual(cache.builds, 2)


# ---------------------------------------------------------------------------
# §10 item 6: two clients + two nodes, same slot, 1000 requests
# ---------------------------------------------------------------------------


class TestTwoClientsTwoNodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slot = 314159265
        cls.manifest = make_synthetic_manifest(cls.slot, seed=1701)
        cls.result = run_two_client_two_node_check(
            num_requests=1000,
            slot=cls.slot,
            seed=1701,
            manifest=cls.manifest,
        )

    def test_zero_mismatches_in_both_hops_and_trace_roots(self):
        r = self.result
        self.assertEqual(r["requests"], 1000)
        self.assertEqual(r["clients"], 2)
        self.assertEqual(r["nodes"], 2)
        self.assertEqual(r["global_hop_mismatches"], 0)
        self.assertEqual(r["pool_mismatches"], 0)
        self.assertEqual(r["local_arrow_mismatches"], 0)
        self.assertEqual(r["trace_root_mismatches"], 0)
        self.assertEqual(r["reference_mismatches"], 0)
        self.assertEqual(r["centroid_mismatches"], 0)
        self.assertTrue(r["deterministic_repeat_ok"])
        self.assertEqual(r["manifest_experts"], len(self.manifest["experts"]))
        self.assertEqual(r["leaves_per_request"], self.manifest["layers"])
        self.assertEqual(len(r["sample"]), 3)
        for sample in r["sample"]:
            self.assertEqual(sample["family_a"], sample["family_b"])
            self.assertEqual(sample["experts_a"], sample["experts_b"])
            self.assertEqual(sample["root_a"], sample["root_b"])

    def test_clients_agree_on_family_and_expert_set(self):
        client_a = GlobalClientA()
        client_b = GlobalClientB()
        for i in range(50):
            prompt = f"probe-{i}"
            route_a = client_a.route(self.manifest, prompt)
            route_b = client_b.route(self.manifest, prompt)
            self.assertEqual(route_a["family"], route_b["family"])
            self.assertEqual(route_a["pool"], route_b["pool"])
            self.assertEqual(route_a["experts"], route_b["experts"])
            self.assertEqual(route_a["ranked_experts"], route_b["ranked_experts"])
            self.assertEqual(
                route_a["pooled_embedding"], pool_prompt_embedding(
                    derive_prompt_tokens(
                        prompt,
                        tokens=self.manifest["tokens"],
                        d=self.manifest["d"],
                    ),
                    self.manifest["d"],
                )
            )
            self.assertTrue(route_b["stored_centroids_match"])
            self.assertEqual(len(route_a["experts"]), self.manifest["global_top_k"])
            family = self.manifest["families"][route_a["family"]]
            self.assertEqual(family["pool"], route_a["pool"])
            self.assertTrue(set(route_a["experts"]) <= set(family["members"]))
            # Deterministic: repeat call identical.
            self.assertEqual(route_a, client_a.route(self.manifest, prompt))

    def test_nodes_agree_and_match_reference_trace(self):
        request = {"request_id": "req-node-check", "prompt": "node check", "seed": 9}
        route = GlobalClientA().route(self.manifest, request["prompt"])
        t_a = LocalNodeA().trace(self.manifest, request, route, "node-a")
        t_b = LocalNodeB().trace(self.manifest, request, route, "node-b")
        ref = compute_reference_trace(self.manifest, request, "node-a")
        self.assertEqual(t_a["leaves"], t_b["leaves"])
        self.assertEqual(t_a["root"], t_b["root"])
        self.assertEqual(t_a["root"], ref["root"])
        self.assertEqual(t_a["leaves"], ref["leaves"])
        self.assertEqual(t_a["picks"], t_b["picks"])
        self.assertEqual(len(t_a["leaves"]), self.manifest["layers"])
        # Trace leaves are canonical CBOR with the §2.9.11 fields.
        for idx, body in enumerate(t_a["leaf_bodies"]):
            self.assertEqual(body["f_version"], self.manifest["f_version"])
            self.assertEqual(body["slot"], self.manifest["slot"])
            self.assertEqual(body["request_id"], request["request_id"])
            self.assertEqual(body["pool"], route["pool"])
            self.assertEqual(body["node_set"], self.manifest["node_set"])
            self.assertEqual(body["chunk_idx"], 0)
            self.assertEqual(body["layer"], idx)
            self.assertEqual(
                bytes(t_a["leaves"][idx]), cbor_encode(body)
            )
            p = merkle_proof(t_a["leaves"], idx)
            self.assertTrue(
                verify_merkle_proof(t_a["root"], idx, t_a["leaves"][idx], p)
            )
        # Independently recomputed root from leaves matches.
        self.assertEqual(merkle_root(t_a["leaves"]), t_a["root"])
        # Repeat run deterministic.
        t_a2 = LocalNodeA().trace(self.manifest, request, route, "node-a")
        self.assertEqual(t_a["root"], t_a2["root"])
        self.assertEqual(t_a["leaves"], t_a2["leaves"])

    def test_different_slot_changes_trace_and_same_slot_same(self):
        other = make_synthetic_manifest(self.slot + 1, seed=1701)
        self.assertNotEqual(other["manifest_hash"], self.manifest["manifest_hash"])
        request = {"request_id": "req-slot", "prompt": "slot changes", "seed": 1}
        route_a = GlobalClientA().route(self.manifest, request["prompt"])
        route_o = GlobalClientA().route(other, request["prompt"])
        ta = LocalNodeA().trace(self.manifest, request, route_a, "node-a")
        to = LocalNodeA().trace(other, request, route_o, "node-a")
        self.assertNotEqual(ta["root"], to["root"])
        self.assertTrue(all(b["slot"] == self.slot for b in ta["leaf_bodies"]))
        self.assertTrue(all(b["slot"] == self.slot + 1 for b in to["leaf_bodies"]))

    def test_trace_leaf_open_and_receipt_replay_roundtrip(self):
        request = {"request_id": "req-rt", "prompt": "receipt roundtrip", "seed": 5}
        trace = compute_reference_trace(self.manifest, request, "node-b")
        receipt = make_anchored_receipt(
            trace,
            request,
            node="node-b",
            owner="owner-node-b",
            anchor_slot=500,
            slash_amount=250,
        )
        for idx in range(len(trace["leaves"])):
            opened = open_trace_leaf(trace, idx)
            self.assertTrue(
                verify_merkle_proof(
                    receipt["trace_root"],
                    opened["leaf_index"],
                    bytes.fromhex(opened["leaf_hex"]),
                    opened["proof"],
                )
            )
        # Every honest leaf equals replay; no leaf mismatch exists.
        replay = compute_reference_trace(self.manifest, request, "node-b")
        self.assertEqual(replay["root"], receipt["trace_root"])


if __name__ == "__main__":
    unittest.main()
