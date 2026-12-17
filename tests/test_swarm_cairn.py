"""Tests for qwg/cairn/1 coordination markers (SPEC v2 §12).

Run with:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_swarm_cairn -v
"""
from __future__ import annotations

import json
import math
import os
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm import cairn as c  # noqa: E402

NAMES = ("worker", "worker2", "verifier", "verifier2", "judge", "anchor")


def make_keys(suffix: str = "") -> dict[str, c.KeyPair]:
    return {
        n: c.key_from_seed(f"w9-test-{n}-{suffix}".encode(), n) for n in NAMES
    }


def standard_env(stake_names=("worker", "worker2", "verifier", "verifier2", "judge", "anchor"), stake=100):
    """Store + ledger + fake-clock graph + staked agents (14-bit PoW, fast)."""
    keys = make_keys()
    store = c.ContentStore()
    ledger = c.StakeLedger()
    for n in stake_names:
        ledger.deposit(keys[n].pubkey, stake)
    clock = [0.0]
    graph = c.MockAichatGraph(
        store=store, ledger=ledger, clock=lambda: clock[0], window_seconds=1800
    )
    agents = {n: c.CairnAgent(n, keys[n], store, graph) for n in NAMES}
    return {"keys": keys, "store": store, "ledger": ledger, "clock": clock,
            "graph": graph, "agents": agents}


def add_task(store: c.ContentStore, name: str = "task", created_slot: int = 100, adapter=None):
    examples = [{"x": i, "y": (i * i + 3) % 101} for i in range(4)]
    ev_obj = {"schema": c.EVALSET_SCHEMA, "examples": examples, "seed": "test"}
    ev = store.put_json(ev_obj)
    spec = c.make_task_spec(
        name, "holoio-1", "lane-a", ev, created_slot,
        adapter_config=adapter or {"kind": "quad", "sq": 1, "add": 3, "odd_bias": 0, "mod": 101},
    )
    task = store.put_json(spec)
    return task, ev, ev_obj, spec


def full_thread(agents, store, task, ev, score=1.0, start_slot=100, lease=10):
    """task -> claim -> result -> verify using distinct worker/verifier keys."""
    claim = agents["worker"].claim(task, slot=start_slot, lease=lease)
    result = agents["worker"].result(
        task, claim["hash"], slot=start_slot + 2,
        score=c.make_score(score, ev),
        payload=c.result_payload(task, claim["hash"], ev, score),
    )
    verify = agents["verifier"].verify(
        task, result["hash"], slot=start_slot + 3,
        score=c.make_score(score, ev),
        payload=c.verify_payload(task, result["hash"], ev, score),
    )
    return claim, result, verify


def apply_all(validator: c.TrailValidator, recs) -> list[dict]:
    return [validator.apply(r["post"] if isinstance(r, dict) and "post" in r else r) for r in recs]


class TestCanonicalAndSchema(unittest.TestCase):
    def test_canonical_json_is_sorted_compact_utf8(self):
        a = {"b": 1, "a": [2, {"z": "x", "y": "é"}]}
        b = {"a": [2, {"y": "é", "z": "x"}], "b": 1}
        self.assertEqual(c.canonical_json(a), c.canonical_json(b))
        self.assertEqual(c.canonical_json(a), '{"a":[2,{"y":"é","z":"x"}],"b":1}'.encode("utf-8"))
        self.assertNotEqual(c.canonical_json(a), json.dumps(a).encode("utf-8"))
        self.assertEqual(c.content_hash(a), c.sha256_hex(c.canonical_json(a)))

    def test_valid_cairns_all_kinds(self):
        h = "a" * 64
        b = "b" * 64
        score = c.make_score(0.75, h)
        claim = c.make_cairn("claim", task=h, prev=h, slot=10, body=b, lease=5)
        c.validate_cairn_schema(claim)
        self.assertEqual(claim["lease"], 5)
        result = c.make_cairn("result", task=h, prev=h, slot=11, body=b, score=score)
        c.validate_cairn_schema(result)
        verify = c.make_cairn("verify", task=h, prev=h, slot=12, body=b, score=score)
        c.validate_cairn_schema(verify)
        handoff = c.make_cairn("handoff", task=h, prev=h, slot=13, body=b)
        retract = c.make_cairn("retract", task=h, prev=h, slot=14, body=b)
        for cairn in (handoff, retract):
            c.validate_cairn_schema(cairn)
            self.assertNotIn("lease", cairn)
            self.assertNotIn("score", cairn)
        self.assertEqual(set(claim), {"schema", "kind", "task", "prev", "slot", "body", "lease"})
        self.assertEqual(set(result), {"schema", "kind", "task", "prev", "slot", "body", "score"})
        # canonical hash stable
        self.assertEqual(c.cairn_hash(claim), c.cairn_hash(json.loads(c.canonical_json(claim))))

    def test_schema_rejects_wrong_fields(self):
        h = "a" * 64
        b = "b" * 64
        score = c.make_score(1.0, h)
        good = c.make_cairn("claim", task=h, prev=h, slot=1, body=b, lease=2)

        def bad(**changes):
            d = dict(good)
            d.update(changes)
            with self.assertRaises(c.SchemaError):
                c.validate_cairn_schema(d)

        bad(schema="qwg/cairn/2")
        bad(kind="task")
        bad(task="nothex")
        bad(task="A" * 64)
        bad(prev="z" * 64)
        bad(body="b" * 63)
        bad(slot=-1)
        bad(slot=True)
        bad(slot=1.5)
        bad(extra=1)
        bad(lease=0)
        bad(lease=-3)
        bad(lease=True)
        # missing required
        for key in list(good):
            d = dict(good)
            d.pop(key)
            with self.assertRaises(c.SchemaError):
                c.validate_cairn_schema(d)
        # lease only on claim, score only on result/verify
        with self.assertRaises(c.SchemaError):
            c.validate_cairn_schema({**good, "kind": "handoff"})  # lease present on handoff
        res = c.make_cairn("result", task=h, prev=h, slot=1, body=b, score=score)
        with self.assertRaises(c.SchemaError):
            c.validate_cairn_schema({**res, "lease": 3})
        with self.assertRaises(c.SchemaError):
            c.make_cairn("claim", task=h, prev=h, slot=1, body=b)  # missing lease
        with self.assertRaises(c.SchemaError):
            c.make_cairn("result", task=h, prev=h, slot=1, body=b)  # missing score
        with self.assertRaises(c.SchemaError):
            c.make_cairn("handoff", task=h, prev=h, slot=1, body=b, lease=2)
        with self.assertRaises(c.SchemaError):
            c.make_cairn("handoff", task=h, prev=h, slot=1, body=b, score=score)

    def test_score_validation(self):
        h = "c" * 64
        self.assertEqual(c.make_score(1, h), {"value": 1.0, "eval_set": h})
        for bad in (
            {"value": float("nan"), "eval_set": h},
            {"value": float("inf"), "eval_set": h},
            {"value": True, "eval_set": h},
            {"value": "1.0", "eval_set": h},
            {"value": 0.5, "eval_set": "nothex"},
            {"value": 0.5},
            {"value": 0.5, "eval_set": h, "extra": 1},
            None,
        ):
            with self.assertRaises(c.SchemaError):
                c.validate_score(bad)

    def test_content_store_content_addressed(self):
        store = c.ContentStore()
        obj = {"b": [1, 2, 3], "a": "x"}
        h = store.put_json(obj)
        self.assertEqual(h, c.content_hash(obj))
        self.assertEqual(store.get_json(h), obj)
        self.assertTrue(store.has(h))
        self.assertEqual(len(store), 1)
        # same payload -> same address, idempotent
        self.assertEqual(store.put_json(obj), h)
        self.assertEqual(len(store), 1)
        with self.assertRaises(c.CairnError):
            store.get("f" * 64)
        with self.assertRaises(TypeError):
            store.put_bytes("not-bytes")  # type: ignore[arg-type]

    def test_task_evalset_stream_specs(self):
        store = c.ContentStore()
        ev = c.make_evalset(store, [{"x": 1, "y": 2}])
        self.assertTrue(c.is_hex64(ev))
        spec = c.make_task_spec("t", "holoio-1", "lane-a", ev, 5)
        c.validate_task_spec(spec)
        with self.assertRaises(c.SchemaError):
            c.validate_task_spec({**spec, "schema": "qwg/task/2"})
        with self.assertRaises(c.SchemaError):
            c.validate_task_spec({**spec, "created_slot": -1})
        with self.assertRaises(c.SchemaError):
            c.validate_task_spec({**spec, "eval_set": "nope"})
        pub = c.key_from_seed(b"stream-test").pubkey
        ss = c.make_stream_spec("s", pub)
        c.validate_stream_spec(ss)
        with self.assertRaises(c.SchemaError):
            c.validate_stream_spec({**ss, "agent": "bad"})
        with self.assertRaises(c.SchemaError):
            c.validate_evalset_spec({"schema": "wrong", "examples": []})


