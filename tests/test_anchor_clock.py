"""Tests for swarm/anchor_clock.py (REBUILD v2 step 3, holo-agave anchor clock)."""

from __future__ import annotations

import copy
import json
import random
import unittest

from swarm import anchor_clock as ac
from swarm.anchor_clock import (
    ANCHOR_WINDOW_SECONDS,
    ANCHOR_WINDOW_SLOTS,
    ANCHOR_SIGNED_FIELDS,
    DEFAULT_F_VERSION,
    EMPTY_MERKLE_ROOT,
    FIRST_TEST_PARAMS,
    SCHEMA_ANCHOR,
    SCHEMA_CAIRN,
    AnchorClock,
    AnchorError,
    AnchorParams,
    DuplicateAnchorError,
    KeyPair,
    MockGraphBus,
    MockSolanaNode,
    anchor_tx_sig,
    canonical_json,
    key_from_seed,
    leaf_event,
    make_cairn,
    merkle_leaf,
    merkle_proof,
    merkle_root,
    replay,
    replay_with_node,
    sha256_hex,
    validate_cairn_schema,
    verify_anchor_record,
    verify_merkle_proof,
    verify_signature,
    window_bounds,
    window_of,
)


# ---------------------------------------------------------------------------
# test helpers
# ---------------------------------------------------------------------------
def task_hash(tag: str) -> str:
    return sha256_hex(f"task:{tag}".encode())


def body_hash(tag: str) -> str:
    return sha256_hex(f"body:{tag}".encode())


def make_claim(tag: str, slot: int = 0, lease: int = 150) -> dict:
    return make_cairn(
        "claim",
        task=task_hash(tag),
        prev=task_hash(tag),
        slot=slot,
        body=body_hash(tag + ":claim"),
        lease=lease,
    )


def make_result(tag: str, slot: int = 0, value: float = 0.75) -> dict:
    return make_cairn(
        "result",
        task=task_hash(tag),
        prev=task_hash(tag),
        slot=slot,
        body=body_hash(tag + ":result"),
        score={"value": value, "eval_set": task_hash("evalset")},
    )


def make_verify(tag: str, slot: int = 0, value: float = 0.76) -> dict:
    return make_cairn(
        "verify",
        task=task_hash(tag),
        prev=task_hash(tag),
        slot=slot,
        body=body_hash(tag + ":verify"),
        score={"value": value, "eval_set": task_hash("evalset")},
    )


def make_handoff(tag: str, slot: int = 0) -> dict:
    return make_cairn(
        "handoff",
        task=task_hash(tag),
        prev=task_hash(tag),
        slot=slot,
        body=body_hash(tag + ":handoff"),
    )


def make_retract(tag: str, slot: int = 0) -> dict:
    return make_cairn(
        "retract",
        task=task_hash(tag),
        prev=task_hash(tag),
        slot=slot,
        body=body_hash(tag + ":retract"),
    )


def signed_anchor(
    key: KeyPair,
    window_id: int,
    *,
    slot: int,
    merkle_root: str,
    cairn_count: int = 1,
    f_version: str = DEFAULT_F_VERSION,
    window_slots: int = ANCHOR_WINDOW_SLOTS,
) -> dict:
    """Build a free-standing signed anchor record (not tied to a node)."""
    payload = {
        "schema": SCHEMA_ANCHOR,
        "window_id": window_id,
        "window_slots": window_slots,
        "slot": slot,
        "merkle_root": merkle_root,
        "cairn_count": cairn_count,
        "f_version": f_version,
        "anchor_pubkey": key.pubkey,
    }
    sig = key.sign(canonical_json(payload))
    start, end = window_bounds(window_id, window_slots)
    anchor = dict(payload)
    anchor.update(
        {
            "signature": sig,
            "tx_sig": anchor_tx_sig(payload, sig),
            "window_start_slot": start,
            "window_end_slot": end,
        }
    )
    return anchor


def new_clock(
    *,
    seed: str = "anchor-seed-1",
    processed: int = 149,
    confirmed: int = 145,
    finalized: int = 140,
    params: AnchorParams | None = None,
    graph: MockGraphBus | None = None,
    key: KeyPair | None = None,
):
    key = key or key_from_seed(seed, "anchor")
    node = MockSolanaNode(processed, confirmed, finalized)
    graph = graph if graph is not None else MockGraphBus()
    clock = AnchorClock(key, node, graph, params=params)
    return clock, node, graph, key


# ---------------------------------------------------------------------------
# 1. first-test params: 1-minute window ~ 150 slots
# ---------------------------------------------------------------------------
class TestFirstTestParams(unittest.TestCase):
    def test_first_test_params_1min_window(self):
        p = AnchorParams()
        self.assertEqual(p.window_slots, 150)
        self.assertEqual(ANCHOR_WINDOW_SLOTS, 150)
        self.assertEqual(p.window_seconds, 60.0)
        self.assertEqual(ANCHOR_WINDOW_SECONDS, 60.0)
        self.assertAlmostEqual(p.slots_per_second, 2.5)
        self.assertEqual(p.f_version, "f1")
        self.assertEqual(FIRST_TEST_PARAMS["anchor_window_slots"], 150)
        self.assertEqual(FIRST_TEST_PARAMS["anchor_window_seconds"], 60.0)
        self.assertEqual(FIRST_TEST_PARAMS["k"], 2)
        self.assertEqual(FIRST_TEST_PARAMS["W_slots"], 150)
        self.assertEqual(FIRST_TEST_PARAMS["m"], 2)

    def test_window_math(self):
        self.assertEqual(window_of(0), 0)
        self.assertEqual(window_of(149), 0)
        self.assertEqual(window_of(150), 1)
        self.assertEqual(window_of(299), 1)
        self.assertEqual(window_of(300), 2)
        self.assertEqual(window_bounds(0), (0, 149))
        self.assertEqual(window_bounds(1), (150, 299))
        self.assertEqual(window_bounds(7), (1050, 1199))
        # 1 minute ~ 150 slots at 400ms/slot
        self.assertEqual(int(60.0 * 2.5), 150)
        with self.assertRaises(ValueError):
            window_of(-1)
        with self.assertRaises(ValueError):
            window_of(1, 0)
        with self.assertRaises(ValueError):
            window_bounds(-1)
        with self.assertRaises(ValueError):
            AnchorParams(window_slots=0)
        with self.assertRaises(ValueError):
            AnchorParams(window_seconds=0)
        with self.assertRaises(ValueError):
            AnchorParams(f_version="")

    def test_custom_small_window_params(self):
        p = AnchorParams(window_slots=4, window_seconds=2.0, max_recovery_windows=2)
        self.assertEqual(p.slots_per_second, 2.0)
        self.assertEqual(window_of(7, p.window_slots), 1)
        self.assertEqual(window_bounds(1, p.window_slots), (4, 7))


