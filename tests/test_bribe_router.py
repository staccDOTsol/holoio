"""Tests for SPEC v0.8/v0.9 §2.9 bribe-resistant router + §10 item 8.

Run from the worker directory:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_bribe_router -v
"""
from __future__ import annotations

import json
import math
import unittest
from dataclasses import replace
from pathlib import Path

from swarm import bribe_router as br


ROOT = Path(__file__).resolve().parent.parent


def _prompt_and_manifest(seed="t0", *, extra_expert=True, slot=100):
    """Deterministic manifest where e0/e1 route high and e2 is the favored trap."""
    base_prompt = br.make_prompt(seed, n_tokens=2, n_layers=2, dim=4)
    prompt = br.Prompt(
        text="route me",
        embedding=(1000, 1000, 1000, 1000),
        layers=base_prompt.layers,
    )
    e0 = br.make_expert(
        "e0",
        owner="owner-e0",
        domain="general",
        seed="e0",
        dim=4,
        n_layers=2,
        pooled_proto=(1000, 1000, 1000, 1000),
    )
    e1 = br.make_expert(
        "e1",
        owner="owner-e1",
        domain="general",
        seed="e1",
        dim=4,
        n_layers=2,
        pooled_proto=(1000, 1000, 1000, 990),
    )
    e2 = br.make_expert(
        "e2",
        owner="owner-e2",
        domain="general",
        seed="e2",
        dim=4,
        n_layers=2,
        pooled_proto=(-1000, -1000, -1000, -1000),
    )
    experts = (e0, e1, e2) if extra_expert else (e0, e1)
    node = br.NodeSpec(
        node_id="node-1",
        owner="node-owner",
        experts=("e0", "e1", "e2") if extra_expert else ("e0", "e1"),
        rtt_ms=0,
        stake_account="stake-node-1",
    )
    manifest = br.Manifest(
        slot=slot,
        f_version=br.F_VERSION,
        pool="pool-x",
        experts=experts,
        nodes=(node,),
        families=(
            br.FamilyCentroid("fam0", (1000, 1000, 1000, 1000)),
            br.FamilyCentroid("fam1", (-1000, -1000, -1000, -1000)),
        ),
    )
    return prompt, manifest, node, experts


def _signed_and_receipt(seed="t0", *, served_slot=100, fee=100, node_sig=False):
    prompt, manifest, node, experts = _prompt_and_manifest(seed)
    client = br.KeyPair(f"client-{seed}")
    sdk = br.ClientSDK(client)
    req, gr = sdk.build_request(
        manifest,
        prompt,
        manifest.slot,
        request_id=f"req-{seed}",
        domain="general",
        fee=fee,
    )
    node_kp = br.KeyPair(f"node-key-{seed}") if node_sig else None
    server = br.NodeServer(node, manifest, keypair=node_kp)
    receipt = server.serve(req, prompt, served_slot=served_slot)
    return {
        "prompt": prompt,
        "manifest": manifest,
        "node": node,
        "experts": experts,
        "client": client,
        "sdk": sdk,
        "req": req,
        "gr": gr,
        "receipt": receipt,
        "server": server,
    }


def _fraudulent_receipt(world, *, favored="e2"):
    """Same signed request, but node routed off-trace to favored expert."""
    prompt = world["prompt"]
    manifest = world["manifest"]
    node = world["node"]
    req = world["req"]
    honest = world["receipt"]
    favored_route = br.GlobalRoute(
        slot=manifest.slot,
        pool=manifest.pool,
        node_id=node.node_id,
        experts=(favored,),
        scores=(),
        families=(),
    )
    off_trace = br.build_trace(
        manifest,
        favored_route,
        prompt,
        req.request_id,
        config=br.RouteConfig(k=1),
    )
    off_root = br.merkle_root_hex(br.trace_leaves(off_trace))
    fraud = replace(
        honest,
        experts=tuple(req.experts),  # signed set unchanged
        trace_hash=br.trace_hash(off_trace),
        trace_root=off_root,
        trace_leaf_count=len(br.trace_leaves(off_trace)),
        node_pub_hex="",
        node_signature="",
    )
    return fraud, off_trace


class TestCanonicalCborAndMerkle(unittest.TestCase):
    def test_cbor_known_vectors_and_deterministic_map_order(self):
        self.assertEqual(br.canonical_cbor(None), b"\xf6")
        self.assertEqual(br.canonical_cbor(False), b"\xf4")
        self.assertEqual(br.canonical_cbor(True), b"\xf5")
        self.assertEqual(br.canonical_cbor(0), b"\x00")
        self.assertEqual(br.canonical_cbor(23), b"\x17")
        self.assertEqual(br.canonical_cbor(24), b"\x18\x18")
        self.assertEqual(br.canonical_cbor(-1), b"\x20")
        self.assertEqual(br.canonical_cbor("a"), b"\x61a")
        # bytewise lexicographic key order: "a" before "b"
        self.assertEqual(
            br.canonical_cbor({"b": 2, "a": 1}), b"\xa2\x61a\x01\x61b\x02"
        )
        # key order is by encoded bytes, not insertion order
        self.assertEqual(
            br.canonical_cbor({"bb": 1, "a": 2}),
            b"\xa2\x61a\x02\x62bb\x01",
        )
        # same semantic map different insertion order -> same bytes
        self.assertEqual(
            br.canonical_cbor({"x": [1, 2], "y": {"z": True}}),
            br.canonical_cbor({"y": {"z": True}, "x": [1, 2]}),
        )

    def test_template_matches_canonical_cbor(self):
        fixed = {"f_version": "0.9", "slot": 7, "pool": "p", "chunks": [1, 2]}
        tpl = br.CanonicalMapTemplate(fixed, ["request_id"])
        for rid in ("r0", "request-123", "λ"):
            full = dict(fixed, request_id=rid)
            self.assertEqual(tpl.encode(request_id=rid), br.canonical_cbor(full))
            self.assertEqual(
                tpl.hash_hex(request_id=rid),
                br.sha256_hex(br.canonical_cbor(full)),
            )

    def test_merkle_inclusion_and_tamper(self):
        leaves = [f"leaf-{i}".encode() for i in range(5)]
        root = br.merkle_root(leaves)
        self.assertEqual(root, br.merkle_root_from_levels(br.merkle_levels(leaves)))
        self.assertEqual(len(root), 32)
        for i, leaf in enumerate(leaves):
            proof = br.merkle_proof(leaves, i)
            self.assertTrue(br.verify_merkle_proof(leaf, proof, root.hex()))
            self.assertFalse(
                br.verify_merkle_proof(leaf + b"x", proof, root.hex())
            )
            bad = dict(proof)
            bad["root"] = "00" * 32
            self.assertFalse(br.verify_merkle_proof(leaf, bad, root.hex()))
        with self.assertRaises(ValueError):
            br.merkle_root([])
        with self.assertRaises(IndexError):
            br.merkle_proof(leaves, 5)