class TestKeysAndSignatures(unittest.TestCase):
    def test_deterministic_distinct_keys(self):
        k1 = c.key_from_seed(b"seed-one", "w")
        k2 = c.key_from_seed(b"seed-one", "w2")
        k3 = c.key_from_seed(b"seed-two", "v")
        self.assertEqual(k1.pubkey, k2.pubkey)
        self.assertNotEqual(k1.pubkey, k3.pubkey)
        self.assertTrue(c.is_hex64(k1.pubkey))
        self.assertTrue(c.is_hex64(k1.seed_hex))
        self.assertEqual(len(k1.pubkey), 64)
        self.assertEqual(len(k1.seed_hex), 64)

    def test_sign_and_verify(self):
        w = c.key_from_seed(b"worker-test", "worker")
        v = c.key_from_seed(b"verifier-test", "verifier")
        msg = b"hello cairn"
        sig = w.sign(msg)
        self.assertTrue(c.verify_signature(w.pubkey, sig, msg))
        self.assertTrue(w.verify(msg, sig))
        self.assertFalse(v.verify(msg, sig))
        self.assertFalse(c.verify_signature(v.pubkey, sig, msg))
        self.assertFalse(c.verify_signature(w.pubkey, sig, b"other"))
        self.assertFalse(c.verify_signature(w.pubkey, "00" * 64, msg))
        self.assertFalse(c.verify_signature("zz", sig, msg))

    def test_post_roundtrip_and_tamper(self):
        w = c.key_from_seed(b"worker-post", "w")
        h = "a" * 64
        cairn = c.make_cairn("claim", task=h, prev=h, slot=10, body="b" * 64, lease=5)
        post = c.make_post(cairn, w, bits=8)  # easy bits for unit speed
        self.assertEqual(set(post), {"text", "author", "sig", "nonce"})
        info = c.verify_post(post, bits=8)
        self.assertEqual(info["hash"], c.cairn_hash(cairn))
        self.assertEqual(info["author"], w.pubkey)
        self.assertEqual(c.post_hash(post), c.cairn_hash(cairn))
        self.assertTrue(c.is_valid_post(post, bits=8))
        self.assertIsNone(c.post_problem(post, bits=8))

        # tamper text -> signature fails (and schema mismatch)
        tampered = dict(post, text=post["text"].replace('"slot":10', '"slot":11'))
        with self.assertRaises(c.SignatureError):
            c.verify_post(tampered, bits=8)
        # tamper author -> signature fails
        other = c.key_from_seed(b"other", "o")
        with self.assertRaises(c.SignatureError):
            c.verify_post(dict(post, author=other.pubkey), bits=8)
        # tamper signature -> fails
        with self.assertRaises(c.SignatureError):
            c.verify_post(dict(post, sig="00" * 64), bits=8)
        # tamper nonce to a non-solving nonce -> pow fails
        bad_nonce = _nonce_failing(post, 8)
        with self.assertRaises(c.PowError):
            c.verify_post(dict(post, nonce=bad_nonce), bits=8)
        # extra envelope key -> schema fail
        with self.assertRaises(c.SchemaError):
            c.verify_post({**post, "extra": 1}, bits=8)

    def test_post_rejects_non_canonical_text_and_oversize(self):
        w = c.key_from_seed(b"worker-canon", "w")
        cairn = c.make_cairn("claim", task="a" * 64, prev="a" * 64, slot=1, body="b" * 64, lease=1)
        post = c.make_post(cairn, w, bits=4)
        # pretty-printed / spaced JSON is not canonical
        noncanon = dict(post, text=json.dumps(cairn, sort_keys=True, indent=1))
        with self.assertRaises(c.SchemaError):
            c.validate_post_envelope(noncanon)
        # valid canonical text but > 2000 bytes
        long_extra = dict(post)
        long_extra["text"] = post["text"] + " " * 2001
        with self.assertRaises(c.SchemaError):
            c.validate_post_envelope(long_extra)
        with self.assertRaises(c.SchemaError):
            c.validate_post_envelope({"text": post["text"]})
        with self.assertRaises(c.SchemaError):
            c.validate_post_envelope({"text": "not json", "author": w.pubkey, "sig": "00" * 64, "nonce": 0})


def _nonce_failing(post: dict, bits: int) -> int:
    """Find a deterministic nonce that fails the requested PoW bits."""
    w_pub, sig, text = post["author"], post["sig"], post["text"]
    prefix = c.pow_prefix(text, w_pub, sig)
    start = post["nonce"] + 1
    for cand in range(start, start + 1000):
        if not c.check_pow(prefix, cand, bits):
            return cand
    raise AssertionError("could not find failing nonce")


class TestPow(unittest.TestCase):
    def test_leading_zero_bits(self):
        self.assertEqual(c.leading_zero_bits(b"\x00\x00\x10" + b"\xff" * 29), 19)
        self.assertEqual(c.leading_zero_bits(b"\xff" * 32), 0)
        self.assertEqual(c.leading_zero_bits(b"\x00" * 32), 256)
        self.assertEqual(c.leading_zero_bits(b"\x80" + b"\x00" * 31), 0)
        self.assertEqual(c.leading_zero_bits(b"\x01" + b"\x00" * 31), 7)

    def test_mine_easy_bits(self):
        prefix = c.pow_prefix("text", "a" * 64, "b" * 128)
        for bits in (0, 1, 4, 8, 10):
            nonce = c.mine_nonce(prefix, bits)
            self.assertTrue(c.check_pow(prefix, nonce, bits))
            self.assertGreaterEqual(c.leading_zero_bits(c.pow_digest(prefix, nonce)), bits)
        n8 = c.mine_nonce(prefix, 8)
        self.assertTrue(c.check_pow(prefix, n8, 8))
        bad = next(n for n in range(n8 + 1, n8 + 500) if not c.check_pow(prefix, n, 8))
        self.assertFalse(c.check_pow(prefix, bad, 8))
        self.assertFalse(c.check_pow(prefix, -1, 8))
        self.assertFalse(c.check_pow(prefix, 2**64, 8))
        with self.assertRaises(c.PowError):
            c.mine_nonce(prefix, 256, max_iter=1)  # practically impossible
        with self.assertRaises(c.PowError):
            c.mine_nonce(prefix, 8, start=2**64)

    def test_real_20_bit_default_and_14_bit_staked(self):
        self.assertEqual(c.DEFAULT_POW_BITS, 20)
        self.assertEqual(c.STAKED_POW_BITS, 14)
        w = c.key_from_seed(b"pow-worker", "w")
        v = c.key_from_seed(b"pow-verifier", "v")
        h = "a" * 64
        cairn = c.make_cairn("claim", task=h, prev=h, slot=1, body="b" * 64, lease=2)

        # real 20-bit PoW (this is the default tier for unstaked keys)
        post20 = c.make_post(cairn, w, bits=c.DEFAULT_POW_BITS)
        z = c.leading_zero_bits(c.pow_digest(c.pow_prefix(post20["text"], post20["author"], post20["sig"]), post20["nonce"]))
        self.assertGreaterEqual(z, 20)
        self.assertTrue(c.is_valid_post(post20, bits=20))
        # verifying with one more bit than actually mined fails deterministically
        with self.assertRaises(c.PowError):
            c.verify_post(post20, bits=z + 1)

        # staked key gets the cheaper 14-bit tier via ledger
        ledger = c.StakeLedger()
        self.assertEqual(ledger.required_pow_bits(v.pubkey), 20)
        ledger.deposit(v.pubkey, c.MIN_STAKE)
        self.assertEqual(ledger.required_pow_bits(v.pubkey), 14)
        post14 = c.make_post(cairn, v, bits=14)
        self.assertTrue(c.is_valid_post(post14, bits=14))
        # a 14-bit post is rejected if the graph expects the unstaked 20-bit tier
        self.assertFalse(c.is_valid_post(post14, bits=20))
        # and an unstaked key's post mined at 14 bits fails the default check
        post_w14 = c.make_post(cairn, w, bits=14)
        self.assertFalse(c.is_valid_post(post_w14, bits=c.DEFAULT_POW_BITS))

    def test_different_nonces_for_mined_posts(self):
        w = c.key_from_seed(b"nonce-worker", "w")
        cairn = c.make_cairn("claim", task="a" * 64, prev="a" * 64, slot=1, body="b" * 64, lease=2)
        p1 = c.make_post(cairn, w, bits=8)
        p2 = c.make_post(cairn, w, bits=8)
        self.assertEqual(p1, p2)  # deterministic mining
        self.assertEqual(p1["text"], p2["text"])