# ---------------------------------------------------------------------------
# 2. collect inscribed qwg/cairn/1 posts only
# ---------------------------------------------------------------------------
class TestCollectOnlyCairns(unittest.TestCase):
    def test_only_valid_cairn_posts_collected(self):
        g = MockGraphBus()
        # noise: all must be ignored
        g.post_raw("gm frens, no schema here", author="k0", inscribed_slot=1)
        g.post_raw("{not valid json", author="k1", inscribed_slot=2)
        g.post_raw(json.dumps({"schema": "qwg/vouch/1", "type": "vouch"}), author="k2", inscribed_slot=3)
        g.post_vouch_or_tip({"type": "vouch", "target": "abc", "score": 0.99}, author="k3", inscribed_slot=4)
        g.post_raw(
            json.dumps({"schema": "qwg/cairn/2", "kind": "claim", "task": "x"}),
            author="k4",
            inscribed_slot=5,
        )
        # right schema but missing fields -> invalid cairn
        bad = make_claim("bad")
        del bad["body"]
        g.post_raw(json.dumps(bad), author="k5", inscribed_slot=6)
        # wrong score shape on result
        bad2 = make_result("bad2")
        bad2["score"] = {"value": 1.0}
        g.post_raw(json.dumps(bad2), author="k6", inscribed_slot=7)
        # extra field not allowed by exact schema
        bad3 = make_claim("bad3")
        bad3["extra"] = 1
        g.post_raw(json.dumps(bad3), author="k7", inscribed_slot=8)

        c1 = make_claim("t1", slot=0)
        c2 = make_result("t1", slot=1, value=0.8)
        c3 = make_verify("t1", slot=2, value=0.81)
        p1 = g.post_cairn(c1, author="worker", inscribed_slot=10)
        p2 = g.post_cairn(c2, author="worker", inscribed_slot=11)
        p3 = g.post_cairn(c3, author="verifier", inscribed_slot=12)

        recs = g.inscribed_cairns()
        self.assertEqual(len(recs), 3)
        self.assertEqual(len(g.ignored_posts), 8)
        self.assertEqual([r["cairn"] for r in recs], [c1, c2, c3])
        self.assertEqual([r["post_hash"] for r in recs], [p1["post_hash"], p2["post_hash"], p3["post_hash"]])
        for r in recs:
            self.assertEqual(r["cairn"]["schema"], SCHEMA_CAIRN)
            validate_cairn_schema(r["cairn"])
            self.assertNotIn("proof", r)
        # posts flagged as cairns are exactly the valid ones
        self.assertEqual(sum(1 for p in g.posts if p["is_cairn"]), 3)
        for p in g.posts:
            if not p["is_cairn"]:
                self.assertIn("ignore_reason", p)

    def test_non_cairn_posts_not_in_merkle_root(self):
        c1 = make_claim("only")
        c1_hash = sha256_hex(b"c1-post-hash-marker")

        def populate(g: MockGraphBus, with_noise: bool):
            if with_noise:
                g.post_raw("hello world", author="spam", inscribed_slot=1, seq=20)
                g.post_vouch_or_tip({"type": "tip", "amount": 10}, author="spam", inscribed_slot=2)
                g.post_raw(json.dumps({"schema": "qwg/cairn/1", "kind": "claim"}), author="spam", inscribed_slot=3, seq=21)
            g.post_raw(
                canonical_json(c1).decode("utf-8"),
                author="worker",
                inscribed_slot=10,
                seq=0,
            )

        g_noise = MockGraphBus()
        populate(g_noise, True)
        g_clean = MockGraphBus()
        populate(g_clean, False)
        # noise posts are ignored so the single cairn has the identical post_hash
        # (and leaf event) on both graphs
        self.assertEqual(len(g_noise.inscribed_cairns()), 1)
        self.assertEqual(len(g_clean.inscribed_cairns()), 1)
        rec_noise = g_noise.inscribed_cairns()[0]
        rec_clean = g_clean.inscribed_cairns()[0]
        self.assertNotEqual(rec_noise["post_hash"], c1_hash)
        self.assertEqual(rec_noise["post_hash"], rec_clean["post_hash"])
        self.assertEqual(
            merkle_root([leaf_event(rec_noise)]),
            merkle_root([leaf_event(rec_clean)]),
        )

        clock, node, _, _ = new_clock(graph=g_noise)
        tick = clock.tick(149)
        self.assertEqual(len(tick["new_anchors"]), 1)
        anchor = tick["new_anchors"][0]
        self.assertEqual(anchor["cairn_count"], 1)
        self.assertEqual(anchor["merkle_root"], merkle_root([leaf_event(rec_noise)]))

        node.confirm_through(149)
        node.finalize_through(149)
        r = replay_with_node(clock.all_anchors(), g_noise.published_records(), node, 149)
        self.assertEqual(r["covered_cairn_count"], 1)
        self.assertEqual(r["covered_cairns"][0]["cairn"], c1)
        # no non-cairn text ever lands in covered set
        self.assertNotIn("hello world", json.dumps(r["covered_cairns"]))
        self.assertNotIn("vouch", json.dumps(r["covered_cairns"]))

    def test_all_cairn_kinds_are_collected(self):
        g = MockGraphBus()
        cairns = [
            make_claim("k", slot=0),
            make_result("k", slot=1),
            make_verify("k", slot=2),
            make_handoff("k", slot=3),
            make_retract("k", slot=4),
        ]
        for i, c in enumerate(cairns):
            g.post_cairn(c, author=f"key{i}", inscribed_slot=i)
        recs = g.inscribed_cairns()
        self.assertEqual(len(recs), 5)
        self.assertEqual(sorted(r["cairn"]["kind"] for r in recs), ["claim", "handoff", "result", "retract", "verify"])
        clock, node, _, _ = new_clock(graph=g)
        anchor = clock.tick(149)["new_anchors"][0]
        self.assertEqual(anchor["cairn_count"], 5)
        node.confirm_through(149)
        node.finalize_through(149)
        r = replay_with_node(clock.all_anchors(), g.published_records(), node, 149)
        self.assertEqual(r["covered_cairn_count"], 5)


# ---------------------------------------------------------------------------
# 3. merkle root / inclusion proofs / tamper rejection (low level)
# ---------------------------------------------------------------------------
class TestMerkle(unittest.TestCase):
    def setUp(self):
        self.events = [{"i": i, "body": body_hash(str(i))} for i in range(5)]

    def test_root_and_proofs_verify(self):
        root = merkle_root(self.events)
        self.assertTrue(ac.is_hex64(root))
        for i, ev in enumerate(self.events):
            proof = merkle_proof(self.events, i)
            self.assertTrue(verify_merkle_proof(ev, proof, root))
            self.assertGreaterEqual(len(proof), 1)

    def test_empty_and_single_roots(self):
        self.assertEqual(merkle_root([]), EMPTY_MERKLE_ROOT)
        single = merkle_root([self.events[0]])
        self.assertNotEqual(single, EMPTY_MERKLE_ROOT)
        self.assertEqual(merkle_root([self.events[0]]), merkle_leaf(self.events[0]))
        self.assertTrue(verify_merkle_proof(self.events[0], [], single))
        self.assertFalse(verify_merkle_proof(self.events[0], [], EMPTY_MERKLE_ROOT))

    def test_tampered_event_root_proof_rejected(self):
        root = merkle_root(self.events)
        proof = merkle_proof(self.events, 2)
        tampered_ev = dict(self.events[2])
        tampered_ev["body"] = body_hash("tampered")
        self.assertFalse(verify_merkle_proof(tampered_ev, proof, root))
        # tampered root
        bad_root = sha256_hex(b"bad-root")
        self.assertFalse(verify_merkle_proof(self.events[2], proof, bad_root))
        # tampered proof sibling
        bad_proof = copy.deepcopy(proof)
        bad_proof[0]["hash"] = sha256_hex(b"bad-sibling")
        self.assertFalse(verify_merkle_proof(self.events[2], bad_proof, root))
        # flipped side
        bad_side = copy.deepcopy(proof)
        bad_side[0]["side"] = "left" if bad_side[0]["side"] == "right" else "right"
        self.assertFalse(verify_merkle_proof(self.events[2], bad_side, root))
        # malformed proof
        self.assertFalse(verify_merkle_proof(self.events[2], [{"side": "up", "hash": proof[0]["hash"]}], root))
        self.assertFalse(verify_merkle_proof(self.events[2], "nope", root))

    def test_root_order_sensitivity_and_determinism(self):
        # merkle root is computed over canonical sorted post_hash order by the
        # clock; low-level root depends on event order (no ambiguous reorder).
        self.assertEqual(merkle_root(self.events), merkle_root(list(self.events)))
        self.assertNotEqual(merkle_root(self.events), merkle_root(list(reversed(self.events))))

        # graph insertion order must NOT change the anchor root
        cairns = [make_claim(f"ord{i}", slot=i) for i in range(4)]
        g1 = MockGraphBus()
        g2 = MockGraphBus()
        for i, c in enumerate(cairns):
            g1.post_cairn(c, author=f"key{i}", inscribed_slot=i)
        # same posts (same seq needed for same post_hash): rebuild g2 by
        # inserting the identical post envelopes in reverse order
        for p in reversed(g1.posts):
            g2.post_raw(p["text"], author=p["author"], inscribed_slot=p["inscribed_slot"], seq=p["seq"])
        c1, n1, _, _ = new_clock(graph=g1, processed=149)
        c2, n2, _, _ = new_clock(graph=g2, processed=149)
        a1 = c1.tick(149)["new_anchors"][0]
        a2 = c2.tick(149)["new_anchors"][0]
        self.assertEqual(g1.inscribed_cairns()[0]["post_hash"], g2.inscribed_cairns()[-1]["post_hash"])
        self.assertEqual(a1["merkle_root"], a2["merkle_root"])
        self.assertEqual(a1["signature"], a2["signature"])


