"""Tests for swarm/graph_bus.py — REBUILD v2 step 2 (qwencoin graph as cairn bus).

Run:  /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_graph_bus -v
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm import graph_bus as gb  # noqa: E402

DEMO_JSON = ROOT / "results" / "graph_bus_demo.json"
DEMO_SCRIPT = ROOT / "scripts" / "graph_bus_demo.py"

K_WORKER = gb.key_from_seed("w25-test/worker", "worker")
K_VERIFY = gb.key_from_seed("w25-test/verifier", "verifier")
K_VERIFY2 = gb.key_from_seed("w25-test/verifier2", "verifier2")
K_VERIFY3 = gb.key_from_seed("w25-test/verifier3", "verifier3")
K_ANON = gb.key_from_seed("w25-test/anon", "anon")
K_OLD = gb.key_from_seed("w25-test/old", "old")


# --------------------------------------------------------------------------
# Direct BusState helpers (no PoW needed)
# --------------------------------------------------------------------------


def new_state(registry=(), k=gb.K_RETRACT, min_bond=gb.MIN_BOND, alpha=gb.TRUST_ALPHA):
    store = gb.ContentStore()
    ledger = gb.VerifierBondLedger()
    reg = set(registry)
    state = gb.BusState(registry=reg, ledger=ledger, store=store, k=k, min_bond=min_bond, alpha=alpha)
    return state, store, ledger, reg


def apply_bond(state, store, pubkey, amount=gb.MIN_BOND, slot=100):
    payload = {"schema": gb.BOND_SCHEMA, "verifier": pubkey, "amount": amount}
    body = store.put(payload)
    cairn = gb.make_cairn("bond", task=body, prev=gb.ZERO_HASH, slot=slot, body=body)
    rec = state.process(cairn, gb.cairn_hash(cairn, pubkey), pubkey)
    return rec, cairn


def apply_claim_result(state, store, worker, task=None, eval_set=None, result_value=0.9, slot=100, lease=10):
    task = task or gb.sha256_hex(b"task-spec")
    eval_set = eval_set or gb.sha256_hex(b"eval-set")
    claim_body = store.put({"schema": gb.CLAIM_SCHEMA, "agent": worker, "lease": lease, "slot": slot})
    claim = gb.make_cairn("claim", task=task, prev=task, slot=slot, body=claim_body, lease=lease)
    rec_claim = state.process(claim, gb.cairn_hash(claim, worker), worker)
    claim_h = gb.cairn_hash(claim, worker)
    result_body = store.put(
        {"schema": gb.RESULT_SCHEMA, "task": task, "claim": claim_h, "eval_set": eval_set, "value": result_value}
    )
    result = gb.make_cairn(
        "result",
        task=task,
        prev=claim_h,
        slot=slot,
        body=result_body,
        score=gb.make_score(result_value, eval_set),
    )
    rec_result = state.process(result, gb.cairn_hash(result, worker), worker)
    return {
        "task": task,
        "eval_set": eval_set,
        "claim": claim,
        "claim_hash": claim_h,
        "result": result,
        "result_hash": gb.cairn_hash(result, worker),
        "rec_claim": rec_claim,
        "rec_result": rec_result,
    }


def apply_verify(state, store, verifier, ctx, value=0.8, eval_set=None, slot=100, prev=None):
    eval_set = eval_set or ctx["eval_set"]
    payload = store.put({"schema": gb.VERIFY_SCHEMA, "task": ctx["task"], "result": ctx["result_hash"]})
    cairn = gb.make_cairn(
        "verify",
        task=ctx["task"],
        prev=prev or ctx["result_hash"],
        slot=slot,
        body=payload,
        score=gb.make_score(value, eval_set),
    )
    h = gb.cairn_hash(cairn, verifier)
    rec = state.process(cairn, h, verifier)
    return rec, cairn, h


def apply_retract(
    state, store, author, ctx, verify_hash, recomputed=0.9, prev=None, eval_set=None, slot=100, reason=""
):
    eval_set = eval_set or ctx["eval_set"]
    payload = {
        "schema": gb.DISPUTE_SCHEMA,
        "retract_of": verify_hash,
        "recomputed_score": recomputed,
        "eval_set": eval_set,
    }
    if reason:
        payload["reason"] = reason
    body = store.put(payload)
    cairn = gb.make_cairn(
        "retract", task=ctx["task"], prev=prev or verify_hash, slot=slot, body=body
    )
    h = gb.cairn_hash(cairn, author)
    rec = state.process(cairn, h, author)
    return rec, cairn, h


def raw_inscribe(graph, text, key, bits=4):
    post = gb.make_post(text, key, bits)
    graph.posts.append(post)
    graph._inscribed_hashes.add(gb.post_hash(post))
    return post


# --------------------------------------------------------------------------
# 1. Schema / codec
# --------------------------------------------------------------------------


class TestSchemaAndCodec(unittest.TestCase):
    def test_canonical_json_and_hash_stable(self):
        a = {"b": 1, "a": [1, 2], "c": "x"}
        b = {"a": [1, 2], "c": "x", "b": 1}
        self.assertEqual(gb.canonical_json(a), gb.canonical_json(b))
        self.assertEqual(gb.canonical_json(a), b'{"a":[1,2],"b":1,"c":"x"}')
        self.assertEqual(gb.content_hash(a), gb.content_hash(b))

    def test_valid_kinds_roundtrip(self):
        h = gb.sha256_hex(b"x")
        s = gb.make_score(0.5, h)
        self.assertEqual(gb.make_cairn("claim", h, h, 1, h, lease=5)["lease"], 5)
        self.assertEqual(gb.make_cairn("result", h, h, 1, h, score=s)["score"], s)
        self.assertEqual(gb.make_cairn("verify", h, h, 1, h, score=s)["score"], s)
        self.assertEqual(gb.make_cairn("handoff", h, h, 1, h)["kind"], "handoff")
        self.assertEqual(gb.make_cairn("retract", h, h, 1, h)["kind"], "retract")
        self.assertEqual(gb.make_cairn("bond", h, gb.ZERO_HASH, 1, h)["kind"], "bond")
        for kind in gb.KINDS:
            self.assertIn(kind, gb.KINDS)

    def test_wrong_schema_rejected(self):
        h = gb.sha256_hex(b"x")
        for schema in ("qwg/cairn/0", "qwg/cairn/2", "", None, 1):
            c = gb.make_cairn("handoff", h, h, 1, h)
            c["schema"] = schema
            with self.assertRaises(gb.SchemaError):
                gb.validate_cairn_schema(c)

    def test_missing_and_extra_fields_rejected(self):
        h = gb.sha256_hex(b"x")
        base = gb.make_cairn("handoff", h, h, 1, h)
        for f in ("schema", "kind", "task", "prev", "slot", "body"):
            c = dict(base)
            del c[f]
            with self.assertRaises(gb.SchemaError):
                gb.validate_cairn_schema(c)
        extra = dict(base)
        extra["note"] = "hi"
        with self.assertRaises(gb.SchemaError):
            gb.validate_cairn_schema(extra)

    def test_kind_field_restrictions(self):
        h = gb.sha256_hex(b"x")
        s = gb.make_score(0.5, h)
        # lease only on claim
        c = gb.make_cairn("verify", h, h, 1, h, score=s)
        c["lease"] = 5
        with self.assertRaises(gb.SchemaError):
            gb.validate_cairn_schema(c)
        # score only on result/verify
        c2 = gb.make_cairn("claim", h, h, 1, h, lease=5)
        c2["score"] = s
        with self.assertRaises(gb.SchemaError):
            gb.validate_cairn_schema(c2)
        # verify without score
        c3 = gb.make_cairn("handoff", h, h, 1, h)
        c3["kind"] = "verify"
        with self.assertRaises(gb.SchemaError):
            gb.validate_cairn_schema(c3)
        # result without score
        c4 = gb.make_cairn("handoff", h, h, 1, h)
        c4["kind"] = "result"
        with self.assertRaises(gb.SchemaError):
            gb.validate_cairn_schema(c4)
        # claim without lease
        c5 = gb.make_cairn("handoff", h, h, 1, h)
        c5["kind"] = "claim"
        with self.assertRaises(gb.SchemaError):
            gb.validate_cairn_schema(c5)

    def test_bad_hex_types_lease_score(self):
        h = gb.sha256_hex(b"x")
        base = gb.make_cairn("handoff", h, h, 1, h)

        def bad(**kw):
            c = dict(base)
            c.update(kw)
            return c

        for c in [
            bad(task="zz" * 32),
            bad(prev="abc"),
            bad(body="0" * 63),
            bad(slot=-1),
            bad(slot=True),
            bad(slot=1.5),
            bad(kind="bogus"),
        ]:
            with self.assertRaises(gb.SchemaError):
                gb.validate_cairn_schema(c)
        # lease
        claim = gb.make_cairn("claim", h, h, 1, h, lease=1)
        for lease in (0, -3, True, 1.5):
            c = dict(claim)
            c["lease"] = lease
            with self.assertRaises(gb.SchemaError):
                gb.validate_cairn_schema(c)
        # score
        for score in (
            {"value": float("nan"), "eval_set": h},
            {"value": float("inf"), "eval_set": h},
            {"value": True, "eval_set": h},
            {"value": 0.5},
            {"value": 0.5, "eval_set": h, "extra": 1},
            {"value": 0.5, "eval_set": "xy"},
        ):
            c = dict(base)
            c["kind"] = "verify"
            c["score"] = score
            with self.assertRaises(gb.SchemaError):
                gb.validate_cairn_schema(c)

    def test_parse_cairn_text_canonical_only(self):
        h = gb.sha256_hex(b"x")
        cairn = gb.make_cairn("handoff", h, h, 1, h)
        good = gb.canonical_json(cairn).decode()
        self.assertEqual(gb.parse_cairn_text(good), cairn)
        # non-canonical spacing/key order -> ignored
        self.assertIsNone(gb.parse_cairn_text(json.dumps(cairn)))
        self.assertIsNone(gb.parse_cairn_text(json.dumps(cairn, indent=1)))
        # plain social / legacy vouch / tip / wrong schema -> ignored
        self.assertIsNone(gb.parse_cairn_text("gm frens"))
        self.assertIsNone(
            gb.parse_cairn_text(json.dumps({"kind": "vouch", "score": {"value": 1.0, "eval_set": h}}))
        )
        self.assertIsNone(gb.parse_cairn_text(json.dumps({"kind": "tip", "amount": 5})))
        wrong = dict(cairn)
        wrong["schema"] = "qwg/cairn/0"
        self.assertIsNone(gb.parse_cairn_text(gb.canonical_json(wrong).decode()))
        wrong2 = dict(cairn)
        wrong2["schema"] = "qwg/cairn/0"
        wrong2["kind"] = "verify"
        wrong2["score"] = gb.make_score(1.0, h)
        self.assertIsNone(gb.parse_cairn_text(gb.canonical_json(wrong2).decode()))
        self.assertIsNone(gb.parse_cairn_text("[1,2,3]"))
        self.assertIsNone(gb.parse_cairn_text(None))
        # parse ignores schema-invalid JSON with the right schema
        invalid = dict(cairn)
        del invalid["body"]
        self.assertIsNone(gb.parse_cairn_text(gb.canonical_json(invalid).decode()))

    def test_content_store_roundtrip_and_missing(self):
        store = gb.ContentStore()
        payload = {"schema": "qwg/task/1", "spec": "x"}
        h = store.put(payload)
        self.assertEqual(h, gb.content_hash(payload))
        self.assertEqual(store.get(h), payload)
        self.assertTrue(store.has(h))
        self.assertEqual(len(store), 1)
        with self.assertRaises(KeyError):
            store.get("0" * 64)


# --------------------------------------------------------------------------
# 2. Keys, signatures, post envelope, text cap
# --------------------------------------------------------------------------


class TestKeysAndPosts(unittest.TestCase):
    def test_ed25519_sign_verify_roundtrip(self):
        sig = K_WORKER.sign(b"hello")
        self.assertTrue(gb.verify_signature(K_WORKER.pubkey_hex, sig, b"hello"))
        self.assertFalse(gb.verify_signature(K_WORKER.pubkey_hex, sig, b"hello!"))
        self.assertFalse(gb.verify_signature(K_ANON.pubkey_hex, sig, b"hello"))
        self.assertFalse(gb.verify_signature("nothex", sig, b"hello"))
        self.assertFalse(gb.verify_signature(K_WORKER.pubkey_hex, "00" * 64, b"hello"))
        self.assertFalse(gb.verify_signature(K_WORKER.pubkey_hex, "zz" * 64, b"hello"))

    def test_post_envelope_exact_keys_and_types(self):
        good = gb.make_post("hi", K_WORKER, 4)
        self.assertEqual(set(good), {"text", "author", "sig", "nonce"})
        gb.validate_post_envelope(good)
        for bad in [
            {**good, "extra": 1},
            {k: v for k, v in good.items() if k != "nonce"},
            {**good, "text": 123},
            {**good, "author": "abc"},
            {**good, "sig": "00" * 63},
            {**good, "nonce": -1},
            {**good, "nonce": True},
            "notadict",
        ]:
            with self.assertRaises(gb.PostError):
                gb.validate_post_envelope(bad)

    def test_make_and_verify_post_pow(self):
        post = gb.make_post("pow test", K_WORKER, 8)
        gb.verify_post(post, 8)
        prefix = gb.pow_prefix(post["text"], post["author"], post["sig"])
        self.assertTrue(gb.check_pow(prefix, post["nonce"], 8))
        # find a nonce that fails 8 bits and check rejection
        bad_nonce = post["nonce"] + 1
        while gb.check_pow(prefix, bad_nonce, 8):
            bad_nonce += 1
        with self.assertRaises(gb.PowError):
            gb.verify_post({**post, "nonce": bad_nonce}, 8)
        # tampered text fails signature
        with self.assertRaises(gb.SignatureError):
            gb.verify_post({**post, "text": post["text"] + "!"}, 8)

    def test_text_cap_2000_bytes(self):
        ok_text = "a" * gb.MAX_TEXT_BYTES
        too_long = "a" * (gb.MAX_TEXT_BYTES + 1)
        post = {"text": ok_text, "author": K_WORKER.pubkey_hex, "sig": "00" * 64, "nonce": 0}
        gb.validate_post_envelope(post)
        bad = dict(post)
        bad["text"] = too_long
        with self.assertRaises(gb.PostError):
            gb.validate_post_envelope(bad)
        with self.assertRaises(gb.PostError):
            gb.make_post(too_long, K_WORKER, 4)
        graph = gb.MockQwencoinGraph()
        p_ok = graph.seed_legacy(ok_text, K_OLD, bits=4, reason="cap")
        self.assertEqual(len(p_ok["text"].encode("utf-8")), 2000)
        with self.assertRaises(gb.PostError):
            graph.seed_legacy(too_long, K_OLD, bits=4, reason="cap")
        # multi-byte utf-8 counted in bytes, not chars
        multibyte = "é" * 1001  # 2002 bytes
        bad["text"] = multibyte
        with self.assertRaises(gb.PostError):
            gb.validate_post_envelope(bad)


# --------------------------------------------------------------------------
# 3. PoW tiers + key classes + bond cairn
# --------------------------------------------------------------------------


class TestPowTiersAndKeyClasses(unittest.TestCase):
    def test_pow_bits_table(self):
        self.assertEqual(gb.POW_BITS, {"anonymous": 20, "staked_anonymous": 14, "swarm": 8})

    def test_anonymous_post_needs_20_bits(self):
        clock = gb.FakeClock()
        bus = gb.GraphBus(clock=clock)
        for bits in (4, 8, 14, 19):
            post = gb.make_post(f"low {bits}", K_ANON, bits)
            with self.assertRaises(gb.PowError):
                bus.graph.submit(post)
        self.assertEqual(len(bus.graph.relay_queue), 0)
        post = gb.make_post("valid anon", K_ANON, 20)
        bus.graph.submit(post)
        self.assertEqual(len(bus.graph.relay_queue), 1)

    def test_legacy_staked_tier_14_bits_never_bonds(self):
        clock = gb.FakeClock()
        bus = gb.GraphBus(clock=clock)
        bus.ledger.credit_legacy_stake(K_ANON.pubkey_hex, 500)
        self.assertEqual(bus.class_of(K_ANON.pubkey_hex), "staked_anonymous")
        self.assertEqual(bus.ledger.bonded(K_ANON.pubkey_hex), 0)
        low = gb.make_post("too low", K_ANON, 8)
        with self.assertRaises(gb.PowError):
            bus.graph.submit(low)
        post = gb.make_post("staked anon 14 bits", K_ANON, 14)
        bus.graph.submit(post)
        self.assertEqual(len(bus.graph.relay_queue), 1)

    def test_swarm_class_requires_registry_and_fresh_bond_cairn(self):
        clock = gb.FakeClock()
        bus = gb.GraphBus(registry={K_VERIFY.pubkey_hex}, clock=clock)
        # registry alone is not enough
        self.assertEqual(bus.class_of(K_VERIFY.pubkey_hex), "anonymous")
        # pre-schema stake never becomes a bond
        bus.ledger.credit_legacy_stake(K_VERIFY.pubkey_hex, 500)
        self.assertEqual(bus.ledger.bonded(K_VERIFY.pubkey_hex), 0)
        self.assertEqual(bus.class_of(K_VERIFY.pubkey_hex), "staked_anonymous")
        # a queued bond cairn does not bond until inscribed
        bond_post = bus.post_bond(K_VERIFY, 100, slot=10)
        self.assertEqual(bus.ledger.bonded(K_VERIFY.pubkey_hex), 0)
        self.assertEqual(bus.class_of(K_VERIFY.pubkey_hex), "staked_anonymous")
        relay = gb.RelayNode(coins=5, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"})
        bus.pump(relay)
        self.assertEqual(bus.ledger.bonded(K_VERIFY.pubkey_hex), 100)
        self.assertEqual(bus.class_of(K_VERIFY.pubkey_hex), "swarm")
        bond_h = gb.cairn_hash_of_post(bond_post)
        self.assertEqual(bus.ledger.bond_cairns[bond_h], K_VERIFY.pubkey_hex)

    def test_swarm_key_8_bits(self):
        clock = gb.FakeClock()
        bus = gb.GraphBus(registry={K_VERIFY.pubkey_hex}, clock=clock)
        bus.post_bond(K_VERIFY, 100, slot=10)
        bus.pump(gb.RelayNode(coins=5, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}))
        self.assertEqual(bus.class_of(K_VERIFY.pubkey_hex), "swarm")
        self.assertEqual(bus.pow_bits_for(K_VERIFY.pubkey_hex), 8)
        low = gb.make_post("swarm too low", K_VERIFY, 4)
        with self.assertRaises(gb.PowError):
            bus.graph.submit(low)
        post = gb.make_post("swarm 8 bits", K_VERIFY, 8)
        bus.graph.submit(post)
        self.assertEqual(len(bus.graph.relay_queue), 1)

    def test_bond_cairn_must_be_in_registry(self):
        state, store, ledger, _ = new_state(registry=())
        rec, _ = apply_bond(state, store, K_VERIFY.pubkey_hex)
        self.assertEqual(rec["status"], "ignored")
        self.assertEqual(rec["reason"], "not_in_swarm_registry")
        self.assertEqual(ledger.bonded(K_VERIFY.pubkey_hex), 0)

    def test_malformed_bond_cairns_do_not_bond(self):
        state, store, ledger, _ = new_state(registry={K_VERIFY.pubkey_hex})
        cases = [
            ({"schema": gb.BOND_SCHEMA, "verifier": K_ANON.pubkey_hex, "amount": 100}, K_VERIFY.pubkey_hex, "bond_verifier_mismatch"),
            ({"schema": gb.BOND_SCHEMA, "verifier": K_VERIFY.pubkey_hex, "amount": 0}, K_VERIFY.pubkey_hex, "bad_bond_amount"),
            ({"schema": gb.BOND_SCHEMA, "verifier": K_VERIFY.pubkey_hex, "amount": True}, K_VERIFY.pubkey_hex, "bad_bond_amount"),
            ({"schema": "qwg/bond/0", "verifier": K_VERIFY.pubkey_hex, "amount": 100}, K_VERIFY.pubkey_hex, "bad_bond_schema"),
            ({"schema": gb.BOND_SCHEMA, "verifier": K_VERIFY.pubkey_hex, "amount": 100, "x": 1}, K_VERIFY.pubkey_hex, "bad_bond_fields"),
        ]
        for payload, author, reason in cases:
            body = store.put(payload)
            cairn = gb.make_cairn("bond", task=body, prev=gb.ZERO_HASH, slot=1, body=body)
            rec = state.process(cairn, gb.cairn_hash(cairn, author), author)
            self.assertEqual(rec["status"], "ignored")
            self.assertEqual(rec["reason"], reason)
        # non-genesis prev rejected
        body = store.put({"schema": gb.BOND_SCHEMA, "verifier": K_VERIFY.pubkey_hex, "amount": 100})
        cairn = gb.make_cairn("bond", task=body, prev="11" * 32, slot=1, body=body)
        rec = state.process(cairn, gb.cairn_hash(cairn, K_VERIFY.pubkey_hex), K_VERIFY.pubkey_hex)
        self.assertEqual(rec["reason"], "bond_prev_not_genesis")
        # missing payload rejected
        cairn = gb.make_cairn("bond", task="22" * 32, prev=gb.ZERO_HASH, slot=1, body="22" * 32)
        rec = state.process(cairn, gb.cairn_hash(cairn, K_VERIFY.pubkey_hex), K_VERIFY.pubkey_hex)
        self.assertEqual(rec["reason"], "payload_missing")
        self.assertEqual(ledger.bonded(K_VERIFY.pubkey_hex), 0)


# --------------------------------------------------------------------------
# 4. Rate limits / burst
# --------------------------------------------------------------------------


class TestRateLimit(unittest.TestCase):
    def test_anonymous_two_posts_per_30min_and_refill(self):
        limiter = gb.RateLimiter()
        self.assertTrue(limiter.allow("anonA", "anonymous", 0.0))
        self.assertTrue(limiter.allow("anonA", "anonymous", 0.0))
        self.assertFalse(limiter.allow("anonA", "anonymous", 10.0))
        self.assertFalse(limiter.allow("anonA", "anonymous", 1799.0))
        self.assertTrue(limiter.allow("anonA", "anonymous", 1801.0))
        # staked_anonymous keeps the same 2/30min cap
        self.assertTrue(limiter.allow("saA", "staked_anonymous", 0.0))
        self.assertTrue(limiter.allow("saA", "staked_anonymous", 0.0))
        self.assertFalse(limiter.allow("saA", "staked_anonymous", 0.0))
        # independent per key
        self.assertTrue(limiter.allow("anonB", "anonymous", 0.0))

    def test_swarm_token_bucket_60_burst_and_refill(self):
        limiter = gb.RateLimiter()
        self.assertEqual(limiter.swarm_burst, 60)
        allowed = sum(1 for _ in range(60) if limiter.allow("sw1", "swarm", 100.0))
        self.assertEqual(allowed, 60)
        self.assertFalse(limiter.allow("sw1", "swarm", 100.0))
        self.assertFalse(limiter.allow("sw1", "swarm", 100.9))
        self.assertTrue(limiter.allow("sw1", "swarm", 101.0))
        self.assertFalse(limiter.allow("sw1", "swarm", 101.0))
        # 60s later the bucket is full again
        allowed_again = sum(1 for _ in range(60) if limiter.allow("sw1", "swarm", 161.0))
        self.assertEqual(allowed_again, 60)
        self.assertFalse(limiter.allow("sw1", "swarm", 161.0))

    def test_swarm_bucket_independent_per_key(self):
        limiter = gb.RateLimiter()
        for _ in range(60):
            self.assertTrue(limiter.allow("sw1", "swarm", 0.0))
        self.assertFalse(limiter.allow("sw1", "swarm", 0.0))
        self.assertTrue(limiter.allow("sw2", "swarm", 0.0))
        self.assertEqual(limiter.remaining_swarm_tokens("sw1", 0.0), 0.0)
        self.assertEqual(limiter.remaining_swarm_tokens("sw2", 0.0), 59.0)

    def test_graph_rate_limit_2_per_window_and_refill(self):
        clock = gb.FakeClock()
        bus = gb.GraphBus(clock=clock)
        bus.ledger.credit_legacy_stake(K_ANON.pubkey_hex, 500)  # 14-bit tier, same 2/window cap
        bus.post_text(K_ANON, "one")
        bus.post_text(K_ANON, "two")
        with self.assertRaises(gb.RateLimitError):
            bus.post_text(K_ANON, "three")
        self.assertEqual(len(bus.graph.relay_queue), 2)
        clock.advance(gb.ANON_WINDOW_SECONDS + 1)
        bus.post_text(K_ANON, "four")
        self.assertEqual(len(bus.graph.relay_queue), 3)

    def test_graph_swarm_burst_60_per_min(self):
        clock = gb.FakeClock()
        bus = gb.GraphBus(registry={K_VERIFY.pubkey_hex}, clock=clock)
        bus.post_bond(K_VERIFY, 100, slot=1)
        bus.pump(gb.RelayNode(coins=5, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}))
        self.assertEqual(bus.class_of(K_VERIFY.pubkey_hex), "swarm")
        for i in range(gb.SWARM_BURST):
            bus.post_text(K_VERIFY, f"swarm post {i}")
        with self.assertRaises(gb.RateLimitError):
            bus.post_text(K_VERIFY, "burst 61")
        clock.advance(1.0)
        bus.post_text(K_VERIFY, "after 1s refill")
        self.assertEqual(len(bus.graph.relay_queue), 61)


# --------------------------------------------------------------------------
# 5. Relay queue
# --------------------------------------------------------------------------


class TestRelay(unittest.TestCase):
    def _bus_with_posts(self, n=3):
        """Mini bus with one inscribed bond cairn and `n` swarm posts queued."""
        clock = gb.FakeClock()
        key = gb.key_from_seed("w25-test/relay-staked", "relay")
        bus = gb.GraphBus(registry={key.pubkey_hex}, clock=clock)
        bus.ledger.credit_legacy_stake(key.pubkey_hex, 500)  # 14-bit bond post (cheap test PoW)
        bus.post_bond(key, 100, slot=1)
        bus.pump(gb.RelayNode(coins=1, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}))
        self.assertEqual(bus.class_of(key.pubkey_hex), "swarm")
        self.assertEqual(len(bus.graph.posts), 1)
        bus.graph.relays = False  # reset relay advertisement for the drain tests below
        for i in range(n):
            bus.post_text(key, f"queued-{i}")
        return bus, key, clock

    def test_relay_env_flags_matrix(self):
        bus, _, _ = self._bus_with_posts(3)
        self.assertEqual(bus.graph.relays, False)
        for env, coins in [
            ({}, 100),
            ({"QWG_RELAY": "1"}, 100),
            ({"QWG_RELAY_PAY": "1"}, 100),
            ({"QWG_RELAY": "0", "QWG_RELAY_PAY": "1"}, 100),
            ({"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}, 0),
        ]:
            node = gb.RelayNode(coins=coins, env=env)
            self.assertEqual(node.drain(bus.graph), [], msg=f"env={env} coins={coins}")
            self.assertEqual(len(bus.graph.relay_queue), 3)
            self.assertEqual(len(bus.graph.posts), 1)  # only the earlier bond cairn
        # wrong type "true" instead of "1" does not count
        self.assertEqual(gb.RelayNode(coins=10, env={"QWG_RELAY": "true", "QWG_RELAY_PAY": "1"}).drain(bus.graph), [])
        self.assertEqual(len(bus.graph.relay_queue), 3)

    def test_paid_relay_drains_fifo_debits_coins(self):
        bus, _, _ = self._bus_with_posts(3)
        paid = gb.RelayNode(coins=5, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}, graph=bus.graph)
        self.assertTrue(paid.relays and paid.pays and paid.can_drain())
        self.assertTrue(bus.graph.relays)
        drained = paid.drain(bus.graph)
        self.assertEqual(len(drained), 3)
        self.assertEqual([p["text"] for p in bus.graph.posts][-3:], ["queued-0", "queued-1", "queued-2"])
        self.assertEqual(len(bus.graph.posts), 4)
        self.assertEqual(bus.graph.relay_queue, [])
        self.assertEqual(paid.coins, 5 - 3 * gb.RELAY_FEE)
        self.assertEqual(paid.spent, 3 * gb.RELAY_FEE)
        self.assertEqual(paid.inscribed_count, 3)
        # second drain with empty queue is a no-op
        self.assertEqual(paid.drain(bus.graph), [])

    def test_partial_drain_when_coins_run_out(self):
        bus, _, _ = self._bus_with_posts(3)
        paid = gb.RelayNode(coins=2, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"})
        drained = paid.drain(bus.graph)
        self.assertEqual(len(drained), 2)
        self.assertEqual(paid.coins, 0)
        self.assertEqual(len(bus.graph.relay_queue), 1)
        self.assertEqual(len(bus.graph.posts), 3)  # bond + 2 drained

    def test_relay_reads_os_environ_by_default(self):
        with mock.patch.dict(os.environ, {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}, clear=False):
            node = gb.RelayNode(coins=10)
            self.assertTrue(node.relays and node.pays and node.can_drain())
        with mock.patch.dict(os.environ, {}, clear=True):
            node2 = gb.RelayNode(coins=10)
            self.assertFalse(node2.relays)
            self.assertFalse(node2.can_drain())

    def test_queued_posts_invisible_to_f_until_drained(self):
        bus, _, _ = self._bus_with_posts(2)
        before = bus.f_read()
        self.assertEqual(before["counts"]["inscribed_posts"], 1)  # bond cairn only
        self.assertEqual(before["counts"]["cairn_posts"], 1)
        self.assertEqual(before["counts"]["non_cairn_ignored"], 0)
        bus.pump(gb.RelayNode(coins=5, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}))
        after = bus.f_read()
        self.assertEqual(after["counts"]["inscribed_posts"], 3)  # bond + 2 queued
        self.assertEqual(after["counts"]["cairn_posts"], 1)
        self.assertEqual(after["counts"]["non_cairn_ignored"], 2)

    def test_duplicate_post_rejected(self):
        bus, _, _ = self._bus_with_posts(1)
        queued = bus.graph.relay_queue[0]
        with self.assertRaises(gb.PostError):
            bus.graph.submit(queued)
        # after inscription still duplicate
        bus.pump(gb.RelayNode(coins=5, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}))
        with self.assertRaises(gb.PostError):
            bus.graph.submit(queued)


# --------------------------------------------------------------------------
# 6. Bus state machine: bonds, verify evidence, retracts, slashing
# --------------------------------------------------------------------------


class TestBusStateMachine(unittest.TestCase):
    def _setup_bonded(self, *verifier_keys, worker_key=K_WORKER):
        reg = {k.pubkey_hex for k in verifier_keys}
        state, store, ledger, _ = new_state(registry=reg)
        for k in verifier_keys:
            rec, _ = apply_bond(state, store, k.pubkey_hex)
            self.assertEqual(rec["status"], "accepted", msg=rec)
        ctx = apply_claim_result(state, store, worker_key.pubkey_hex)
        self.assertEqual(ctx["rec_claim"]["status"], "accepted")
        self.assertEqual(ctx["rec_result"]["status"], "accepted")
        return state, store, ledger, ctx

    def test_claim_requires_prev_eq_task(self):
        state, store, ledger, _ = new_state()
        task = gb.sha256_hex(b"task")
        body = store.put({"schema": gb.CLAIM_SCHEMA})
        bad = gb.make_cairn("claim", task=task, prev="11" * 32, slot=1, body=body, lease=5)
        rec = state.process(bad, gb.cairn_hash(bad, K_WORKER.pubkey_hex), K_WORKER.pubkey_hex)
        self.assertEqual(rec["status"], "ignored")
        self.assertEqual(rec["reason"], "claim_prev_not_task")
        good = gb.make_cairn("claim", task=task, prev=task, slot=1, body=body, lease=5)
        rec = state.process(good, gb.cairn_hash(good, K_WORKER.pubkey_hex), K_WORKER.pubkey_hex)
        self.assertEqual(rec["status"], "accepted")
        self.assertIn(gb.cairn_hash(good, K_WORKER.pubkey_hex), state.claims)

    def test_result_requires_claim_and_same_worker(self):
        state, store, _, _ = new_state()
        task = gb.sha256_hex(b"task")
        eval_set = gb.sha256_hex(b"eval")
        body = store.put({"schema": gb.RESULT_SCHEMA})
        # no claim yet
        orphan = gb.make_cairn(
            "result", task=task, prev="11" * 32, slot=1, body=body, score=gb.make_score(0.5, eval_set)
        )
        rec = state.process(orphan, gb.cairn_hash(orphan, K_WORKER.pubkey_hex), K_WORKER.pubkey_hex)
        self.assertEqual(rec["reason"], "result_missing_claim")

        ctx = apply_claim_result(state, store, K_WORKER.pubkey_hex, task=task, eval_set=eval_set)
        # another key cannot answer the claim with a result
        body2 = store.put({"schema": gb.RESULT_SCHEMA, "other": True})
        stolen = gb.make_cairn(
            "result",
            task=task,
            prev=ctx["claim_hash"],
            slot=1,
            body=body2,
            score=gb.make_score(0.5, eval_set),
        )
        rec = state.process(stolen, gb.cairn_hash(stolen, K_ANON.pubkey_hex), K_ANON.pubkey_hex)
        self.assertEqual(rec["status"], "ignored")
        self.assertEqual(rec["reason"], "result_not_by_claimer")

    def test_verify_accepts_and_moves_trust_ema(self):
        state, store, ledger, ctx = self._setup_bonded(K_VERIFY)
        self.assertEqual(state.trust(K_WORKER.pubkey_hex), 0.0)  # result alone counts nothing
        rec, cairn, vh = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.9)
        self.assertEqual(rec["status"], "accepted")
        self.assertAlmostEqual(state.trust(K_WORKER.pubkey_hex), 0.45, places=12)
        ev = state.verify_evidence()
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["verify"], vh)
        self.assertEqual(ev[0]["worker"], K_WORKER.pubkey_hex)
        self.assertEqual(ev[0]["verifier"], K_VERIFY.pubkey_hex)
        self.assertEqual(ev[0]["score"], 0.9)
        self.assertEqual(ev[0]["eval_set"], ctx["eval_set"])
        self.assertEqual(ev[0]["kind"], "verify")
        self.assertEqual(ev[0]["schema"], gb.SCHEMA)
        # second verify: EMA over accepted history (0.5*0.45 + 0.5*0.6 = 0.525)
        rec2, _, vh2 = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.6)
        self.assertEqual(rec2["status"], "accepted")
        self.assertAlmostEqual(state.trust(K_WORKER.pubkey_hex), 0.525, places=12)
        self.assertEqual(len(state.verify_evidence()), 2)

    def test_result_without_verify_counts_nothing(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY)
        self.assertEqual(state.verify_evidence(), [])
        self.assertEqual(state.trust_table(), {})
        self.assertEqual(state.trust(K_WORKER.pubkey_hex), 0.0)

    def test_worker_cannot_verify_own_result(self):
        # Worker is itself a bonded swarm verifier; still cannot verify its own result.
        reg = {K_WORKER.pubkey_hex, K_VERIFY.pubkey_hex}
        state, store, _, _ = new_state(registry=reg)
        apply_bond(state, store, K_WORKER.pubkey_hex)
        apply_bond(state, store, K_VERIFY.pubkey_hex)
        ctx = apply_claim_result(state, store, K_WORKER.pubkey_hex)
        rec, _, vh = apply_verify(state, store, K_WORKER.pubkey_hex, ctx, value=0.9)
        self.assertEqual(rec["status"], "ignored")
        self.assertEqual(rec["reason"], "self_verify")
        self.assertEqual(state.verify_evidence(), [])
        self.assertEqual(state.trust(K_WORKER.pubkey_hex), 0.0)
        # a different bonded key can verify
        rec2, _, _ = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.9)
        self.assertEqual(rec2["status"], "accepted")
        self.assertEqual(len(state.verify_evidence()), 1)

    def test_verify_requires_bonded_swarm_verifier(self):
        # unbonded anonymous verifier
        state, store, _, _ = new_state(registry={K_VERIFY.pubkey_hex})
        ctx = apply_claim_result(state, store, K_WORKER.pubkey_hex, result_value=0.9)
        rec, _, _ = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.90)
        self.assertEqual(rec["reason"], "verifier_not_staked")
        # legacy stake is not a bond
        state.ledger.credit_legacy_stake(K_VERIFY.pubkey_hex, 500)
        rec2, _, _ = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.91)
        self.assertEqual(rec2["reason"], "verifier_not_staked")
        # bond below min_bond is not enough
        recb, _ = apply_bond(state, store, K_VERIFY.pubkey_hex, amount=50)
        self.assertEqual(recb["status"], "accepted")
        self.assertEqual(state.classify(K_VERIFY.pubkey_hex), "staked_anonymous")
        rec3, _, _ = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.92)
        self.assertEqual(rec3["reason"], "verifier_not_staked")
        # a not-in-registry key cannot even bond
        rec4, _ = apply_bond(state, store, K_ANON.pubkey_hex, amount=100)
        self.assertEqual(rec4["reason"], "not_in_swarm_registry")
        self.assertEqual(state.verify_evidence(), [])

    def test_verify_eval_set_must_match_result(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY)
        other_eval = gb.sha256_hex(b"other-eval")
        rec, _, _ = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.9, eval_set=other_eval)
        self.assertEqual(rec["status"], "ignored")
        self.assertEqual(rec["reason"], "verify_eval_set_mismatch")
        self.assertEqual(state.verify_evidence(), [])

    def test_verify_missing_result_and_task_mismatch(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY)
        payload = store.put({"schema": gb.VERIFY_SCHEMA})
        orphan = gb.make_cairn(
            "verify",
            task=ctx["task"],
            prev="33" * 32,
            slot=1,
            body=payload,
            score=gb.make_score(0.9, ctx["eval_set"]),
        )
        rec = state.process(orphan, gb.cairn_hash(orphan, K_VERIFY.pubkey_hex), K_VERIFY.pubkey_hex)
        self.assertEqual(rec["reason"], "verify_missing_result")
        wrong_task = gb.make_cairn(
            "verify",
            task="44" * 32,
            prev=ctx["result_hash"],
            slot=1,
            body=payload,
            score=gb.make_score(0.9, ctx["eval_set"]),
        )
        rec2 = state.process(wrong_task, gb.cairn_hash(wrong_task, K_VERIFY.pubkey_hex), K_VERIFY.pubkey_hex)
        self.assertEqual(rec2["reason"], "verify_task_mismatch")

    def test_handoff_requires_known_prev(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY)
        body = store.put({"schema": gb.HANDOFF_SCHEMA})
        bad = gb.make_cairn("handoff", task=ctx["task"], prev="99" * 32, slot=2, body=body)
        rec = state.process(bad, gb.cairn_hash(bad, K_VERIFY.pubkey_hex), K_VERIFY.pubkey_hex)
        self.assertEqual(rec["reason"], "handoff_missing_prev")
        good = gb.make_cairn("handoff", task=ctx["task"], prev=ctx["result_hash"], slot=2, body=body)
        rec2 = state.process(good, gb.cairn_hash(good, K_VERIFY.pubkey_hex), K_VERIFY.pubkey_hex)
        self.assertEqual(rec2["status"], "accepted")

    def test_thread_prev_chain(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY)
        _, vcairn, vh = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.8)
        self.assertEqual(ctx["claim"]["prev"], ctx["task"])
        self.assertEqual(ctx["claim"]["task"], ctx["task"])
        self.assertEqual(ctx["result"]["prev"], ctx["claim_hash"])
        self.assertEqual(vcairn["prev"], ctx["result_hash"])
        self.assertEqual(vcairn["task"], ctx["task"])
        self.assertNotEqual(vh, ctx["result_hash"])

    def test_duplicate_cairn_ignored(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY)
        rec, cairn, vh = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.8)
        self.assertEqual(rec["status"], "accepted")
        again = state.process(cairn, vh, K_VERIFY.pubkey_hex)
        self.assertEqual(again["status"], "ignored")
        self.assertEqual(again["reason"], "duplicate")
        self.assertEqual(len(state.verify_evidence()), 1)

    # -- retract / slash ---------------------------------------------------

    def test_retract_requires_disproved_score(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY, K_VERIFY2)
        _, _, vh = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.8)
        # same score -> not disproved
        rec, _, _ = apply_retract(state, store, K_VERIFY2.pubkey_hex, ctx, vh, recomputed=0.8)
        self.assertEqual(rec["reason"], "verify_not_disproved")
        # eval-set mismatch on retract
        rec2, _, _ = apply_retract(
            state, store, K_VERIFY2.pubkey_hex, ctx, vh, recomputed=0.9, eval_set=gb.sha256_hex(b"other")
        )
        self.assertEqual(rec2["reason"], "retract_eval_set_mismatch")
        # retract of unknown verify
        rec3, _, _ = apply_retract(state, store, K_VERIFY2.pubkey_hex, ctx, "55" * 32, recomputed=0.9)
        self.assertEqual(rec3["reason"], "retract_missing_verify")
        # retract_of mismatch with prev verify
        wrong_payload = {
            "schema": gb.DISPUTE_SCHEMA,
            "retract_of": "66" * 32,
            "recomputed_score": 0.9,
            "eval_set": ctx["eval_set"],
        }
        body = store.put(wrong_payload)
        cairn = gb.make_cairn("retract", task=ctx["task"], prev=vh, slot=1, body=body)
        rec4 = state.process(cairn, gb.cairn_hash(cairn, K_VERIFY2.pubkey_hex), K_VERIFY2.pubkey_hex)
        self.assertEqual(rec4["reason"], "retract_target_mismatch")
        # nothing was upheld or slashed
        self.assertEqual(len(state.verify_evidence()), 1)
        self.assertEqual(state.ledger.bonded(K_VERIFY.pubkey_hex), 100)

    def test_retract_non_staked_supporter_does_not_count(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY)
        _, _, vh = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.8)
        rec, _, rh = apply_retract(state, store, K_ANON.pubkey_hex, ctx, vh, recomputed=0.9)
        self.assertEqual(rec["status"], "accepted")
        self.assertFalse(rec["upheld"])
        self.assertEqual(rec["supporters"], 0)
        self.assertFalse(state.retracts[vh]["upheld"])
        self.assertEqual(state.verify_evidence()[0]["verify"], vh)
        self.assertEqual(state.ledger.bonded(K_VERIFY.pubkey_hex), 100)
        # siding by another non-staked key still does not reach k=2
        rec2, _, _ = apply_retract(state, store, K_OLD.pubkey_hex, ctx, vh, recomputed=0.9, prev=rh)
        self.assertEqual(rec2["status"], "accepted")
        self.assertEqual(rec2["supporters"], 0)
        self.assertFalse(state.retracts[vh]["upheld"])

    def test_retract_by_bad_verifier_or_worker_does_not_count(self):
        reg = {K_WORKER.pubkey_hex, K_VERIFY.pubkey_hex, K_VERIFY2.pubkey_hex}
        state, store, _, _ = new_state(registry=reg)
        for pk in (K_WORKER.pubkey_hex, K_VERIFY.pubkey_hex, K_VERIFY2.pubkey_hex):
            apply_bond(state, store, pk)
        ctx = apply_claim_result(state, store, K_WORKER.pubkey_hex)
        _, _, vh = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.8)
        # bad verifier retracting its own verify does not count
        rec, _, rh = apply_retract(state, store, K_VERIFY.pubkey_hex, ctx, vh, recomputed=0.9)
        self.assertEqual(rec["status"], "accepted")
        self.assertEqual(rec["supporters"], 0)
        # the result's worker retracting does not count either
        rec2, _, _ = apply_retract(state, store, K_WORKER.pubkey_hex, ctx, vh, recomputed=0.9, prev=rh)
        self.assertEqual(rec2["supporters"], 0)
        self.assertFalse(state.retracts[vh]["upheld"])
        self.assertEqual(state.ledger.bonded(K_VERIFY.pubkey_hex), 100)

    def test_retract_same_supporter_not_counted_twice(self):
        state, store, _, ctx = self._setup_bonded(K_VERIFY, K_VERIFY2)
        _, _, vh = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.8)
        rec1, _, rh = apply_retract(state, store, K_VERIFY2.pubkey_hex, ctx, vh, recomputed=0.9)
        self.assertEqual(rec1["supporters"], 1)
        rec2, _, _ = apply_retract(state, store, K_VERIFY2.pubkey_hex, ctx, vh, recomputed=0.95, prev=rh)
        self.assertEqual(rec2["status"], "accepted")
        self.assertEqual(rec2["supporters"], 1)
        self.assertFalse(rec2["upheld"])
        self.assertEqual(state.ledger.bonded(K_VERIFY.pubkey_hex), 100)

    def test_retract_k2_upholds_slashes_and_rolls_back(self):
        state, store, ledger, ctx = self._setup_bonded(K_VERIFY, K_VERIFY2, K_VERIFY3)
        _, _, vh = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.8)
        self.assertAlmostEqual(state.trust(K_WORKER.pubkey_hex), 0.4, places=12)
        # k=1: opening retract only -> not upheld, no slash, evidence intact
        rec1, _, rh = apply_retract(state, store, K_VERIFY2.pubkey_hex, ctx, vh, recomputed=0.9)
        self.assertEqual(rec1["supporters"], 1)
        self.assertFalse(rec1["upheld"])
        self.assertEqual(len(state.verify_evidence()), 1)
        self.assertAlmostEqual(state.trust(K_WORKER.pubkey_hex), 0.4, places=12)
        self.assertEqual(ledger.bonded(K_VERIFY.pubkey_hex), 100)
        self.assertEqual(ledger.slashed(K_VERIFY.pubkey_hex), 0)
        # bad verifier tries to retract its own verify: does not count
        rec_self, _, _ = apply_retract(state, store, K_VERIFY.pubkey_hex, ctx, vh, recomputed=0.9, prev=rh)
        self.assertFalse(rec_self["upheld"])
        # k=2: second other staked verifier sides -> upheld
        rec2, _, _ = apply_retract(state, store, K_VERIFY3.pubkey_hex, ctx, vh, recomputed=0.9, prev=rh)
        self.assertEqual(rec2["status"], "accepted")
        self.assertEqual(rec2["supporters"], 2)
        self.assertTrue(rec2["upheld"])
        # bad verifier bond slashed; disputers untouched
        self.assertEqual(ledger.bonded(K_VERIFY.pubkey_hex), 0)
        self.assertEqual(ledger.slashed(K_VERIFY.pubkey_hex), 100)
        self.assertEqual(ledger.bonded(K_VERIFY2.pubkey_hex), 100)
        self.assertEqual(ledger.bonded(K_VERIFY3.pubkey_hex), 100)
        self.assertEqual(ledger.slashed(K_VERIFY2.pubkey_hex), 0)
        # evidence removed, trust rolled back
        self.assertEqual(state.verify_evidence(), [])
        self.assertEqual(state.trust_table(), {})
        self.assertEqual(state.trust(K_WORKER.pubkey_hex), 0.0)
        self.assertEqual(state.upheld_retracts, [vh])
        # bad verifier lost swarm class and cannot verify again
        self.assertEqual(state.classify(K_VERIFY.pubkey_hex), "anonymous")
        rec_again, _, _ = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.9)
        self.assertEqual(rec_again["reason"], "verifier_not_staked")

    def test_retract_rollback_with_other_verify_remaining(self):
        state, store, ledger, ctx = self._setup_bonded(K_VERIFY, K_VERIFY2, K_VERIFY3)
        _, _, vh_bad = apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.8)
        _, _, vh_good = apply_verify(state, store, K_VERIFY2.pubkey_hex, ctx, value=0.6)
        self.assertAlmostEqual(state.trust(K_WORKER.pubkey_hex), 0.5, places=12)  # .5*.4+.5*.6
        rec1, _, rh = apply_retract(state, store, K_VERIFY2.pubkey_hex, ctx, vh_bad, recomputed=0.9)
        rec2, _, _ = apply_retract(state, store, K_VERIFY3.pubkey_hex, ctx, vh_bad, recomputed=0.9, prev=rh)
        self.assertTrue(rec2["upheld"])
        self.assertEqual([e["verify"] for e in state.verify_evidence()], [vh_good])
        self.assertAlmostEqual(state.trust(K_WORKER.pubkey_hex), 0.3, places=12)  # alpha*0.6
        self.assertEqual(ledger.slashed(K_VERIFY.pubkey_hex), 100)
        self.assertEqual(ledger.bonded(K_VERIFY2.pubkey_hex), 100)

    def test_slash_all_active_bond_records(self):
        state, store, ledger, _ = new_state(registry={K_VERIFY.pubkey_hex})
        apply_bond(state, store, K_VERIFY.pubkey_hex, amount=100)
        apply_bond(state, store, K_VERIFY.pubkey_hex, amount=50)
        self.assertEqual(ledger.bonded(K_VERIFY.pubkey_hex), 150)
        total = ledger.slash_all(K_VERIFY.pubkey_hex, "test")
        self.assertEqual(total, 150)
        self.assertEqual(ledger.bonded(K_VERIFY.pubkey_hex), 0)
        self.assertEqual(ledger.slashed(K_VERIFY.pubkey_hex), 150)
        self.assertEqual(ledger.slash_all(K_VERIFY.pubkey_hex, "again"), 0)


# --------------------------------------------------------------------------
# 7. Payments + f reader
# --------------------------------------------------------------------------


class TestPaymentsAndReader(unittest.TestCase):
    def test_tips_never_touch_trust(self):
        reg = {K_VERIFY.pubkey_hex}
        state, store, ledger, _ = new_state(registry=reg)
        apply_bond(state, store, K_VERIFY.pubkey_hex)
        ctx = apply_claim_result(state, store, K_WORKER.pubkey_hex)
        apply_verify(state, store, K_VERIFY.pubkey_hex, ctx, value=0.9)
        before = state.trust(K_WORKER.pubkey_hex)
        payments = gb.PaymentLedger()
        payments.tip(K_VERIFY.pubkey_hex, K_WORKER.pubkey_hex, 25, "tip")
        payments.tip(K_WORKER.pubkey_hex, K_VERIFY.pubkey_hex, 500, "big tip")
        self.assertEqual(len(payments.tips), 2)
        self.assertEqual(payments.balances[K_WORKER.pubkey_hex], 25 - 500)
        self.assertEqual(state.trust(K_WORKER.pubkey_hex), before)
        self.assertEqual(state.trust_table(), {K_WORKER.pubkey_hex: before})

    def _f_graph(self):
        """Build graph + store with legacy posts and a full cairn chain."""
        graph = gb.MockQwencoinGraph()
        store = gb.ContentStore()
        h = lambda b: gb.sha256_hex(b)

        # pre-schema legacy posts (old vouch / tip / social / stake / wrong schema)
        graph.seed_legacy(
            json.dumps({"kind": "vouch", "vouched": K_WORKER.pubkey_hex, "score": {"value": 1.0, "eval_set": h(b"e")}}),
            K_OLD,
            bits=4,
            reason="legacy_vouch",
        )
        graph.seed_legacy(json.dumps({"kind": "tip", "to": K_VERIFY.pubkey_hex, "amount": 50}), K_OLD, bits=4, reason="legacy_tip")
        graph.seed_legacy("gm frens", K_OLD, bits=4, reason="legacy_social")
        graph.seed_legacy(
            json.dumps({"kind": "stake", "verifier": K_VERIFY.pubkey_hex, "amount": 500}), K_OLD, bits=4, reason="legacy_stake"
        )
        wrong_verify = {
            "schema": "qwg/cairn/0",
            "kind": "verify",
            "task": h(b"task"),
            "prev": h(b"result"),
            "slot": 100,
            "body": h(b"body"),
            "score": {"value": 1.0, "eval_set": h(b"e")},
        }
        graph.seed_legacy(gb.canonical_json(wrong_verify).decode(), K_OLD, bits=4, reason="legacy_wrong_schema")

        # schema ships: build cairn chain directly in order
        task = h(b"task-spec")
        eval_set = h(b"eval-set")
        registry = {K_VERIFY.pubkey_hex}
        # 1. bond cairn for verifier
        bond_body = store.put({"schema": gb.BOND_SCHEMA, "verifier": K_VERIFY.pubkey_hex, "amount": 100})
        bond = gb.make_cairn("bond", task=bond_body, prev=gb.ZERO_HASH, slot=100, body=bond_body)
        raw_inscribe(graph, gb.canonical_json(bond).decode(), K_VERIFY)
        # 2. claim
        claim_body = store.put({"schema": gb.CLAIM_SCHEMA, "agent": K_WORKER.pubkey_hex})
        claim = gb.make_cairn("claim", task=task, prev=task, slot=100, body=claim_body, lease=10)
        raw_inscribe(graph, gb.canonical_json(claim).decode(), K_WORKER)
        claim_h = gb.cairn_hash(claim, K_WORKER.pubkey_hex)
        # 3. result
        res_body = store.put({"schema": gb.RESULT_SCHEMA, "task": task, "eval_set": eval_set})
        result = gb.make_cairn(
            "result", task=task, prev=claim_h, slot=100, body=res_body, score=gb.make_score(0.9, eval_set)
        )
        raw_inscribe(graph, gb.canonical_json(result).decode(), K_WORKER)
        result_h = gb.cairn_hash(result, K_WORKER.pubkey_hex)
        # 4. verify (bonded verifier, distinct from worker)
        ver_body = store.put({"schema": gb.VERIFY_SCHEMA, "task": task, "result": result_h})
        verify = gb.make_cairn(
            "verify", task=task, prev=result_h, slot=100, body=ver_body, score=gb.make_score(0.9, eval_set)
        )
        raw_inscribe(graph, gb.canonical_json(verify).decode(), K_VERIFY)
        verify_h = gb.cairn_hash(verify, K_VERIFY.pubkey_hex)
        # 5. post-schema social post (plain text, not a cairn)
        raw_inscribe(graph, "gm frens, schema is live", K_ANON)
        return graph, store, registry, {"task": task, "eval_set": eval_set, "claim": claim_h, "result": result_h, "verify": verify_h}

    def test_f_read_schema_only_ignores_legacy_vouch_tip_social(self):
        graph, store, registry, ids = self._f_graph()
        f = gb.f_read(graph, store, registry=registry)
        self.assertEqual(f["schema"], gb.SCHEMA)
        self.assertTrue(f["schema_only"])
        self.assertEqual(f["counts"]["legacy_ignored"], 5)
        self.assertEqual(f["counts"]["non_cairn_ignored"], 6)  # 5 legacy + 1 post-schema social
        self.assertEqual(f["counts"]["cairn_posts"], 4)  # bond, claim, result, verify
        self.assertEqual(len(f["verify_evidence"]), 1)
        ev = f["verify_evidence"][0]
        self.assertEqual(ev["kind"], "verify")
        self.assertEqual(ev["schema"], gb.SCHEMA)
        self.assertEqual(ev["verify"], ids["verify"])
        self.assertEqual(ev["worker"], K_WORKER.pubkey_hex)
        self.assertEqual(ev["verifier"], K_VERIFY.pubkey_hex)
        self.assertEqual(ev["score"], 0.9)
        self.assertEqual(ev["eval_set"], ids["eval_set"])
        # legacy vouch (score 1.0) and tip never appear anywhere in f
        self.assertEqual(f["trust"], {K_WORKER.pubkey_hex: 0.45})
        self.assertEqual(f["bonds"], {K_VERIFY.pubkey_hex: 100})
        serialized = json.dumps(f)
        self.assertNotIn("legacy_vouch", serialized)
        self.assertNotIn("legacy_tip", serialized)
        self.assertEqual(f["slashed"], {})
        self.assertEqual(f["upheld_retracts"], [])

    def test_f_read_is_pure_and_deterministic(self):
        graph, store, registry, _ = self._f_graph()
        f1 = gb.f_read(graph, store, registry=registry)
        f2 = gb.f_read(graph, store, registry=registry)
        self.assertEqual(f1, f2)
        # mutating the returned dict does not affect a fresh read
        f1["trust"]["bogus"] = 1.0
        f3 = gb.f_read(graph, store, registry=registry)
        self.assertNotIn("bogus", f3["trust"])

    def test_f_read_at_slot_filter(self):
        graph, store, registry, _ = self._f_graph()
        f = gb.f_read(graph, store, registry=registry, at_slot=50)
        self.assertEqual(f["verify_evidence"], [])
        self.assertEqual(f["trust"], {})
        self.assertEqual(f["bonds"], {})
        self.assertEqual(f["counts"]["cairn_posts"], 0)
        self.assertEqual(f["counts"]["skipped_after_slot"], 4)
        f_full = gb.f_read(graph, store, registry=registry, at_slot=100)
        self.assertEqual(len(f_full["verify_evidence"]), 1)

    def test_f_read_ignores_unbonded_verifier_and_self_verify(self):
        graph = gb.MockQwencoinGraph()
        store = gb.ContentStore()
        task = gb.sha256_hex(b"t")
        eval_set = gb.sha256_hex(b"e")
        claim_body = store.put({"schema": gb.CLAIM_SCHEMA})
        claim = gb.make_cairn("claim", task=task, prev=task, slot=1, body=claim_body, lease=1)
        raw_inscribe(graph, gb.canonical_json(claim).decode(), K_WORKER)
        claim_h = gb.cairn_hash(claim, K_WORKER.pubkey_hex)
        res_body = store.put({"schema": gb.RESULT_SCHEMA})
        result = gb.make_cairn("result", task=task, prev=claim_h, slot=1, body=res_body, score=gb.make_score(0.9, eval_set))
        raw_inscribe(graph, gb.canonical_json(result).decode(), K_WORKER)
        result_h = gb.cairn_hash(result, K_WORKER.pubkey_hex)
        ver_body = store.put({"schema": gb.VERIFY_SCHEMA})
        # unbonded verifier
        v1 = gb.make_cairn("verify", task=task, prev=result_h, slot=1, body=ver_body, score=gb.make_score(0.9, eval_set))
        raw_inscribe(graph, gb.canonical_json(v1).decode(), K_VERIFY)
        # worker self-verify
        v2 = gb.make_cairn("verify", task=task, prev=result_h, slot=1, body=ver_body, score=gb.make_score(0.9, eval_set))
        raw_inscribe(graph, gb.canonical_json(v2).decode(), K_WORKER)
        f = gb.f_read(graph, store, registry={K_VERIFY.pubkey_hex})  # registry but no bond cairn
        self.assertEqual(f["verify_evidence"], [])
        self.assertEqual(f["trust"], {})
        reasons = sorted(rec["reason"] for rec in f["ignored_cairns"])
        self.assertIn("verifier_not_staked", reasons)
        self.assertIn("self_verify", reasons)


# --------------------------------------------------------------------------
# 8. Demo / CLI
# --------------------------------------------------------------------------


class TestRunDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="w25_graph_bus_")
        out = pathlib.Path(cls.tmpdir) / "demo.json"
        cls.out_path = out
        cls.proc = subprocess.run(
            [sys.executable, str(DEMO_SCRIPT), "--legacy-bits", "8", "--out", str(out)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=300,
        )
        cls.demo = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_cli_exit_and_stdout(self):
        self.assertEqual(self.proc.returncode, 0, msg=self.proc.stderr + self.proc.stdout)
        self.assertIn("ALL CHECKS TRUE: True", self.proc.stdout)
        self.assertTrue(self.out_path.exists())

    def test_all_checks_true(self):
        demo = self.demo
        self.assertTrue(demo["all_checks_true"])
        self.assertGreaterEqual(len(demo["checks"]), 20)
        for name, ok in demo["checks"].items():
            self.assertIs(ok, True, msg=f"check failed: {name}")
        for expected in (
            "legacy_posts_seeded_pre_schema",
            "queued_posts_invisible_before_inscription",
            "relay_requires_relay_and_pay_and_coins",
            "paid_relay_node_drains_queue_fifo",
            "result_without_verify_counts_nothing",
            "bond_only_after_fresh_bond_cairn_inscribed",
            "worker_cannot_verify_own_result",
            "verify_cairn_with_score_and_evalset_moves_trust",
            "retract_needs_k2_other_staked_verifiers",
            "k2_upholds_retract_slashes_bad_verifier_bond",
            "upheld_retract_rolls_back_trust_and_evidence",
            "slashed_verifier_loses_swarm_class",
            "tips_payments_never_touch_trust",
            "thread_prev_replies",
            "signed_posts_tamper_rejected",
            "pow_tiers_enforced",
            "text_cap_2000_bytes",
            "anon_rate_limit_2_per_30min",
            "swarm_burst_60_per_min_token_bucket",
            "f_reader_schema_only_and_pure",
        ):
            self.assertIn(expected, demo["checks"])

    def test_demo_evidence_invariants(self):
        e = self.demo["evidence"]
        self.assertEqual(e["f_final"]["verify_evidence"], [])
        self.assertEqual(e["f_final"]["trust"], {})
        self.assertEqual(e["f_final"]["bonds"][e["keys"]["verifier_bad"]], 0)
        self.assertEqual(e["f_final"]["slashed"][e["keys"]["verifier_bad"]], 100)
        self.assertEqual(e["f_final"]["bonds"][e["keys"]["verifier_a"]], 100)
        self.assertEqual(e["f_final"]["bonds"][e["keys"]["verifier_b"]], 100)
        self.assertEqual(e["f_legacy"]["verify_evidence"], [])
        self.assertEqual(e["f_legacy"]["counts"]["legacy_ignored"], 5)
        self.assertEqual(len(e["f_after_bad_verify"]["verify_evidence"]), 1)
        self.assertEqual(e["f_after_bad_verify"]["trust"][e["keys"]["worker"]], 0.4)
        self.assertEqual(e["f_open_retract"]["retracts"][e["cairns"]["verify_bad"]]["upheld"], False)
        self.assertEqual(e["f_final"]["retracts"][e["cairns"]["verify_bad"]]["upheld"], True)
        self.assertEqual(e["payments"][0]["amount"], 25)
        self.assertEqual(e["relay"]["drained_total"], 11)
        self.assertEqual(e["relay"]["unpaid_drained"], 0)
        self.assertEqual(e["relay"]["broke_drained"], 0)

    def test_committed_demo_json_all_true(self):
        self.assertTrue(DEMO_JSON.exists(), msg=f"missing {DEMO_JSON}")
        data = json.loads(DEMO_JSON.read_text(encoding="utf-8"))
        self.assertTrue(data["all_checks_true"])
        self.assertTrue(all(data["checks"].values()))
        self.assertEqual(data["schema"], gb.SCHEMA)
        self.assertIn("f_final", data["evidence"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
