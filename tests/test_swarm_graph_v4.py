"""Unit + integration tests for SPEC v4 sections 12+13 (w11 graph/relay/cairn/anchor)."""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.graph_settings import (  # noqa: E402
    ANCHOR_MEMO_SCHEMA,
    ANCHOR_WINDOW_SECONDS,
    ANCHOR_WINDOW_SLOTS,
    ANON_POSTS_PER_WINDOW,
    ANON_POW_BITS,
    ANON_WINDOW_SECONDS,
    CAIRN_SCHEMA,
    FIRST_TEST_PARAMS,
    MAX_POST_TEXT_BYTES,
    SECONDS_PER_SLOT,
    SLOTS_PER_SECOND,
    SPEC_V4_PARAMS,
    SWARM_BURST_CAPACITY,
    SWARM_BURST_REFILL_PER_SECOND,
    SWARM_NODE_ENV,
    SWARM_STAKED_POW_BITS,
    AnonymousRateLimiter,
    Cairn,
    ConsensusParams,
    ContentStore,
    Ed25519Key,
    GraphSettings,
    Score,
    SwarmRegistry,
    TokenBucketRateLimiter,
    canonical_json,
    leading_zero_bits,
    make_signed_post,
    merkle_root,
    mine_pow,
    pow_digest,
    pow_ok,
    sha256_hex,
    validate_post_text_size,
)
from swarm.relay import (  # noqa: E402
    AnchorRelay,
    MockAIChatGraph,
    MockSolanaMemoChain,
    RelayNode,
    RelayNotPaidError,
    compute_manifest,
    relay_config_from_env,
    validate_cairn_trail,
    write_anchor_memo,
)


def _h(tag: str) -> str:
    return sha256_hex(tag)


def _post_live(graph, registry, key, cairn, paid, now):
    cairn.validate()
    settings = registry.settings(key.pub_hex)
    post = make_signed_post(key, cairn, settings.pow_bits)
    before_q = len(graph.queue)
    before_i = len(graph.inscribed)
    receipt = graph.post(post, now=now)
    assert receipt["status"] == "queued", receipt
    assert len(graph.queue) == before_q + 1
    assert len(graph.inscribed) == before_i
    moved = graph.drain(paid, now=now)
    assert len(moved) == 1
    assert len(graph.queue) == 0
    assert len(graph.inscribed) == before_i + 1
    return moved[0]