# ---------------------------------------------------------------------------
# 4. anchor record: memo tx signed by anchor key, fields, finality read
# ---------------------------------------------------------------------------
class TestAnchorRecordAndNode(unittest.TestCase):
    def test_tick_creates_signed_memo_anchor_with_required_fields(self):
        clock, node, graph, key = new_clock(processed=149, confirmed=145, finalized=140)
        c1 = make_claim("a", slot=0)
        c2 = make_result("a", slot=1)
        graph.post_cairn(c1, author="worker", inscribed_slot=10)
        graph.post_cairn(c2, author="worker", inscribed_slot=120)

        tick = clock.tick(149)
        self.assertEqual(tick["now_slot"], 149)
        self.assertEqual(tick["window_of_now"], 0)
        self.assertEqual(tick["finalized_slot"], 140)
        self.assertEqual(tick["processed_slot"], 149)
        self.assertEqual(tick["confirmed_slot"], 145)
        self.assertEqual(node.slot_reads["finalized"] >= 1, True)
        self.assertEqual(tick["recovered_windows"], [])
        self.assertEqual(tick["next_window"], 1)
        self.assertEqual(len(tick["new_anchors"]), 1)
        anchor = tick["new_anchors"][0]

        # required anchor record fields from the task brief
        for field in ("slot", "window_id", "merkle_root", "f_version", "signature"):
            self.assertIn(field, anchor)
        self.assertEqual(anchor["window_id"], 0)
        self.assertEqual(anchor["slot"], 149)
        self.assertEqual(anchor["f_version"], "f1")
        self.assertEqual(anchor["window_slots"], 150)
        self.assertEqual(anchor["window_start_slot"], 0)
        self.assertEqual(anchor["window_end_slot"], 149)
        self.assertEqual(anchor["cairn_count"], 2)
        self.assertEqual(anchor["finalized_slot_at_write"], 140)
        self.assertEqual(anchor["processed_slot_at_write"], 149)
        self.assertEqual(anchor["anchor_pubkey"], key.pubkey)
        self.assertEqual(set(ac.anchor_signing_payload(anchor).keys()), set(ANCHOR_SIGNED_FIELDS))
        expected_root = merkle_root(
            [
                leaf_event(r)
                for r in sorted(graph.inscribed_cairns(), key=lambda r: r["post_hash"])
            ]
        )
        self.assertEqual(anchor["merkle_root"], expected_root)
        self.assertTrue(verify_anchor_record(anchor)["ok"])
        self.assertTrue(verify_anchor_record(anchor, anchor_pubkey=key.pubkey, f_version="f1", window_slots=150)["ok"])
        # signature is over canonical signed payload, verifies under anchor key
        self.assertTrue(
            verify_signature(
                key.pubkey,
                anchor["signature"],
                canonical_json(ac.anchor_signing_payload(anchor)),
            )
        )
        self.assertEqual(anchor["tx_sig"], anchor_tx_sig(ac.anchor_signing_payload(anchor), anchor["signature"]))
        # memo tx in mock node has the same payload + signature
        self.assertEqual(len(node.txs), 1)
        tx = node.txs[anchor["tx_sig"]]
        self.assertEqual(tx["slot"], 149)
        self.assertEqual(tx["window_id"], 0)
        self.assertEqual(tx["signature"], anchor["signature"])
        self.assertEqual(tx["memo"], ac.anchor_signing_payload(anchor))
        self.assertEqual(node.memo_by_window, {0: anchor["tx_sig"]})

    def test_node_reads_processed_vs_finalized_and_anchor_not_finalized(self):
        clock, node, graph, _ = new_clock(processed=149, confirmed=145, finalized=140)
        graph.post_cairn(make_claim("f", slot=0), author="worker", inscribed_slot=10)
        anchor = clock.tick(149)["new_anchors"][0]
        tx_sig = anchor["tx_sig"]
        # node reports processed/confirmed/finalized distinctly
        self.assertEqual(node.get_slot("processed"), 149)
        self.assertEqual(node.get_slot("confirmed"), 145)
        self.assertEqual(node.get_slot("finalized"), 140)
        self.assertEqual(node.commitment_of(145), "confirmed")
        self.assertEqual(node.commitment_of(146), "processed")
        self.assertEqual(node.commitment_of(149), "processed")
        self.assertEqual(node.commitment_of(140), "finalized")
        self.assertEqual(node.get_signature_status(tx_sig, "processed"), "processed")
        self.assertIsNone(node.get_signature_status(tx_sig, "confirmed"))
        self.assertIsNone(node.get_signature_status(tx_sig, "finalized"))
        self.assertFalse(node.is_finalized(tx_sig))
        self.assertEqual(clock.anchor_status(anchor), None)
        self.assertEqual(clock.anchor_status(anchor, "processed"), "processed")
        self.assertEqual(clock.read_finalized_slot(), 140)

        node.advance(processed=150, confirmed=149)
        self.assertEqual(node.get_signature_status(tx_sig, "confirmed"), "confirmed")
        self.assertIsNone(node.get_signature_status(tx_sig, "finalized"))
        node.advance(finalized=148)
        self.assertIsNone(node.get_signature_status(tx_sig, "finalized"))
        node.finalize_through(149)
        self.assertEqual(node.get_signature_status(tx_sig, "finalized"), "finalized")
        self.assertTrue(node.is_finalized(tx_sig))
        self.assertEqual(clock.anchor_status(anchor), "finalized")
        statuses = node.get_signature_statuses([tx_sig, "deadbeef"], "finalized")
        self.assertEqual(statuses[tx_sig]["status"], "finalized")
        self.assertTrue(statuses[tx_sig]["meets_commitment"])
        self.assertIsNone(statuses["deadbeef"])

    def test_node_rejects_bad_memo_and_bad_slot(self):
        clock, node, graph, key = new_clock(processed=149, confirmed=145, finalized=140)
        payload = {
            "schema": SCHEMA_ANCHOR,
            "window_id": 0,
            "window_slots": 150,
            "slot": 149,
            "merkle_root": EMPTY_MERKLE_ROOT,
            "cairn_count": 0,
            "f_version": "f1",
            "anchor_pubkey": key.pubkey,
        }
        sig = key.sign(canonical_json(payload))
        # wrong slot (not current processed head)
        bad_slot = dict(payload, slot=140, window_id=1)
        bad_slot_sig = key.sign(canonical_json(bad_slot))
        with self.assertRaises(ac.SlotError):
            node.submit_memo_tx(bad_slot, bad_slot_sig)
        # bad signature
        with self.assertRaises(ac.SignatureError):
            node.submit_memo_tx(payload, "00" * 64)
        # wrong schema / missing field
        with self.assertRaises(ac.SchemaError):
            node.submit_memo_tx(dict(payload, schema="qwg/anchor/2"), sig)
        partial = dict(payload)
        del partial["f_version"]
        with self.assertRaises(ac.SchemaError):
            node.submit_memo_tx(partial, sig)
        # valid submission works once
        tx = node.submit_memo_tx(payload, sig)
        self.assertEqual(tx["window_id"], 0)
        self.assertEqual(len(node.txs), 1)

    def test_verify_anchor_record_tamper_checks(self):
        key = key_from_seed("verify-seed", "anchor")
        anchor = signed_anchor(key, 0, slot=149, merkle_root=merkle_root([{"a": 1}]))
        self.assertTrue(verify_anchor_record(anchor)["ok"])

        # tampered slot (signature no longer matches)
        bad = copy.deepcopy(anchor)
        bad["slot"] = 150
        self.assertEqual(verify_anchor_record(bad)["reason"], "bad_signature")
        # tampered merkle root
        bad = copy.deepcopy(anchor)
        bad["merkle_root"] = sha256_hex(b"tampered")
        self.assertEqual(verify_anchor_record(bad)["reason"], "bad_signature")
        # tampered signature encoding
        bad = copy.deepcopy(anchor)
        bad["signature"] = "zz" * 64
        self.assertEqual(verify_anchor_record(bad)["reason"], "bad_signature_encoding")
        # tampered tx_sig (binding)
        bad = copy.deepcopy(anchor)
        bad["tx_sig"] = sha256_hex(b"other-tx")
        self.assertEqual(verify_anchor_record(bad)["reason"], "tx_sig_mismatch")
        # tampered window bounds
        bad = copy.deepcopy(anchor)
        bad["window_end_slot"] = 148
        self.assertEqual(verify_anchor_record(bad)["reason"], "window_end_mismatch")
        # empty root policy consistency
        bad = signed_anchor(key, 0, slot=149, merkle_root=EMPTY_MERKLE_ROOT, cairn_count=1)
        self.assertEqual(verify_anchor_record(bad)["reason"], "nonempty_root_is_empty")
        bad = signed_anchor(key, 0, slot=149, merkle_root=merkle_root([{"a": 1}]), cairn_count=0)
        self.assertEqual(verify_anchor_record(bad)["reason"], "empty_root_mismatch")
        # policy filters
        self.assertEqual(verify_anchor_record(anchor, f_version="f0")["reason"], "f_version_mismatch")
        self.assertEqual(verify_anchor_record(anchor, window_slots=149)["reason"], "window_slots_mismatch")
        other = key_from_seed("other-seed", "other")
        self.assertEqual(
            verify_anchor_record(anchor, trusted_pubkeys={other.pubkey})["reason"],
            "anchor_pubkey_untrusted",
        )
        self.assertEqual(
            verify_anchor_record(anchor, anchor_pubkey=other.pubkey)["reason"],
            "anchor_pubkey_mismatch",
        )
        self.assertTrue(verify_anchor_record(anchor, trusted_pubkeys=[key.pubkey])["ok"])
        self.assertTrue(verify_anchor_record(anchor, trusted_pubkeys=key.pubkey)["ok"])