class TestMerkle(unittest.TestCase):
    def _events(self, n):
        return [{"seq": i, "kind": "offchain", "value": f"event-{i}"} for i in range(n)]

    def test_roots_and_proofs_for_sizes(self):
        for n in range(1, 11):
            events = self._events(n)
            root = c.merkle_root(events)
            self.assertTrue(c.is_hex64(root))
            self.assertEqual(root, c.merkle_root(list(reversed(list(reversed(events))))))
            for i in range(n):
                proof = c.merkle_proof(events, i)
                self.assertTrue(c.verify_merkle_proof(events[i], proof, root), (n, i))
                # tampered leaf fails
                tampered = {**events[i], "value": "tampered"}
                self.assertFalse(c.verify_merkle_proof(tampered, proof, root))
                # wrong root fails
                self.assertFalse(c.verify_merkle_proof(events[i], proof, "0" * 64))
                # tampered proof hash fails
                if proof:
                    bad = [dict(step) for step in proof]
                    bad[0]["hash"] = "f" * 64
                    self.assertFalse(c.verify_merkle_proof(events[i], bad, root))
                    bad_side = [dict(step) for step in proof]
                    bad_side[0]["side"] = "up"
                    self.assertFalse(c.verify_merkle_proof(events[i], bad_side, root))

    def test_odd_node_duplication_and_single_leaf(self):
        evs = self._events(3)
        root = c.merkle_root(evs)
        # manual: H(H(leaf0,leaf1), H(leaf2,leaf2))
        l0, l1, l2 = [c.merkle_leaf(e) for e in evs]
        p01 = c.sha256_hex(b"\x01" + bytes.fromhex(l0) + bytes.fromhex(l1))
        p22 = c.sha256_hex(b"\x01" + bytes.fromhex(l2) + bytes.fromhex(l2))
        manual = c.sha256_hex(b"\x01" + bytes.fromhex(p01) + bytes.fromhex(p22))
        self.assertEqual(root, manual)
        self.assertEqual(c.merkle_root([evs[0]]), c.merkle_leaf(evs[0]))

    def test_proof_validation_errors(self):
        evs = self._events(4)
        root = c.merkle_root(evs)
        with self.assertRaises(ValueError):
            c.merkle_root([])
        with self.assertRaises(IndexError):
            c.merkle_proof(evs, 4)
        self.assertFalse(c.verify_merkle_proof(evs[0], [{"side": "left", "hash": "bad"}], root))
        self.assertFalse(c.verify_merkle_proof(evs[0], ["notadict"], root))  # type: ignore[list-item]
        # domain separation: leaf prefix 0x00, node prefix 0x01
        self.assertNotEqual(c.merkle_leaf(evs[0]), c.sha256_hex(c.canonical_json(evs[0])))

    def test_event_batcher_anchor_one_post(self):
        env = standard_env()
        store, graph, keys = env["store"], env["graph"], env["keys"]
        batcher = c.EventBatcher(keys["anchor"], store, graph, stream_name="test-stream")
        with self.assertRaises(c.CairnError):
            batcher.flush(slot=10)  # no events
        events = [batcher.add_event("claim_submitted", task="a" * 64, i=i) for i in range(5)]
        self.assertEqual(len(events), 5)
        self.assertEqual(batcher.root(), c.merkle_root(events))
        batch = batcher.flush(slot=20)
        self.assertTrue(batch["ok"])
        self.assertEqual(batch["status"], "queued")  # graph relay not enabled
        self.assertEqual(batch["bits"], 14)
        self.assertEqual(batch["cairn"]["kind"], "handoff")
        self.assertEqual(batch["manifest"]["count"], 5)
        self.assertEqual(batch["merkle_root"], c.merkle_root(events))
        self.assertEqual(len(batch["proofs"]), 5)
        for ev, pr in zip(events, batch["proofs"]):
            self.assertTrue(c.verify_merkle_proof(ev, pr, batch["merkle_root"]))
        self.assertTrue(store.has(batch["body"]))
        self.assertEqual(batch["cairn"]["body"], c.sha256_hex(c.canonical_json(batch["manifest"])))
        # off-chain events were not posted; exactly one cairn hit the graph
        self.assertEqual(len(graph.submissions), 1)
        self.assertEqual(graph.submissions[0]["kind"], "handoff")
        self.assertEqual(len(graph.queue), 1)
        self.assertEqual(batcher.events, [])  # reset after flush
        self.assertEqual(batcher.prev_anchor, batch["cairn_hash"])
        # second batch links prev to the first anchor
        batcher.add_event("verify_submitted", task="a" * 64, i=99)
        batch2 = batcher.flush(slot=30)
        self.assertTrue(batch2["ok"])
        self.assertEqual(batch2["cairn"]["prev"], batch["cairn_hash"])
        self.assertNotEqual(batch2["merkle_root"], batch["merkle_root"])
        self.assertEqual(len(graph.submissions), 2)

    def test_handoff_validation_rules(self):
        env = standard_env()
        store, graph, keys, ledger = env["store"], env["graph"], env["keys"], env["ledger"]
        batcher = c.EventBatcher(keys["anchor"], store, graph, stream_name="anchor-rules")
        batcher.add_event("e", i=0)
        batcher.add_event("e", i=1)
        batch = batcher.flush(slot=20)
        v = c.TrailValidator(store, ledger)
        r1 = v.apply(batch["post"])
        self.assertTrue(r1["ok"], r1)
        self.assertEqual(r1["event"]["merkle_root"], batch["merkle_root"])
        self.assertEqual(r1["event"]["count"], 2)
        # duplicate window rejected
        b2 = c.EventBatcher(keys["anchor"], store, graph, stream_name="anchor-rules-2")
        b2.add_event("x", i=0)
        batch_other = b2.flush(slot=21)
        self.assertTrue(v.apply(batch_other["post"])["ok"])
        # same stream + same window -> rejected
        stream = batcher.stream_hash
        evs = [{"i": 5}]
        manifest = {"schema": c.BATCH_SCHEMA, "stream": stream, "agent": keys["anchor"].pubkey,
                    "slot": 22, "window": batch["window"], "merkle_root": c.merkle_root(evs),
                    "count": 1, "events": evs}
        dup_cairn = c.make_cairn("handoff", task=stream, prev=batch["cairn_hash"], slot=22,
                                 body=store.put_json(manifest))
        dup_post = c.make_post(dup_cairn, keys["anchor"], bits=14)
        r_dup = v.apply(dup_post)
        self.assertFalse(r_dup["ok"])
        self.assertIn("one anchor per window", r_dup["error"])

        # root mismatch rejected
        bad_manifest = {**manifest, "window": batch["window"] + 1, "merkle_root": "f" * 64}
        bad_cairn = c.make_cairn("handoff", task=stream, prev=batch["cairn_hash"], slot=23,
                                 body=store.put_json(bad_manifest))
        r_bad_root = v.apply(c.make_post(bad_cairn, keys["anchor"], bits=14))
        self.assertFalse(r_bad_root["ok"])
        self.assertIn("merkle_root mismatch", r_bad_root["error"])

        # non-owner cannot anchor the stream
        b_other = c.EventBatcher(keys["verifier"], store, graph, stream_name="anchor-rules")
        # stream_hash differs because agent differs; make a handoff for anchor's stream by wrong key
        a_other = c.make_cairn("handoff", task=stream, prev=stream, slot=24,
                               body=store.put_json({"schema": c.BATCH_SCHEMA, "stream": stream,
                                                    "agent": keys["verifier"].pubkey, "slot": 24,
                                                    "window": 99, "merkle_root": c.merkle_root(evs),
                                                    "count": 1, "events": evs}))
        r_non_owner = v.apply(c.make_post(a_other, keys["verifier"], bits=14))
        self.assertFalse(r_non_owner["ok"])
        self.assertIn("stream owner", r_non_owner["error"])

        # unknown stream rejected
        unknown_stream = "c" * 64
        unknown_payload = {"schema": c.BATCH_SCHEMA, "stream": unknown_stream,
                           "agent": keys["anchor"].pubkey, "slot": 25, "window": 5,
                           "merkle_root": c.merkle_root(evs), "count": 1, "events": evs}
        u_cairn = c.make_cairn("handoff", task=unknown_stream, prev=unknown_stream, slot=25,
                               body=store.put_json(unknown_payload))
        r_unknown = v.apply(c.make_post(u_cairn, keys["anchor"], bits=14))
        self.assertFalse(r_unknown["ok"])
        self.assertIn("stream spec not found", r_unknown["error"])