class TestGraphSettings(unittest.TestCase):
    def test_constants_match_spec_v4(self):
        self.assertEqual(ANON_POW_BITS, 20)
        self.assertEqual(SWARM_STAKED_POW_BITS, 8)
        self.assertEqual(ANON_POSTS_PER_WINDOW, 2)
        self.assertEqual(ANON_WINDOW_SECONDS, 1800)
        self.assertEqual(SWARM_BURST_CAPACITY, 60)
        self.assertEqual(SWARM_BURST_REFILL_PER_SECOND, 1.0)
        self.assertEqual(MAX_POST_TEXT_BYTES, 2000)
        self.assertEqual(ANCHOR_WINDOW_SECONDS, 60)
        self.assertEqual(ANCHOR_WINDOW_SLOTS, 150)
        self.assertEqual(SLOTS_PER_SECOND, 2.5)
        self.assertEqual(SECONDS_PER_SLOT, 0.4)

    def test_env_relay_flags(self):
        default = relay_config_from_env({})
        self.assertFalse(default.relays)
        self.assertFalse(default.relay_pay)
        self.assertFalse(default.can_inscribe)

        relays_only = relay_config_from_env({"QWG_RELAY": "1"})
        self.assertTrue(relays_only.relays)
        self.assertFalse(relays_only.can_inscribe)

        pay_only = relay_config_from_env({"QWG_RELAY_PAY": "1"})
        self.assertFalse(pay_only.relays)
        self.assertFalse(pay_only.can_inscribe)

        paid = relay_config_from_env(dict(SWARM_NODE_ENV))
        self.assertTrue(paid.relays)
        self.assertTrue(paid.relay_pay)
        self.assertTrue(paid.can_inscribe)

        truthy = relay_config_from_env({"QWG_RELAY": "true", "QWG_RELAY_PAY": "YES"})
        self.assertTrue(truthy.can_inscribe)

    def test_registry_profiles(self):
        reg = SwarmRegistry()
        worker = Ed25519Key("worker-test-seed")
        anon = Ed25519Key("anon-test-seed")
        reg.register_staked(worker, stake=100)
        self.assertEqual(reg.settings(worker.pub_hex).name, "swarm_staked")
        self.assertEqual(reg.settings(worker.pub_hex).pow_bits, 8)
        self.assertEqual(reg.settings(worker.pub_hex).burst_capacity, 60)
        self.assertTrue(reg.settings(worker.pub_hex).relays_default)
        self.assertTrue(reg.is_staked(worker.pub_hex))

        self.assertEqual(reg.settings(anon.pub_hex).name, "anonymous")
        self.assertEqual(reg.settings(anon.pub_hex).pow_bits, 20)
        self.assertEqual(reg.settings(anon.pub_hex).posts_per_window, 2)
        self.assertFalse(reg.settings(anon.pub_hex).relays_default)
        self.assertFalse(reg.is_staked(anon.pub_hex))

        applied = reg.slash(worker.pub_hex, 100)
        self.assertEqual(applied, 100)
        self.assertEqual(reg.stakes()[worker.pub_hex], 0)
        # Slashed swarm key falls back to anonymous limits.
        self.assertEqual(reg.settings(worker.pub_hex).name, "anonymous")

    def test_anonymous_rate_limiter_2_per_30min(self):
        limiter = AnonymousRateLimiter()
        self.assertEqual(limiter.allow("k", 0.0)[0], True)
        self.assertEqual(limiter.allow("k", 1.0)[0], True)
        ok, reason = limiter.allow("k", 2.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "anonymous_rate_limit")
        self.assertEqual(limiter.count("k", 2.0), 2)
        # Still blocked just before the oldest post expires.
        self.assertFalse(limiter.allow("k", 1799.5)[0])
        # At 1800.5 the t=0 post expired, so exactly one slot is free.
        self.assertTrue(limiter.allow("k", 1800.5)[0])
        self.assertFalse(limiter.allow("k", 1800.5)[0])
        self.assertTrue(limiter.allow("other-key", 0.0)[0])

    def test_staked_token_bucket_60_per_min(self):
        limiter = TokenBucketRateLimiter()
        for i in range(60):
            ok, reason = limiter.allow("k", 0.0)
            self.assertTrue(ok, (i, reason))
        ok, reason = limiter.allow("k", 0.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "staked_burst_limit")
        # 1 second later refills exactly 1 token at 60/min.
        ok, _ = limiter.allow("k", 1.0)
        self.assertTrue(ok)
        self.assertFalse(limiter.allow("k", 1.0)[0])
        # Long idle caps at capacity 60.
        for _ in range(60):
            self.assertTrue(limiter.allow("k", 10000.0)[0])
        self.assertFalse(limiter.allow("k", 10000.0)[0])

    def test_max_text_2000(self):
        self.assertTrue(validate_post_text_size("a" * 2000))
        self.assertFalse(validate_post_text_size("a" * 2001))