# ---------------------------------------------------------------------------
# 5. cutoff semantics: finalized anchor at or before S only
# ---------------------------------------------------------------------------
class TestCutoffSemantics(unittest.TestCase):
    def _clock_with_two_windows(self):
        clock, node, graph, key = new_clock(processed=149, confirmed=145, finalized=140)
        c0 = make_claim("s", slot=0)
        graph.post_cairn(c0, author="worker", inscribed_slot=10)
        a0 = clock.tick(149)["new_anchors"][0]
        node.confirm_through(149)
        node.finalize_through(149)
        c1 = make_result("s", slot=1)
        graph.post_cairn(c1, author="worker", inscribed_slot=200)
        node.advance(processed=299, confirmed=299, finalized=299)
        tick1 = clock.tick(299)
        a1 = tick1["new_anchors"][0]
        return clock, node, graph, key, (a0, a1), (c0, c1)

    def test_unfinalized_anchor_not_usable_until_finalized(self):
        clock, node, graph, key = new_clock(processed=149, confirmed=145, finalized=140)
        graph.post_cairn(make_claim("u", slot=0), author="worker", inscribed_slot=10)
        anchor = clock.tick(149)["new_anchors"][0]
        anchors = clock.all_anchors()
        records = graph.published_records()
        self.assertEqual(len(records), 1)

        # not finalized at S=149
        r_before = replay(anchors, records, 149, finalized_slot=node.get_slot("finalized"))
        self.assertEqual(r_before["covered_cairn_count"], 0)
        self.assertEqual(len(r_before["unfinalized_anchors"]), 1)
        self.assertEqual(r_before["unfinalized_anchors"][0]["tx_sig"], anchor["tx_sig"])
        self.assertEqual(r_before["anchors_usable"], [])
        self.assertEqual(r_before["manifest_input"]["cairns"], [])

        # processed -> confirmed -> finalized ladder
        node.confirm_through(149)
        r_conf = replay(anchors, records, 149, finalized_slot=node.get_slot("finalized"))
        self.assertEqual(r_conf["covered_cairn_count"], 0)
        self.assertEqual(len(r_conf["unfinalized_anchors"]), 1)
        node.finalize_through(149)
        r_after = replay_with_node(anchors, records, node, 149)
        self.assertEqual(r_after["covered_cairn_count"], 1)
        self.assertEqual(r_after["unfinalized_anchors"], [])
        self.assertEqual(len(r_after["anchors_usable"]), 1)
        self.assertNotEqual(r_before["manifest_input_hash"], r_after["manifest_input_hash"])

    def test_cutoff_at_slot_S(self):
        clock, node, graph, key, (a0, a1), (c0, c1) = self._clock_with_two_windows()
        anchors = clock.all_anchors()
        records = graph.published_records()
        self.assertEqual((a0["slot"], a1["slot"]), (149, 299))

        # S before window-0 anchor slot: neither anchor at/before S
        r = replay(anchors, records, 148, finalized_slot=148)
        self.assertEqual(r["covered_cairn_count"], 0)
        self.assertEqual(len(r["after_slot_anchors"]), 2)
        self.assertEqual(r["unfinalized_anchors"], [])

        # S == a0.slot: only window 0 covered
        r = replay(anchors, records, 149, finalized_slot=149)
        self.assertEqual(r["covered_post_hashes"], [records[0]["post_hash"]])
        self.assertEqual([a["window_id"] for a in r["anchors_usable"]], [0])
        self.assertEqual(len(r["after_slot_anchors"]), 1)
        self.assertEqual(r["covered_cairns"][0]["cairn"], c0)

        # S between anchors: still only window 0
        r = replay(anchors, records, 250, finalized_slot=250)
        self.assertEqual(r["covered_cairn_count"], 1)

        # S == a1.slot: both windows covered (ordered by anchor slot)
        r = replay(anchors, records, 299, finalized_slot=299)
        self.assertEqual(r["covered_cairn_count"], 2)
        self.assertEqual([a["window_id"] for a in r["anchors_usable"]], [0, 1])
        self.assertEqual(
            {json.dumps(x["cairn"], sort_keys=True) for x in r["covered_cairns"]},
            {json.dumps(c0, sort_keys=True), json.dumps(c1, sort_keys=True)},
        )
        win_by_post = {x["post_hash"]: x["anchor_window_id"] for x in r["covered_cairns"]}
        rec_by_cairn = {json.dumps(r0["cairn"], sort_keys=True): r0["post_hash"] for r0 in records}
        self.assertEqual(win_by_post[rec_by_cairn[json.dumps(c0, sort_keys=True)]], 0)
        self.assertEqual(win_by_post[rec_by_cairn[json.dumps(c1, sort_keys=True)]], 1)

        # finalized_slot beyond S is capped at S: anchor at slot 299 not
        # usable at S=200 even if caller passes finalized_slot=999
        r = replay(anchors, records, 200, finalized_slot=999)
        self.assertEqual(r["finalized_slot"], 200)
        self.assertEqual(r["covered_cairn_count"], 1)
        self.assertEqual([a["window_id"] for a in r["anchors_usable"]], [0])

        # unfinalized at S=299: only window 0 (finalized at 149)
        r = replay(anchors, records, 299, finalized_slot=200)
        self.assertEqual(r["covered_cairn_count"], 1)
        self.assertEqual(len(r["unfinalized_anchors"]), 1)
        self.assertEqual(r["unfinalized_anchors"][0]["window_id"], 1)

    def test_cairn_under_unfinalized_anchor_reports_reason(self):
        clock, node, graph, _ = new_clock(processed=149, confirmed=145, finalized=140)
        graph.post_cairn(make_claim("r", slot=0), author="worker", inscribed_slot=10)
        anchor = clock.tick(149)["new_anchors"][0]
        records = graph.published_records()
        r = replay([anchor], records, 149, finalized_slot=140)
        self.assertEqual(r["covered_cairn_count"], 0)
        self.assertEqual(len(r["unsupported_records"]), 1)
        self.assertEqual(r["unsupported_records"][0]["reason"], "window_anchor_unfinalized")