class TestClientGlobalHop(unittest.TestCase):
    def test_route_pure_deterministic_slot_pinned(self):
        prompt, manifest, node, _ = _prompt_and_manifest()
        before = json.dumps(manifest.public_prototypes(), sort_keys=True)
        r1 = br.route(manifest.slot, prompt, manifest)
        r2 = br.route(manifest.slot, prompt, manifest)
        self.assertEqual(r1, r2)
        self.assertEqual(r1.node_id, "node-1")
        self.assertEqual(r1.pool, "pool-x")
        self.assertEqual(len(r1.experts), 2)
        self.assertIn("e2", manifest.expert_map())  # e2 exists but loses
        self.assertNotIn("e2", r1.experts)
        self.assertTrue(all(isinstance(s, int) for _, s in r1.scores))
        self.assertEqual(before, json.dumps(manifest.public_prototypes(), sort_keys=True))
        with self.assertRaises(br.SlotMismatch):
            br.route(manifest.slot + 1, prompt, manifest)

    def test_route_hides_local_layer_protos_from_global_hop(self):
        prompt, manifest, node, experts = _prompt_and_manifest()
        r1 = br.route(manifest.slot, prompt, manifest)
        # Change only node-local per-layer prototypes: global hop unchanged.
        mutated = tuple(
            replace(e, layer_protos=tuple((0, 0, 0, 0) for _ in e.layer_protos))
            for e in experts
        )
        m2 = replace(manifest, experts=mutated)
        r2 = br.route(manifest.slot, prompt, m2)
        self.assertEqual(r1.experts, r2.experts)
        self.assertEqual(r1.node_id, r2.node_id)

    def test_rtt_penalty_and_tie_break(self):
        prompt, manifest, node, experts = _prompt_and_manifest()
        node_slow = replace(node, node_id="a-slow", rtt_ms=1000)
        node_fast = replace(node, node_id="z-fast", rtt_ms=0)
        m = replace(manifest, nodes=(node_slow, node_fast))
        r = br.route(m.slot, prompt, m)
        self.assertEqual(r.node_id, "z-fast")
        # equal RTT: lexicographically smallest node_id wins
        node_a = replace(node, node_id="a", rtt_ms=0)
        node_z = replace(node, node_id="z", rtt_ms=0)
        m2 = replace(manifest, nodes=(node_z, node_a))
        self.assertEqual(br.route(m2.slot, prompt, m2).node_id, "a")

    def test_client_signature_and_node_cannot_change_eligible_experts(self):
        w = _signed_and_receipt("sig")
        req = w["req"]
        self.assertTrue(br.verify_signed_request(req))
        # Tampering with experts, node, pool, or slot invalidates signature.
        for bad in (
            replace(req, experts=("e2",)),
            replace(req, node_id="other-node"),
            replace(req, pool="other-pool"),
            replace(req, slot=req.slot + 1),
            replace(req, fee=0),
        ):
            self.assertFalse(br.verify_signed_request(bad))
            with self.assertRaises(br.InvalidSignature):
                w["server"].serve(bad, w["prompt"])
        # Prompt mismatch rejected.
        other_prompt = br.make_prompt("other-prompt", n_tokens=2, n_layers=2, dim=4)
        with self.assertRaises(br.InvalidRequest):
            w["server"].serve(req, other_prompt)
        # Node cannot serve an expert outside signed eligible set / residence.
        other_node = replace(w["node"], node_id="node-2", experts=("e2",))
        with self.assertRaises(br.InvalidRequest):
            br.node_eligible_experts(req, w["manifest"], other_node)
        other_node2 = replace(w["node"], node_id=req.node_id, experts=("e2",))
        with self.assertRaises(br.IneligibleExpert):
            br.node_eligible_experts(req, w["manifest"], other_node2)
        # Serving uses exactly the signed eligible experts.
        receipt = w["receipt"]
        self.assertEqual(receipt.experts, req.experts)
        trace = br.build_trace(
            w["manifest"], w["gr"], w["prompt"], req.request_id
        )
        for ch in trace.chunks:
            for ly in ch.layers:
                self.assertTrue(set(ly.experts).issubset(set(req.experts)))

    def test_node_eligibility_rejects_wrong_manifest_slot(self):
        w = _signed_and_receipt("slot")
        wrong_manifest = replace(w["manifest"], slot=999)
        with self.assertRaises(br.SlotMismatch):
            br.node_eligible_experts(w["req"], wrong_manifest, w["node"])