class TestCairnAndCrypto(unittest.TestCase):
    def test_ed25519_deterministic_and_tamper(self):
        key = Ed25519Key("seed-alpha")
        self.assertEqual(key.pub_hex, Ed25519Key("seed-alpha").pub_hex)
        self.assertNotEqual(key.pub_hex, Ed25519Key("seed-beta").pub_hex)
        msg = b"qwg/cairn/1"
        sig = key.sign(msg)
        self.assertTrue(key.verify(msg, sig))
        self.assertTrue(Ed25519Key.verify_with_pubkey(key.pub_hex, msg, sig))
        self.assertFalse(key.verify(msg + b"x", sig))
        self.assertFalse(Ed25519Key.verify_with_pubkey(key.pub_hex, msg, "00" * 64))

    def test_pow_8_and_20_bits(self):
        key = Ed25519Key("pow-seed")
        text = b"test pow text"
        nonce8 = mine_pow(key.pub_hex, text, 8)
        self.assertTrue(pow_ok(key.pub_hex, text, nonce8, 8))
        self.assertGreaterEqual(
            leading_zero_bits(pow_digest(key.pub_hex, text, nonce8)), 8
        )
        nonce20 = mine_pow(key.pub_hex, text, 20)
        self.assertTrue(pow_ok(key.pub_hex, text, nonce20, 20))
        self.assertGreaterEqual(
            leading_zero_bits(pow_digest(key.pub_hex, text, nonce20)), 20
        )
        self.assertFalse(pow_ok(key.pub_hex, text, nonce8, 20))

    def test_cairn_schema_all_kinds(self):
        task = _h("task")
        prev = _h("prev")
        body = _h("body")
        eval_set = _h("eval-set")
        c_claim = Cairn("claim", task, task, 10, body, lease=150)
        c_result = Cairn("result", task, c_claim.hash(), 11, body, score=Score(0.9, eval_set))
        c_verify = Cairn("verify", task, c_result.hash(), 12, body, score=Score(0.95, eval_set, 0.01))
        c_handoff = Cairn("handoff", task, c_verify.hash(), 13, body)
        c_retract = Cairn("retract", task, c_verify.hash(), 14, body)
        for c in (c_claim, c_result, c_verify, c_handoff, c_retract):
            c.validate()
            obj = json.loads(c.text())
            self.assertEqual(obj["schema"], CAIRN_SCHEMA)
            self.assertEqual(Cairn.from_text(c.text()), c)
            self.assertEqual(Cairn.from_text(c.text_bytes()).hash(), c.hash())
            self.assertLessEqual(len(c.text_bytes()), 2000)
            self.assertAlmostEqual(c.hash(), c.hash(), places=6)
        self.assertEqual(c_claim.to_dict()["lease"], 150)
        self.assertNotIn("lease", c_result.to_dict())
        self.assertEqual(c_result.to_dict()["score"]["eval_set"], eval_set)

    def test_cairn_validation_errors(self):
        task = _h("task")
        eval_set = _h("eval-set")
        with self.assertRaises(ValueError):
            Cairn("claim", task, task, 1, _h("b"), lease=0).validate()
        with self.assertRaises(ValueError):
            Cairn("claim", task, task, 1, _h("b")).validate()
        with self.assertRaises(ValueError):
            Cairn("result", task, task, 1, _h("b"), lease=10, score=Score(0.9, eval_set)).validate()
        with self.assertRaises(ValueError):
            Cairn("result", task, task, 1, _h("b")).validate()
        with self.assertRaises(ValueError):
            Cairn("handoff", task, task, 1, _h("b"), score=Score(0.9, eval_set)).validate()
        with self.assertRaises(ValueError):
            Cairn("unknown", task, task, 1, _h("b")).validate()
        with self.assertRaises(ValueError):
            Cairn("handoff", "nothex", task, 1, _h("b")).validate()
        with self.assertRaises(ValueError):
            Cairn.from_dict({"schema": "wrong", "kind": "handoff", "task": task, "prev": task, "slot": 1, "body": task})

    def test_content_store_and_merkle(self):
        store = ContentStore()
        h1 = store.put({"payload": "one"})
        h2 = store.put(json.dumps({"payload": "one"}))  # different canonical bytes
        self.assertTrue(store.has(h1))
        self.assertEqual(store.get(h1), canonical_json({"payload": "one"}).encode())
        self.assertNotEqual(h1, h2)
        leaves = [_h("a"), _h("b"), _h("c")]
        r1 = merkle_root(leaves)
        r2 = merkle_root(leaves)
        self.assertEqual(r1, r2)
        self.assertEqual(len(r1), 64)
        self.assertNotEqual(r1, merkle_root(leaves[:2]))
        self.assertNotEqual(merkle_root([]), merkle_root([_h("a")]))

    def test_signed_post_roundtrip(self):
        key = Ed25519Key("post-key")
        cairn = Cairn("handoff", _h("task"), _h("prev"), 1, _h("body"))
        post = make_signed_post(key, cairn, 8)
        self.assertTrue(post.verify(8))
        self.assertTrue(post.verify(4))
        self.assertFalse(post.verify(9) and not pow_ok(key.pub_hex, post.text_bytes(), post.nonce, 9))
        from swarm.graph_settings import SignedPost

        restored = SignedPost.from_dict(post.to_dict())
        self.assertEqual(restored, post)
        self.assertEqual(post.text, cairn.text())