# ---------------------------------------------------------------------------
# 6. late cairn rollover, missed tick recovery, idempotency
# ---------------------------------------------------------------------------
class TestWindowRolloverAndRecovery(unittest.TestCase):
    def test_late_cairn_rolls_to_next_window(self):
        clock, node, graph, _ = new_clock(processed=149, confirmed=149, finalized=149)
        c0 = make_claim("late", slot=0)
        graph.post_cairn(c0, author="worker", inscribed_slot=10)
        a0 = clock.tick(149)["new_anchors"][0]
        self.assertEqual(a0["window_id"], 0)
        self.assertEqual(a0["cairn_count"], 1)

        # c_late is inscribed at slot 120 (inside window 0) but shows up after
        # the window-0 anchor was written -> must roll to window 1, not mutate w0.
        c_late = make_result("late", slot=120)
        graph.post_cairn(c_late, author="worker", inscribed_slot=120)
        # c_next inscribed inside window 1
        c_next = make_verify("late", slot=200)
        graph.post_cairn(c_next, author="verifier", inscribed_slot=200)
        # c_future inscribed at slot 300 (window 2) -> not eligible for window 1
        c_future = make_handoff("late", slot=300)
        graph.post_cairn(c_future, author="worker", inscribed_slot=300)

        node.advance(processed=299, confirmed=299, finalized=299)
        tick1 = clock.tick(299)
        a1 = tick1["new_anchors"][0]
        self.assertEqual(a1["window_id"], 1)
        self.assertEqual(a1["cairn_count"], 2)
        late_hashes = [r["post_hash"] for r in graph.inscribed_cairns() if r["cairn"] in (c_late, c_next)]
        recs = {r["post_hash"]: r for r in graph.inscribed_cairns()}
        for ph in late_hashes:
            self.assertEqual(recs[ph]["anchor_window_id"], 1)
        # w0 root/proof unchanged, c_late is not covered at S=149
        self.assertEqual(a0["cairn_count"], 1)
        r149 = replay_with_node(clock.all_anchors(), graph.published_records(), node, 149)
        self.assertEqual([x["cairn"] for x in r149["covered_cairns"]], [c0])
        # at S=299, late + next are covered, future is not yet
        r299 = replay_with_node(clock.all_anchors(), graph.published_records(), node, 299)
        covered = [x["cairn"] for x in r299["covered_cairns"]]
        self.assertIn(c_late, covered)
        self.assertIn(c_next, covered)
        self.assertNotIn(c_future, covered)
        self.assertEqual(r299["covered_cairn_count"], 3)

        # window 2 anchor picks up c_future
        node.advance(processed=449, confirmed=449, finalized=449)
        a2 = clock.tick(449)["new_anchors"][0]
        self.assertEqual(a2["window_id"], 2)
        self.assertEqual(a2["cairn_count"], 1)
        recs = {r["post_hash"]: r for r in graph.inscribed_cairns()}
        future_hash = [r["post_hash"] for r in graph.inscribed_cairns() if r["cairn"] == c_future][0]
        self.assertEqual(recs[future_hash]["anchor_window_id"], 2)
        r449 = replay_with_node(clock.all_anchors(), graph.published_records(), node, 449)
        self.assertEqual(r449["covered_cairn_count"], 4)

    def test_missed_tick_recovery(self):
        clock, node, graph, _ = new_clock(processed=149, confirmed=149, finalized=149)
        c0 = make_claim("rec", slot=0)
        graph.post_cairn(c0, author="worker", inscribed_slot=10)
        clock.tick(149)  # window 0

        # timer misses windows 1 and 2; cairns arrive in both
        c1 = make_result("rec", slot=160)
        c2 = make_verify("rec", slot=310)
        graph.post_cairn(c1, author="worker", inscribed_slot=160)  # window 1
        graph.post_cairn(c2, author="verifier", inscribed_slot=310)  # window 2

        node.advance(processed=599, confirmed=599, finalized=599)
        tick3 = clock.tick(599)  # jumps to window 3
        self.assertEqual(tick3["recovered_windows"], [1, 2])
        self.assertEqual(tick3["next_window"], 4)
        self.assertEqual(len(tick3["new_anchors"]), 3)
        by_w = {a["window_id"]: a for a in clock.all_anchors()}
        self.assertEqual(sorted(by_w), [0, 1, 2, 3])
        self.assertEqual(by_w[0]["cairn_count"], 1)
        self.assertEqual(by_w[1]["cairn_count"], 1)
        self.assertEqual(by_w[2]["cairn_count"], 1)
        self.assertEqual(by_w[3]["cairn_count"], 0)
        self.assertEqual(by_w[3]["merkle_root"], EMPTY_MERKLE_ROOT)
        # recovered anchors have their own roots and proofs
        for r in graph.inscribed_cairns():
            if r["cairn"] == c1:
                self.assertEqual(r["anchor_window_id"], 1)
                self.assertTrue(verify_merkle_proof(leaf_event(r), r["proof"], by_w[1]["merkle_root"]))
            if r["cairn"] == c2:
                self.assertEqual(r["anchor_window_id"], 2)
                self.assertTrue(verify_merkle_proof(leaf_event(r), r["proof"], by_w[2]["merkle_root"]))
        # one memo tx per window, all in node
        self.assertEqual(node.snapshot()["tx_count"], 4)
        self.assertEqual(sorted(node.memo_by_window), [0, 1, 2, 3])
        self.assertEqual(clock.recovered_windows, [1, 2])
        r = replay_with_node(clock.all_anchors(), graph.published_records(), node, 599)
        self.assertEqual(r["covered_cairn_count"], 3)
        self.assertEqual([a["window_id"] for a in r["anchors_usable"]], [0, 1, 2, 3])

    def test_missed_tick_recovery_capped_with_rollforward(self):
        params = AnchorParams(window_slots=150, window_seconds=60.0, max_recovery_windows=2)
        clock, node, graph, _ = new_clock(processed=149, confirmed=149, finalized=149, params=params)
        clock.tick(149)  # window 0, empty
        c_old = make_claim("cap", slot=200)
        graph.post_cairn(c_old, author="worker", inscribed_slot=200)  # window 1
        # jump far ahead: window 33 (slot 5000); only last 2 windows recovered
        node.advance(processed=5000, confirmed=5000, finalized=5000)
        tick = clock.tick(5000)
        self.assertEqual(tick["window_of_now"], 33)
        self.assertEqual([a["window_id"] for a in tick["new_anchors"]], [32, 33])
        self.assertEqual(tick["skipped_windows"], list(range(1, 32)))
        self.assertEqual(tick["recovered_windows"], [32])
        self.assertEqual(sorted(clock.anchors), [0, 32, 33])
        # cairn from skipped window 1 rolls forward into the earliest recovered anchor
        rec = [r for r in graph.inscribed_cairns() if r["cairn"] == c_old][0]
        self.assertEqual(rec["anchor_window_id"], 32)
        self.assertTrue(verify_merkle_proof(leaf_event(rec), rec["proof"], clock.anchors[32]["merkle_root"]))
        r = replay_with_node(clock.all_anchors(), graph.published_records(), node, 5000)
        self.assertEqual([x["cairn"] for x in r["covered_cairns"]], [c_old])
        self.assertEqual(r["covered_cairns"][0]["anchor_window_id"], 32)

    def test_one_anchor_per_window_idempotent_no_double_anchor(self):
        clock, node, graph, key = new_clock(processed=149, confirmed=149, finalized=149)
        c0 = make_claim("idem", slot=0)
        graph.post_cairn(c0, author="worker", inscribed_slot=10)
        tick = clock.tick(149)
        a0 = tick["new_anchors"][0]
        self.assertEqual(clock.memo_submissions, 1)
        self.assertEqual(node.snapshot()["tx_count"], 1)

        # re-anchoring the same window returns the exact same anchor, no new memo
        a0_again = clock.anchor_window(0)
        self.assertEqual(a0_again, a0)
        self.assertEqual(clock.idempotent_replays, 1)
        self.assertEqual(clock.memo_submissions, 1)
        self.assertEqual(node.snapshot()["tx_count"], 1)
        self.assertEqual(len(clock.all_anchors()), 1)

        # ticking again at the same slot does nothing
        tick2 = clock.tick(149)
        self.assertEqual(tick2["new_anchors"], [])
        self.assertEqual(tick2["reused_anchors"], [])
        self.assertEqual(node.snapshot()["tx_count"], 1)
        self.assertEqual(clock.memo_submissions, 1)

        # a late cairn arriving before a retry still cannot alter window 0
        c_late = make_result("idem", slot=120)
        graph.post_cairn(c_late, author="worker", inscribed_slot=120)
        self.assertEqual(clock.anchor_window(0), a0)
        self.assertEqual(a0["cairn_count"], 1)
        self.assertEqual(node.snapshot()["tx_count"], 1)
        # late cairn is still unanchored, rolls to window 1
        late = [r for r in graph.inscribed_cairns() if r["cairn"] == c_late][0]
        self.assertNotIn("anchor_window_id", late)

        # node itself refuses a double anchor for the same window
        c_alt = make_handoff("alt", slot=120)
        alt_root = merkle_root([{"alt": True}])
        bad_payload = {
            "schema": SCHEMA_ANCHOR,
            "window_id": 0,
            "window_slots": 150,
            "slot": 149,
            "merkle_root": alt_root,
            "cairn_count": 1,
            "f_version": "f1",
            "anchor_pubkey": key.pubkey,
        }
        bad_sig = key.sign(canonical_json(bad_payload))
        with self.assertRaises(DuplicateAnchorError):
            node.submit_memo_tx(bad_payload, bad_sig)
        self.assertEqual(node.snapshot()["tx_count"], 1)
        self.assertEqual(len(node.rejected_double_anchors), 1)
        self.assertEqual(node.rejected_double_anchors[0]["window_id"], 0)

        # next window anchors the late cairn
        node.advance(processed=299, confirmed=299, finalized=299)
        a1 = clock.tick(299)["new_anchors"][0]
        self.assertEqual(a1["window_id"], 1)
        self.assertEqual(a1["cairn_count"], 1)
        self.assertEqual(node.snapshot()["tx_count"], 2)
        late = [r for r in graph.inscribed_cairns() if r["cairn"] == c_late][0]
        self.assertEqual(late["anchor_window_id"], 1)

    def test_empty_window_anchor(self):
        clock, node, graph, _ = new_clock(processed=149, confirmed=149, finalized=149)
        a0 = clock.tick(149)["new_anchors"][0]
        self.assertEqual(a0["cairn_count"], 0)
        self.assertEqual(a0["merkle_root"], EMPTY_MERKLE_ROOT)
        self.assertTrue(verify_anchor_record(a0)["ok"])
        self.assertEqual(node.snapshot()["tx_count"], 1)
        r = replay_with_node(clock.all_anchors(), graph.published_records(), node, 149)
        self.assertEqual(r["covered_cairn_count"], 0)
        self.assertEqual(r["covered_cairns"], [])
        # empty manifest input hash is deterministic
        r2 = replay_with_node(clock.all_anchors(), graph.published_records(), node, 149)
        self.assertEqual(r["manifest_input_hash"], r2["manifest_input_hash"])
        # distinct from a non-empty window root
        self.assertNotEqual(EMPTY_MERKLE_ROOT, merkle_root([{"a": 1}]))


