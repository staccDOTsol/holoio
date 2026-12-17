"""Unit tests for swarm.consensus (SPEC v3 section 13)."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from swarm.consensus import (  # noqa: E402
    ANCHOR_SCHEMA,
    CAIRN_SCHEMA,
    DEFAULT_ANCHOR_WINDOW_SLOTS,
    DEFAULT_K,
    DEFAULT_M,
    DEFAULT_W,
    Anchor,
    AnchorError,
    Cairn,
    ConsensusError,
    ConsensusNode,
    ConsensusParams,
    MockAnchorRelay,
    MockGraph,
    MockSolanaFinalizedStore,
    ServingTrust,
    apply_step,
    build_receipt,
    canonical_hash,
    canonical_json,
    challenge_seed,
    compute_logit_hash,
    compute_manifest_at,
    expected_logit_hash,
    keypair,
    make_attestation_challenge,
    make_cairn,
    merkle_root,
    payload_hash,
    resolve_f_version,
    sha256_hex,
    verify_receipt,
)

WIN = 4500
ANCHOR = 4499


def ah(label: str) -> str:
    return sha256_hex("adapter:" + label)


def bh(label: str) -> str:
    return sha256_hex("base:" + label)


class ConsensusTestBase(unittest.TestCase):
    SEEDS = [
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
    ]

    def setUp(self) -> None:
        self.priv = {}
        self.pub = {}
        for s in self.SEEDS:
            priv, pub = keypair(s)
            self.priv[s] = priv
            self.pub[s] = pub
        self.domains = {
            "solana-idl": {
                "bar": 0.80,
                "eval_set_hash": "eval-idl-v1",
                "general_baseline": 0.85,
                "anti_collapse_tolerance": 0.02,
            }
        }
        self.stakes = {self.pub[s]: 100 for s in self.SEEDS}
        self.params = ConsensusParams(
            domains=self.domains,
            genesis_stakes=self.stakes,
        )
        self._ctr = 0
        self._reset()

    def _reset(self) -> None:
        self.store = MockSolanaFinalizedStore()
        self.graph = MockGraph()
        self.relay = MockAnchorRelay(self.store, WIN)
        self.task = payload_hash("task:" + self.id() + str(self._ctr))
        self._ctr += 1

    # ---- builders ---------------------------------------------------------
    def _body(self, label: str) -> str:
        self._ctr += 1
        return payload_hash(f"body:{label}:{self._ctr}")

    def score(self, value: float, tol: float = 0.01, esh: str = "eval-idl-v1"):
        return {"value": round(float(value), 6), "tolerance": float(tol), "eval_set_hash": esh}

    def artifact(
        self,
        adapter_hash: str,
        parent=None,
        pool="pool-a",
        base="base-a",
        domain="solana-idl",
        private=False,
        general=0.86,
        fp=(0.1, 0.2, 0.3),
    ):
        return {
            "adapter_hash": adapter_hash,
            "parent": parent,
            "base_hash": bh(base),
            "pool": pool,
            "domain": domain,
            "private": bool(private),
            "general_score": float(general),
            "router_fingerprint": list(fp),
        }

    def post_result(
        self,
        priv,
        slot,
        adapter_hash,
        *,
        parent=None,
        pool="pool-a",
        base="base-a",
        domain="solana-idl",
        private=False,
        general=0.86,
        value=0.85,
        tol=0.01,
        esh="eval-idl-v1",
        prev=None,
        fp=(0.1, 0.2, 0.3),
    ):
        art = self.artifact(
            adapter_hash,
            parent=parent,
            pool=pool,
            base=base,
            domain=domain,
            private=private,
            general=general,
            fp=fp,
        )
        c = make_cairn(
            priv,
            kind="result",
            task=self.task,
            prev=prev or self.task,
            slot=slot,
            body=self._body("result"),
            score=self.score(value, tol, esh),
            artifact=art,
        )
        self.graph.post(c)
        return c, art

    def post_verify(self, priv, result, slot, value, *, tol=0.01, esh="eval-idl-v1"):
        c = make_cairn(
            priv,
            kind="verify",
            task=self.task,
            prev=result.hash,
            slot=slot,
            body=self._body("verify"),
            score=self.score(value, tol, esh),
        )
        self.graph.post(c)
        return c

    def post_attest(
        self,
        priv,
        result,
        slot,
        adapter_hash,
        result_slot,
        *,
        kernel=None,
        weights_hash=None,
        holds=True,
        mutate=None,
        target_prev=None,
        task=None,
    ):
        ch = make_attestation_challenge(
            adapter_hash,
            result_slot,
            kernel or self.params.reference_kernel,
            weights_hash=weights_hash,
            holds_weights=holds,
            tested_slot=slot,
        )
        if mutate:
            ch = mutate(dict(ch))
        c = make_cairn(
            priv,
            kind="attest",
            task=task or self.task,
            prev=target_prev or result.hash,
            slot=slot,
            body=self._body("attest"),
            challenge=ch,
        )
        self.graph.post(c)
        return c

    def post_retract(
        self,
        priv,
        result,
        slot,
        value,
        *,
        tol=0.01,
        esh="eval-idl-v1",
        prev=None,
        target=None,
    ):
        c = make_cairn(
            priv,
            kind="retract",
            task=self.task,
            prev=prev or result.hash,
            target=target or result.hash,
            slot=slot,
            body=self._body("retract"),
            score=self.score(value, tol, esh),
            reason="re-eval mismatch",
        )
        self.graph.post(c)
        return c

    def anchor(self, slot):
        self.store.set_head(slot)
        a = self.relay.write_anchor(slot, self.graph)
        self.store.finalize(slot)
        return a

    def finalize(self, slot):
        if slot > self.store.head_slot:
            self.store.set_head(slot)
        if slot > self.store.finalized_slot:
            self.store.finalize(slot)

    def node(self, params=None, finalized=None, name="node"):
        if finalized is None:
            finalized = self.store.finalized_slot
        return ConsensusNode(
            params or self.params,
            self.graph.cairns.values(),
            self.relay.anchors,
            finalized_slot=finalized,
            name=name,
        )

    def post_valid_expert(
        self,
        adapter_hash,
        *,
        result_slot=4300,
        value=0.86,
        general=0.86,
        parent=None,
        pool="pool-a",
        base="base-a",
        at_anchor=ANCHOR,
        worker="worker",
        verifiers=("va", "vb"),
        attestors=("n1", "n2"),
        anchor_now=True,
        fp=(0.1, 0.2, 0.3),
        private=False,
    ):
        res, art = self.post_result(
            self.priv[worker],
            result_slot,
            adapter_hash,
            parent=parent,
            pool=pool,
            base=base,
            value=value,
            general=general,
            fp=fp,
            private=private,
        )
        for i, v in enumerate(verifiers):
            self.post_verify(self.priv[v], res, result_slot + 10 + i * 10, value)
        for i, n in enumerate(attestors):
            self.post_attest(
                self.priv[n], res, result_slot + 40 + i * 10, adapter_hash, result_slot
            )
        if anchor_now:
            self.anchor(at_anchor)
        return res, art


class TestCanonicalJsonAndCairns(ConsensusTestBase):
    def test_canonical_json_and_manifest_hash(self):
        a = {"b": 1, "a": [2, {"z": 1, "y": 2}]}
        b = {"a": [2, {"y": 2, "z": 1}], "b": 1}
        self.assertEqual(canonical_json(a), canonical_json(b))
        self.assertEqual(canonical_hash(a), canonical_hash(b))
        self.assertEqual(canonical_json(a), '{"a":[2,{"y":2,"z":1}],"b":1}')

        self.post_valid_expert(ah("A"), result_slot=4300, at_anchor=ANCHOR)
        node = self.node()
        m = node.manifest_at(4600)
        body = {k: v for k, v in m.items() if k != "manifest_hash"}
        self.assertEqual(m["manifest_hash"], canonical_hash(body))
        # Same content with different insertion order hashes identically.
        body_reordered = {k: body[k] for k in reversed(list(body.keys()))}
        self.assertEqual(canonical_hash(body_reordered), m["manifest_hash"])
        # Tampering any field changes the hash.
        tampered = copy.deepcopy(body)
        tampered["experts"][ah("A")]["trust"] = 0.99
        self.assertNotEqual(canonical_hash(tampered), m["manifest_hash"])
        # Manifest JSON round-trips through canonical JSON deterministically.
        self.assertEqual(canonical_json(json_loads(canonical_json(m))), canonical_json(m))

    def test_cairn_signature_and_tamper(self):
        priv, pub = keypair("alice")
        priv2, pub2 = keypair("alice")
        self.assertEqual(pub, pub2)
        self.assertEqual(priv.private_bytes_raw(), priv2.private_bytes_raw())
        self.assertNotEqual(pub, self.pub["bob"] if "bob" in self.pub else keypair("bob")[1])

        claim = make_cairn(
            priv,
            kind="claim",
            task=payload_hash("t"),
            slot=10,
            body=payload_hash("c"),
            lease=100,
        )
        self.assertTrue(claim.verify_signature())
        self.assertEqual(claim.to_dict()["schema"], CAIRN_SCHEMA)
        tampered = Cairn.from_dict({**claim.to_dict(), "slot": 11})
        self.assertFalse(tampered.verify_signature())
        # Wrong key field also invalidates.
        bad_key = Cairn.from_dict({**claim.to_dict(), "key": keypair("mallory")[1]})
        self.assertFalse(bad_key.verify_signature())

        g = MockGraph()
        g.post(claim)
        with self.assertRaises(ConsensusError):
            g.post(tampered)

    def test_merkle_root_deterministic_and_sensitive(self):
        leaves = ["a" * 64, "b" * 64, "c" * 64]
        r1 = merkle_root(leaves)
        r2 = merkle_root(list(leaves))
        self.assertEqual(r1, r2)
        self.assertNotEqual(r1, merkle_root(leaves[::-1]))
        self.assertNotEqual(r1, merkle_root(leaves[:2]))
        self.assertEqual(len(r1), 64)


def json_loads(s):
    import json

    return json.loads(s)


class TestAnchors(ConsensusTestBase):
    def test_once_per_window_and_missed_window_rolls(self):
        c1 = make_cairn(
            self.priv["worker"],
            kind="claim",
            task=self.task,
            slot=100,
            body=self._body("c1"),
            lease=10,
        )
        self.graph.post(c1)
        # Window 0 is missed entirely: no relay call.
        c2 = make_cairn(
            self.priv["worker"],
            kind="claim",
            task=self.task,
            slot=WIN + 100,
            body=self._body("c2"),
            lease=10,
        )
        self.graph.post(c2)
        self.store.set_head(ANCHOR + WIN)
        a = self.relay.write_anchor(ANCHOR + WIN, self.graph)  # window 1
        self.assertEqual(a.window, 1)
        self.assertEqual(set(a.leaves), {c1.hash, c2.hash})
        self.assertEqual(a.merkle_root, merkle_root(a.leaves))
        self.assertEqual(a.to_dict()["schema"], ANCHOR_SCHEMA)
        # Relay writes at most once per 30-min window.
        with self.assertRaises(AnchorError):
            self.relay.write_anchor(ANCHOR + WIN + 1, self.graph)
        # Cairn posted after the anchor rolls to the next window.
        c3 = make_cairn(
            self.priv["worker"],
            kind="claim",
            task=self.task,
            slot=ANCHOR + WIN + 2,
            body=self._body("c3"),
            lease=10,
        )
        self.graph.post(c3)
        self.store.set_head(ANCHOR + 2 * WIN)
        a2 = self.relay.write_anchor(ANCHOR + 2 * WIN, self.graph)  # window 2
        self.assertEqual(a2.window, 2)
        self.assertEqual(a2.leaves, (c3.hash,))

    def test_finalized_cutoff_excludes_unfinalized_anchor(self):
        self.post_valid_expert(ah("A"), result_slot=4300, value=0.86)
        # Anchor memo is at 4499 and finalized at 4499.
        self.store.finalize(4499)
        # Node whose finalized cutoff is lower must not see the anchor.
        n_unfinal = self.node(finalized=4400)
        m_unfinal = n_unfinal.manifest_at(4600)
        self.assertNotIn(ah("A"), m_unfinal["experts"])
        n_final = self.node(finalized=4499)
        m_final = n_final.manifest_at(4600)
        self.assertIn(ah("A"), m_final["experts"])

    def test_tampered_anchor_root_or_leaves_rejected(self):
        self.post_valid_expert(ah("A"), result_slot=4300)
        orig = list(self.relay.anchors)
        bad_root = Anchor(
            window=orig[0].window,
            slot=orig[0].slot,
            merkle_root="00" * 32,
            leaves=orig[0].leaves,
            memo=orig[0].memo,
        )
        n1 = ConsensusNode(
            self.params,
            self.graph.cairns.values(),
            [bad_root],
            finalized_slot=4600,
        )
        self.assertNotIn(ah("A"), n1.manifest_at(4600)["experts"])
        # Tampered extra leaf changes root mismatch too.
        bad_leaves = Anchor(
            window=orig[0].window,
            slot=orig[0].slot,
            merkle_root=orig[0].merkle_root,
            leaves=tuple(list(orig[0].leaves) + ["ff" * 32]),
            memo=orig[0].memo,
        )
        n2 = ConsensusNode(
            self.params,
            self.graph.cairns.values(),
            [bad_leaves],
            finalized_slot=4600,
        )
        self.assertNotIn(ah("A"), n2.manifest_at(4600)["experts"])

    def test_default_anchor_window_is_30_minutes(self):
        self.assertEqual(DEFAULT_ANCHOR_WINDOW_SLOTS, 30 * 60 * 1000 // 400)
        self.assertEqual(DEFAULT_K, 2)
        self.assertEqual(DEFAULT_W, 150)
        self.assertEqual(DEFAULT_M, 2)


class TestCanonicality(ConsensusTestBase):
    def test_requires_k_distinct_staked_nonworker_verifiers(self):
        cases = [
            ("one_verify", [("va", 0.86)]),
            ("duplicate_key", [("va", 0.86), ("va", 0.86)]),
            ("worker_as_verifier", [("worker", 0.86), ("va", 0.86)]),
            ("unstaked_verifier", [("va", 0.86), ("nobody", 0.86)]),
        ]
        for name, verifiers in cases:
            with self.subTest(name=name):
                self._reset()
                res, _ = self.post_result(
                    self.priv["worker"], 4300, ah("A-" + name), value=0.86
                )
                for i, (who, val) in enumerate(verifiers):
                    priv = self.priv[who] if who in self.priv else keypair(who)[0]
                    if who == "va" and i > 0:
                        # same key, different cairn
                        self.post_verify(priv, res, 4310 + i * 10, val)
                    else:
                        self.post_verify(priv, res, 4310 + i * 10, val)
                for i, n in enumerate(("n1", "n2")):
                    self.post_attest(
                        self.priv[n], res, 4340 + i * 10, ah("A-" + name), 4300
                    )
                self.anchor(ANCHOR)
                m = self.node().manifest_at(4600)
                self.assertNotIn(ah("A-" + name), m["experts"])

        # Two distinct staked non-worker verifiers pass.
        self._reset()
        self.post_valid_expert(ah("GOOD"), result_slot=4300, value=0.86)
        m = self.node().manifest_at(4600)
        self.assertIn(ah("GOOD"), m["experts"])
        meta = m["experts"][ah("GOOD")]
        self.assertEqual(len(meta["verifiers"]), 2)
        self.assertNotIn(self.pub["worker"], meta["verifiers"])

    def test_median_bar_tolerance_band_and_eval_hash(self):
        # Build a controlled pair: 0.79 and 0.81 -> median 0.80 (exactly bar).
        res, _ = self.post_result(self.priv["worker"], 4300, ah("MED"), value=0.80)
        self.post_verify(self.priv["va"], res, 4310, 0.79)
        self.post_verify(self.priv["vb"], res, 4320, 0.81)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4330 + i * 10, ah("MED"), 4300)
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertIn(ah("MED"), m["experts"])
        self.assertEqual(m["experts"][ah("MED")]["median_score"], 0.8)

        # Below bar does not canonicalize.
        self._reset()
        res, _ = self.post_result(self.priv["worker"], 4300, ah("LOW"), value=0.799)
        self.post_verify(self.priv["va"], res, 4310, 0.798)
        self.post_verify(self.priv["vb"], res, 4320, 0.799)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4330 + i * 10, ah("LOW"), 4300)
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertNotIn(ah("LOW"), m["experts"])
        self.assertEqual(m["pending"][res.hash]["reason"], "median_below_bar")

        # Nondeterministic GPU drift within tolerance band passes; median is used.
        self._reset()
        res, _ = self.post_result(
            self.priv["worker"], 4300, ah("DRIFT"), value=0.85, tol=0.01
        )
        self.post_verify(self.priv["va"], res, 4310, 0.8501, tol=0.01)
        self.post_verify(self.priv["vb"], res, 4320, 0.8499, tol=0.01)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(
                self.priv[n], res, 4330 + i * 10, ah("DRIFT"), 4300
            )
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertIn(ah("DRIFT"), m["experts"])
        self.assertAlmostEqual(m["experts"][ah("DRIFT")]["median_score"], 0.85, places=6)

        # Verify outside tolerance band (or wrong eval-set hash) is rejected.
        self._reset()
        res, _ = self.post_result(
            self.priv["worker"], 4300, ah("BAND"), value=0.85, tol=0.01
        )
        self.post_verify(self.priv["va"], res, 4310, 0.8505, tol=0.01)
        self.post_verify(self.priv["vb"], res, 4320, 0.95, tol=0.01)  # outlier
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4330 + i * 10, ah("BAND"), 4300)
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertNotIn(ah("BAND"), m["experts"])

        self._reset()
        res, _ = self.post_result(self.priv["worker"], 4300, ah("ESH"), value=0.85)
        self.post_verify(self.priv["va"], res, 4310, 0.85)
        self.post_verify(self.priv["vb"], res, 4320, 0.85, esh="other-eval")
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4330 + i * 10, ah("ESH"), 4300)
        self.anchor(ANCHOR)
        self.assertNotIn(ah("ESH"), self.node().manifest_at(4600)["experts"])

        # Median of k with k=3 is the true median, not the mean.
        self._reset()
        params3 = ConsensusParams(
            k=3, domains=self.domains, genesis_stakes=self.stakes
        )
        res, _ = self.post_result(
            self.priv["worker"], 4300, ah("MED3"), value=0.85, tol=0.20
        )
        self.post_verify(self.priv["va"], res, 4310, 0.90, tol=0.20)
        self.post_verify(self.priv["vb"], res, 4320, 0.70, tol=0.20)
        self.post_verify(self.priv["vc"], res, 4330, 0.90, tol=0.20)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4340 + i * 10, ah("MED3"), 4300)
        self.anchor(ANCHOR)
        m = ConsensusNode(
            params3, self.graph.cairns.values(), self.relay.anchors, 4600
        ).manifest_at(4600)
        self.assertIn(ah("MED3"), m["experts"])
        self.assertEqual(m["experts"][ah("MED3")]["median_score"], 0.9)

    def test_challenge_window_W(self):
        result_slot = 4000
        res, _ = self.post_result(self.priv["worker"], result_slot, ah("W"), value=0.86)
        self.post_verify(self.priv["va"], res, 4010, 0.86)
        self.post_verify(self.priv["vb"], res, 4020, 0.86)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4030 + i * 10, ah("W"), result_slot)
        self.anchor(4100)  # anchor before deadline 4150
        node = self.node(finalized=4200)
        m_before = node.manifest_at(result_slot + DEFAULT_W - 1)  # 4149
        self.assertNotIn(ah("W"), m_before["experts"])
        self.assertIn(res.hash, m_before["pending"])
        m_at = node.manifest_at(result_slot + DEFAULT_W)  # 4150
        self.assertIn(ah("W"), m_at["experts"])

    def test_result_without_verify_counts_for_nothing(self):
        res, _ = self.post_result(self.priv["worker"], 4300, ah("NOVERIFY"), value=0.95)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4340 + i * 10, ah("NOVERIFY"), 4300)
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertNotIn(ah("NOVERIFY"), m["experts"])
        self.assertEqual(m["pending"][res.hash]["reason"], "insufficient_verifiers")

    def test_availability_attestations_and_logit_challenge(self):
        result_slot = 4300
        A = ah("AVAIL")

        def build(attestors, mutate_kwargs=None):
            self._reset()
            res, _ = self.post_result(self.priv["worker"], result_slot, A, value=0.86)
            self.post_verify(self.priv["va"], res, 4310, 0.86)
            self.post_verify(self.priv["vb"], res, 4320, 0.86)
            for i, spec in enumerate(attestors):
                who, kw = spec
                priv = self.priv[who] if who in self.priv else keypair(who)[0]
                self.post_attest(
                    priv,
                    res,
                    4330 + i * 10,
                    A,
                    result_slot,
                    **kw,
                )
            self.anchor(ANCHOR)
            return self.node().manifest_at(4600), res, A

        # Only one attestation -> not enough for m=2.
        m, _, _ = build([("n1", {})])
        self.assertNotIn(A, m["experts"])
        self.assertEqual(m["pending"][next(iter(m["pending"]))]["reason"], "availability_insufficient")

        # Same key twice counts once.
        m, _, _ = build([("n1", {}), ("n1", {})])
        self.assertNotIn(A, m["experts"])

        # Wrong weights -> wrong logit hash -> invalid attestation.
        m, _, _ = build([("n1", {}), ("n2", {"weights_hash": "bad-weights"})])
        self.assertNotIn(A, m["experts"])

        # Wrong reference kernel invalid.
        m, _, _ = build([("n1", {}), ("n2", {"kernel": "other-kernel"})])
        self.assertNotIn(A, m["experts"])

        # holds_weights false invalid.
        m, _, _ = build([("n1", {}), ("n2", {"holds": False})])
        self.assertNotIn(A, m["experts"])

        # Unstaked or worker attestor invalid.
        m, _, _ = build([("n1", {}), ("nobody", {})])
        self.assertNotIn(A, m["experts"])
        m, _, _ = build([("n1", {}), ("worker", {})])
        self.assertNotIn(A, m["experts"])

        # Correct two distinct staked non-worker node attestations pass.
        m, res, art_h = build([("n1", {}), ("n2", {})])
        self.assertIn(art_h, m["experts"])
        meta = m["experts"][art_h]
        self.assertEqual(meta["availability_attestations"], sorted([self.pub["n1"], self.pub["n2"]]))
        seed = challenge_seed(art_h, result_slot)
        expected = expected_logit_hash(art_h, seed, self.params.reference_kernel)
        self.assertEqual(meta["logit_hash"], expected)
        # Section 7 stub: a node with mismatched weights produces a different hash.
        wrong = compute_logit_hash("different-weights", seed, self.params.reference_kernel)
        self.assertNotEqual(wrong, expected)

    def test_anti_collapse_tolerance(self):
        # Baseline 0.85, tolerance 0.02 -> threshold 0.83.
        self.post_valid_expert(ah("AC-PASS"), result_slot=4300, general=0.831,
                               anchor_now=False)
        self.post_valid_expert(ah("AC-FAIL"), result_slot=4310, general=0.829,
                               anchor_now=False)
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertIn(ah("AC-PASS"), m["experts"])
        self.assertNotIn(ah("AC-FAIL"), m["experts"])
        # Permanent rejection recorded.
        rejected = [v for v in m["rejected"].values() if v.get("artifact_hash") == ah("AC-FAIL")]
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["reason"], "anti_collapse_fail")


class TestDisputes(ConsensusTestBase):
    def _bad_scenario(self, supporters, retract_in_window=True):
        result_slot = 13100
        A = ah("BADEXP")
        res, _ = self.post_result(
            self.priv["worker"], result_slot, A, value=0.95, general=0.86
        )
        self.post_verify(self.priv["bad1"], res, result_slot + 10, 0.95)
        self.post_verify(self.priv["bad2"], res, result_slot + 20, 0.95)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(
                self.priv[n], res, result_slot + 30 + i * 10, A, result_slot
            )
        r0 = self.post_retract(
            self.priv["ret"], res, result_slot + 50, 0.40
        )
        for i, name in enumerate(supporters):
            prev = r0.hash if i == 0 else None
            self.post_retract(
                self.priv[name], res, result_slot + 60 + i * 10, 0.40
            )
        return res, A, result_slot

    def test_retract_with_only_one_other_supporter_not_upheld(self):
        res, A, result_slot = self._bad_scenario(["s1"])
        self.anchor(13499)
        m = self.node().manifest_at(13500)
        self.assertIn(A, m["experts"])
        self.assertEqual(m["stakes"][self.pub["bad1"]], 100)
        self.assertEqual(m["stakes"][self.pub["bad2"]], 100)
        self.assertNotIn(res.hash, m["rejected"])

    def test_retract_with_k_other_staked_verifiers_slashes_and_drops(self):
        res, A, result_slot = self._bad_scenario(["s1", "s2"])
        self.anchor(13499)
        m = self.node().manifest_at(13500)
        self.assertNotIn(A, m["experts"])
        self.assertIn(res.hash, m["rejected"])
        rec = m["rejected"][res.hash]
        self.assertEqual(rec["reason"], "retract_upheld")
        self.assertEqual(m["stakes"][self.pub["bad1"]], 0)
        self.assertEqual(m["stakes"][self.pub["bad2"]], 0)
        self.assertEqual(m["slashed"][self.pub["bad1"]], 100)
        self.assertEqual(m["slashed"][self.pub["bad2"]], 100)
        # Retractor and supporters keep their stake.
        for name in ("ret", "s1", "s2"):
            self.assertEqual(m["stakes"][self.pub[name]], 100)
        self.assertEqual(m["pending"], {})
        # Slashed verifiers cannot verify a later result.
        res2, _ = self.post_result(self.priv["worker"], 13510, ah("AFTER"), value=0.86)
        self.post_verify(self.priv["bad1"], res2, 13520, 0.86)
        self.post_verify(self.priv["va"], res2, 13530, 0.86)
        self.post_attest(self.priv["n1"], res2, 13540, ah("AFTER"), 13510)
        self.post_attest(self.priv["n2"], res2, 13550, ah("AFTER"), 13510)
        self.relay.anchors  # same window already anchored; simulate next window
        self.store.set_head(17999)
        self.relay.write_anchor(17999, self.graph)
        self.store.finalize(17999)
        m2 = self.node().manifest_at(18000)
        self.assertNotIn(ah("AFTER"), m2["experts"])

    def test_retract_after_W_is_final_and_ignored(self):
        result_slot = 4000
        A = ah("FINAL")
        res, _ = self.post_result(self.priv["worker"], result_slot, A, value=0.95)
        self.post_verify(self.priv["bad1"], res, 4010, 0.95)
        self.post_verify(self.priv["bad2"], res, 4020, 0.95)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4030 + i * 10, A, result_slot)
        self.anchor(4100)
        node = self.node(finalized=9000)
        m0 = node.manifest_at(4160)  # after W=150 deadline 4150
        self.assertIn(A, m0["experts"])
        # Late retract with k other supporters, posted after W, rolls to next anchor.
        r0 = self.post_retract(self.priv["ret"], res, 4200, 0.40)
        self.post_retract(self.priv["s1"], res, 4210, 0.40)
        self.post_retract(self.priv["s2"], res, 4220, 0.40)
        self.anchor(8999)  # window 1
        m1 = node.manifest_at(9000)
        self.assertIn(A, m1["experts"])
        self.assertNotIn(res.hash, m1["rejected"])
        self.assertEqual(m1["stakes"][self.pub["bad1"]], 100)
        self.assertEqual(m1["stakes"][self.pub["bad2"]], 100)

    def test_retract_conflicting_score_required(self):
        result_slot = 4300
        A = ah("NOCONFLICT")
        res, _ = self.post_result(self.priv["worker"], result_slot, A, value=0.90)
        self.post_verify(self.priv["bad1"], res, 4310, 0.90)
        self.post_verify(self.priv["bad2"], res, 4320, 0.90)
        for i, n in enumerate(("n1", "n2")):
            self.post_attest(self.priv[n], res, 4330 + i * 10, A, result_slot)
        # Retract scores within tolerance do not conflict -> not upheld.
        self.post_retract(self.priv["ret"], res, 4340, 0.9005)
        self.post_retract(self.priv["s1"], res, 4350, 0.9005)
        self.post_retract(self.priv["s2"], res, 4360, 0.9005)
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertIn(A, m["experts"])
        self.assertEqual(m["stakes"][self.pub["bad1"]], 100)


class TestForks(ConsensusTestBase):
    def test_adapter_retrain_lineage_routing_parent_stays_listed(self):
        A = ah("ROOT")
        resA, _ = self.post_valid_expert(A, result_slot=4000, value=0.85, at_anchor=4100)
        # Child B beats parent A; grandchild C beats B.
        B = ah("CHILD")
        resB, _ = self.post_valid_expert(
            B, result_slot=4300, value=0.90, parent=A, anchor_now=False
        )
        C = ah("GRANDCHILD")
        resC, _ = self.post_valid_expert(
            C, result_slot=8800, value=0.92, parent=B, anchor_now=False
        )
        # Sibling D does not beat parent A -> listed, routing unchanged.
        D = ah("SIBLING")
        resD, _ = self.post_valid_expert(
            D, result_slot=8810, value=0.84, parent=A, anchor_now=False
        )
        self.anchor(8999)
        m = self.node().manifest_at(9000)
        for h in (A, B, C, D):
            self.assertIn(h, m["experts"])
        self.assertEqual(m["experts"][A]["parent"], None)
        self.assertEqual(m["experts"][B]["parent"], A)
        self.assertEqual(m["experts"][B]["lineage"], [A])
        self.assertEqual(m["experts"][C]["parent"], B)
        self.assertEqual(m["experts"][C]["lineage"], [A, B])
        self.assertEqual(m["experts"][D]["parent"], A)
        self.assertEqual(m["experts"][D]["lineage"], [A])
        # Same pool/base; parent stays listed; routing shifts to best child.
        self.assertEqual(m["pools"]["pool-a"]["base_hash"], bh("base-a"))
        self.assertEqual(
            set(m["pools"]["pool-a"]["experts"]), {A, B, C, D}
        )
        self.assertEqual(m["pools"]["pool-a"]["routing"]["solana-idl"], C)
        # Parent and intermediate lineage are retained forever in the manifest.
        self.assertIn(A, m["pools"]["pool-a"]["experts"])
        self.assertIn(B, m["pools"]["pool-a"]["experts"])

        # A sibling that does not beat its parent never replaces routing.
        self._reset()
        A2 = ah("ROOT2")
        self.post_valid_expert(A2, result_slot=4000, value=0.88, at_anchor=4100)
        E = ah("LOWER")
        self.post_valid_expert(
            E, result_slot=4300, value=0.86, parent=A2, anchor_now=False
        )
        self.anchor(8999)
        m2 = self.node().manifest_at(9000)
        self.assertIn(A2, m2["experts"])
        self.assertIn(E, m2["experts"])
        self.assertEqual(m2["pools"]["pool-a"]["routing"]["solana-idl"], A2)

    def test_new_base_model_new_pool_pools_never_mix(self):
        A = ah("BASEA")
        self.post_valid_expert(A, result_slot=4000, pool="pool-a", base="base-a",
                               anchor_now=False)
        X = ah("BASEB")
        self.post_valid_expert(
            X, result_slot=4010, pool="pool-b", base="base-b", anchor_now=False,
        )
        # Cross-pool parent and pool/base mismatch are rejected.
        CROSS = ah("CROSS")
        self.post_valid_expert(
            CROSS, result_slot=4020, pool="pool-b", base="base-b", parent=A,
            anchor_now=False,
        )
        MIX = ah("MIX")
        self.post_valid_expert(
            MIX, result_slot=4030, pool="pool-a", base="base-b", parent=None,
            anchor_now=False,
        )
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertEqual(set(m["pools"].keys()), {"pool-a", "pool-b"})
        self.assertEqual(m["pools"]["pool-a"]["base_hash"], bh("base-a"))
        self.assertEqual(m["pools"]["pool-b"]["base_hash"], bh("base-b"))
        self.assertEqual(m["pools"]["pool-a"]["experts"], [A])
        self.assertEqual(m["pools"]["pool-b"]["experts"], [X])
        self.assertEqual(m["pools"]["pool-a"]["routing"]["solana-idl"], A)
        self.assertEqual(m["pools"]["pool-b"]["routing"]["solana-idl"], X)
        self.assertNotIn(CROSS, m["experts"])
        self.assertNotIn(MIX, m["experts"])
        reasons = sorted(v["reason"] for v in m["rejected"].values())
        self.assertIn("parent_pool_mismatch", reasons)
        self.assertIn("pool_base_mismatch", reasons)

    def test_private_fork_excluded_from_manifest(self):
        PUB = ah("PUBLIC")
        self.post_valid_expert(PUB, result_slot=4000, anchor_now=False)
        PRIV = ah("PRIVATE")
        self.post_valid_expert(
            PRIV, result_slot=4010, private=True, anchor_now=False
        )
        self.anchor(ANCHOR)
        m = self.node().manifest_at(4600)
        self.assertIn(PUB, m["experts"])
        self.assertNotIn(PRIV, m["experts"])
        self.assertNotIn(PRIV, m["pools"]["pool-a"]["experts"])
        self.assertNotIn(PRIV, canonical_json(m["pending"]))
        self.assertNotIn(PRIV, canonical_json(m["rejected"]))

    def test_rule_fork_f2_activates_at_named_slot(self):
        ACT = 16200
        params_f1 = self.params
        params_f2 = self.params.with_fork("f2", ACT)
        self.assertEqual(resolve_f_version(ACT - 1, params_f2), "f1")
        self.assertEqual(resolve_f_version(ACT, params_f2), "f2")
        self.assertEqual(resolve_f_version(10**9, params_f1), "f1")

        self.post_valid_expert(ah("BASE"), result_slot=4300, value=0.86,
                               at_anchor=ANCHOR)
        self.anchor(17999)  # window 3 anchor (windows 1 & 2 missed)
        self.finalize(18000)
        old_node = self.node(params_f1, finalized=18000, name="old")
        new_node = self.node(params_f2, finalized=18000, name="new")
        before_old = old_node.manifest_at(ACT - 1)
        before_new = new_node.manifest_at(ACT - 1)
        self.assertEqual(before_old["f_version"], "f1")
        self.assertEqual(before_new["f_version"], "f1")
        self.assertEqual(before_old["manifest_hash"], before_new["manifest_hash"])

        at_old = old_node.manifest_at(ACT)
        at_new = new_node.manifest_at(ACT)
        self.assertEqual(at_old["f_version"], "f1")
        self.assertEqual(at_new["f_version"], "f2")
        self.assertNotEqual(at_old["manifest_hash"], at_new["manifest_hash"])
        # Old node remains on old manifest after activation.
        self.assertEqual(old_node.manifest_at(17900)["f_version"], "f1")
        self.assertEqual(new_node.manifest_at(17900)["f_version"], "f2")

        # f2 halves anti-collapse tolerance: 0.83 passes f1, fails f2 threshold 0.84.
        # Fresh scenario with a post-activation borderline candidate.
        self._reset()
        self.post_valid_expert(ah("BASE2"), result_slot=4300, value=0.86,
                               at_anchor=ANCHOR)
        self.post_valid_expert(
            ah("BORDER"), result_slot=17000, general=0.83, value=0.86,
            anchor_now=False,
        )
        self.anchor(17999)
        self.finalize(18000)
        old2 = self.node(params_f1, finalized=18000, name="old2")
        new2 = self.node(params_f2, finalized=18000, name="new2")
        m_old = old2.manifest_at(18000)
        m_new = new2.manifest_at(18000)
        self.assertIn(ah("BASE2"), m_old["experts"])
        self.assertIn(ah("BASE2"), m_new["experts"])
        self.assertIn(ah("BORDER"), m_old["experts"])  # f1 tolerance 0.02 -> 0.83 ok
        self.assertNotIn(ah("BORDER"), m_new["experts"])  # f2 tolerance 0.01 -> fail
        self.assertEqual(m_old["f_version"], "f1")
        self.assertEqual(m_new["f_version"], "f2")
        new_reasons = [v["reason"] for v in m_new["rejected"].values()]
        self.assertIn("anti_collapse_fail", new_reasons)

        # Receipts carry f version + slot, showing which side served.
        old_receipt = old2.serve(
            ah("BORDER"), request_id="req-old", node_key="old2", pinned_slot=18000
        )
        self.assertEqual(old_receipt["f_version"], "f1")
        self.assertEqual(old_receipt["manifest_slot"], 18000)
        new_receipt = new2.serve(
            ah("BASE2"), request_id="req-new", node_key="new2", pinned_slot=18000
        )
        self.assertEqual(new_receipt["f_version"], "f2")
        self.assertEqual(new_receipt["manifest_slot"], 18000)
        self.assertTrue(verify_receipt(old_receipt, old2.manifest_at(18000)))
        self.assertTrue(verify_receipt(new_receipt, new2.manifest_at(18000)))
        with self.assertRaises(ConsensusError):
            new2.serve(ah("BORDER"), request_id="req-x", node_key="new2")


class TestRecomputeAndServing(ConsensusTestBase):
    def test_two_independent_nodes_recompute_identical_manifest(self):
        A = ah("N1")
        B = ah("N2")
        self.post_valid_expert(A, result_slot=4300, value=0.86, anchor_now=False)
        self.post_valid_expert(
            B, result_slot=4310, value=0.90, parent=A, anchor_now=False
        )
        # Add a private fork and a rejected anti-collapse candidate too.
        self.post_valid_expert(
            ah("PRIV"), result_slot=4320, private=True, anchor_now=False
        )
        self.post_valid_expert(
            ah("ACFAIL"), result_slot=4330, general=0.70, anchor_now=False
        )
        self.anchor(ANCHOR)
        # Two independent nodes with separately copied cairn/anchor views.
        n1 = ConsensusNode(
            self.params,
            [copy.deepcopy(c) for c in self.graph.cairns.values()],
            [copy.deepcopy(a) for a in self.relay.anchors],
            finalized_slot=4600,
            name="n1",
        )
        n2 = ConsensusNode(
            self.params,
            [copy.deepcopy(c) for c in reversed(list(self.graph.cairns.values()))],
            [copy.deepcopy(a) for a in reversed(self.relay.anchors)],
            finalized_slot=4600,
            name="n2",
        )
        m1 = n1.manifest_at(4700)
        m2 = n2.manifest_at(4700)
        self.assertEqual(canonical_json(m1), canonical_json(m2))
        self.assertEqual(m1["manifest_hash"], m2["manifest_hash"])
        self.assertIn(A, m1["experts"])
        self.assertIn(B, m1["experts"])
        self.assertEqual(m1["experts"][B]["lineage"], [A])
        self.assertNotIn(ah("PRIV"), m1["experts"])
        self.assertNotIn(ah("ACFAIL"), m1["experts"])
        body = {k: v for k, v in m1.items() if k != "manifest_hash"}
        self.assertEqual(m1["manifest_hash"], canonical_hash(body))

    def test_manifest_recurrence_matches_slot_step(self):
        self.post_valid_expert(ah("REC"), result_slot=4300, value=0.86)
        node = self.node(finalized=9000)
        m_prev = node.manifest_at(6999)
        m_next = node.manifest_at(7000)
        stepped = apply_step(m_prev, [], 7000, self.params)
        self.assertEqual(m_next["manifest_hash"], stepped["manifest_hash"])
        self.assertEqual(canonical_json(m_next), canonical_json(stepped))

    def test_serving_receipt_pinning_and_mismatched_weights(self):
        A = ah("SERVE")
        self.post_valid_expert(A, result_slot=4000, value=0.86, at_anchor=4100)
        self.finalize(9000)
        old_node = self.node(self.params, finalized=9000, name="old-node")
        # Expert is canonical from slot 4150 onward; pin the older slot.
        pinned = old_node.manifest_at(4200)
        self.assertIn(A, pinned["experts"])
        receipt = old_node.serve(
            A,
            request_id="req-pinned",
            node_key=self.pub["old_node"],
            pinned_slot=4200,
            payment={"mode": "x402", "amount": 1},
            verification={"mode": "schema", "passed": True},
        )
        self.assertEqual(receipt["manifest_slot"], 4200)
        self.assertEqual(receipt["f_version"], "f1")
        self.assertEqual(receipt["manifest_hash"], pinned["manifest_hash"])
        self.assertTrue(verify_receipt(receipt, pinned))
        # A later receipt names the later slot.
        later = old_node.serve(
            A, request_id="req-later", node_key=self.pub["old_node"], pinned_slot=9000
        )
        self.assertEqual(later["manifest_slot"], 9000)
        self.assertNotEqual(later["manifest_hash"], receipt["manifest_hash"])
        # Tampered receipt fields fail verification.
        bad = dict(receipt)
        bad["manifest_slot"] = 9000
        self.assertFalse(verify_receipt(bad, pinned))
        bad = dict(receipt)
        bad["f_version"] = "f2"
        self.assertFalse(verify_receipt(bad, pinned))
        # Expert not in manifest cannot get a receipt.
        with self.assertRaises(ConsensusError):
            old_node.serve(ah("MISSING"), request_id="req-x", pinned_slot=4200)

        # Section-7 challenge: honest weights pass, mismatched weights fail + lose trust.
        trust = ServingTrust(reference_kernel=self.params.reference_kernel)
        good = trust.check_challenge(
            self.pub["node_good"], A, A, slot=4200
        )
        self.assertTrue(good["ok"])
        self.assertEqual(good["got_logit_hash"], good["expected_logit_hash"])
        self.assertEqual(trust.trust_of(self.pub["node_good"]), 1.0)
        badres = trust.check_challenge(
            self.pub["node_bad"], A, "mismatched-weights", slot=4200
        )
        self.assertFalse(badres["ok"])
        self.assertNotEqual(badres["got_logit_hash"], badres["expected_logit_hash"])
        self.assertEqual(trust.trust_of(self.pub["node_bad"]), 0.0)
        self.assertEqual(len(trust.history), 2)

    def test_supporting_custom_manifest_params(self):
        # Manifest carries params summary + config hash for determinism.
        self.post_valid_expert(ah("CFG"), result_slot=4300)
        m = self.node().manifest_at(4600)
        self.assertEqual(m["params"]["k"], 2)
        self.assertEqual(m["params"]["W"], 150)
        self.assertEqual(m["params"]["m"], 2)
        self.assertEqual(m["config_hash"], self.params.config_hash())
        self.assertEqual(m["schema"], "qwg/manifest/1")


if __name__ == "__main__":
    unittest.main()