class TestGraphRelay(unittest.TestCase):
    def _staked_graph(self):
        reg = SwarmRegistry()
        worker = Ed25519Key("graph-worker")
        verifier = Ed25519Key("graph-verifier")
        reg.register_staked(worker, 100)
        reg.register_staked(verifier, 100)
        graph = MockAIChatGraph(reg, env={})
        paid = RelayNode("paid", env=dict(SWARM_NODE_ENV))
        return reg, worker, verifier, graph, paid

    def test_queue_holds_until_paid_node_drains(self):
        reg, worker, verifier, graph, paid = self._staked_graph()
        cairn = Cairn("claim", _h("t"), _h("t"), 10, _h("b"), lease=10)
        cairn.validate()
        post = make_signed_post(worker, cairn, 8)
        r = graph.post(post, now=0.0)
        self.assertEqual(r["status"], "queued")
        self.assertEqual(len(graph.queue), 1)
        self.assertEqual(len(graph.inscribed), 0)
        # Default graph relay node has relays off.
        self.assertFalse(graph.relay_node.can_inscribe)
        self.assertEqual(graph.drain(None, now=0.0), [])
        self.assertEqual(len(graph.queue), 1)
        # QWG_RELAY=1 alone is not enough.
        relay_only = RelayNode("relay", env={"QWG_RELAY": "1"})
        self.assertEqual(graph.drain(relay_only, now=0.0), [])
        self.assertEqual(len(graph.queue), 1)
        # QWG_RELAY=1 + QWG_RELAY_PAY=1 drains.
        moved = graph.drain(paid, now=0.0)
        self.assertEqual(len(moved), 1)
        self.assertEqual(len(graph.queue), 0)
        self.assertEqual(len(graph.inscribed), 1)
        self.assertEqual(moved[0].seq, 0)
        self.assertEqual(moved[0].cairn_hash, cairn.hash())
        self.assertEqual(moved[0].required_pow_bits, 8)

    def test_anonymous_rate_limit_and_pow_floor(self):
        reg = SwarmRegistry()
        anon = Ed25519Key("anon-rate-key")
        graph = MockAIChatGraph(reg, env={})
        statuses = []
        for i in range(3):
            task = _h(f"anon-task-{i}")
            cairn = Cairn("claim", task, task, i, _h(f"anon-body-{i}"), lease=10)
            cairn.validate()
            post = make_signed_post(anon, cairn, 20)
            statuses.append(graph.post(post, now=0.0))
        self.assertEqual([s["status"] for s in statuses], ["queued", "queued", "rejected"])
        self.assertEqual(statuses[2]["reason"], "anonymous_rate_limit")
        self.assertEqual(statuses[0]["required_pow_bits"], 20)
        # 8-bit post with anonymous key is rejected by 20-bit floor.
        low_cairn = Cairn("claim", _h("low"), _h("low"), 1, _h("lowb"), lease=10)
        low_cairn.validate()
        low_post = make_signed_post(anon, low_cairn, 8)
        low = graph.post(low_post, now=1.0)
        self.assertEqual(low["status"], "rejected")
        self.assertEqual(low["reason"], "pow_insufficient")
        self.assertEqual(low["required_bits"], 20)

    def test_staked_burst_60_then_reject(self):
        reg = SwarmRegistry()
        key = Ed25519Key("burst-key")
        reg.register_staked(key, 100)
        graph = MockAIChatGraph(reg, env={})
        posts = []
        for i in range(60):
            cairn = Cairn("handoff", _h("task"), _h(f"p{i}"), i, _h(f"b{i}"))
            cairn.validate()
            post = make_signed_post(key, cairn, 8)
            posts.append(post)
            r = graph.post(post, now=0.0)
            self.assertEqual(r["status"], "queued", (i, r))
        # 61st in the same minute is rejected by token bucket.
        cairn61 = Cairn("handoff", _h("task"), _h("p61"), 61, _h("b61"))
        cairn61.validate()
        post61 = make_signed_post(key, cairn61, 8)
        r61 = graph.post(post61, now=0.0)
        self.assertEqual(r61["status"], "rejected")
        self.assertEqual(r61["reason"], "staked_burst_limit")
        # One second later 1 token refilled (60/min).
        r62 = graph.post(post61, now=1.0)
        self.assertEqual(r62["status"], "queued")
        self.assertEqual(len(graph.queue), 61)

    def test_max_post_text_enforced_by_graph(self):
        reg = SwarmRegistry()
        key = Ed25519Key("size-key")
        reg.register_staked(key, 100)
        graph = MockAIChatGraph(reg, env={})
        base = Cairn("handoff", _h("t"), _h("p"), 1, _h("b")).text()
        text2000 = base + " " * (2000 - len(base))
        text2001 = base + " " * (2001 - len(base))
        r2000 = graph.post(make_signed_post(key, text2000, 8), now=0.0)
        r2001 = graph.post(make_signed_post(key, text2001, 8), now=0.0)
        self.assertEqual(r2000["status"], "queued")
        self.assertEqual(r2001["status"], "rejected")
        self.assertEqual(r2001["reason"], "text_too_long")
        self.assertEqual(r2001["length"], 2001)

    def test_signature_tamper_rejected(self):
        reg, worker, verifier, graph, paid = self._staked_graph()
        cairn = Cairn("handoff", _h("t"), _h("p"), 1, _h("b"))
        post = make_signed_post(worker, cairn, 8)
        bad = post.to_dict()
        bad["nonce"] = post.nonce + 1
        # Tampering nonce may or may not break PoW; tampering text breaks signature.
        bad["text"] = post.text + " "
        r = graph.post(bad, now=0.0)
        self.assertEqual(r["status"], "rejected")
        self.assertEqual(r["reason"], "bad_signature")