# ---------------------------------------------------------------------------
# 7. merkle inclusion proof verification + tampered root/cairn rejection
# ---------------------------------------------------------------------------
class TestProofsAndTamperRejection(unittest.TestCase):
    def _anchored(self, n=4):
        clock, node, graph, key = new_clock(processed=149, confirmed=149, finalized=149)
        cairns = []
        for i in range(n):
            c = make_claim(f"m{i}", slot=i)
            cairns.append(c)
            graph.post_cairn(c, author=f"key{i}", inscribed_slot=10 + i)
        anchor = clock.tick(149)["new_anchors"][0]
        node.confirm_through(149)
        node.finalize_through(149)
        return clock, node, graph, key, anchor, cairns

    def test_inclusion_proofs_verify_for_every_covered_cairn(self):
        clock, node, graph, key, anchor, cairns = self._anchored(5)
        records = graph.published_records()
        self.assertEqual(len(records), 5)
        self.assertEqual(
            anchor["merkle_root"],
            merkle_root([leaf_event(r) for r in sorted(records, key=lambda r: r["post_hash"])]),
        )
        for rec in records:
            self.assertEqual(rec["anchor_window_id"], 0)
            self.assertTrue(verify_merkle_proof(leaf_event(rec), rec["proof"], anchor["merkle_root"]))
            # wrong root
            self.assertFalse(verify_merkle_proof(leaf_event(rec), rec["proof"], sha256_hex(b"wrong")))
        r = replay_with_node(clock.all_anchors(), records, node, 149)
        self.assertEqual(r["covered_cairn_count"], 5)
        self.assertEqual(r["invalid_proofs"], [])
        self.assertEqual(len(r["covered_post_hashes"]), 5)
        self.assertEqual(
            {json.dumps(x["cairn"], sort_keys=True) for x in r["covered_cairns"]},
            {json.dumps(c, sort_keys=True) for c in cairns},
        )

    def test_tampered_root_rejected(self):
        clock, node, graph, key, anchor, cairns = self._anchored(3)
        records = graph.published_records()
        # 1) tampered root without re-signing -> invalid anchor
        bad = copy.deepcopy(anchor)
        bad["merkle_root"] = sha256_hex(b"tampered-root")
        r = replay([bad], records, 149, finalized_slot=149)
        self.assertEqual(r["covered_cairn_count"], 0)
        self.assertEqual(len(r["invalid_anchors"]), 1)
        self.assertEqual(r["invalid_anchors"][0]["reason"], "bad_signature")
        self.assertEqual(r["anchors_usable"], [])
        # 2) tampered root re-signed by the anchor key -> usable anchor, but
        #    every inclusion proof fails against the forged root
        forged = signed_anchor(
            key, 0, slot=anchor["slot"], merkle_root=sha256_hex(b"forged-root"), cairn_count=3
        )
        r2 = replay([forged], records, 149, finalized_slot=149)
        self.assertEqual(r2["covered_cairn_count"], 0)
        self.assertEqual(len(r2["invalid_proofs"]), 3)
        self.assertEqual(len(r2["anchors_usable"]), 1)
        self.assertEqual(r2["invalid_anchors"], [])
        # 3) attacker key re-signing the original root: rejected when anchor
        #    key is trusted, proving pubkey trust matters too
        attacker = key_from_seed("attacker-seed", "attacker")
        forged_key = signed_anchor(
            attacker, 0, slot=anchor["slot"], merkle_root=anchor["merkle_root"], cairn_count=3
        )
        r3 = replay([forged_key], records, 149, finalized_slot=149, trusted_pubkeys={key.pubkey})
        self.assertEqual(r3["covered_cairn_count"], 0)
        self.assertEqual(r3["invalid_anchors"][0]["reason"], "anchor_pubkey_untrusted")
        r4 = replay([forged_key], records, 149, finalized_slot=149, anchor_pubkey=key.pubkey)
        self.assertEqual(r4["covered_cairn_count"], 0)
        self.assertEqual(r4["invalid_anchors"][0]["reason"], "anchor_pubkey_mismatch")

    def test_tampered_cairn_rejected(self):
        clock, node, graph, key, anchor, cairns = self._anchored(3)
        records = graph.published_records()
        good = replay_with_node(clock.all_anchors(), records, node, 149)
        self.assertEqual(good["covered_cairn_count"], 3)

        # tamper cairn body on a copy -> proof fails, rejected, others stay
        tampered = copy.deepcopy(records)
        tampered[1]["cairn"]["body"] = sha256_hex(b"tampered body")
        validate_cairn_schema(tampered[1]["cairn"])  # still schema-valid, wrong content
        r = replay_with_node(clock.all_anchors(), tampered, node, 149)
        self.assertEqual(r["covered_cairn_count"], 2)
        self.assertEqual(len(r["invalid_proofs"]), 1)
        self.assertEqual(r["invalid_proofs"][0]["post_hash"], records[1]["post_hash"])
        self.assertNotIn(records[1]["post_hash"], r["covered_post_hashes"])
        self.assertNotEqual(r["manifest_input_hash"], good["manifest_input_hash"])

        # tamper post_hash -> leaf changes -> proof fails
        tampered2 = copy.deepcopy(records)
        tampered2[0]["post_hash"] = sha256_hex(b"swapped-post-hash")
        r2 = replay_with_node(clock.all_anchors(), tampered2, node, 149)
        self.assertEqual(r2["covered_cairn_count"], 2)
        self.assertEqual(len(r2["invalid_proofs"]), 1)

        # tamper proof sibling -> rejected
        tampered3 = copy.deepcopy(records)
        tampered3[2]["proof"][0]["hash"] = sha256_hex(b"bad-sibling")
        r3 = replay_with_node(clock.all_anchors(), tampered3, node, 149)
        self.assertEqual(r3["covered_cairn_count"], 2)
        self.assertEqual(len(r3["invalid_proofs"]), 1)
        self.assertEqual(r3["invalid_proofs"][0]["post_hash"], records[2]["post_hash"])

        # tamper author -> leaf changes -> proof fails
        tampered4 = copy.deepcopy(records)
        tampered4[0]["author"] = "mallory"
        r4 = replay_with_node(clock.all_anchors(), tampered4, node, 149)
        self.assertEqual(r4["covered_cairn_count"], 2)
        self.assertEqual(r4["invalid_proofs"][0]["post_hash"], records[0]["post_hash"])

    def test_proof_from_wrong_window_or_anchor_rejected(self):
        clock, node, graph, key = new_clock(processed=149, confirmed=149, finalized=149)
        graph.post_cairn(make_claim("w", slot=0), author="worker", inscribed_slot=10)
        a0 = clock.tick(149)["new_anchors"][0]
        node.confirm_through(149)
        node.finalize_through(149)
        graph.post_cairn(make_result("w", slot=1), author="worker", inscribed_slot=160)
        node.advance(processed=299, confirmed=299, finalized=299)
        a1 = clock.tick(299)["new_anchors"][0]
        records = graph.published_records()
        r = replay_with_node(clock.all_anchors(), records, node, 299)
        self.assertEqual(r["covered_cairn_count"], 2)
        # move the window-0 record under window 1 -> proof does not verify
        moved = copy.deepcopy(records)
        moved[0]["anchor_window_id"] = 1
        rm = replay_with_node(clock.all_anchors(), moved, node, 299)
        self.assertEqual(rm["covered_cairn_count"], 1)
        self.assertEqual(len(rm["invalid_proofs"]), 1)
        self.assertEqual(rm["invalid_proofs"][0]["post_hash"], records[0]["post_hash"])
        # anchor missing from replay input -> record unsupported, not covered
        ra = replay([a1], records, 299, finalized_slot=299)
        self.assertEqual(ra["covered_cairn_count"], 1)
        self.assertEqual(
            ra["unsupported_records"][0]["reason"], "window_anchor_not_usable"
        )

    def test_conflicting_double_anchor_for_window_rejected(self):
        clock, node, graph, key, anchor, cairns = self._anchored(2)
        records = graph.published_records()
        # second valid signed anchor for window 0 with a different root
        rival = signed_anchor(
            key, 0, slot=anchor["slot"], merkle_root=merkle_root([{"rival": 1}]), cairn_count=1
        )
        self.assertTrue(verify_anchor_record(rival)["ok"])
        self.assertNotEqual(rival["tx_sig"], anchor["tx_sig"])
        r = replay_with_node([anchor, rival], records, node, 149)
        self.assertEqual(r["covered_cairn_count"], 0)
        self.assertEqual(len(r["conflicts"]), 1)
        self.assertEqual(r["conflicts"][0]["window_id"], 0)
        self.assertEqual(len(r["conflicts"][0]["merkle_roots"]), 2)
        self.assertEqual(r["anchors_usable"], [])
        # same conflict result in either input order and with duplicates
        r_rev = replay_with_node([rival, anchor, rival], records, node, 149)
        self.assertEqual(r["conflicts"], r_rev["conflicts"])
        self.assertEqual(r["covered_post_hashes"], r_rev["covered_post_hashes"])
        self.assertEqual(r["manifest_input_hash"], r_rev["manifest_input_hash"])

    def test_duplicate_identical_anchor_input_deduped(self):
        clock, node, graph, key, anchor, cairns = self._anchored(2)
        records = graph.published_records()
        r = replay_with_node([anchor, copy.deepcopy(anchor)], records, node, 149)
        self.assertEqual(r["covered_cairn_count"], 2)
        self.assertEqual(r["conflicts"], [])
        self.assertEqual(len(r["duplicate_window_anchors"]), 1)
        self.assertEqual(r["duplicate_window_anchors"][0]["kept_tx_sig"], anchor["tx_sig"])