class TestLedger(unittest.TestCase):
    def test_stake_and_pow_tier(self):
        ledger = c.StakeLedger()
        k = c.key_from_seed(b"ledger-key", "k")
        self.assertEqual(ledger.balance(k.pubkey), 0)
        self.assertFalse(ledger.is_staked(k.pubkey))
        self.assertEqual(ledger.required_pow_bits(k.pubkey), 20)
        ledger.deposit(k.pubkey, 60)
        self.assertFalse(ledger.is_staked(k.pubkey))
        self.assertEqual(ledger.required_pow_bits(k.pubkey), 20)
        ledger.deposit(k.pubkey, 40)
        self.assertTrue(ledger.is_staked(k.pubkey))
        self.assertEqual(ledger.required_pow_bits(k.pubkey), 14)
        self.assertEqual(ledger.balance(k.pubkey), 100)
        with self.assertRaises(c.CairnError):
            ledger.deposit(k.pubkey, 0)
        with self.assertRaises(c.CairnError):
            ledger.deposit(k.pubkey, -5)
        with self.assertRaises(c.CairnError):
            ledger.deposit("nope", 10)

    def test_trust_ema_and_rollback(self):
        ledger = c.StakeLedger(trust_alpha=0.5)
        w = c.key_from_seed(b"ema-worker", "w").pubkey
        v1 = c.key_from_seed(b"ema-v1", "v1").pubkey
        v2 = c.key_from_seed(b"ema-v2", "v2").pubkey
        ev = "e" * 64
        self.assertEqual(ledger.trust(w), 0.0)
        j1 = ledger.apply_verify(w, v1, 1.0, "1" * 64, ev)
        self.assertEqual(j1["trust_before"], 0.0)
        self.assertEqual(j1["trust_after"], 0.5)
        j2 = ledger.apply_verify(w, v1, 1.0, "2" * 64, ev)
        self.assertEqual(j2["trust_after"], 0.75)
        j3 = ledger.apply_verify(w, v2, 0.0, "3" * 64, ev)
        self.assertEqual(j3["trust_after"], 0.375)
        self.assertEqual(ledger.trust(w), 0.375)
        # rollback middle entry recomputes remaining history exactly
        rb = ledger.rollback_verify(w, "2" * 64)
        self.assertEqual(rb["trust_before"], 0.375)
        # remaining: [1.0, 0.0] -> 0.5 -> 0.25
        self.assertAlmostEqual(rb["trust_after"], 0.25, places=12)
        self.assertEqual(ledger.trust(w), 0.25)
        with self.assertRaises(c.CairnError):
            ledger.rollback_verify(w, "f" * 64)

    def test_slash_behavior(self):
        ledger = c.StakeLedger()
        k = c.key_from_seed(b"slash-key", "k")
        ledger.deposit(k.pubkey, 150)
        res = ledger.slash(k.pubkey)
        self.assertEqual(res["slashed"], 100)
        self.assertEqual(res["stake_before"], 150)
        self.assertEqual(res["stake_after"], 50)
        self.assertFalse(res["staked_after"])
        self.assertFalse(ledger.is_staked(k.pubkey))
        res2 = ledger.slash(k.pubkey)
        self.assertEqual(res2["slashed"], 50)  # capped at remaining balance
        self.assertEqual(res2["stake_after"], 0)
        res3 = ledger.slash(k.pubkey)
        self.assertEqual(res3["slashed"], 0)
        # custom amount
        ledger.deposit(k.pubkey, 300)
        r4 = ledger.slash(k.pubkey, amount=25)
        self.assertEqual(r4["slashed"], 25)
        self.assertEqual(r4["stake_after"], 275)
        self.assertTrue(r4["staked_after"])

    def test_snapshot_restore_clone(self):
        ledger = c.StakeLedger()
        k = c.key_from_seed(b"snap-key", "k")
        ledger.deposit(k.pubkey, 100)
        ledger.apply_verify(k.pubkey, "v" * 64, 1.0, "a" * 64, "e" * 64)
        snap = ledger.snapshot()
        clone = ledger.clone()
        clone.slash(k.pubkey)
        clone.apply_verify(k.pubkey, "v" * 64, 0.0, "b" * 64, "e" * 64)
        self.assertEqual(ledger.balance(k.pubkey), 100)
        self.assertEqual(clone.balance(k.pubkey), 0)
        self.assertNotEqual(ledger.trust(k.pubkey), clone.trust(k.pubkey))
        ledger.restore(snap)
        self.assertEqual(ledger.trust(k.pubkey), 0.5)
        self.assertEqual(ledger.balance(k.pubkey), 100)