class TestTraceCommitAndReplay(unittest.TestCase):
    def test_trace_schema_hash_leaves_and_committer(self):
        prompt, manifest, node, _ = _prompt_and_manifest("trace")
        gr = br.route(manifest.slot, prompt, manifest)
        cfg = br.RouteConfig(k=2, chunk_tokens=1, softmax_temperature=2_000_000)
        trace = br.build_trace(manifest, gr, prompt, "req-1", config=cfg)
        obj = br.trace_to_obj(trace)
        self.assertEqual(list(obj.keys()), list(br.TRACE_FIELD_ORDER))
        self.assertEqual(obj["f_version"], manifest.f_version)
        self.assertEqual(obj["slot"], manifest.slot)
        self.assertEqual(obj["request_id"], "req-1")
        self.assertEqual(obj["pool"], manifest.pool)
        self.assertEqual(obj["node_set"], [gr.node_id])
        self.assertEqual(len(obj["chunks"]), prompt.n_tokens)  # chunk_tokens=1
        for ch in obj["chunks"]:
            self.assertEqual(list(ch.keys()), ["chunk_idx", "layers"])
            for ly in ch["layers"]:
                self.assertEqual(list(ly.keys()), ["layer", "experts", "weights"])
                self.assertEqual(len(ly["experts"]), len(ly["weights"]))
                self.assertTrue(set(ly["experts"]).issubset(set(gr.experts)))
                for w in ly["weights"]:
                    self.assertIsInstance(w, int)
                    self.assertGreaterEqual(w, 0)
                    self.assertLessEqual(w, br.INT16_MAX)
        self.assertEqual(
            br.trace_hash(trace),
            br.sha256_hex(br.canonical_cbor(obj)),
        )
        leaves = br.trace_leaves(trace)
        self.assertEqual(
            len(leaves), len(trace.chunks) * len(trace.chunks[0].layers)
        )
        root = br.merkle_root_hex(leaves)
        proof = br.merkle_proof(leaves, 1)
        self.assertTrue(br.verify_merkle_proof(leaves[1], proof, root))
        # TraceCommitter must equal real canonical CBOR trace hash per request_id.
        committer = br.TraceCommitter(trace)
        for rid in ("req-1", "other", "request-with-id"):
            t2 = br.build_trace(manifest, gr, prompt, rid, config=cfg)
            self.assertEqual(committer.hash_hex(rid), br.trace_hash(t2))
            self.assertEqual(
                committer.encode(rid), br.canonical_cbor(br.trace_to_obj(t2))
            )

    def test_opened_leaf_and_verify(self):
        prompt, manifest, node, _ = _prompt_and_manifest("leaf")
        gr = br.route(manifest.slot, prompt, manifest)
        trace = br.build_trace(manifest, gr, prompt, "req-leaf")
        leaf_obj, leaf_bytes, proof = br.open_trace_leaf(trace, 0)
        root = br.merkle_root_hex(br.trace_leaves(trace))
        self.assertTrue(br.verify_opened_leaf(leaf_obj, proof, root))
        bad = dict(leaf_obj, experts=["e2"])
        self.assertFalse(br.verify_opened_leaf(bad, proof, root))

    def test_receipt_commit_fields_and_trace_root(self):
        w = _signed_and_receipt("rcpt", node_sig=True)
        r = w["receipt"]
        self.assertEqual(len(r.trace_hash), 64)
        self.assertEqual(len(r.trace_root), 64)
        self.assertEqual(r.trace_leaf_count, 2)  # 1 chunk * 2 layers
        self.assertEqual(
            r.trace_hash,
            br.trace_hash(
                br.build_trace(w["manifest"], w["gr"], w["prompt"], r.request_id)
            ),
        )
        h1 = br.receipt_hash(r)
        h2 = br.receipt_hash(replace(r, output_score=r.output_score + 0.001))
        self.assertNotEqual(h1, h2)
        self.assertTrue(br.verify_receipt_node_signature(r))
        self.assertFalse(
            br.verify_receipt_node_signature(replace(r, fee=r.fee + 1))
        )

    def test_replay_honest_tamper_and_tolerance_noise(self):
        w = _signed_and_receipt("replay")
        r = w["receipt"]
        prompt, manifest = w["prompt"], w["manifest"]
        ok = br.replay_receipt(r, manifest, prompt)
        self.assertTrue(ok.ok, ok)
        # Tampered trace root/mismatch.
        bad_trace = replace(r, trace_root="00" * 32)
        bad = br.replay_receipt(bad_trace, manifest, prompt)
        self.assertFalse(bad.ok)
        self.assertFalse(bad.trace_root_match)
        # Node changed eligible experts in receipt relative to signed request.
        bad_experts = replace(r, experts=("e0",))
        bad2 = br.replay_receipt(bad_experts, manifest, prompt)
        self.assertFalse(bad2.ok)
        self.assertFalse(bad2.route_match)
        # Output tolerance-band noise accepted.
        noisy = replace(r, output_score=0.8 + 0.015)
        res_noise = br.replay_receipt(
            noisy,
            manifest,
            prompt,
            output_reference=0.8,
            output_tolerance=0.02,
        )
        self.assertTrue(res_noise.ok, res_noise)
        # Outside tolerance only counts when it reproduces on reference kernel.
        out = replace(r, output_score=0.9)
        res_out = br.replay_receipt(
            out,
            manifest,
            prompt,
            output_reference=0.8,
            output_tolerance=0.02,
            reference_kernel_reproduces=True,
        )
        self.assertFalse(res_out.ok)
        self.assertFalse(res_out.output_ok)
        res_no_repro = br.replay_receipt(
            out,
            manifest,
            prompt,
            output_reference=0.8,
            output_tolerance=0.02,
            reference_kernel_reproduces=False,
        )
        self.assertTrue(res_no_repro.ok)
        self.assertTrue(res_no_repro.output_ok)