# ---------------------------------------------------------------------------
# 8. f_version filter + rule-version anchors
# ---------------------------------------------------------------------------
class TestFVersion(unittest.TestCase):
    def test_f_version_filtering(self):
        clock, node, graph, key = new_clock(processed=149, confirmed=149, finalized=149)
        c0 = make_claim("fv", slot=0)
        graph.post_cairn(c0, author="worker", inscribed_slot=10)
        anchor = clock.tick(149)["new_anchors"][0]
        node.confirm_through(149)
        node.finalize_through(149)
        records = graph.published_records()
        self.assertEqual(anchor["f_version"], "f1")

        r1 = replay_with_node(clock.all_anchors(), records, node, 149, f_version="f1")
        self.assertEqual(r1["covered_cairn_count"], 1)
        r_other = replay_with_node(clock.all_anchors(), records, node, 149, f_version="f0")
        self.assertEqual(r_other["covered_cairn_count"], 0)
        self.assertEqual(r_other["invalid_anchors"][0]["reason"], "f_version_mismatch")
        self.assertNotEqual(r1["manifest_input_hash"], r_other["manifest_input_hash"])
        # default replay f_version is f1
        self.assertEqual(replay_with_node(clock.all_anchors(), records, node, 149)["f_version"], "f1")

    def test_anchor_produced_under_other_f_version(self):
        params = AnchorParams(f_version="f2")
        clock, node, graph, _ = new_clock(processed=149, confirmed=149, finalized=149, params=params)
        graph.post_cairn(make_claim("f2", slot=0), author="worker", inscribed_slot=10)
        anchor = clock.tick(149)["new_anchors"][0]
        self.assertEqual(anchor["f_version"], "f2")
        node.confirm_through(149)
        node.finalize_through(149)
        records = graph.published_records()
        rf1 = replay_with_node(clock.all_anchors(), records, node, 149, f_version="f1")
        self.assertEqual(rf1["covered_cairn_count"], 0)
        self.assertEqual(rf1["invalid_anchors"][0]["reason"], "f_version_mismatch")
        rf2 = replay_with_node(clock.all_anchors(), records, node, 149, f_version="f2")
        self.assertEqual(rf2["covered_cairn_count"], 1)