class TestThreadsTrail(unittest.TestCase):
    def setUp(self):
        self.env = standard_env()
        self.store = self.env["store"]
        self.ledger = self.env["ledger"]
        self.graph = self.env["graph"]
        self.agents = self.env["agents"]
        self.pub = {n: self.env["keys"][n].pubkey for n in NAMES}
        self.task, self.ev, self.ev_obj, self.task_spec = add_task(self.store, "t-main", 100)

    def _validator(self):
        return c.TrailValidator(self.store, self.ledger)

    def test_full_thread_trust_only_on_verify(self):
        v = self._validator()
        claim, result, verify = full_thread(self.agents, self.store, self.task, self.ev)
        r1 = v.apply(claim["post"])
        self.assertTrue(r1["ok"], r1)
        self.assertEqual(self.ledger.trust(self.pub["worker"]), 0.0)
        r2 = v.apply(result["post"])
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(self.ledger.trust(self.pub["worker"]), 0.0)
        self.assertTrue(r2["event"]["trust_unchanged"])
        r3 = v.apply(verify["post"])
        self.assertTrue(r3["ok"], r3)
        self.assertEqual(self.ledger.trust(self.pub["worker"]), 0.5)
        self.assertEqual(r3["event"]["trust_before"], 0.0)
        self.assertEqual(r3["event"]["trust_after"], 0.5)
        rep = v.report()
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["posts_applied"], 3)
        self.assertEqual(rep["threads"][self.task]["verified_results"], [result["hash"]])
        self.assertEqual(rep["threads"][self.task]["unverified_results"], [])
        self.assertEqual(rep["threads"][self.task]["claims"], 1)
        self.assertEqual(len(rep["trust_updates"]), 1)

    def test_same_key_verify_rejected(self):
        v = self._validator()
        claim = self.agents["worker"].claim(self.task, slot=100, lease=10)
        result = self.agents["worker"].result(
            self.task, claim["hash"], slot=102, score=c.make_score(1.0, self.ev),
            payload=c.result_payload(self.task, claim["hash"], self.ev, 1.0),
        )
        self.assertTrue(v.apply(claim["post"])["ok"])
        self.assertTrue(v.apply(result["post"])["ok"])
        bad_verify = self.agents["worker"].verify(
            self.task, result["hash"], slot=103, score=c.make_score(1.0, self.ev),
            payload=c.verify_payload(self.task, result["hash"], self.ev, 1.0),
        )
        r = v.apply(bad_verify["post"])
        self.assertFalse(r["ok"])
        self.assertIn("differ", r["error"])
        self.assertEqual(self.ledger.trust(self.pub["worker"]), 0.0)
        # same for the result author even if a different key from the claim author
        bad_verify2 = self.agents["worker2"].verify(
            self.task, result["hash"], slot=103, score=c.make_score(1.0, self.ev),
            payload=c.verify_payload(self.task, result["hash"], self.ev, 1.0),
        )
        # worker2 is not claim author, but verify must not be a result author; worker is
        # result author -> worker2 is allowed by distinctness; here worker2 is distinct
        # from claim author (worker)?? no: claim author is worker, so worker2 IS distinct.
        # Check that the rejection above was specifically same-key:
        self.assertEqual(r.get("error"), "verifier key must differ from worker/claim/result key")
        # ensure worker2 distinct verify is accepted (sanity on the rule)
        r2 = v.apply(bad_verify2["post"])
        self.assertTrue(r2["ok"], r2)

    def test_unstaked_verifier_rejected_and_unstaked_claim_allowed(self):
        env = standard_env(stake_names=())  # nobody staked
        store, graph, ledger = env["store"], env["graph"], env["ledger"]
        agents = env["agents"]
        task, ev, _, _ = add_task(store, "unstaked", 100)
        claim = agents["worker"].claim(task, slot=100, lease=10)
        self.assertEqual(claim["bits"], 20)  # real 20-bit PoW for unstaked claim
        result = agents["worker"].result(
            task, claim["hash"], slot=102, score=c.make_score(1.0, ev),
            payload=c.result_payload(task, claim["hash"], ev, 1.0),
        )
        self.assertEqual(result["bits"], 20)
        v = c.TrailValidator(store, ledger)
        self.assertTrue(v.apply(claim["post"])["ok"])
        self.assertTrue(v.apply(result["post"])["ok"])
        # verifier is unstaked -> rejected even though PoW/sig/schema are valid
        ver = agents["verifier"].verify(
            task, result["hash"], slot=103, score=c.make_score(1.0, ev),
            payload=c.verify_payload(task, result["hash"], ev, 1.0),
        )
        self.assertEqual(ver["bits"], 20)
        r = v.apply(ver["post"])
        self.assertFalse(r["ok"])
        self.assertIn("staked", r["error"])
        self.assertEqual(ledger.trust(agents["worker"].pubkey), 0.0)

    def test_lease_live_blocks_competing_claim(self):
        v = self._validator()
        claim1 = self.agents["worker"].claim(self.task, slot=100, lease=5)  # expires 105
        self.assertTrue(v.apply(claim1["post"])["ok"])
        self.assertTrue(c.claim_is_live(claim1["cairn"], 100))
        self.assertTrue(c.claim_is_live(claim1["cairn"], 105))
        self.assertFalse(c.claim_is_live(claim1["cairn"], 106))
        self.assertEqual(c.claim_expiry_slot(claim1["cairn"]), 105)
        other = self.agents["worker2"].claim(self.task, slot=105, lease=5)
        r_live = v.apply(other["post"])
        self.assertFalse(r_live["ok"])
        self.assertIn("live claim", r_live["error"])
        # at slot 106 the first lease has lapsed: new claim accepted
        later = self.agents["worker2"].claim(self.task, slot=106, lease=5)
        r_lapsed = v.apply(later["post"])
        self.assertTrue(r_lapsed["ok"], r_lapsed)

    def test_lease_lapsed_rejects_late_result(self):
        v = self._validator()
        claim = self.agents["worker"].claim(self.task, slot=100, lease=5)  # expires 105
        self.assertTrue(v.apply(claim["post"])["ok"])
        late_result = self.agents["worker"].result(
            self.task, claim["hash"], slot=106, score=c.make_score(1.0, self.ev),
            payload=c.result_payload(self.task, claim["hash"], self.ev, 1.0),
        )
        r = v.apply(late_result["post"])
        self.assertFalse(r["ok"])
        self.assertIn("lapse", r["error"])
        # at exactly expiry slot it is still within lease
        ok_result = self.agents["worker"].result(
            self.task, claim["hash"], slot=105, score=c.make_score(1.0, self.ev),
            payload=c.result_payload(self.task, claim["hash"], self.ev, 1.0),
        )
        self.assertTrue(v.apply(ok_result["post"])["ok"])

    def test_claim_before_task_slot_or_unknown_task_rejected(self):
        v = self._validator()
        early = self.agents["worker"].claim(self.task, slot=99, lease=5)
        r = v.apply(early["post"])
        self.assertFalse(r["ok"])
        self.assertIn("precedes task created_slot", r["error"])
        fake_task = "d" * 64
        fake_claim = self.agents["worker"].claim(fake_task, slot=100, lease=5)
        r2 = v.apply(fake_claim["post"])
        self.assertFalse(r2["ok"])
        self.assertIn("task spec not found", r2["error"])

    def test_result_rules(self):
        v = self._validator()
        claim = self.agents["worker"].claim(self.task, slot=100, lease=10)
        self.assertTrue(v.apply(claim["post"])["ok"])
        # wrong author (not claim author)
        wrong_author = self.agents["worker2"].result(
            self.task, claim["hash"], slot=102, score=c.make_score(1.0, self.ev),
            payload=c.result_payload(self.task, claim["hash"], self.ev, 1.0),
        )
        r = v.apply(wrong_author["post"])
        self.assertFalse(r["ok"])
        self.assertIn("claim author", r["error"])
        # score eval_set mismatch with task
        other_ev = "e" * 64
        bad_eval = self.agents["worker"].result(
            self.task, claim["hash"], slot=102, score=c.make_score(1.0, other_ev),
            payload=c.result_payload(self.task, claim["hash"], other_ev, 1.0),
        )
        r = v.apply(bad_eval["post"])
        self.assertFalse(r["ok"])
        self.assertIn("eval_set", r["error"])
        # payload score mismatch
        bad_payload = self.agents["worker"].result(
            self.task, claim["hash"], slot=102, score=c.make_score(1.0, self.ev),
            payload=c.result_payload(self.task, claim["hash"], self.ev, 0.25),
        )
        r = v.apply(bad_payload["post"])
        self.assertFalse(r["ok"])
        self.assertIn("payload score", r["error"])
        # missing payload body
        missing_body = "f" * 64
        missing_cairn = c.make_cairn("result", task=self.task, prev=claim["hash"], slot=102,
                                     body=missing_body, score=c.make_score(1.0, self.ev))
        missing_post = c.make_post(missing_cairn, self.env["keys"]["worker"], bits=14)
        r = v.apply(missing_post)
        self.assertFalse(r["ok"])
        self.assertIn("missing from content store", r["error"])
        # unknown claim prev
        no_claim = self.agents["worker"].result(
            self.task, "9" * 64, slot=102, score=c.make_score(1.0, self.ev),
            payload=c.result_payload(self.task, "9" * 64, self.ev, 1.0),
        )
        r = v.apply(no_claim["post"])
        self.assertFalse(r["ok"])
        self.assertIn("known claim", r["error"])
        # valid result accepted, duplicate rejected
        good = self.agents["worker"].result(
            self.task, claim["hash"], slot=102, score=c.make_score(1.0, self.ev),
            payload=c.result_payload(self.task, claim["hash"], self.ev, 1.0),
        )
        self.assertTrue(v.apply(good["post"])["ok"])
        second = self.agents["worker"].result(
            self.task, claim["hash"], slot=103, score=c.make_score(0.5, self.ev),
            payload=c.result_payload(self.task, claim["hash"], self.ev, 0.5),
        )
        r = v.apply(second["post"])
        self.assertFalse(r["ok"])
        self.assertIn("already has a result", r["error"])

    def test_verify_rules(self):
        v = self._validator()
        claim = self.agents["worker"].claim(self.task, slot=100, lease=10)
        result = self.agents["worker"].result(
            self.task, claim["hash"], slot=102, score=c.make_score(1.0, self.ev),
            payload=c.result_payload(self.task, claim["hash"], self.ev, 1.0),
        )
        self.assertTrue(v.apply(claim["post"])["ok"])
        self.assertTrue(v.apply(result["post"])["ok"])
        # verify.prev not a result
        bad_prev_payload = c.verify_payload(self.task, claim["hash"], self.ev, 1.0)
        bad_prev_cairn = c.make_cairn("verify", task=self.task, prev=claim["hash"], slot=103,
                                      body=self.store.put_json(bad_prev_payload),
                                      score=c.make_score(1.0, self.ev))
        r = v.apply(c.make_post(bad_prev_cairn, self.env["keys"]["verifier"], bits=14))
        self.assertFalse(r["ok"])
        self.assertIn("known result", r["error"])
        # verify slot before result
        v_before = self.agents["verifier"].verify(
            self.task, result["hash"], slot=101, score=c.make_score(1.0, self.ev),
            payload=c.verify_payload(self.task, result["hash"], self.ev, 1.0),
        )
        r = v.apply(v_before["post"])
        self.assertFalse(r["ok"])
        self.assertIn("precedes result slot", r["error"])
        # verify eval_set mismatch
        v_bad_ev = self.agents["verifier"].verify(
            self.task, result["hash"], slot=103, score=c.make_score(1.0, "d" * 64),
            payload=c.verify_payload(self.task, result["hash"], "d" * 64, 1.0),
        )
        r = v.apply(v_bad_ev["post"])
        self.assertFalse(r["ok"])
        self.assertIn("eval_set", r["error"])
        # verify payload score mismatch
        v_bad_payload = self.agents["verifier"].verify(
            self.task, result["hash"], slot=103, score=c.make_score(1.0, self.ev),
            payload=c.verify_payload(self.task, result["hash"], self.ev, 0.5),
        )
        r = v.apply(v_bad_payload["post"])
        self.assertFalse(r["ok"])
        self.assertIn("payload score", r["error"])
        # wrong task on verify
        other_task, _, _, _ = add_task(self.store, "other", 100)
        v_wrong_task = self.agents["verifier"].verify(
            other_task, result["hash"], slot=103, score=c.make_score(1.0, self.ev),
            payload=c.verify_payload(other_task, result["hash"], self.ev, 1.0),
        )
        r = v.apply(v_wrong_task["post"])
        self.assertFalse(r["ok"])
        self.assertIn("verify.task", r["error"])
        # valid verify accepted
        good = self.agents["verifier"].verify(
            self.task, result["hash"], slot=103, score=c.make_score(1.0, self.ev),
            payload=c.verify_payload(self.task, result["hash"], self.ev, 1.0),
        )
        r = v.apply(good["post"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.ledger.trust(self.pub["worker"]), 0.5)

    def test_two_verifiers_and_targeted_rollback(self):
        v = self._validator()
        claim, result, verify1 = full_thread(self.agents, self.store, self.task, self.ev, score=1.0)
        verify2 = self.agents["verifier2"].verify(
            self.task, result["hash"], slot=104, score=c.make_score(1.0, self.ev),
            payload=c.verify_payload(self.task, result["hash"], self.ev, 1.0),
        )
        for rec in (claim, result, verify1, verify2):
            self.assertTrue(v.apply(rec["post"])["ok"])
        self.assertAlmostEqual(self.ledger.trust(self.pub["worker"]), 0.75, places=12)
        # retract verify1 only -> history keeps verify2 (1.0) -> trust 0.5
        dispute = c.dispute_payload(
            self.task, verify1["hash"], self.ev, 0.0,
            verify_score=1.0, verify_author=self.pub["verifier"],
        )
        retract = self.agents["judge"].retract(self.task, verify1["hash"], slot=105, payload=dispute)
        rr = v.apply(retract["post"])
        self.assertTrue(rr["ok"], rr)
        self.assertAlmostEqual(self.ledger.trust(self.pub["worker"]), 0.5, places=12)
        self.assertEqual(self.ledger.balance(self.pub["verifier"]), 0)  # slashed
        self.assertEqual(self.ledger.balance(self.pub["verifier2"]), 100)
        # result remains verified because verify2 is still live
        rep = v.report()
        self.assertEqual(rep["threads"][self.task]["verified_results"], [result["hash"]])

    def test_retract_rules_and_rollback(self):
        v = self._validator()
        claim, result, verify = full_thread(self.agents, self.store, self.task, self.ev, score=1.0)
        for rec in (claim, result, verify):
            self.assertTrue(v.apply(rec["post"])["ok"])
        self.assertEqual(self.ledger.trust(self.pub["worker"]), 0.5)
        dispute = c.dispute_payload(self.task, verify["hash"], self.ev, 0.0, verify_score=1.0)
        # retract signed by the verify author itself -> rejected
        self_retract = self.agents["verifier"].retract(self.task, verify["hash"], slot=105, payload=dispute)
        r = v.apply(self_retract["post"])
        self.assertFalse(r["ok"])
        self.assertIn("different from the verify author", r["error"])
        # retract answering a non-verify cairn -> rejected
        wrong_prev_dispute = c.dispute_payload(self.task, result["hash"], self.ev, 0.0)
        wrong_prev = self.agents["judge"].retract(self.task, result["hash"], slot=105, payload=wrong_prev_dispute)
        r = v.apply(wrong_prev["post"])
        self.assertFalse(r["ok"])
        self.assertIn("known verify", r["error"])
        # retract payload retract_of mismatch
        bad_payload = {**dispute, "retract_of": "f" * 64}
        bad_retract = self.agents["judge"].retract(self.task, verify["hash"], slot=105, payload=bad_payload)
        r = v.apply(bad_retract["post"])
        self.assertFalse(r["ok"])
        self.assertIn("retract_of", r["error"])
        # retract missing payload
        missing_cairn = c.make_cairn("retract", task=self.task, prev=verify["hash"], slot=105, body="e" * 64)
        r = v.apply(c.make_post(missing_cairn, self.env["keys"]["judge"], bits=14))
        self.assertFalse(r["ok"])
        self.assertIn("missing from content store", r["error"])
        # valid retract by judge: rollback trust + slash verifier
        retract = self.agents["judge"].retract(self.task, verify["hash"], slot=105, payload=dispute)
        rr = v.apply(retract["post"])
        self.assertTrue(rr["ok"], rr)
        self.assertEqual(rr["event"]["trust_before"], 0.5)
        self.assertEqual(rr["event"]["trust_after"], 0.0)
        self.assertEqual(rr["event"]["slash"]["slashed"], 100)
        self.assertEqual(self.ledger.trust(self.pub["worker"]), 0.0)
        self.assertEqual(self.ledger.balance(self.pub["verifier"]), 0)
        self.assertFalse(self.ledger.is_staked(self.pub["verifier"]))
        self.assertFalse(rr["event"]["result_verified_after"])
        rep = v.report()
        self.assertEqual(rep["threads"][self.task]["verified_results"], [])
        self.assertIn(result["hash"], rep["threads"][self.task]["unverified_results"])
        self.assertEqual(len(rep["retractions"]), 1)
        # duplicate retract rejected
        retract2 = self.agents["judge"].retract(self.task, verify["hash"], slot=106, payload=dispute)
        r2 = v.apply(retract2["post"])
        self.assertFalse(r2["ok"])
        self.assertIn("already retracted", r2["error"])
        # slashed verifier can no longer verify (unstaked)
        payload_v2 = c.verify_payload(self.task, result["hash"], self.ev, 0.0)
        cairn_v2 = c.make_cairn("verify", task=self.task, prev=result["hash"], slot=106,
                                body=self.store.put_json(payload_v2), score=c.make_score(0.0, self.ev))
        post_v2 = c.make_post(cairn_v2, self.env["keys"]["verifier"], bits=20)  # now unstaked tier
        r3 = v.apply(post_v2)
        self.assertFalse(r3["ok"])
        self.assertIn("staked", r3["error"])

    def test_prev_chain_tamper_and_duplicate(self):
        v = self._validator()
        claim, result, verify = full_thread(self.agents, self.store, self.task, self.ev)
        self.assertTrue(v.apply(claim["post"])["ok"])
        # duplicate cairn rejected
        r_dup = v.apply(claim["post"])
        self.assertFalse(r_dup["ok"])
        self.assertIn("duplicate cairn", r_dup["error"])
        # result with tampered prev (valid signature, wrong chain) -> unknown claim
        bad_payload = c.result_payload(self.task, "8" * 64, self.ev, 1.0)
        bad_cairn = c.make_cairn("result", task=self.task, prev="8" * 64, slot=102,
                                 body=self.store.put_json(bad_payload), score=c.make_score(1.0, self.ev))
        bad_post = c.make_post(bad_cairn, self.env["keys"]["worker"], bits=14)
        r = v.apply(bad_post)
        self.assertFalse(r["ok"])
        self.assertIn("known claim", r["error"])
        # result with valid prev but tampered task hash -> task mismatch
        wrong_task_cairn = c.make_cairn("result", task="7" * 64, prev=claim["hash"], slot=102,
                                        body=self.store.put_json(bad_payload), score=c.make_score(1.0, self.ev))
        r = v.apply(c.make_post(wrong_task_cairn, self.env["keys"]["worker"], bits=14))
        self.assertFalse(r["ok"])
        self.assertIn("result.task", r["error"])
        # post with tampered text: signature invalid
        tampered = dict(claim["post"], text=claim["post"]["text"].replace('"lease":10', '"lease":11'))
        r = v.apply(tampered)
        self.assertFalse(r["ok"])
        self.assertIn("signature", r["error"])
        # post with invalid pow: bad nonce
        bad_nonce = _nonce_failing(claim["post"], 14)
        r = v.apply(dict(claim["post"], nonce=bad_nonce))
        self.assertFalse(r["ok"])
        self.assertIn("pow", r["error"])
        # malformed envelopes
        self.assertFalse(v.apply("not a post")["ok"])
        self.assertFalse(v.apply({"author": self.pub["worker"]})["ok"])
        # valid chain continues; report lists only accepted events and errors for rejects
        self.assertTrue(v.apply(result["post"])["ok"])
        self.assertTrue(v.apply(verify["post"])["ok"])
        rep = v.report()
        self.assertFalse(rep["ok"])  # earlier injected rejections are recorded
        self.assertGreaterEqual(len(rep["errors"]), 4)
        self.assertEqual(rep["posts_applied"], 3)
        self.assertEqual(rep["threads"][self.task]["verified_results"], [result["hash"]])

    def test_validate_trail_helper(self):
        v = self._validator()
        claim, result, verify = full_thread(self.agents, self.store, self.task, self.ev)
        posts = [claim["post"], result["post"], verify["post"]]
        # fresh ledger with same stakes for replay
        replay_ledger = c.StakeLedger()
        for n in NAMES:
            replay_ledger.deposit(self.pub[n], 100)
        rep = c.validate_trail(posts, self.store, replay_ledger)
        self.assertTrue(rep["ok"], rep["errors"])
        self.assertEqual(rep["posts_applied"], 3)
        self.assertEqual(rep["posts_submitted"], 3)
        self.assertEqual(rep["trust"][self.pub["worker"]], 0.5)
        # adding a bad post makes replay fail but still reports accepted count
        bad = dict(claim["post"], nonce=_nonce_failing(claim["post"], 14))
        rep2 = c.validate_trail(posts + [bad], self.store, replay_ledger.clone())
        self.assertFalse(rep2["ok"])
        self.assertEqual(len(rep2["errors"]), 1)

    def test_verify_pow_tier_uses_ledger_state(self):
        v = self._validator()
        claim, result, _ = full_thread(self.agents, self.store, self.task, self.ev)
        self.assertTrue(v.apply(claim["post"])["ok"])
        self.assertTrue(v.apply(result["post"])["ok"])
        # verifier gets slashed before verifying -> its post must use 20-bit tier
        self.ledger.slash(self.pub["verifier"])
        ver = self.agents["verifier"].verify(
            self.task, result["hash"], slot=103, score=c.make_score(1.0, self.ev),
            payload=c.verify_payload(self.task, result["hash"], self.ev, 1.0),
        )
        self.assertEqual(ver["bits"], 20)
        r = v.apply(ver["post"])
        self.assertFalse(r["ok"])
        self.assertIn("staked", r["error"])


class TestRateLimitAndRelay(unittest.TestCase):
    def _setup(self, relays=False):
        keys = make_keys("relay")
        store = c.ContentStore()
        ledger = c.StakeLedger()
        ledger.deposit(keys["worker"].pubkey, 100)
        ledger.deposit(keys["judge"].pubkey, 100)
        clock = [0.0]
        graph = c.MockAichatGraph(store=store, ledger=ledger, clock=lambda: clock[0],
                                  window_seconds=1800, relay_fee=1)
        agent = c.CairnAgent("worker", keys["worker"], store, graph)
        judge = c.CairnAgent("judge", keys["judge"], store, graph)
        return keys, store, ledger, graph, agent, judge, clock

    def _claim_post(self, agent, slot):
        task = "a" * 64
        return agent.claim(task, slot=slot, lease=5)

    def test_rate_limit_two_per_key_per_window(self):
        keys, store, ledger, graph, agent, judge, clock = self._setup()
        self.assertEqual(graph.window_index(), 0)
        self.assertEqual(graph.remaining_quota(agent.pubkey), 2)
        p1 = self._claim_post(agent, 10)
        p2 = self._claim_post(agent, 11)
        self.assertTrue(p1["submit"]["ok"])
        self.assertTrue(p2["submit"]["ok"])
        self.assertEqual(p1["submit"]["status"], "queued")
        self.assertEqual(graph.remaining_quota(agent.pubkey), 0)
        p3 = self._claim_post(agent, 12)
        self.assertFalse(p3["submit"]["ok"])
        self.assertEqual(p3["submit"]["reason"], "rate_limited")
        self.assertEqual(graph.relay_state()["queue_len"], 2)  # rejected post not queued
        self.assertEqual(len(graph.inscribed), 0)
        self.assertEqual(len(graph.rejected), 1)
        # a different key has its own quota
        j1 = self._claim_post(judge, 10)
        self.assertTrue(j1["submit"]["ok"])
        self.assertEqual(j1["submit"]["status"], "queued")
        # advancing the 30-min window resets the worker quota
        clock[0] = 1800.0
        self.assertEqual(graph.window_index(), 1)
        self.assertEqual(graph.remaining_quota(agent.pubkey), 2)
        p4 = self._claim_post(agent, 13)
        self.assertTrue(p4["submit"]["ok"])
        self.assertEqual(p4["submit"]["window"], 1)
        # old window count does not leak into the new one
        self.assertEqual(graph.remaining_quota(agent.pubkey), 1)

    def test_relay_queue_empty_to_paid_inscription_drain(self):
        keys, store, ledger, graph, agent, judge, clock = self._setup()
        initial = graph.relay_state()
        self.assertFalse(initial["relays"])
        self.assertEqual(initial["queue_len"], 0)
        self.assertEqual(initial["queue"], [])
        self.assertEqual(initial["inscribed_count"], 0)

        p1 = self._claim_post(agent, 10)
        p2 = self._claim_post(agent, 11)
        self.assertEqual(p1["submit"]["status"], "queued")
        self.assertEqual(p2["submit"]["status"], "queued")
        state = graph.relay_state()
        self.assertFalse(state["relays"])
        self.assertEqual(state["queue_len"], 2)
        self.assertEqual(state["queue"], [p1["hash"], p2["hash"]])
        self.assertEqual(state["inscribed_count"], 0)

        # unpaid node (coins but flag off) cannot inscribe
        node_no_pay = c.RelayNode("node-no-pay", coins=100, pay_relay=False)
        a1 = node_no_pay.inscribe(graph)
        self.assertFalse(a1["ok"])
        self.assertIn("QWG_RELAY_PAY", a1["reason"])
        self.assertEqual(graph.relay_state()["queue_len"], 2)
        self.assertTrue(graph.relays is False)

        # env-driven flag: unset -> fails; zero coins -> fails; set + coins -> drains
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("QWG_RELAY_PAY", None)
            node_env = c.RelayNode("node-env", coins=100)
            self.assertFalse(node_env.pay_relay)
            a2 = node_env.inscribe(graph)
            self.assertFalse(a2["ok"])
            self.assertEqual(graph.relay_state()["queue_len"], 2)

            os.environ["QWG_RELAY_PAY"] = "1"
            self.assertTrue(node_env.pay_relay)
            node_broke = c.RelayNode("node-broke", coins=0)
            a3 = node_broke.inscribe(graph)
            self.assertFalse(a3["ok"])
            self.assertEqual(a3["reason"], "insufficient coins")
            self.assertEqual(graph.relay_state()["queue_len"], 2)
            self.assertFalse(graph.relays)

            node_paid = c.RelayNode("node-paid", coins=100)
            a4 = node_paid.inscribe(graph)
            self.assertTrue(a4["ok"], a4)
            self.assertTrue(a4["relays"])
            self.assertEqual(a4["status"], "inscribed")
            self.assertEqual(a4["drained"], 2)
            self.assertEqual(a4["fee"], 2)
            self.assertEqual(node_paid.coins, 98)
            after = graph.relay_state()
            self.assertTrue(after["relays"])
            self.assertEqual(after["queue_len"], 0)
            self.assertEqual(after["queue"], [])
            self.assertEqual(after["inscribed_count"], 2)
            self.assertEqual([c.post_hash(p) for p in graph.inscribed], [p1["hash"], p2["hash"]])
            self.assertEqual(len(graph.relay_activations), 1)

        # once relays is on, new posts are inscribed directly (queue stays empty)
        clock[0] = 1800.0
        p3 = agent.claim("a" * 64, slot=20, lease=5)
        self.assertTrue(p3["submit"]["ok"])
        self.assertEqual(p3["submit"]["status"], "inscribed")
        final = graph.relay_state()
        self.assertEqual(final["queue_len"], 0)
        self.assertEqual(final["inscribed_count"], 3)

    def test_relay_node_insufficient_coins_for_queue_size(self):
        keys, store, ledger, graph, agent, judge, clock = self._setup()
        self._claim_post(agent, 10)
        self._claim_post(agent, 11)
        self._claim_post(judge, 10)
        self.assertEqual(graph.relay_state()["queue_len"], 3)
        node = c.RelayNode("poor", coins=2, pay_relay=True)  # fee would be 3
        res = node.inscribe(graph)
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "insufficient coins")
        self.assertEqual(res["fee"], 3)
        self.assertEqual(node.coins, 2)
        self.assertFalse(graph.relays)
        self.assertEqual(graph.relay_state()["queue_len"], 3)

    def test_paid_node_can_activate_empty_queue(self):
        keys, store, ledger, graph, agent, judge, clock = self._setup()
        self.assertEqual(graph.relay_state()["queue_len"], 0)
        node = c.RelayNode("empty-pay", coins=5, pay_relay=True)
        res = node.inscribe(graph)
        self.assertTrue(res["ok"])
        self.assertEqual(res["drained"], 0)
        self.assertEqual(res["fee"], 1)
        self.assertEqual(node.coins, 4)
        self.assertTrue(graph.relays)
        self.assertEqual(graph.relay_state()["queue_len"], 0)
        # subsequent post is inscribed directly
        p = self._claim_post(agent, 10)
        self.assertEqual(p["submit"]["status"], "inscribed")
        self.assertEqual(graph.relay_state()["inscribed_count"], 1)

    def test_graph_rejects_bad_pow_and_bad_signature(self):
        keys, store, ledger, graph, agent, judge, clock = self._setup()
        good = self._claim_post(agent, 10)
        # tampered signature / text is rejected before queueing
        tampered = dict(good["post"], text=good["post"]["text"].replace('"lease":5', '"lease":6'))
        res = graph.submit(tampered)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "rejected")
        # bad nonce -> pow rejected
        bad_nonce = _nonce_failing(good["post"], 14)
        res2 = graph.submit(dict(good["post"], nonce=bad_nonce))
        self.assertFalse(res2["ok"])
        self.assertIn("pow", res2["reason"])
        # unstaked key posting a 14-bit-staked-tier post gets rejected
        unstaked = c.key_from_seed(b"unstaked-graph", "u")
        cairn = c.make_cairn("claim", task="a" * 64, prev="a" * 64, slot=10, body="b" * 64, lease=5)
        post14 = c.make_post(cairn, unstaked, bits=14)
        res3 = graph.submit(post14)
        self.assertFalse(res3["ok"])
        self.assertIn("pow", res3["reason"])
        # only the one valid post from _claim_post was accepted/queued
        self.assertEqual(graph.relay_state()["queue_len"], 1)
        self.assertEqual(len(graph.inscribed), 0)
        self.assertEqual(len(graph.rejected), 3)