class TestBeaconAndAuditSelection(unittest.TestCase):
    def _committee(self):
        kps = [br.KeyPair(f"cm-{i}") for i in range(5)]
        return br.VRFCommittee(kps, t=3, n=5), kps

    def test_committee_threshold_any_three(self):
        committee, kps = self._committee()
        msg = b"input-slot-hash"
        revs = [committee.reveal(kp.key_id, msg) for kp in kps]
        self.assertTrue(all(committee.verify_reveal(r, msg) for r in revs))
        out0 = committee.combine(msg, revs[:3])
        out1 = committee.combine(msg, [revs[4], revs[1], revs[2]])
        out2 = committee.combine(msg, revs)  # all five, deterministic
        self.assertEqual(out0, out1)
        self.assertEqual(out0, out2)
        with self.assertRaises(br.CommitteeThreshold):
            committee.combine(msg, revs[:2])
        tampered = replace(revs[0], output="00" * 32)
        self.assertFalse(committee.verify_reveal(tampered, msg))
        with self.assertRaises(br.CommitteeThreshold):
            committee.combine(msg, [tampered, revs[1], revs[2]])

    def test_beacon_slot_hash_at_anchor_plus_D_and_future_requirement(self):
        committee, kps = self._committee()
        anchor = 1000
        audit_slot = anchor + br.DEFAULT_D
        hashes = {
            audit_slot: "ab" * 32,
            audit_slot + 1: "cd" * 32,
        }
        with self.assertRaises(br.SlotNotFinalized):
            br.compute_beacon(
                {anchor: "00" * 32},
                anchor_slot=anchor,
                committee=committee,
                reveals=[],
                now_slot=audit_slot,
            )
        msg = bytes.fromhex(hashes[audit_slot])
        reveals = [committee.reveal(kp.key_id, msg) for kp in kps[:3]]
        b1 = br.compute_beacon(
            hashes,
            anchor_slot=anchor,
            committee=committee,
            reveals=reveals,
            now_slot=audit_slot,
        )
        self.assertFalse(b1.fallback)
        self.assertTrue(b1.committee_ok)
        self.assertEqual(b1.audit_slot, audit_slot)
        self.assertEqual(b1.effective_p_audit, br.DEFAULT_P_AUDIT)
        # Changing finalized slot hash at anchor+D changes seed.
        hashes2 = dict(hashes)
        hashes2[audit_slot] = "ef" * 32
        msg2 = bytes.fromhex(hashes2[audit_slot])
        reveals2 = [committee.reveal(kp.key_id, msg2) for kp in kps[:3]]
        b2 = br.compute_beacon(
            hashes2,
            anchor_slot=anchor,
            committee=committee,
            reveals=reveals2,
            now_slot=audit_slot,
        )
        self.assertNotEqual(b1.seed_hex, b2.seed_hex)
        # A later slot hash isn't used: changing slot anchor+D+1 doesn't alter seed.
        hashes3 = dict(hashes)
        hashes3[audit_slot + 1] = "12" * 32
        b3 = br.compute_beacon(
            hashes3,
            anchor_slot=anchor,
            committee=committee,
            reveals=reveals,
            now_slot=audit_slot,
        )
        self.assertEqual(b1.seed_hex, b3.seed_hex)

    def test_committee_stall_fallback_doubles_p_audit(self):
        committee, kps = self._committee()
        anchor = 1000
        audit_slot = anchor + br.DEFAULT_D
        sh = "ab" * 32
        hashes = {audit_slot: sh}
        msg = bytes.fromhex(sh)
        one_reveal = [committee.reveal(kps[0].key_id, msg)]
        # Before 2D with too few reveals -> pending.
        with self.assertRaises(br.CommitteePending):
            br.compute_beacon(
                hashes,
                anchor_slot=anchor,
                p_audit=0.01,
                committee=committee,
                reveals=one_reveal,
                now_slot=anchor + 2 * br.DEFAULT_D - 1,
            )
        # At/past 2D -> fallback to slot hash alone, p_audit doubled.
        fb = br.compute_beacon(
            hashes,
            anchor_slot=anchor,
            p_audit=0.01,
            committee=committee,
            reveals=one_reveal,
            now_slot=anchor + 2 * br.DEFAULT_D,
        )
        self.assertTrue(fb.fallback)
        self.assertFalse(fb.committee_ok)
        self.assertAlmostEqual(fb.effective_p_audit, 0.02)
        self.assertEqual(fb.seed_hex, fb.slot_seed_hex)
        # High-value 10% doubled clamps at 100%.
        fb2 = br.compute_beacon(
            hashes,
            anchor_slot=anchor,
            p_audit=0.10,
            committee=committee,
            reveals=[],
            now_slot=anchor + 2 * br.DEFAULT_D,
        )
        self.assertAlmostEqual(fb2.effective_p_audit, 0.20)

    def test_vrf_audit_selection_rates_and_determinism(self):
        seed = "aa" * 32
        hashes = [br.sha256_hex(f"receipt:{i}".encode()) for i in range(6000)]
        sel1 = br.select_audits(hashes, seed, 0.01)
        sel2 = br.select_audits(hashes, seed, 0.01)
        self.assertEqual(sel1, sel2)
        rate1 = len(sel1) / len(hashes)
        self.assertGreater(rate1, 0.005)
        self.assertLess(rate1, 0.017)
        sel_hi = br.select_audits(hashes, seed, 0.10)
        rate_hi = len(sel_hi) / len(hashes)
        self.assertGreater(rate_hi, 0.08)
        self.assertLess(rate_hi, 0.12)
        # Different finalized slot seed -> different selection.
        sel_other = br.select_audits(hashes, "bb" * 32, 0.01)
        self.assertNotEqual(sel1, sel_other)

    def test_audit_confidence_formula(self):
        c1 = br.audit_confidence(0.05, 0.01, 1000)
        self.assertAlmostEqual(c1, 1 - (1 - 0.0005) ** 1000, places=12)
        self.assertGreater(c1, 0.38)
        self.assertLess(c1, 0.41)
        c2 = br.audit_confidence(0.05, 0.01, 9200)
        self.assertGreater(c2, 0.985)
        self.assertAlmostEqual(
            br.audit_confidence(0.05, 0.0, 1000), 0.0, places=12
        )