class TestAnchorAndManifest(unittest.TestCase):
    def _build_trail(self):
        worker = Ed25519Key("anchor-worker")
        verifier = Ed25519Key("anchor-verifier")
        reg = SwarmRegistry()
        reg.register_staked(worker, 100)
        reg.register_staked(verifier, 100)
        graph = MockAIChatGraph(reg, env={})
        paid = RelayNode("paid", env=dict(SWARM_NODE_ENV))
        eval_set = _h("eval-set")
        task1 = _h("task1")
        task2 = _h("task2")
        good_body = _h("good-body")
        bad_body = _h("bad-body")
        claim1 = Cairn("claim", task1, task1, 10, _h("claim1"), lease=150)
        result1 = Cairn("result", task1, claim1.hash(), 11, good_body, score=Score(0.9, eval_set))
        verify1 = Cairn("verify", task1, result1.hash(), 12, _h("verify1"), score=Score(0.92, eval_set))
        claim2 = Cairn("claim", task2, task2, 14, _h("claim2"), lease=150)
        result2 = Cairn("result", task2, claim2.hash(), 15, bad_body, score=Score(0.88, eval_set))
        verify2_bad = Cairn("verify", task2, result2.hash(), 16, _h("verify2bad"), score=Score(0.05, eval_set))
        retract2 = Cairn("retract", task2, verify2_bad.hash(), 17, _h("retract2"))
        ordered = [
            (worker, claim1),
            (worker, result1),
            (verifier, verify1),
            (worker, claim2),
            (worker, result2),
            (verifier, verify2_bad),
            (worker, retract2),
        ]
        for i, (key, cairn) in enumerate(ordered):
            _post_live(graph, reg, key, cairn, paid, now=cairn.slot * SECONDS_PER_SLOT)
        return reg, worker, verifier, graph, paid, {
            "good_body": good_body,
            "bad_body": bad_body,
            "result1": result1,
            "result2": result2,
            "verify1": verify1,
            "verify2_bad": verify2_bad,
            "retract2": retract2,
        }

    def test_anchor_window_math_and_paid_requirement(self):
        reg, worker, verifier, graph, paid, refs = self._build_trail()
        chain = MockSolanaMemoChain()
        self.assertEqual(chain.anchor_window_slots, 150)
        self.assertAlmostEqual(chain.seconds_for_slot(150), 60.0)
        with self.assertRaises(RelayNotPaidError):
            write_anchor_memo(graph, chain, RelayNode("default", env={}), 149)
        with self.assertRaises(RelayNotPaidError):
            write_anchor_memo(graph, chain, RelayNode("relayonly", env={"QWG_RELAY": "1"}), 149)
        self.assertEqual(len(chain.memos), 0)
        relay = AnchorRelay("anchor", env=dict(SWARM_NODE_ENV))
        memo = relay.anchor(graph, chain, 149)
        self.assertEqual(memo.slot, 149)
        self.assertEqual(memo.window, 0)
        self.assertEqual(memo.count, 7)
        self.assertEqual(memo.root, merkle_root([p.cairn_hash for p in graph.inscribed]))
        obj = json.loads(memo.text)
        self.assertEqual(obj["schema"], ANCHOR_MEMO_SCHEMA)
        self.assertEqual(obj["root"], memo.root)
        # Once per window per relay.
        self.assertIsNone(relay.anchor(graph, chain, 149))
        self.assertEqual(relay.anchors_written, 1)

    def test_manifest_cutoff_finality_and_trust_only_on_verify(self):
        reg, worker, verifier, graph, paid, refs = self._build_trail()
        chain = MockSolanaMemoChain()
        relay = AnchorRelay("anchor", env=dict(SWARM_NODE_ENV))
        relay.anchor(graph, chain, 149)
        stakes = reg.stakes()
        att = {refs["good_body"]: ["n1", "n2"], refs["bad_body"]: ["n1"]}
        # Unfinalized anchor not consumed.
        before = compute_manifest(149, chain.memos, graph.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=stakes, attestations=att)
        self.assertEqual(before["cairns_consumed_count"], 0)
        self.assertEqual(before["trust"], {})
        self.assertEqual(before["anchors_used"], [])
        chain.finalize(150)
        # Finalized at 150, but query slot 149 cannot see future finality.
        self.assertEqual(
            compute_manifest(149, chain.memos, graph.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=stakes, attestations=att)["cairns_consumed_count"],
            0,
        )
        m_early = compute_manifest(150, chain.memos, graph.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=stakes, attestations=att)
        self.assertEqual(m_early["cairns_consumed_count"], 7)
        self.assertEqual(m_early["last_covered_seq"], 6)
        # Trust only appears for good result at verify, and removed for bad after retract.
        self.assertEqual(m_early["trust"], {refs["good_body"]: 0.92})
        self.assertNotIn(refs["bad_body"], m_early["trust"])
        self.assertTrue(all(e["event"] in ("verify", "retract") for e in m_early["trust_events"]))
        # Wrong verify retract + slash.
        self.assertEqual(len(m_early["slashed"]), 1)
        slash = m_early["slashed"][0]
        self.assertEqual(slash["key"], verifier.pub_hex)
        self.assertEqual(slash["amount"], 100)
        self.assertEqual(m_early["stakes"][verifier.pub_hex], 0)
        self.assertEqual(m_early["stakes"][worker.pub_hex], 100)
        self.assertIn(refs["verify2_bad"].hash(), m_early["invalid_verifies"])
        experts = list(m_early["experts"].values())
        by_body = {e["expert_id"]: e for e in experts}
        self.assertEqual(by_body[refs["bad_body"]]["status"], "dropped")
        self.assertFalse(by_body[refs["bad_body"]]["canonical"])
        # At slot 310 challenge window W=150 elapsed for result slot 11.
        m310 = compute_manifest(
            310,
            chain.memos,
            graph.inscribed,
            params=FIRST_TEST_PARAMS,
            prev_manifest=m_early,
            genesis_stakes=stakes,
            attestations=att,
        )
        good = {e["expert_id"]: e for e in m310["experts"].values()}[refs["good_body"]]
        self.assertEqual(good["status"], "canonical")
        self.assertTrue(good["canonical"])
        self.assertEqual(good["trust"], 0.92)
        self.assertEqual(good["verifiers"], [verifier.pub_hex])
        # Unanchored extra post ignored.
        extra = {"seq": 7, "cairn_hash": _h("extra"), "text": "junk", "pubkey": worker.pub_hex, "profile": "swarm_staked"}
        m_extra = compute_manifest(310, chain.memos, list(graph.inscribed) + [extra], params=FIRST_TEST_PARAMS, genesis_stakes=stakes, attestations=att)
        self.assertEqual(m_extra["cairns_consumed_count"], 7)

    def test_verifier_same_key_rejected(self):
        worker = Ed25519Key("selfverify-worker")
        reg = SwarmRegistry()
        reg.register_staked(worker, 100)
        graph = MockAIChatGraph(reg, env={})
        paid = RelayNode("paid", env=dict(SWARM_NODE_ENV))
        eval_set = _h("eval")
        task = _h("task")
        claim = Cairn("claim", task, task, 10, _h("c"), lease=100)
        result = Cairn("result", task, claim.hash(), 11, _h("body"), score=Score(0.9, eval_set))
        self_verify = Cairn("verify", task, result.hash(), 12, _h("vbody"), score=Score(0.99, eval_set))
        for cairn in (claim, result, self_verify):
            _post_live(graph, reg, worker, cairn, paid, now=cairn.slot * 0.4)
        chain = MockSolanaMemoChain()
        AnchorRelay("anchor", env=dict(SWARM_NODE_ENV)).anchor(graph, chain, 149)
        chain.finalize(150)
        m = compute_manifest(310, chain.memos, graph.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=reg.stakes())
        self.assertIn("verifier_same_as_worker", [i["reason"] for i in m["ignored"]])
        self.assertEqual(m["trust"], {})
        expert = list(m["experts"].values())[0]
        self.assertEqual(expert["status"], "unverified")
        self.assertFalse(expert["canonical"])
        # Trail validator also rejects the same-key verify.
        trail = validate_cairn_trail(graph.inscribed, registry=reg, genesis_stakes=reg.stakes(), expected_pow_bits=8)
        self.assertFalse(trail["valid"])
        self.assertTrue(any("verifier same key" in e for e in trail["errors"]))

    def test_missed_window_rolls_to_next(self):
        key = Ed25519Key("rollover-worker")
        reg = SwarmRegistry()
        reg.register_staked(key, 100)
        graph = MockAIChatGraph(reg, env={})
        paid = RelayNode("paid", env=dict(SWARM_NODE_ENV))
        task = _h("roll-task")
        claim = Cairn("claim", task, task, 30, _h("roll-c1"), lease=100)
        result = Cairn("result", task, claim.hash(), 40, _h("roll-r1"), score=Score(0.9, _h("eval")))
        task2 = _h("roll-task2")
        claim2 = Cairn("claim", task2, task2, 200, _h("roll-c2"), lease=100)
        for cairn in (claim, result, claim2):
            _post_live(graph, reg, key, cairn, paid, now=cairn.slot * SECONDS_PER_SLOT)
        chain = MockSolanaMemoChain()
        relay = AnchorRelay("roll-anchor", env=dict(SWARM_NODE_ENV))
        # No anchor in window 0 (slots 0..149); anchor in window 1 at slot 299.
        memo = relay.anchor(graph, chain, 299)
        self.assertEqual(memo.window, 1)
        self.assertEqual(memo.count, 3)
        self.assertEqual(memo.upto_seq, 2)
        chain.finalize(300)
        m200 = compute_manifest(200, chain.memos, graph.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=reg.stakes())
        m299 = compute_manifest(299, chain.memos, graph.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=reg.stakes())
        m300 = compute_manifest(300, chain.memos, graph.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=reg.stakes())
        self.assertEqual(m200["cairns_consumed_count"], 0)
        self.assertEqual(m299["cairns_consumed_count"], 0)
        self.assertEqual(m300["cairns_consumed_count"], 3)
        self.assertEqual(m300["anchors_used"][0]["window"], 1)
        self.assertEqual(m300["cairns_consumed"][:2], [claim.hash(), result.hash()])

    def test_manifest_deterministic_across_nodes(self):
        reg_a, worker_a, verifier_a, graph_a, paid_a, refs_a = self._build_trail()
        chain_a = MockSolanaMemoChain()
        AnchorRelay("anchor-a", env=dict(SWARM_NODE_ENV)).anchor(graph_a, chain_a, 149)
        chain_a.finalize(150)
        att_a = {refs_a["good_body"]: ["n1", "n2"]}
        a_early = compute_manifest(150, chain_a.memos, graph_a.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=reg_a.stakes(), attestations=att_a)
        a_late = compute_manifest(310, chain_a.memos, graph_a.inscribed, params=FIRST_TEST_PARAMS, prev_manifest=a_early, genesis_stakes=reg_a.stakes(), attestations=att_a)

        # Independently rebuild the same trail with fresh deterministic keys/objects.
        reg_b, worker_b, verifier_b, graph_b, paid_b, refs_b = self._build_trail()
        self.assertEqual([p.cairn_hash for p in graph_a.inscribed], [p.cairn_hash for p in graph_b.inscribed])
        chain_b = MockSolanaMemoChain()
        AnchorRelay("anchor-b", env=dict(SWARM_NODE_ENV)).anchor(graph_b, chain_b, 149)
        chain_b.finalize(150)
        self.assertEqual(chain_a.memos[0].root, chain_b.memos[0].root)
        self.assertEqual(chain_a.memos[0].text, chain_b.memos[0].text)
        b_early = compute_manifest(150, chain_b.memos, graph_b.inscribed, params=FIRST_TEST_PARAMS, genesis_stakes=reg_b.stakes(), attestations={refs_b["good_body"]: ["n1", "n2"]})
        b_late = compute_manifest(310, chain_b.memos, graph_b.inscribed, params=FIRST_TEST_PARAMS, prev_manifest=b_early, genesis_stakes=reg_b.stakes(), attestations={refs_b["good_body"]: ["n1", "n2"]})
        self.assertEqual(a_early["manifest_hash"], b_early["manifest_hash"])
        self.assertEqual(a_late["manifest_hash"], b_late["manifest_hash"])
        self.assertEqual(a_late["trust"], b_late["trust"])
        self.assertEqual(a_late["experts"], b_late["experts"])
        self.assertEqual(a_late["stakes"], b_late["stakes"])
        # Recompute from serialized copies is identical too.
        ser = compute_manifest(
            310,
            [m.to_dict() for m in chain_a.memos],
            [p.to_dict() for p in graph_a.inscribed],
            params=FIRST_TEST_PARAMS,
            prev_manifest=a_early,
            genesis_stakes=reg_a.stakes(),
            attestations=att_a,
        )
        self.assertEqual(ser["manifest_hash"], a_late["manifest_hash"])

    def test_params_defaults(self):
        self.assertEqual(SPEC_V4_PARAMS.k, 2)
        self.assertEqual(SPEC_V4_PARAMS.W, 150)
        self.assertEqual(SPEC_V4_PARAMS.m, 2)
        self.assertEqual(SPEC_V4_PARAMS.anchor_window_slots, 150)
        self.assertEqual(SPEC_V4_PARAMS.anchor_window_seconds, 60.0)
        self.assertEqual(FIRST_TEST_PARAMS.W, 150)


if __name__ == "__main__":
    unittest.main()