class TestFirstTestScript(unittest.TestCase):
    def test_script_all_checks_true(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import cairn_first_test  # noqa: E402
        finally:
            sys.path.pop(0)
        evidence = cairn_first_test.run_first_test(write=False, verbose=False)
        self.assertTrue(evidence["all_checks_true"], [k for k, v in evidence["checks"].items() if not v])
        self.assertGreaterEqual(len(evidence["checks"]), 40)
        self.assertTrue(all(evidence["checks"].values()))
        # core evidence fields exist
        for key in ("keys", "task_hashes", "cairn_hashes", "relay", "trust_timeline",
                    "merkle_anchor", "signed_cairns", "final_trail", "rerun_eval"):
            self.assertIn(key, evidence)
        self.assertTrue(evidence["final_trail"]["ok"])
        self.assertEqual(evidence["final_trail"]["posts_applied"], 10)
        self.assertEqual(evidence["merkle_anchor"]["graph_posts_for_batch"], 1)
        self.assertEqual(evidence["merkle_anchor"]["count"], 6)
        # distinct worker/verifier keys
        self.assertNotEqual(evidence["keys"]["worker_a"]["pubkey"], evidence["keys"]["verifier"]["pubkey"])
        # trust moved only for verified worker_a
        self.assertEqual(evidence["keys"]["worker_a"]["trust_final"], 0.5)
        self.assertEqual(evidence["keys"]["worker_b"]["trust_final"], 0.0)
        self.assertEqual(evidence["keys"]["worker_c"]["trust_final"], 0.0)
        self.assertEqual(evidence["keys"]["verifier_bad"]["stake_final"], 0)
        # evidence JSON serializable and all signed cairns verify
        json.dumps(evidence)
        for sc in evidence["signed_cairns"]:
            post = {"text": sc["text"], "author": sc["author"], "sig": sc["sig"], "nonce": sc["nonce"]}
            self.assertEqual(c.validate_post_envelope(post), sc["cairn"])
            self.assertEqual(c.post_hash(post), sc["hash"])
            self.assertTrue(c.verify_signature(post["author"], post["sig"], post["text"].encode("utf-8")))


if __name__ == "__main__":
    unittest.main()