class TestConflictGraphAndVerifierAssignment(unittest.TestCase):
    def test_conflict_edges_and_distance(self):
        regs = [
            br.KeyRegistration("k1", "owner-a", "fund-1"),
            br.KeyRegistration("k2", "owner-a", "fund-2"),  # same owner -> edge
            br.KeyRegistration("k3", "owner-c", "fund-1"),  # same funder as k1
            br.KeyRegistration("k4", "owner-d", "fund-3"),
            br.KeyRegistration("k5", "owner-e", "fund-4"),
        ]
        graph = br.ConflictGraph(regs, co_signed_cairns=[["k4", "k5"]])
        self.assertEqual(graph.distance("k1", "k2"), 1)
        self.assertEqual(graph.distance("k1", "k3"), 1)
        self.assertEqual(graph.distance("k4", "k5"), 1)
        # k2 -> k1 -> k3 is distance 2
        self.assertEqual(graph.distance("k2", "k3"), 2)
        self.assertIsNone(graph.distance("k1", "k4"))
        # Behavior is not an input: co-signing is, verify history is not.
        graph2 = br.ConflictGraph(regs, co_signed_cairns=[])
        self.assertIsNone(graph2.distance("k4", "k5"))

    def test_eligible_excludes_owner_and_distance_lt2(self):
        regs = [
            br.KeyRegistration("node-owner", "owner-n", "f-n"),
            br.KeyRegistration("expert-owner", "owner-e", "f-e"),
            br.KeyRegistration("same-owner-as-node", "owner-n", "f-x"),
            br.KeyRegistration("co-signer-with-expert", "owner-cs", "f-cs"),
            br.KeyRegistration("same-funder-as-node", "owner-sf", "f-n"),
            br.KeyRegistration("clean-1", "owner-1", "f-1"),
            br.KeyRegistration("clean-2", "owner-2", "f-2"),
        ]
        graph = br.ConflictGraph(
            regs, co_signed_cairns=[["expert-owner", "co-signer-with-expert"]]
        )
        stakes = {r.key_id: 100.0 for r in regs}
        stakes["clean-2"] = 300.0
        eligible = br.eligible_verifiers(
            graph,
            stakes,
            node_owner="node-owner",
            expert_owners=["expert-owner"],
            min_distance=2,
        )
        self.assertEqual(set(eligible.keys()), {"clean-1", "clean-2"})
        self.assertNotIn("node-owner", eligible)
        self.assertNotIn("expert-owner", eligible)
        self.assertNotIn("same-owner-as-node", eligible)
        self.assertNotIn("co-signer-with-expert", eligible)
        self.assertNotIn("same-funder-as-node", eligible)

    def test_stake_weighted_verifier_assignment_and_determinism(self):
        stakes = {"a": 100.0, "b": 200.0, "c": 300.0}
        seed = "11" * 32
        first = [br.assign_verifier(seed, f"r{i}", stakes) for i in range(10)]
        second = [br.assign_verifier(seed, f"r{i}", stakes) for i in range(10)]
        self.assertEqual(first, second)
        counts = {"a": 0, "b": 0, "c": 0}
        for i in range(6000):
            k = br.assign_verifier(seed, f"receipt-{i}", stakes)
            counts[k] += 1
        self.assertGreater(counts["c"], counts["a"] * 2.2)
        self.assertGreater(counts["b"], counts["a"] * 1.5)
        self.assertIsNone(br.assign_verifier(seed, "x", {}))


class TestStakeSizingAndLockup(unittest.TestCase):
    def test_v08_floor_ge_100x_at_1pct_and_margin(self):
        fee = 100.0
        p = 0.01
        floor = br.required_stake_v08(fee, p)
        self.assertGreaterEqual(floor, 100.0 * fee)
        self.assertAlmostEqual(floor, 10000.0)
        self.assertGreater(br.required_stake_v08(fee, p, margin=0.25), floor)
        # High-value 10% requires 10x less than 1% for same kickback.
        self.assertLess(br.required_stake_v08(fee, 0.10), floor)
        with self.assertRaises(ValueError):
            br.required_stake_v08(fee, 0.0)

    def test_v09_kappa50_concurrent_slots_and_max_floor(self):
        fee_ref = 2.0
        p = 0.01
        f1 = br.required_stake_v09(fee_ref, p, kappa=50, concurrent_slots=1)
        self.assertAlmostEqual(f1, 50 * fee_ref / p * 2)
        f2 = br.required_stake_v09(fee_ref, p, kappa=50, concurrent_slots=3)
        self.assertAlmostEqual(f2, 3 * f1)
        combined = br.required_stake(
            fee_ref,
            p,
            kappa=50,
            concurrent_slots=1,
            max_kickback_per_call=fee_ref * 10000,
        )
        self.assertAlmostEqual(combined, br.required_stake_v08(fee_ref * 10000, p))
        with self.assertRaises(ValueError):
            br.required_stake_v09(0, p)

    def test_domain_listing_refuses_missing_params(self):
        with self.assertRaises(br.DomainListingRefused):
            br.domain_listing(br.DomainParams("d", 0.0, 100.0))
        with self.assertRaises(br.DomainListingRefused):
            br.domain_listing(br.DomainParams("d", 0.01, 0.0))
        with self.assertRaises(br.DomainListingRefused):
            br.domain_listing(br.DomainParams("d", 0.01, 100.0, kappa=0))
        listing = br.domain_listing(br.DomainParams("d", 0.01, 100.0))
        self.assertGreaterEqual(listing["required_stake"], 10000.0)
        self.assertEqual(
            listing["lockup_slots"],
            br.DEFAULT_W_SLOTS + 2 * br.DEFAULT_D + br.DEFAULT_ANCHOR_WINDOW_SLOTS,
        )

    def test_fee_ref_median_7d(self):
        receipts = [
            {"domain": "d", "fee": 10, "anchor_slot": 100},
            {"domain": "d", "fee": 30, "anchor_slot": 200},
            {"domain": "d", "fee": 20, "anchor_slot": 300},
            {"domain": "other", "fee": 999, "anchor_slot": 300},
            {"domain": "d", "fee": 999, "anchor_slot": 1},  # stale
        ]
        # window large enough to include 100..300 and exclude slot 1
        self.assertEqual(
            br.fee_ref_7d(
                receipts, domain="d", anchor_slot=300, window_slots=250
            ),
            20.0,
        )
        with self.assertRaises(ValueError):
            br.fee_ref_7d(receipts, domain="missing", anchor_slot=300)

    def test_withdrawal_lockup_ge_W_2D_window(self):
        W, D, win = 150, 32, 4500
        cooldown = br.lockup_slots(W=W, D=D, anchor_window=win)
        self.assertGreaterEqual(cooldown, W + 2 * D + win)
        ledger = br.Ledger(W_slots=W, D=D, anchor_window_slots=win)
        ledger.register_node("n1", "o1", 1000.0, "d")
        locked = ledger.lock_node("n1", last_served_slot=5000)
        self.assertEqual(locked, 5000 + cooldown)
        with self.assertRaises(br.StakeLocked):
            ledger.withdraw_stake("n1", slot=5000 + cooldown - 1, amount=10)
        remaining = ledger.withdraw_stake("n1", slot=5000 + cooldown, amount=10)
        self.assertEqual(remaining, 990.0)
        with self.assertRaises(br.InsufficientStake):
            ledger.withdraw_stake("n1", slot=5000 + cooldown, amount=10000)


