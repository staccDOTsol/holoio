"""Tests for the generic outside agent worker (SPEC v4 cairns, no privileged APIs).

Run: /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_agent_worker -v
"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from swarm.agent_worker import (  # noqa: E402
    ANCHOR_WINDOW_SECONDS,
    ANCHOR_WINDOW_SLOTS,
    CAIRN_KINDS,
    CAIRN_SCHEMA,
    SPEC_V4_PARAMS,
    TASK_SCHEMA,
    AgentWorker,
    AnonymousRateLimiter,
    Cairn,
    ContentStore,
    Ed25519Key,
    InscribedGraphView,
    MockAIChatGraph,
    MockSwarmRegistry,
    PublicGraphView,
    RelayNode,
    Score,
    SignedPost,
    TaskSpec,
    TokenBucketRateLimiter,
    VerifierAgent,
    anchor_windows,
    canonical_json,
    derive_state,
    leading_zero_bits,
    make_signed_post,
    merkle_root,
    mine_pow,
    post_task,
    pow_digest,
    pow_ok,
    sha256_hex,
    task_views,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def toy_eval(task, payload):
    dataset = task["dataset"]
    answers = payload.get("answers", {}) if isinstance(payload, dict) else {}
    return sum(1 for item in dataset if answers.get(item["input"]) == item["expected"]) / len(dataset)


def honest_work(task):
    return {"answers": {item["input"]: item["expected"] for item in task["dataset"]}}


def bad_work(task):
    return {"answers": {item["input"]: "wrong" for item in task["dataset"]}}


def make_task(idx=0, *, lease_slots=150, n_items=4, domain="old-faithful-slot-eval"):
    eval_set = sha256_hex(f"old-faithful:eval-set:{domain}:{idx}")
    dataset = tuple(
        {"input": f"{domain}:{idx}:item:{i}", "expected": f"ans-{sha256_hex(f'{domain}:{idx}:{i}')[:8]}"}
        for i in range(n_items)
    )
    return TaskSpec(
        domain=domain,
        eval_set=eval_set,
        dataset=dataset,
        score_bar=0.8,
        tolerance=0.02,
        lease_slots=lease_slots,
    )


class TestWorld:
    def __init__(self, env=None):
        self.registry = MockSwarmRegistry()
        if env is None:
            env = {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}
        self.graph = MockAIChatGraph(self.registry, env=env)
        self.store = ContentStore()
        self.paid = self.graph.relay_node.can_inscribe
        self.view = InscribedGraphView(self.graph) if self.paid else PublicGraphView(self.graph)
        self.keys = {}

    def key(self, name, *, staked=True, swarm=True, stake=100):
        key = Ed25519Key(f"test:{name}")
        self.keys[name] = key
        self.registry.register(key, name, staked=staked, swarm=swarm, stake=stake)
        return key

    def worker(self, name, *, work_fn=honest_work, eval_fn=toy_eval, view=None, **kw):
        return AgentWorker(
            self.keys[name],
            self.view if view is None else view,
            self.store,
            work_fn=work_fn,
            eval_fn=eval_fn,
            name=f"agent-{name}",
            **kw,
        )

    def verifier(self, name, *, eval_fn=toy_eval, view=None, colluding=False, **kw):
        return VerifierAgent(
            self.keys[name],
            self.view if view is None else view,
            self.store,
            eval_fn=eval_fn,
            name=f"verifier-{name}",
            colluding=colluding,
            **kw,
        )

    def post_task(self, spec, slot):
        return post_task(self.keys["issuer"], self.graph, spec, slot=slot)

    def derive(self, reference_eval=toy_eval):
        return derive_state(
            self.graph.read_trail(),
            self.registry.public(),
            SPEC_V4_PARAMS,
            store=self.store,
            reference_eval=reference_eval,
        )


def dummy_claim(slot, tag):
    task = sha256_hex(f"dummy-task:{tag}")
    return Cairn(
        kind="claim",
        task=task,
        prev=task,
        slot=slot,
        body=sha256_hex(f"dummy-body:{tag}"),
        lease=10,
    )


# ---------------------------------------------------------------------------
# Schema, crypto, PoW, rate limiters
# ---------------------------------------------------------------------------


class TestSchemaAndPrimitives(unittest.TestCase):
    def test_cairn_roundtrip_canonical_hash_and_validation(self):
        score = Score(value=0.9375, eval_set=sha256_hex("eval-set"), tolerance=0.02)
        cairn = Cairn(
            kind="result",
            task=sha256_hex("task"),
            prev=sha256_hex("claim"),
            slot=123,
            body=sha256_hex("payload"),
            score=score,
        )
        text = cairn.text()
        self.assertEqual(text, canonical_json(cairn.to_dict()))
        self.assertEqual(cairn.hash(), sha256_hex(text.encode("utf-8")))
        roundtrip = Cairn.from_text(text)
        self.assertEqual(roundtrip, cairn)
        self.assertEqual(roundtrip.to_dict()["schema"], CAIRN_SCHEMA)

        claim = Cairn(
            kind="claim",
            task=sha256_hex("task"),
            prev=sha256_hex("task"),
            slot=1,
            body=sha256_hex("b"),
            lease=150,
        )
        self.assertEqual(Cairn.from_text(claim.text()).lease, 150)

        # handoff is valid, no lease, no score
        handoff = Cairn(
            kind="handoff",
            task=sha256_hex("task"),
            prev=sha256_hex("prev"),
            slot=2,
            body=sha256_hex("note"),
        )
        self.assertEqual(Cairn.from_text(handoff.text()).kind, "handoff")
        self.assertEqual(set(CAIRN_KINDS), {"claim", "result", "verify", "handoff", "retract"})

        # claim requires lease
        with self.assertRaises(ValueError):
            Cairn(kind="claim", task=sha256_hex("t"), prev=sha256_hex("t"), slot=1, body=sha256_hex("b")).validate()
        with self.assertRaises(ValueError):
            Cairn(kind="claim", task=sha256_hex("t"), prev=sha256_hex("t"), slot=1, body=sha256_hex("b"), lease=0).validate()
        # lease only on claim
        with self.assertRaises(ValueError):
            Cairn(kind="result", task=sha256_hex("t"), prev=sha256_hex("c"), slot=1, body=sha256_hex("b"), lease=10, score=score).validate()
        # result/verify require score
        with self.assertRaises(ValueError):
            Cairn(kind="result", task=sha256_hex("t"), prev=sha256_hex("c"), slot=1, body=sha256_hex("b")).validate()
        with self.assertRaises(ValueError):
            Cairn(kind="verify", task=sha256_hex("t"), prev=sha256_hex("r"), slot=1, body=sha256_hex("b")).validate()
        # score only on result/verify
        with self.assertRaises(ValueError):
            Cairn(kind="retract", task=sha256_hex("t"), prev=sha256_hex("r"), slot=1, body=sha256_hex("b"), score=score).validate()
        # bad eval_set
        with self.assertRaises(ValueError):
            Score(value=1.0, eval_set="not-hex").validate()
        # unknown field / wrong schema
        obj = claim.to_dict()
        obj["extra"] = 1
        with self.assertRaises(ValueError):
            Cairn.from_dict(obj)
        obj = claim.to_dict()
        obj["schema"] = "qwg/cairn/2"
        with self.assertRaises(ValueError):
            Cairn.from_dict(obj)

    def test_task_spec_roundtrip_and_cap(self):
        spec = make_task(1)
        text = spec.text()
        self.assertEqual(text, canonical_json(spec.to_dict()))
        self.assertEqual(spec.hash(), sha256_hex(text.encode("utf-8")))
        self.assertEqual(TaskSpec.from_text(text), spec)
        self.assertEqual(spec.to_dict()["schema"], TASK_SCHEMA)
        with self.assertRaises(ValueError):
            TaskSpec(domain="d", eval_set="abc", dataset=spec.dataset).validate()
        with self.assertRaises(ValueError):
            TaskSpec(domain="d", eval_set=sha256_hex("e"), dataset=()).validate()
        huge = TaskSpec(
            domain="d",
            eval_set=sha256_hex("e"),
            dataset=tuple({"input": "x" * 200, "expected": "y" * 200} for _ in range(10)),
        )
        with self.assertRaises(ValueError):
            huge.validate()

    def test_ed25519_sign_verify_and_content_store(self):
        key = Ed25519Key("unit-key")
        msg = b"hello swarm"
        sig = key.sign(msg)
        self.assertTrue(key.verify(msg, sig))
        self.assertTrue(Ed25519Key.verify_with_pubkey(key.pub_hex, msg, sig))
        self.assertFalse(key.verify(b"other", sig))
        self.assertFalse(Ed25519Key.verify_with_pubkey(key.pub_hex, msg, "00" * 64))

        store = ContentStore()
        addr = store.put({"b": 2, "a": 1})
        self.assertEqual(addr, sha256_hex(canonical_json({"a": 1, "b": 2})))
        self.assertEqual(store.get_json(addr), {"a": 1, "b": 2})
        self.assertIsNone(store.get(sha256_hex("missing")))
        # content address is verified on read
        store._blobs[addr] = b"tampered"
        self.assertIsNone(store.get(addr))

    def test_pow_bits(self):
        key = Ed25519Key("pow-key")
        text = dummy_claim(1, "pow").text().encode("utf-8")
        for bits in (8, 14):
            nonce = mine_pow(key.pub_hex, text, bits)
            self.assertTrue(pow_ok(key.pub_hex, text, nonce, bits))
            digest = pow_digest(key.pub_hex, text, nonce)
            self.assertGreaterEqual(leading_zero_bits(digest), bits)
        self.assertTrue(pow_ok(key.pub_hex, text, 0, 0))
        self.assertGreaterEqual(leading_zero_bits(b"\x00\x0f" + b"\xff" * 30), 12)
        self.assertEqual(leading_zero_bits(b"\xff" * 32), 0)
        self.assertEqual(leading_zero_bits(b"\x00" * 32), 256)

    def test_rate_limiters(self):
        anon = AnonymousRateLimiter(max_posts=2, window_seconds=1800.0)
        self.assertEqual(anon.allow("k", 0.0), (True, "ok"))
        self.assertEqual(anon.allow("k", 10.0), (True, "ok"))
        self.assertEqual(anon.allow("k", 20.0), (False, "anonymous_rate_limit"))
        self.assertEqual(anon.allow("other", 20.0), (True, "ok"))
        self.assertEqual(anon.allow("k", 1800.0), (True, "ok"))  # first post fell out of window

        bucket = TokenBucketRateLimiter(capacity=60, refill_per_second=1.0)
        for _ in range(60):
            self.assertEqual(bucket.allow("s", 0.0), (True, "ok"))
        self.assertEqual(bucket.allow("s", 0.0), (False, "staked_burst_limit"))
        self.assertAlmostEqual(bucket.tokens("s", 5.0), 5.0)
        for _ in range(5):
            self.assertEqual(bucket.allow("s", 5.0), (True, "ok"))
        self.assertEqual(bucket.allow("s", 5.0), (False, "staked_burst_limit"))

    def test_merkle_root_and_anchor_windows(self):
        self.assertEqual(merkle_root([]), sha256_hex(b""))
        self.assertEqual(merkle_root(["a", "b"]), merkle_root([b"a", b"b"]))
        self.assertNotEqual(merkle_root(["a", "b"]), merkle_root(["a", "c"]))
        self.assertEqual(len(merkle_root(["a", "b", "c"])), 64)

        posts = [
            {"seq": 0, "hash": sha256_hex("p0"), "text": dummy_claim(10, "m0").text(), "pubkey": "00" * 32},
            {"seq": 1, "hash": sha256_hex("p1"), "text": dummy_claim(200, "m1").text(), "pubkey": "00" * 32},
            {"seq": 2, "hash": sha256_hex("p2"), "text": dummy_claim(250, "m2").text(), "pubkey": "00" * 32},
        ]
        windows = anchor_windows(posts, 150)
        self.assertEqual([w["window"] for w in windows], [0, 1])
        self.assertEqual([w["post_count"] for w in windows], [1, 2])
        self.assertEqual(sum(w["post_count"] for w in windows), len(posts))
        self.assertTrue(all(len(w["merkle_root"]) == 64 for w in windows))
        self.assertEqual(ANCHOR_WINDOW_SECONDS, 60)
        self.assertEqual(ANCHOR_WINDOW_SLOTS, 150)


# ---------------------------------------------------------------------------
# Agent loop happy path
# ---------------------------------------------------------------------------


class TestAgentLoopHappyPath(unittest.TestCase):
    def setUp(self):
        self.sim = TestWorld()
        self.sim.key("issuer", stake=0)
        for name in ("a", "v1", "v2"):
            self.sim.key(name, stake=100)
        self.task = make_task(0)
        self.sim.post_task(self.task, 100)
        self.tid = self.task.hash()
        self.a = self.sim.worker("a")
        self.v1 = self.sim.verifier("v1")
        self.v2 = self.sim.verifier("v2")

    def test_discover_claim_work_upload_result_cairn(self):
        sim = self.sim
        open_list = self.a.discover_open_tasks(101)
        self.assertEqual(len(open_list), 1)
        self.assertEqual(open_list[0]["task_id"], self.tid)
        self.assertFalse(open_list[0]["live_lease"])

        rec = self.a.run_once(101)
        self.assertEqual(rec["status"], "result_posted")
        self.assertTrue(rec["result_valid"])
        self.assertEqual(rec["claimed_score"], 1.0)
        self.assertEqual(rec["true_score"], 1.0)

        trail = sim.graph.read_trail()
        kinds = [p.cairn.kind for p in trail if p.cairn is not None]
        self.assertEqual(kinds, ["claim", "result"])

        claim_post, result_post = [p for p in trail if p.cairn is not None]
        claim = claim_post.cairn
        result = result_post.cairn
        self.assertEqual(claim.kind, "claim")
        self.assertEqual(claim.task, self.tid)
        self.assertEqual(claim.prev, self.tid)
        self.assertEqual(claim.lease, self.task.lease_slots)
        self.assertEqual(result.kind, "result")
        self.assertEqual(result.task, self.tid)
        self.assertEqual(result.prev, claim_post.hash)
        self.assertEqual(result.score.eval_set, self.task.eval_set)
        self.assertAlmostEqual(result.score.value, 1.0)
        self.assertNotEqual(claim_post.pubkey, claim_post.sig)

        # Signed + PoW-stamped post envelope verifies under swarm bits (8).
        for post in trail:
            if post.pubkey == self.a.pubkey:
                signed = SignedPost(text=post.text, pubkey=post.pubkey, sig=post.sig, nonce=post.nonce)
                self.assertTrue(signed.verify(required_bits=8))

        # Payload stays off-chain at a content address matching the cairn body.
        payload = sim.store.get_json(result.body)
        self.assertEqual(payload, honest_work({"dataset": list(self.task.dataset)}))
        self.assertEqual(result.body, sha256_hex(canonical_json(payload)))

        # Result alone counts for nothing: trust has not moved.
        state = sim.derive()
        self.assertEqual(state["trust"].get(self.a.pubkey, 0.0), 0.0)
        self.assertEqual(state["trust_history"], [])
        self.assertEqual(len(state["verifies"]), 0)
        self.assertEqual([r["reason"] for r in state["rejected"]], [])
        self.assertFalse(task_views(state, 101)[0]["verified"])

    def test_trust_moves_only_on_verify_and_needs_k_distinct_verifiers(self):
        sim = self.sim
        rec = self.a.run_once(101)
        self.assertTrue(rec["result_valid"])

        actions = self.v1.verify_results(105)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["action"], "verify")
        state1 = sim.derive()
        self.assertEqual(state1["trust"][self.a.pubkey], 0.5)
        self.assertEqual(len(state1["verifies"]), 1)
        view1 = task_views(state1, 105)[0]
        self.assertFalse(view1["verified"])  # k=2 not reached with one verify

        again = self.v1.verify_results(106)
        self.assertEqual(again, [])  # verifier does not double-verify
        self.assertEqual(len(sim.derive()["verifies"]), 1)

        actions2 = self.v2.verify_results(106)
        self.assertEqual(len(actions2), 1)
        state2 = sim.derive()
        self.assertEqual(state2["trust"][self.a.pubkey], 0.75)
        view2 = task_views(state2, 106)[0]
        self.assertTrue(view2["verified"])
        self.assertEqual(len({v["author"] for v in view2["valid_verifies"]}), 2)
        self.assertEqual(len(state2["trust_history"]), 2)
        self.assertEqual(state2["trust_history"][-1]["trust_after"], 0.75)
        # No rejected posts anywhere in the honest path.
        self.assertEqual(state2["rejected"], [])
        # Verifier is never the worker.
        self.assertTrue(all(v["author"] != self.a.pubkey for v in state2["verifies"]))

    def test_agent_skips_task_with_live_lease(self):
        sim = self.sim
        sim.key("b", stake=100)
        b = sim.worker("b")
        first = self.a.run_once(101, stall=True)
        self.assertEqual(first["status"], "claimed_stalled")
        trail_len_after_claim = len(sim.graph.read_trail())

        # Open-task discovery hides tasks with live leases.
        self.assertEqual(b.discover_open_tasks(102), [])
        # Explicitly asking about the task checks the live lease and skips.
        skipped = b.run_once(102, task_id=self.tid)
        self.assertEqual(skipped["status"], "skipped_live_lease")
        self.assertEqual(skipped["claim"]["holder"], self.a.pubkey)
        self.assertEqual(skipped["claim"]["deadline"], 101 + self.task.lease_slots)
        self.assertEqual(len(sim.graph.read_trail()), trail_len_after_claim)  # no post made
        self.assertEqual(len(sim.derive()["claims"]), 1)


# ---------------------------------------------------------------------------
# Duplicate claim rejection
# ---------------------------------------------------------------------------


class TestDuplicateClaimRejection(unittest.TestCase):
    def test_duplicate_claim_while_lease_live_is_rejected_by_trail(self):
        sim = TestWorld()
        sim.key("issuer", stake=0)
        for name in ("a", "b", "c", "v1", "v2"):
            sim.key(name, stake=100)
        task = make_task(20, lease_slots=50)
        sim.post_task(task, 200)
        tid = task.hash()
        workers = {n: sim.worker(n) for n in ("a", "b", "c")}

        sim.graph.set_slot(201)
        attempts = {n: workers[n].post_claim(tid, 201) for n in ("a", "b", "c")}
        # The graph accepts all three signed posts; first claim wins on the trail.
        self.assertTrue(all(attempts[n]["ok"] for n in attempts))
        state = sim.derive()
        accepted = [c for c in state["claims"] if c["task"] == tid]
        self.assertEqual(len(accepted), 1)
        dups = [r for r in state["rejected"] if r["reason"] == "duplicate_claim_live_lease"]
        self.assertEqual(len(dups), 2)
        self.assertEqual({r["holder"] for r in dups}, {accepted[0]["author"]})
        self.assertTrue(all(r["holder_deadline"] == 251 for r in dups))

        # Agents that check first skip instead of posting.
        for n in ("a", "b", "c"):
            res = workers[n].claim_if_free(tid, 201)
            self.assertEqual(res["status"], "skipped_live_lease")
            self.assertEqual(res["holder"], accepted[0]["author"])

        winner = next(n for n in ("a", "b", "c") if attempts[n]["claim_id"] == accepted[0]["id"])
        winner_result = workers[winner].submit_result(tid, accepted[0]["id"], 202, payload=honest_work(state["tasks"][tid]))
        self.assertEqual(winner_result["status"], "result_posted")

        # A loser's result referencing its rejected claim is rejected by the trail.
        task_dict = state["tasks"][tid]
        for n in ("a", "b", "c"):
            if n == winner:
                continue
            body = sim.store.put(honest_work(task_dict))
            score = Score(value=1.0, eval_set=task_dict["eval_set"], tolerance=task_dict["tolerance"])
            cairn = Cairn(kind="result", task=tid, prev=attempts[n]["claim_id"], slot=202, body=body, score=score)
            post = make_signed_post(workers[n].key, cairn, 8)
            sim.view.post(post)
            rejects = [r for r in sim.derive()["rejected"] if r.get("post_hash") == cairn.hash()]
            self.assertEqual(rejects[0]["reason"], "result_prev_not_claim")

        mid = sim.derive()
        valid_results = [r for r in mid["results"] if r["valid"] and r["task"] == tid]
        self.assertEqual(len(valid_results), 1)
        self.assertEqual(valid_results[0]["author"], workers[winner].pubkey)

        sim.verifier("v1").verify_results(205)
        sim.verifier("v2").verify_results(206)
        final = sim.derive()
        for n in ("a", "b", "c"):
            trust = final["trust"].get(workers[n].pubkey, 0.0)
            if n == winner:
                self.assertGreater(trust, 0.0)
            else:
                self.assertEqual(trust, 0.0)

    def test_result_must_come_from_claimant(self):
        sim = TestWorld()
        sim.key("issuer", stake=0)
        for name in ("a", "b"):
            sim.key(name, stake=100)
        task = make_task(21)
        sim.post_task(task, 100)
        tid = task.hash()
        a = sim.worker("a")
        b = sim.worker("b")
        a.run_once(101, stall=True)
        state = sim.derive()
        task_dict = state["tasks"][tid]
        claim_id = state["claims"][0]["id"]

        body = sim.store.put(honest_work(task_dict))
        score = Score(value=1.0, eval_set=task_dict["eval_set"], tolerance=task_dict["tolerance"])
        forged = Cairn(kind="result", task=tid, prev=claim_id, slot=102, body=body, score=score)
        sim.view.post(make_signed_post(b.key, forged, 8))
        rejects = [r for r in sim.derive()["rejected"] if r.get("post_hash") == forged.hash()]
        self.assertEqual(rejects[0]["reason"], "result_not_claimant")
        self.assertEqual(sim.derive()["results"], [])


# ---------------------------------------------------------------------------
# Lease lapse / steal
# ---------------------------------------------------------------------------


class TestLeaseLapseSteal(unittest.TestCase):
    def test_lease_lapse_allows_steal_and_rejects_late_result(self):
        sim = TestWorld()
        sim.key("issuer", stake=0)
        for name in ("a", "b", "v1", "v2"):
            sim.key(name, stake=100)
        task = make_task(30, lease_slots=10)
        sim.post_task(task, 300)
        tid = task.hash()
        a = sim.worker("a")
        b = sim.worker("b")

        claim_a = a.run_once(305, stall=True)
        self.assertEqual(claim_a["status"], "claimed_stalled")
        claim_id_a = claim_a["claim_id"]

        # Lease deadline is 305 + 10 = 315; still live at 312.
        read = b.claim_if_free(tid, 312)
        self.assertEqual(read["status"], "skipped_live_lease")
        self.assertEqual(read["holder"], a.pubkey)
        self.assertEqual(read["deadline"], 315)
        self.assertEqual(b.run_once(312, task_id=tid)["status"], "skipped_live_lease")

        # At 316 the lease has lapsed, so b may claim and work.
        steal = b.run_once(316)
        self.assertEqual(steal["status"], "result_posted")
        self.assertTrue(steal["result_valid"])
        self.assertNotEqual(steal["claim_id"], claim_id_a)
        mid = sim.derive()
        old_claim = mid["claims_by_id"][claim_id_a]
        self.assertEqual(old_claim["superseded_at"], 316)
        self.assertEqual(old_claim["superseded_by"], steal["claim_id"])

        # Lapsed claimant wakes up and posts a late result: trail rejects it.
        task_dict = mid["tasks"][tid]
        late = a.submit_result(tid, claim_id_a, 318, payload=honest_work(task_dict))
        self.assertTrue(late["ok"])  # signed post accepted by graph
        rejects = [r for r in sim.derive()["rejected"] if r.get("post_hash") == late["result_id"]]
        self.assertEqual(rejects[0]["reason"], "claim_lapsed")

        sim.verifier("v1").verify_results(320)
        sim.verifier("v2").verify_results(321)
        final = sim.derive()
        valid_results = [r for r in final["results"] if r["valid"] and r["task"] == tid]
        self.assertEqual(len(valid_results), 1)
        self.assertEqual(valid_results[0]["author"], b.pubkey)
        self.assertEqual(final["trust"].get(b.pubkey), 0.75)
        self.assertEqual(final["trust"].get(a.pubkey, 0.0), 0.0)
        # Late rejected result does not slash; it simply counts for nothing.
        self.assertEqual(final["slashed"], {})

    def test_claim_after_lapse_is_live_again(self):
        sim = TestWorld()
        sim.key("issuer", stake=0)
        for name in ("a", "b"):
            sim.key(name, stake=100)
        task = make_task(31, lease_slots=5)
        sim.post_task(task, 500)
        tid = task.hash()
        a = sim.worker("a")
        b = sim.worker("b")
        c1 = a.run_once(501, stall=True)
        # At 506 (= 501 + 5) the lease is expired and the task is open again.
        views = [v for v in task_views(sim.derive(), 506) if v["task_id"] == tid]
        self.assertTrue(views[0]["open"])
        self.assertFalse(views[0]["live_lease"])
        c2 = b.run_once(506)
        self.assertEqual(c2["status"], "result_posted")
        self.assertTrue(c2["result_valid"])
        self.assertNotEqual(c1["claim_id"], c2["claim_id"])


# ---------------------------------------------------------------------------
# Retract / slash on wrong result and wrong verify
# ---------------------------------------------------------------------------


class TestRetractAndSlash(unittest.TestCase):
    def test_wrong_result_and_colluding_verify_are_retracted_and_slashed(self):
        sim = TestWorld()
        sim.key("issuer", stake=0)
        for name in ("rogue_worker", "rogue_verifier", "v1", "v2"):
            sim.key(name, stake=100)
        task = make_task(40)
        sim.post_task(task, 400)
        tid = task.hash()

        rogue = sim.worker("rogue_worker", work_fn=bad_work)
        liar = rogue.run_once(401, score_override=1.0)
        self.assertEqual(liar["status"], "result_posted")
        self.assertAlmostEqual(liar["true_score"], 0.0)
        self.assertAlmostEqual(liar["claimed_score"], 1.0)
        self.assertTrue(liar["result_valid"])

        rogue_v = sim.verifier("rogue_verifier", colluding=True)
        collude = rogue_v.verify_results(402)
        self.assertEqual(len(collude), 1)
        self.assertEqual(collude[0]["action"], "verify")
        self.assertTrue(collude[0]["colluding"])

        provisional = sim.derive(reference_eval=None)
        self.assertEqual(provisional["trust"][rogue.pubkey], 0.5)
        self.assertEqual(len([v for v in provisional["verifies"] if v["valid"]]), 1)

        v1 = sim.verifier("v1")
        v2 = sim.verifier("v2")
        r1 = v1.verify_results(404)
        self.assertEqual(r1[0]["action"], "retract_result")
        self.assertAlmostEqual(r1[0]["observed_score"], 0.0)
        r2 = v2.verify_results(405)
        self.assertEqual(r2[0]["action"], "retract_result")
        # quorum = 2 distinct staked verifiers
        mid = sim.derive()
        result = next(r for r in mid["results"] if r["id"] == liar["result_id"])
        self.assertTrue(result["retracted"])
        self.assertEqual(result["invalid_reason"], "retract_upheld")
        self.assertEqual(mid["slashed"].get(rogue.pubkey), SPEC_V4_PARAMS.slash_amount)
        self.assertEqual(mid["stakes"][rogue.pubkey], 0)
        self.assertEqual(mid["trust"].get(rogue.pubkey, 0.0), 0.0)

        # The colluding verify is revoked, then disputed by two honest verifiers.
        bad_verify = next(v for v in mid["verifies"] if v["author"] == rogue_v.pubkey)
        self.assertTrue(bad_verify["revoked_by_result"])
        self.assertFalse(bad_verify["valid"])

        d1 = v1.dispute_bad_verifies(406)
        self.assertEqual(d1[0]["action"], "retract_verify")
        self.assertEqual(d1[0]["bad_verifier"], rogue_v.pubkey)
        d2 = v2.dispute_bad_verifies(407)
        self.assertEqual(d2[0]["action"], "retract_verify")
        self.assertEqual(v1.dispute_bad_verifies(408), [])

        final = sim.derive()
        bad_verify = next(v for v in final["verifies"] if v["author"] == rogue_v.pubkey)
        self.assertTrue(bad_verify["retracted"])
        self.assertEqual(bad_verify["invalid_reason"], "retract_upheld")
        self.assertEqual(final["slashed"].get(rogue_v.pubkey), SPEC_V4_PARAMS.slash_amount)
        self.assertEqual(final["stakes"][rogue_v.pubkey], 0)
        self.assertEqual(final["trust"].get(rogue.pubkey, 0.0), 0.0)
        self.assertEqual(len(final["upheld_retracts"]), 2)
        for upheld in final["upheld_retracts"]:
            truthful = [v for v in upheld["votes"] if v["evidence_ok"]]
            self.assertEqual(len(truthful), 2)
            self.assertTrue(upheld["target_wrong"])
            self.assertEqual(upheld["truth_score"], 0.0)

    def test_single_retract_below_quorum_does_not_slash(self):
        sim = TestWorld()
        sim.key("issuer", stake=0)
        for name in ("rogue_worker", "v1"):
            sim.key(name, stake=100)
        task = make_task(41)
        sim.post_task(task, 400)
        rogue = sim.worker("rogue_worker", work_fn=bad_work)
        liar = rogue.run_once(401, score_override=1.0)
        v1 = sim.verifier("v1")
        v1.verify_results(404)
        state = sim.derive()
        result = next(r for r in state["results"] if r["id"] == liar["result_id"])
        self.assertFalse(result["retracted"])
        self.assertEqual(state["slashed"], {})
        self.assertEqual(state["retracts_not_upheld"][0]["quorum"], 2)
        self.assertEqual(len(state["retracts_not_upheld"][0]["votes"]), 1)

    def test_honest_result_is_not_retracted(self):
        sim = TestWorld()
        sim.key("issuer", stake=0)
        for name in ("a", "v1", "v2"):
            sim.key(name, stake=100)
        task = make_task(42)
        sim.post_task(task, 400)
        a = sim.worker("a")
        a.run_once(401)
        v1 = sim.verifier("v1")
        v2 = sim.verifier("v2")
        self.assertEqual(v1.verify_results(405)[0]["action"], "verify")
        self.assertEqual(v2.verify_results(406)[0]["action"], "verify")
        state = sim.derive()
        self.assertEqual(state["upheld_retracts"], [])
        self.assertEqual(state["slashed"], {})
        self.assertEqual(state["trust"][a.pubkey], 0.75)


# ---------------------------------------------------------------------------
# Verifier role rules
# ---------------------------------------------------------------------------


class TestVerifierRoleRules(unittest.TestCase):
    def setUp(self):
        self.sim = TestWorld()
        sim = self.sim
        sim.key("issuer", stake=0)
        for name in ("a", "unstaked", "v1", "v2"):
            sim.key(name, stake=100) if name != "unstaked" else sim.key(name, staked=False, swarm=False, stake=0)
        self.task = make_task(50)
        sim.post_task(self.task, 100)
        self.tid = self.task.hash()
        self.a = sim.worker("a")
        self.rec = self.a.run_once(101)
        self.assertTrue(self.rec["result_valid"])
        self.result_id = self.rec["result_id"]
        state = sim.derive()
        self.task_dict = state["tasks"][self.tid]

    def _verify_cairn(self, key, score_value=1.0, eval_set=None, slot=105):
        body = self.sim.store.put({"replay": "manual"})
        score = Score(value=score_value, eval_set=eval_set or self.task_dict["eval_set"], tolerance=0.02)
        cairn = Cairn(kind="verify", task=self.tid, prev=self.result_id, slot=slot, body=body, score=score)
        bits = int(self.sim.view.profile(key.pub_hex)["pow_bits"])
        self.sim.view.post(make_signed_post(key, cairn, bits))
        return cairn

    def _reject_reason(self, post_hash):
        rejects = [r for r in self.sim.derive()["rejected"] if r.get("post_hash") == post_hash]
        return rejects[0]["reason"] if rejects else None

    def test_verifier_must_not_be_worker(self):
        cairn = self._verify_cairn(self.sim.keys["a"])
        self.assertEqual(self._reject_reason(cairn.hash()), "verifier_is_worker")
        state = self.sim.derive()
        self.assertEqual(state["verifies"], [])
        self.assertEqual(state["trust"], {})

    def test_verifier_must_be_staked(self):
        cairn = self._verify_cairn(self.sim.keys["unstaked"])
        self.assertEqual(self._reject_reason(cairn.hash()), "verifier_not_staked")
        state = self.sim.derive()
        self.assertEqual(state["verifies"], [])
        self.assertEqual(state["trust"], {})

    def test_verify_score_must_agree_and_eval_set_must_match(self):
        bad_score = self._verify_cairn(self.sim.keys["v1"], score_value=0.2)
        self.assertEqual(self._reject_reason(bad_score.hash()), "verify_score_disagrees")
        bad_eval = self._verify_cairn(self.sim.keys["v1"], eval_set=sha256_hex("other-eval-set"))
        self.assertEqual(self._reject_reason(bad_eval.hash()), "eval_set_mismatch")
        # A proper verify from v2 still works and moves trust.
        ok = self._verify_cairn(self.sim.keys["v2"], score_value=1.0)
        self.assertIsNone(self._reject_reason(ok.hash()))
        self.assertEqual(self.sim.derive()["trust"][self.a.pubkey], 0.5)

    def test_retract_rules_self_retract_and_unstaked(self):
        # Honest result; worker cannot retract itself, unstaked key cannot retract.
        body = self.sim.store.put({"observed_score": 0.0, "eval_set": self.task_dict["eval_set"]})
        self_cairn = Cairn(kind="retract", task=self.tid, prev=self.result_id, slot=105, body=body)
        self.sim.view.post(make_signed_post(self.sim.keys["a"], self_cairn, 8))
        self.assertEqual(self._reject_reason(self_cairn.hash()), "self_retract")

        unstaked_cairn = Cairn(kind="retract", task=self.tid, prev=self.result_id, slot=106, body=body)
        self.sim.view.post(make_signed_post(self.sim.keys["unstaked"], unstaked_cairn, 20))
        self.assertEqual(self._reject_reason(unstaked_cairn.hash()), "retract_not_staked")
        self.assertEqual(self.sim.derive()["retracts"], [])

    def test_retract_outside_window_rejected(self):
        body = self.sim.store.put({"observed_score": 0.0, "eval_set": self.task_dict["eval_set"]})
        late = Cairn(kind="retract", task=self.tid, prev=self.result_id, slot=self.rec["slot"] + SPEC_V4_PARAMS.W + 5, body=body)
        self.sim.view.post(make_signed_post(self.sim.keys["v1"], late, 8))
        self.assertEqual(self._reject_reason(late.hash()), "retract_outside_window")


# ---------------------------------------------------------------------------
# No privileged APIs + relay queue
# ---------------------------------------------------------------------------


class MinimalClient:
    """Exposes ONLY the four public read/post methods an outside agent gets.

    The paying relay node is part of the environment: when a post is accepted
    into the queue, the node drains it (QWG_RELAY=1 + QWG_RELAY_PAY=1). The
    agent itself never sees drain/inscribe/registry mutation.
    """

    def __init__(self, graph, relay_node=None):
        self._graph = graph
        self._relay = relay_node

    def read_trail(self):
        return self._graph.read_trail()

    def post(self, post):
        res = self._graph.post(post)
        if res.get("status") == "queued" and self._relay is not None:
            self._graph.drain(self._relay)
        return res

    def profile(self, pubkey):
        return self._graph.profile(pubkey)

    def registry_public(self):
        return self._graph.registry_public()


class TestNoPrivilegedApiAndRelay(unittest.TestCase):
    def test_public_view_exposes_no_privileged_methods(self):
        graph = MockAIChatGraph(MockSwarmRegistry(), env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"})
        for view in (PublicGraphView(graph), InscribedGraphView(graph)):
            public = {m for m in dir(view) if not m.startswith("_")}
            self.assertEqual(public, {"post", "profile", "read_trail", "registry_public"})
            for forbidden in ("drain", "inscribe", "registry", "queue", "inscribed", "set_time", "set_slot", "trust", "stake", "slash"):
                self.assertFalse(hasattr(view, forbidden), forbidden)

    def test_agents_run_through_minimal_four_method_client(self):
        # Build a world manually and hand agents a client with only 4 methods.
        registry = MockSwarmRegistry()
        issuer = Ed25519Key("min-issuer")
        a_key = Ed25519Key("min-a")
        v_key = Ed25519Key("min-v")
        env = {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}
        graph = MockAIChatGraph(registry, env=env)
        registry.register(issuer, "issuer", staked=True, swarm=True, stake=0)
        registry.register(a_key, "a", staked=True, swarm=True, stake=100)
        registry.register(v_key, "v", staked=True, swarm=True, stake=100)
        store = ContentStore()
        task = make_task(60)
        post_task(issuer, graph, task, slot=100)

        client = MinimalClient(graph, RelayNode("paid-relay", env))
        self.assertFalse(hasattr(client, "drain"))
        self.assertEqual({m for m in dir(client) if not m.startswith("_")}, {"post", "profile", "read_trail", "registry_public"})

        agent = AgentWorker(a_key, client, store, work_fn=honest_work, eval_fn=toy_eval, name="min-agent")
        verifier = VerifierAgent(v_key, client, store, eval_fn=toy_eval, name="min-verifier")

        rec = agent.run_once(101)
        self.assertEqual(rec["status"], "result_posted")
        self.assertTrue(rec["result_valid"])
        # Unverified so far: trust still untouched.
        state = derive_state(client.read_trail(), client.registry_public(), SPEC_V4_PARAMS, store=store, reference_eval=toy_eval)
        self.assertEqual(state["trust"], {})

        actions = verifier.verify_results(105)
        self.assertEqual(actions[0]["action"], "verify")
        final = derive_state(client.read_trail(), client.registry_public(), SPEC_V4_PARAMS, store=store, reference_eval=toy_eval)
        self.assertEqual(final["trust"][a_key.pub_hex], 0.5)

    def test_relay_requires_both_env_flags_to_inscribe(self):
        sim = TestWorld(env={})  # relays off
        sim.key("issuer", stake=0)
        for name in ("a", "v1", "v2"):
            sim.key(name, stake=100)
        task = make_task(61)
        sim.post_task(task, 400)
        tid = task.hash()
        self.assertEqual(len(sim.graph.queue), 1)
        self.assertEqual(len(sim.graph.inscribed), 0)
        self.assertEqual(sim.graph.drain(), [])  # relays false -> nothing inscribed
        self.assertEqual(len(sim.graph.inscribed), 0)

        # Paid-flag-only or relay-flag-only nodes still cannot inscribe.
        for env in ({"QWG_RELAY": "1"}, {"QWG_RELAY_PAY": "1"}):
            node = RelayNode("node", env)
            self.assertFalse(node.can_inscribe)
            self.assertEqual(sim.graph.drain(node), [])

        a = sim.worker("a")
        self.assertEqual(a.discover_open_tasks(400), [])
        self.assertEqual(a.run_once(401)["status"], "idle")
        self.assertEqual(len(sim.graph.queue), 1)

        # Node with QWG_RELAY=1 + QWG_RELAY_PAY=1 inscribes the queued task.
        paid_node = RelayNode("paid", {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"})
        self.assertTrue(paid_node.can_inscribe)
        drained = sim.graph.drain(paid_node)
        self.assertEqual(len(drained), 1)
        self.assertEqual(len(sim.graph.inscribed), 1)
        self.assertEqual(sim.graph.status()["queue_len"], 0)

        # Now the same public agent loop completes and gets verified.
        sim.view = InscribedGraphView(sim.graph, paid_node)
        a = sim.worker("a")
        run = a.run_once(401)
        self.assertEqual(run["status"], "result_posted")
        self.assertTrue(run["result_valid"])
        sim.verifier("v1").verify_results(405)
        sim.verifier("v2").verify_results(406)
        final = sim.derive()
        self.assertEqual(final["trust"][a.pubkey], 0.75)
        self.assertEqual(len(final["upheld_retracts"]), 0)


# ---------------------------------------------------------------------------
# Swarm graph settings: PoW bits, rate limits, burst, 2000-byte cap
# ---------------------------------------------------------------------------


class TestSwarmGraphSettings(unittest.TestCase):
    def test_pow_rate_limits_burst_and_post_cap(self):
        registry = MockSwarmRegistry()
        anon = Ed25519Key("unit:anon")
        anon_staked = Ed25519Key("unit:anon-staked")
        swarm = Ed25519Key("unit:swarm")
        registry.register(anon, "anon", staked=False, swarm=False, stake=0)
        registry.register(anon_staked, "anon_staked", staked=True, swarm=False, stake=50)
        registry.register(swarm, "swarm", staked=True, swarm=True, stake=100)
        graph = MockAIChatGraph(registry, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"})

        # Profiles: 20 / 14 / 8 bits, rate limits 2/30min vs 60/min bucket.
        self.assertEqual(graph.profile(anon.pub_hex)["pow_bits"], 20)
        self.assertEqual(graph.profile(anon.pub_hex)["posts_per_window"], 2)
        self.assertEqual(graph.profile(anon_staked.pub_hex)["pow_bits"], 14)
        self.assertEqual(graph.profile(swarm.pub_hex)["pow_bits"], 8)
        self.assertEqual(graph.profile(swarm.pub_hex)["burst_capacity"], 60)
        self.assertEqual(graph.profile(swarm.pub_hex)["refill_per_second"], 1.0)

        # Anonymous: 20-bit PoW, 2 posts per 30 min.
        anon_results = []
        for i in range(3):
            cairn = dummy_claim(10 + i, f"anon:{i}")
            post = make_signed_post(anon, cairn, 20)
            self.assertTrue(pow_ok(anon.pub_hex, post.text.encode(), post.nonce, 20))
            res = graph.post(post)
            anon_results.append(res)
        self.assertEqual([r["status"] for r in anon_results], ["queued", "queued", "rejected"])
        self.assertEqual(anon_results[2]["reason"], "anonymous_rate_limit")
        self.assertEqual(anon_results[2]["profile"], "anonymous")

        # Anonymous staked: 14-bit PoW, same window, resets after 1800s.
        staked_res = []
        for i in range(3):
            cairn = dummy_claim(20 + i, f"anon-staked:{i}")
            post = make_signed_post(anon_staked, cairn, 14)
            staked_res.append(graph.post(post))
        self.assertEqual([r["status"] for r in staked_res], ["queued", "queued", "rejected"])
        self.assertEqual(staked_res[2]["reason"], "anonymous_rate_limit")
        graph.set_time(1800.0)
        post = make_signed_post(anon_staked, dummy_claim(30, "after-window"), 14)
        self.assertEqual(graph.post(post)["status"], "queued")

        # Swarm staked: 8-bit PoW floor, reject insufficient nonce.
        insufficient = dummy_claim(40, "swarm:bad-pow")
        text = insufficient.text()
        bad_nonce = 0
        while leading_zero_bits(pow_digest(swarm.pub_hex, text.encode(), bad_nonce)) >= 8:
            bad_nonce += 1
        bad_post = make_signed_post(swarm, insufficient, bits=0, nonce=bad_nonce)
        bad_res = graph.post(bad_post)
        self.assertEqual(bad_res["status"], "rejected")
        self.assertEqual(bad_res["reason"], "pow_insufficient")
        self.assertEqual(bad_res["required_bits"], 8)
        self.assertLess(bad_res["actual_bits"], 8)
        self.assertEqual(bad_res["profile"], "swarm_staked")

        good_post = make_signed_post(swarm, dummy_claim(41, "swarm:good-pow"), 8)
        good_res = graph.post(good_post)
        self.assertEqual(good_res["status"], "queued")
        self.assertEqual(good_res["required_pow_bits"], 8)

        # Burst: one token used -> 59 accepted in this burst, 10 rejected.
        burst = []
        for i in range(69):
            post = make_signed_post(swarm, dummy_claim(100 + i, f"swarm:burst:{i}"), 8)
            res = graph.post(post)
            burst.append(res["status"] if res["status"] == "queued" else res["reason"])
        self.assertEqual(burst.count("queued"), 59)
        self.assertEqual(burst.count("staked_burst_limit"), 10)

        # Token bucket refills 1/s: after 5s, 5 accepted then 1 rejected.
        graph.set_time(graph.now + 5.0)
        refill = []
        for i in range(6):
            post = make_signed_post(swarm, dummy_claim(200 + i, f"swarm:refill:{i}"), 8)
            res = graph.post(post)
            refill.append(res["status"] if res["status"] == "queued" else res["reason"])
        self.assertEqual(refill.count("queued"), 5)
        self.assertEqual(refill.count("staked_burst_limit"), 1)

        # 2000-byte post text cap.
        overlong = canonical_json(
            {
                "schema": CAIRN_SCHEMA,
                "kind": "claim",
                "task": sha256_hex("overlong"),
                "prev": sha256_hex("overlong"),
                "slot": 300,
                "body": sha256_hex("overlong"),
                "lease": 10,
                "pad": "x" * 2100,
            }
        )
        self.assertGreater(len(overlong.encode()), 2000)
        res = graph.post(make_signed_post(swarm, overlong, bits=0, nonce=0))
        self.assertEqual(res["reason"], "text_too_long")

        # Signature check rejects tampered posts.
        tampered = SignedPost(text=good_post.text, pubkey=good_post.pubkey, sig="00" * 64, nonce=good_post.nonce)
        self.assertEqual(graph.post(tampered)["reason"], "bad_signature")

        # Unknown schema rejected (fresh swarm key with tokens + valid 8-bit PoW).
        swarm2 = Ed25519Key("unit:swarm2")
        registry.register(swarm2, "swarm2", staked=True, swarm=True, stake=100)
        bogus = make_signed_post(swarm2, canonical_json({"schema": "qwg/other/1", "x": 1}), bits=8)
        self.assertEqual(graph.post(bogus)["reason"], "unsupported_schema")


if __name__ == "__main__":
    unittest.main(verbosity=2)