# ---------------------------------------------------------------------------
# 9. non-cairn never covered + pure deterministic replay / two nodes
# ---------------------------------------------------------------------------
class TestReplayDeterminismAndNonCairn(unittest.TestCase):
    def test_non_cairn_records_never_enter_manifest_input(self):
        clock, node, graph, _ = new_clock(processed=149, confirmed=149, finalized=149)
        c0 = make_claim("nc", slot=0)
        graph.post_cairn(c0, author="worker", inscribed_slot=10)
        vouch = graph.post_vouch_or_tip(
            {"type": "vouch", "target": "abc", "score": 0.99}, author="v", inscribed_slot=11
        )
        tip = graph.post_vouch_or_tip({"type": "tip", "amount": 7}, author="t", inscribed_slot=12)
        social = graph.post_raw("vouch @worker score 1.0", author="s", inscribed_slot=13)
        anchor = clock.tick(149)["new_anchors"][0]
        self.assertEqual(anchor["cairn_count"], 1)
        node.confirm_through(149)
        node.finalize_through(149)
        records = graph.published_records()
        # old vouch / tip / social were never collected -> not even provable
        self.assertEqual(len(records), 1)
        # even if a peer feeds us a fake record for an old vouch, replay
        # rejects it as non-cairn and it never enters the manifest input
        fake = {
            "post_hash": vouch["post_hash"],
            "author": "v",
            "cairn": {"type": "vouch", "target": "abc", "score": 0.99},
            "anchor_window_id": 0,
            "proof": [],
            "inscribed_slot": 11,
        }
        fake2 = {
            "post_hash": tip["post_hash"],
            "author": "t",
            "cairn": {"schema": "qwg/cairn/2", "kind": "verify"},
            "anchor_window_id": 0,
            "proof": [],
            "inscribed_slot": 12,
        }
        r = replay_with_node(clock.all_anchors(), records + [fake, fake2], node, 149)
        self.assertEqual(r["covered_cairn_count"], 1)
        self.assertEqual(r["covered_post_hashes"], [records[0]["post_hash"]])
        self.assertEqual(len(r["ignored_non_cairn"]), 2)
        blob = json.dumps(r["manifest_input"])
        self.assertNotIn("vouch", blob)
        self.assertNotIn("tip", blob)
        self.assertNotIn(social["post_hash"], blob)
        self.assertNotIn(vouch["post_hash"], blob)
        self.assertNotIn(tip["post_hash"], blob)

    def _build_node(self, seed: str, reverse: bool = False, noise_order: bool = False):
        key = key_from_seed("shared-anchor-seed", "anchor")
        node = MockSolanaNode(149, 145, 140)
        graph = MockGraphBus()
        specs = [
            ("a0", "claim", 10),
            ("a0", "result", 40),
            ("a1", "verify", 165),
            ("a2", "claim", 190),
            ("a2", "result", 310),
            ("a2", "verify", 330),
        ]
        cairns = []
        for i, (tag, kind, slot) in enumerate(specs):
            if kind == "claim":
                c = make_claim(tag, slot=slot)
            elif kind == "result":
                c = make_result(tag, slot=slot)
            else:
                c = make_verify(tag, slot=slot)
            cairns.append((i, c, f"author{i}", slot))
        noise = [
            ("gm from node", "social", 5),
            (json.dumps({"type": "vouch", "score": 1.0}), "vouch", 6),
            (json.dumps({"type": "tip", "amount": 3}), "tip", 7),
        ]
        if noise_order:
            noise = list(reversed(noise))
        # insert noise first (or interleaved), deterministic seq for posts
        for text, kind, slot in noise:
            graph.post_raw(text, author=f"{seed}-{kind}", inscribed_slot=slot, seq=100 + slot)
        seq_iter = list(cairns)
        if reverse:
            seq_iter = list(reversed(seq_iter))
        for i, c, author, slot in seq_iter:
            # fixed seq so post_hash is identical across node insertion orders
            graph.post_raw(
                canonical_json(c).decode("utf-8"),
                author=author,
                inscribed_slot=slot,
                seq=i,
            )
        clock = AnchorClock(key, node, graph)
        clock.tick(149)
        node.confirm_through(149)
        node.finalize_through(149)
        # late cairn arrives after window-0 anchor -> rolls to window 1
        late = make_result("late", slot=120)
        graph.post_raw(
            canonical_json(late).decode("utf-8"),
            author="late-author",
            inscribed_slot=120,
            seq=50,
        )
        node.advance(processed=299, confirmed=299, finalized=299)
        clock.tick(299)
        node.finalize_through(299)
        node.advance(processed=449, confirmed=449, finalized=449)
        clock.tick(449)
        node.finalize_through(449)
        return clock, node, graph, late, cairns

    def test_two_nodes_recompute_identical_covered_set_and_manifest_input(self):
        clock_a, node_a, graph_a, late_a, _ = self._build_node("nodeA", reverse=False, noise_order=False)
        clock_b, node_b, graph_b, late_b, _ = self._build_node("nodeB", reverse=True, noise_order=True)
        records_a = graph_a.published_records()
        records_b = graph_b.published_records()
        # different insertion order on the two nodes, same inscribed post set
        self.assertNotEqual(
            [r["post_hash"] for r in records_a], [r["post_hash"] for r in records_b]
        )
        self.assertEqual(
            sorted(r["post_hash"] for r in records_a),
            sorted(r["post_hash"] for r in records_b),
        )
        ra = replay_with_node(clock_a.all_anchors(), records_a, node_a, 449)
        rb = replay_with_node(clock_b.all_anchors(), records_b, node_b, 449)
        self.assertEqual(ra["covered_post_hashes"], rb["covered_post_hashes"])
        self.assertEqual(ra["covered_cairns"], rb["covered_cairns"])
        self.assertEqual(ra["covered_cairn_count"], 7)
        self.assertEqual(ra["manifest_input"], rb["manifest_input"])
        self.assertEqual(ra["manifest_input_hash"], rb["manifest_input_hash"])
        self.assertEqual(ra["anchor_roots"], rb["anchor_roots"])
        self.assertEqual(ra["anchors_usable"], rb["anchors_usable"])
        self.assertEqual(ra, rb)
        # late cairn rolled to window 1 on both nodes, not in window 0
        for recs in (records_a, records_b):
            late_rec = [r for r in recs if r["cairn"] == late_a][0]
            self.assertEqual(late_rec["anchor_window_id"], 1)
        # anchors themselves are byte-identical across the two independent nodes
        self.assertEqual(clock_a.all_anchors(), clock_b.all_anchors())

    def test_replay_identical_under_input_shuffle_and_no_mutation(self):
        clock, node, graph, late, _ = self._build_node("shuffle")
        anchors = clock.all_anchors()
        records = graph.published_records()
        baseline = replay_with_node(anchors, records, node, 449)
        anchors_snapshot = copy.deepcopy(anchors)
        records_snapshot = copy.deepcopy(records)

        self.assertEqual(anchors, anchors_snapshot)
        self.assertEqual(records, records_snapshot)
        baseline_again = replay_with_node(anchors, records, node, 449)
        self.assertEqual(baseline, baseline_again)
        self.assertEqual(anchors, anchors_snapshot)
        self.assertEqual(records, records_snapshot)

        rng = random.Random(1214)
        for _ in range(8):
            a_shuf = copy.deepcopy(anchors)
            r_shuf = copy.deepcopy(records)
            rng.shuffle(a_shuf)
            rng.shuffle(r_shuf)
            got = replay_with_node(a_shuf, r_shuf, node, 449)
            self.assertEqual(got, baseline)
            self.assertEqual(got["manifest_input_hash"], baseline["manifest_input_hash"])

    def test_replay_monotonic_covered_set_as_S_advances(self):
        clock, node, graph, late, _ = self._build_node("mono")
        anchors = clock.all_anchors()
        records = graph.published_records()
        prev_set: set[str] = set()
        prev_hash = None
        for S in (148, 149, 250, 299, 350, 449, 500):
            r = replay_with_node(anchors, records, node, S)
            cur = set(r["covered_post_hashes"])
            self.assertTrue(prev_set.issubset(cur), f"covered set shrank at S={S}")
            self.assertEqual(cur, set(r["covered_post_hashes"]))
            self.assertEqual(len(cur), r["covered_cairn_count"])
            if cur:
                self.assertNotEqual(r["manifest_input_hash"], sha256_hex(b"none"))
            if prev_hash is not None and cur != prev_set:
                self.assertNotEqual(r["manifest_input_hash"], prev_hash)
            prev_set = cur
            prev_hash = r["manifest_input_hash"]
        self.assertEqual(len(prev_set), 7)

    def test_replay_does_not_treat_cairn_slot_field_as_inscription_slot(self):
        # cairn.slot is the manifest slot the cairn was written against; it is
        # not the inscription slot and does not decide coverage.
        clock, node, graph, _ = new_clock(processed=149, confirmed=149, finalized=149)
        c = make_claim("slotfield", slot=9999)
        graph.post_cairn(c, author="worker", inscribed_slot=10)
        anchor = clock.tick(149)["new_anchors"][0]
        self.assertEqual(anchor["cairn_count"], 1)
        node.confirm_through(149)
        node.finalize_through(149)
        r = replay_with_node(clock.all_anchors(), graph.published_records(), node, 149)
        self.assertEqual(r["covered_cairn_count"], 1)
        self.assertEqual(r["covered_cairns"][0]["cairn"]["slot"], 9999)


if __name__ == "__main__":
    unittest.main()