class TestLedgerBatchesAuditsDisputes(unittest.TestCase):
    def test_batch_merkle_inclusion_and_late_anchor(self):
        w = _signed_and_receipt("batch")
        r = w["receipt"]
        second = replace(r, request_id="req-batch-2")
        ledger = br.Ledger(anchor_window_slots=100, W_slots=150)
        ledger.register_node(w["node"].node_id, w["node"].owner, 1000.0, "general")
        batch = ledger.anchor_batch(
            [r, second], anchor_slot=r.served_slot + 10, window_slots=100
        )
        self.assertEqual(len(batch.receipt_hashes), 2)
        proof = ledger.verify_inclusion_before_audit(r, batch)
        self.assertTrue(
            br.verify_merkle_proof(
                br.canonical_cbor(r.commit_fields()), proof, batch.merkle_root
            )
        )
        other = replace(r, request_id="not-in-batch")
        with self.assertRaises(br.NotAnchored):
            ledger.verify_inclusion_before_audit(other, batch)
        # Late anchor outside one window is rejected.
        ledger2 = br.Ledger(anchor_window_slots=100)
        ledger2.register_node(w["node"].node_id, w["node"].owner, 1000.0, "general")
        with self.assertRaises(br.OutsideAnchorWindow):
            ledger2.anchor_batch(
                [r], anchor_slot=r.served_slot + 101, window_slots=100
            )
        # Tampered merkle root fails proof.
        tampered = replace(batch, merkle_root="00" * 32)
        with self.assertRaises(br.NotAnchored):
            ledger.verify_inclusion_before_audit(r, tampered)

    def test_audit_requires_inclusion_before_any_audit(self):
        w = _signed_and_receipt("preaudit")
        r = w["receipt"]
        ledger = br.Ledger(anchor_window_slots=100, W_slots=150)
        ledger.register_node(w["node"].node_id, w["node"].owner, 1000.0, "general")
        ledger.register_verifier("v1", "vo1", 100.0)
        batch = ledger.anchor_batch(
            [replace(r, request_id="different")],
            anchor_slot=r.served_slot + 5,
            window_slots=100,
        )
        replay = br.replay_receipt(r, w["manifest"], w["prompt"])
        with self.assertRaises(br.NotAnchored):
            ledger.audit_receipt(
                r,
                batch,
                seed_hex="aa" * 32,
                p_audit=1.0,
                verifier_key="v1",
                replay=replay,
            )
        self.assertEqual(len(ledger.slashes), 0)

    def test_failed_replay_slashes_node_and_drops_trust(self):
        w = _signed_and_receipt("slash")
        r = w["receipt"]
        ledger = br.Ledger(anchor_window_slots=100, W_slots=150)
        ledger.register_node(
            w["node"].node_id, w["node"].owner, 1000.0, "general", trust=0.9
        )
        ledger.register_verifier("v1", "vo1", 100.0)
        batch = ledger.anchor_batch(
            [r], anchor_slot=r.served_slot + 5, window_slots=100
        )
        fraud, _ = _fraudulent_receipt(w)
        # fraud receipt is not in batch -> inclusion check blocks before slash
        fraud_batch = ledger.anchor_batch(
            [fraud], anchor_slot=fraud.served_slot + 5, window_slots=100
        )
        replay = br.replay_receipt(fraud, w["manifest"], w["prompt"])
        self.assertFalse(replay.ok)
        out = ledger.audit_receipt(
            fraud,
            fraud_batch,
            seed_hex="aa" * 32,
            p_audit=1.0,
            verifier_key="v1",
            replay=replay,
        )
        self.assertTrue(out.slashed)
        self.assertTrue(out.mismatch)
        self.assertEqual(ledger.nodes[w["node"].node_id].stake, 0.0)
        self.assertEqual(ledger.nodes[w["node"].node_id].trust, 0.0)
        self.assertEqual(ledger.forfeited_fees_total, r.fee)
        # Honest receipt is not slashed.
        ledger2 = br.Ledger(anchor_window_slots=100, W_slots=150)
        ledger2.register_node(w["node"].node_id, w["node"].owner, 1000.0, "general")
        ledger2.register_verifier("v1", "vo1", 100.0)
        b2 = ledger2.anchor_batch([r], anchor_slot=r.served_slot + 5, window_slots=100)
        out2 = ledger2.audit_receipt(
            r,
            b2,
            seed_hex="aa" * 32,
            p_audit=1.0,
            verifier_key="v1",
            replay=br.replay_receipt(r, w["manifest"], w["prompt"]),
        )
        self.assertFalse(out2.slashed)
        self.assertEqual(ledger2.nodes[w["node"].node_id].stake, 1000.0)
        self.assertEqual(len(ledger2.slashes), 0)

    def test_audit_nonselected_and_conflict_of_interest(self):
        w = _signed_and_receipt("nonsel")
        r = w["receipt"]
        ledger = br.Ledger(anchor_window_slots=100, W_slots=150)
        ledger.register_node(w["node"].node_id, w["node"].owner, 1000.0, "general")
        ledger.register_verifier("v1", "vo1", 100.0)
        batch = ledger.anchor_batch(
            [r], anchor_slot=r.served_slot + 5, window_slots=100
        )
        replay = br.replay_receipt(r, w["manifest"], w["prompt"])
        out = ledger.audit_receipt(
            r,
            batch,
            seed_hex="aa" * 32,
            p_audit=1e-12,
            verifier_key="v1",
            replay=replay,
        )
        self.assertFalse(out.selected)
        with self.assertRaises(br.ConflictOfInterest):
            ledger.audit_receipt(
                r,
                batch,
                seed_hex="aa" * 32,
                p_audit=1.0,
                verifier_key="v1",
                replay=replay,
                forbidden_verifiers={"v1"},
            )

    def test_withholding_and_payment_settlement(self):
        w = _signed_and_receipt("withhold")
        r = w["receipt"]
        ledger = br.Ledger(anchor_window_slots=100, W_slots=150)
        ledger.register_node(w["node"].node_id, w["node"].owner, 1000.0, "general")
        # Before window elapsed: cannot yet claim withholding.
        with self.assertRaises(br.OutsideAnchorWindow):
            ledger.report_withholding(
                r, slot=r.served_slot + 50, anchored=False, anchor_window_slots=100
            )
        # Anchored within window: no withholding.
        ok = ledger.report_withholding(
            r, slot=r.served_slot + 50, anchored=True, anchor_window_slots=100
        )
        self.assertFalse(ok.withholding)
        # Signed unanchored receipt after window -> slash + fee forfeit.
        wh = ledger.report_withholding(
            r, slot=r.served_slot + 101, anchored=False, anchor_window_slots=100
        )
        self.assertTrue(wh.withholding)
        self.assertTrue(wh.node_slashed)
        self.assertEqual(ledger.nodes[w["node"].node_id].stake, 0.0)
        self.assertEqual(wh.forfeited_fee, r.fee)
        # Payment settles only against anchored receipt.
        batch = ledger.anchor_batch(
            [r], anchor_slot=r.served_slot + 10, window_slots=100
        )
        pay = ledger.settle_payment(r, batch=batch, anchor_window_slots=100)
        self.assertTrue(pay.paid)
        self.assertEqual(pay.amount, r.fee)
        no_pay = ledger.settle_payment(r, batch=None)
        self.assertFalse(no_pay.paid)
        self.assertTrue(no_pay.forfeited)

    def test_verifier_covering_mismatch_slashed_via_k2_retract(self):
        w = _signed_and_receipt("cover")
        fraud, off_trace = _fraudulent_receipt(w)
        prompt = w["prompt"]
        manifest = w["manifest"]
        honest_trace = br.build_trace(manifest, w["gr"], prompt, w["req"].request_id)
        honest_leaf_obj, honest_leaf_bytes, _ = br.open_trace_leaf(honest_trace, 0)
        off_leaf_obj, off_leaf_bytes, off_proof = br.open_trace_leaf(off_trace, 0)
        ledger = br.Ledger(anchor_window_slots=100, W_slots=150, beta=0.5)
        ledger.register_node(
            w["node"].node_id, w["node"].owner, 1000.0, "general", trust=1.0
        )
        vkeypairs = {k: br.KeyPair(k) for k in ("v-cover", "v-side-1", "v-side-2")}
        for k in vkeypairs:
            ledger.register_verifier(k, f"o-{k}", 100.0)
        batch = ledger.anchor_batch(
            [fraud], anchor_slot=fraud.served_slot + 5, window_slots=100
        )
        replay = br.replay_receipt(fraud, manifest, prompt)
        self.assertFalse(replay.ok)
        out = ledger.audit_receipt(
            fraud,
            batch,
            seed_hex="cc" * 32,
            p_audit=1.0,
            verifier_key="v-cover",
            replay=replay,
            verifier_verdict="ok",  # cover mismatch
        )
        self.assertTrue(out.covering)
        self.assertFalse(out.slashed)
        self.assertEqual(ledger.nodes[w["node"].node_id].stake, 1000.0)
        # Open retract within W with mismatching opened trace leaf.
        challenger = br.KeyPair("challenger")
        retract = ledger.open_challenge(
            challenger,
            fraud,
            slot=fraud.served_slot + 20,
            leaf_index=0,
            leaf_obj=off_leaf_obj,
            leaf_proof=off_proof,
            expected_leaf_bytes=honest_leaf_bytes,
        )
        # Only one side vote: not upheld, nothing slashed.
        side1 = ledger.make_side_vote(
            vkeypairs["v-side-1"], retract, slot=fraud.served_slot + 21
        )
        res_short = ledger.uphold_retract(retract, fraud, [side1], k=2)
        self.assertFalse(res_short.upheld)
        self.assertEqual(ledger.nodes[w["node"].node_id].stake, 1000.0)
        # Two other staked verifiers uphold -> node + covering verifier slashed.
        side2 = ledger.make_side_vote(
            vkeypairs["v-side-2"], retract, slot=fraud.served_slot + 22
        )
        res = ledger.uphold_retract(retract, fraud, [side1, side2], k=2)
        self.assertTrue(res.upheld)
        self.assertTrue(res.node_slashed)
        self.assertEqual(res.verifiers_slashed, ("v-cover",))
        self.assertEqual(ledger.verifiers["v-cover"].stake, 0.0)
        self.assertEqual(ledger.nodes[w["node"].node_id].stake, 0.0)
        self.assertEqual(ledger.nodes[w["node"].node_id].trust, 0.0)
        self.assertAlmostEqual(res.challenger_bounty, 500.0)
        self.assertAlmostEqual(res.burned, 500.0)
        self.assertEqual(ledger.forfeited_fees_total, fraud.fee)
        self.assertGreater(ledger.challenger_bounties["challenger"], 0)
        with self.assertRaises(br.AlreadyResolved):
            ledger.uphold_retract(retract, fraud, [side1, side2], k=2)

    def test_open_challenge_window_leaf_mismatch_and_validation(self):
        w = _signed_and_receipt("chal")
        fraud, off_trace = _fraudulent_receipt(w)
        honest_trace = br.build_trace(
            w["manifest"], w["gr"], w["prompt"], w["req"].request_id
        )
        honest_leaf_obj, honest_leaf_bytes, honest_proof = br.open_trace_leaf(
            honest_trace, 0
        )
        off_leaf_obj, _, off_proof = br.open_trace_leaf(off_trace, 0)
        ledger = br.Ledger(W_slots=150, anchor_window_slots=100)
        ledger.register_node(w["node"].node_id, w["node"].owner, 1000.0, "general")
        challenger = br.KeyPair("any-key-challenger")
        # Equal leaf -> no mismatch (on the honest receipt).
        with self.assertRaises(br.NoMismatch):
            ledger.open_challenge(
                challenger,
                w["receipt"],
                slot=w["receipt"].served_slot + 5,
                leaf_index=0,
                leaf_obj=honest_leaf_obj,
                leaf_proof=honest_proof,
                expected_leaf_bytes=honest_leaf_bytes,
            )
        # Leaf not under trace root -> invalid proof.
        fake = {"chunk_idx": 0, "layer": 0, "experts": ["e2"], "weights": [1]}
        with self.assertRaises(br.InvalidTraceProof):
            ledger.open_challenge(
                challenger,
                fraud,
                slot=fraud.served_slot + 5,
                leaf_index=0,
                leaf_obj=fake,
                leaf_proof=off_proof,
                expected_leaf_bytes=honest_leaf_bytes,
            )
        # Outside W slots -> expired.
        with self.assertRaises(br.ChallengeWindowExpired):
            ledger.open_challenge(
                challenger,
                fraud,
                slot=fraud.served_slot + 151,
                leaf_index=0,
                leaf_obj=off_leaf_obj,
                leaf_proof=off_proof,
                expected_leaf_bytes=honest_leaf_bytes,
            )
        # Any key can open within W.
        r = ledger.open_challenge(
            challenger,
            fraud,
            slot=fraud.served_slot + 150,
            leaf_index=0,
            leaf_obj=off_leaf_obj,
            leaf_proof=off_proof,
            expected_leaf_bytes=honest_leaf_bytes,
        )
        self.assertTrue(ledger.verify_retract(r))
        # Node owner / expert owner cannot count as side verifiers.
        ledger.register_verifier("owner-e0", "owner-e0", 100.0)
        ledger.register_verifier("v-ok", "vo", 100.0)
        bad_vote = ledger.make_side_vote(
            br.KeyPair("owner-e0"), r, slot=fraud.served_slot + 1
        )
        self.assertEqual(
            ledger.uphold_retract(r, fraud, [bad_vote], k=1).upheld, False
        )


class TestSimulationAndJson(unittest.TestCase):
    def test_bribed_seed_caught_and_slashed_honest_zero(self):
        kps = [br.KeyPair(f"sim-cm-{i}") for i in range(5)]
        comm = br.VRFCommittee(kps, t=3, n=5)
        bribed = br._run_bribed_seed(
            0,
            n_receipts=20000,
            p_audit=0.01,
            cheat_fraction=0.05,
            anchor_window_slots=150,
            W_slots=150,
            D=32,
            beta=0.5,
            committee=comm,
            committee_kp=kps,
        )
        self.assertGreaterEqual(bribed["catches"], 1)
        self.assertTrue(bribed["node_slashed"])
        self.assertEqual(bribed["stake_remaining"], 0.0)
        self.assertEqual(bribed["trust_after"], 0.0)
        self.assertFalse(bribed["conflict_violation"])
        self.assertTrue(bribed["ineligible_conflicts_excluded"])
        self.assertTrue(bribed["floor_v08_ok"])
        self.assertTrue(bribed["floor_v09_ok"])
        self.assertLess(abs(bribed["catches"] - bribed["expected_catches"]), 8)
        honest = br._run_honest_seed(
            0,
            n_receipts=1000,
            p_audit=0.01,
            anchor_window_slots=150,
            W_slots=150,
            D=32,
            beta=0.5,
            committee=comm,
            committee_kp=kps,
        )
        self.assertEqual(honest["slashes"], 0)
        self.assertEqual(honest["tolerance_failures"], 0)
        self.assertEqual(honest["disputes_rejected"], honest["disputes_opened"])
        self.assertGreater(honest["node_stake_remaining"], 0)

    def test_simulation_requires_100_seeds(self):
        with self.assertRaises(ValueError):
            br.run_bribe_simulation(seeds=99, n_receipts=100)
        with self.assertRaises(ValueError):
            br.run_bribe_simulation(seeds=100, n_receipts=100, honest_seeds=99)

    def test_compact_simulation_mechanics(self):
        res = br.run_bribe_simulation(
            seeds=100,
            n_receipts=400,
            honest_seeds=100,
            honest_n_receipts=100,
            anchor_window_slots=150,
            W_slots=150,
        )
        self.assertEqual(res["schema"], "holoio/bribe_sim/1")
        self.assertEqual(res["bribed"]["seeds"], 100)
        self.assertEqual(res["honest"]["seeds"], 100)
        self.assertEqual(res["honest"]["slashes"], 0)
        self.assertEqual(res["honest"]["tolerance_failures"], 0)
        self.assertEqual(
            res["honest"]["disputes_rejected"],
            res["honest"]["disputes_opened"],
        )
        self.assertEqual(res["bribed"]["conflict_violations"], 0)
        self.assertTrue(res["checks"]["detection_distribution_100_seeds"])
        self.assertTrue(res["checks"]["honest_zero_slash_through_disputes_and_noise"])
        self.assertTrue(res["checks"]["offline_simulation_boundary"])
        self.assertFalse(res["gate_status"]["live_deployment"])
        self.assertFalse(res["gate_status"]["counts_as_spec15_live"])
        self.assertFalse(res["gate_status"]["unlocks_gated_steps"])
        self.assertIn("local simulation only", res["honest_boundary"])

    def test_results_json_all_checks_true(self):
        path = ROOT / "results" / "bribe_sim.json"
        self.assertTrue(path.exists(), f"run scripts/bribe_sim.py to create {path}")
        data = json.loads(path.read_text())
        self.assertEqual(data["schema"], "holoio/bribe_sim/1")
        self.assertTrue(data["all_checks_true"], data["checks"])
        for name, val in data["checks"].items():
            self.assertIs(val, True, f"check {name} is not true")
        self.assertGreaterEqual(data["params"]["seeds"], 100)
        self.assertGreaterEqual(data["params"]["honest_seeds"], 100)
        self.assertEqual(data["honest"]["slashes"], 0)
        self.assertTrue(data["bribed"]["all_slashed"])
        self.assertGreaterEqual(data["bribed"]["detected_rate"], 0.95)
        self.assertAlmostEqual(
            data["bribed"]["mean_catches"],
            data["expected_catch_count"],
            delta=max(1.0, 0.25 * data["expected_catch_count"]),
        )
        self.assertAlmostEqual(
            data["audit_confidence"]["N_1000"],
            1 - (1 - 0.05 * 0.01) ** 1000,
            places=9,
        )
        self.assertFalse(data["gate_status"]["counts_as_spec15_live"])


if __name__ == "__main__":
    unittest.main()
