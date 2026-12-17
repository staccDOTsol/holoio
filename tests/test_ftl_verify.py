"""Tests for FTL Intercomposer simulate-as-verify (REBUILD v0.2 step 4).

Run with:  /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_ftl_verify -v
"""

from __future__ import annotations

import json
import time
import unittest

from swarm import ftl_verify as ftl
from swarm import graph_bus as g


def make_bus(names, *, register=True, records=None):
    """Fresh mock cairn bus + paid relay + deterministic keys + fixed clock."""
    clock = g.FakeClock(1_700_000_000.0)
    keys = {name: g.key_from_seed(f"ftl/{name}", name) for name in names}
    registry = {k.pubkey_hex for k in keys.values()} if register else set()
    bus = g.GraphBus(registry=registry, clock=clock)
    relay = ftl.make_paid_relay(bus.graph)
    return bus, relay, keys, clock


def bond_all(bus, relay, keys, amount=100):
    key_list = list(keys.values()) if isinstance(keys, dict) else list(keys)
    return ftl.register_and_bond_all(bus, relay, key_list, amount=amount)


class TestAMMMath(unittest.TestCase):
    def test_swap_output_matches_formula_and_fee(self):
        # Constant product, 30 bps fee: dx_eff = dx*(1-f)
        amount_in, r_in, r_out, fee = 10_000, 1_000_000, 2_000_000, 30
        expected = (amount_in * 9970 * r_out) // (r_in * 10_000 + amount_in * 9970)
        self.assertEqual(ftl.swap_output(amount_in, r_in, r_out, fee), expected)
        # Fee makes output strictly less than the zero-fee output.
        self.assertLess(
            ftl.swap_output(amount_in, r_in, r_out, 30),
            ftl.swap_output(amount_in, r_in, r_out, 0),
        )
        # More input -> more output (monotonic) but never drains the pool.
        self.assertGreater(
            ftl.swap_output(20_000, r_in, r_out, 30),
            ftl.swap_output(10_000, r_in, r_out, 30),
        )
        self.assertLess(ftl.swap_output(10**12, r_in, r_out, 30), r_out)

    def test_apply_swap_preserves_constant_product_invariant(self):
        out, new_in, new_out = ftl.apply_swap(1_000_000, 2_000_000, 10_000, 30)
        self.assertGreater(out, 0)
        self.assertGreaterEqual(new_in * new_out, 1_000_000 * 2_000_000)
        with self.assertRaises(ValueError):
            ftl.apply_swap(1_000_000, 2_000_000, 0, 30)

    def test_domain_uses_two_dummy_pools(self):
        dom = ftl.FTLDomain()
        self.assertEqual(set(dom.pools_by_id), {"pool_a", "pool_b"})
        self.assertEqual(dom.pools_by_id["pool_a"].token0, "AAA")
        self.assertEqual(dom.pools_by_id["pool_a"].token1, "BBB")
        self.assertEqual(dom.pools_by_id["pool_b"].token1, "CCC")


class TestSlotState(unittest.TestCase):
    def test_slot_state_is_deterministic_and_slot_dependent(self):
        dom = ftl.FTLDomain()
        a = dom.state_at(1000)
        b = ftl.FTLDomain().state_at(1000)
        self.assertEqual(a, b)
        other = dom.state_at(1008)
        self.assertNotEqual(a, other)
        # drift bounded by +-5% around base reserves
        for spec in ftl.POOLS:
            for slot in range(1000, 1060):
                r0, r1 = dom.reserves_at(slot, spec.pool_id)
                self.assertGreaterEqual(r0, spec.base_reserve0 * 95 // 100)
                self.assertLessEqual(r0, spec.base_reserve0 * 105 // 100)
                self.assertGreaterEqual(r1, spec.base_reserve1 * 95 // 100)
                self.assertLessEqual(r1, spec.base_reserve1 * 105 // 100)
        with self.assertRaises(ValueError):
            dom.state_at(-1)

    def test_used_nonces_deterministic_and_builder_avoids_them(self):
        dom = ftl.FTLDomain()
        self.assertEqual(dom.used_nonces_at(1000), ftl.FTLDomain().used_nonces_at(1000))
        self.assertEqual(len(dom.used_nonces_at(1000)), ftl.USED_NONCES_PER_SLOT)
        self.assertNotEqual(dom.used_nonces_at(1000), dom.used_nonces_at(1008))
        for slot in range(1000, 1030):
            n = dom.suggest_nonce(slot, "AAA", 10_000)
            self.assertNotIn(n, dom.used_nonces_at(slot))

    def test_simulate_does_not_mutate_slot_state(self):
        dom = ftl.FTLDomain()
        slot = 1000
        tx = dom.build_tx(slot, [ftl.ROUTE_SINGLE_HOP])
        before = dom.state_at(slot)
        r1 = dom.simulate(tx, slot)
        r2 = dom.simulate(tx, slot)
        self.assertTrue(r1["pass"])
        self.assertEqual(r1, r2)
        self.assertEqual(dom.state_at(slot), before)


class TestEvalSet(unittest.TestCase):
    def test_eval_set_hash_is_deterministic_and_slot_sensitive(self):
        es1 = ftl.default_eval_set()
        es2 = ftl.build_eval_set()
        self.assertEqual(es1, es2)
        h1 = ftl.eval_set_hash(es1)
        self.assertTrue(g.is_hex64(h1))
        self.assertEqual(len(es1["slots"]), ftl.EVAL_SET_COUNT)
        self.assertEqual(es1["schema"], "qwg/evalset/1")
        es3 = ftl.build_eval_set(name="other-name")
        self.assertNotEqual(h1, ftl.eval_set_hash(es3))
        es4 = ftl.build_eval_set(slots=[1000, 1001])
        self.assertNotEqual(h1, ftl.eval_set_hash(es4))
        with self.assertRaises(ValueError):
            ftl.build_eval_set(slots=[1000, 1000])


class TestPositiveSimulation(unittest.TestCase):
    def setUp(self):
        self.dom = ftl.FTLDomain()
        self.es = ftl.default_eval_set()
        self.esh = ftl.eval_set_hash(self.es)
        self.max_slot = max(self.es["slots"])

    def test_build_tx_single_hop_simulates(self):
        slot = 1000
        tx = self.dom.build_tx(slot, [ftl.ROUTE_SINGLE_HOP], amount_in=12_345)
        self.assertEqual(tx["schema"], "ftl/tx/1")
        self.assertEqual(len(tx["route"]), 1)
        res = self.dom.simulate(tx, slot)
        self.assertTrue(res["pass"], res)
        self.assertEqual(res["out"], tx["expected_out"])
        self.assertGreaterEqual(res["out"], tx["min_out"])
        self.assertEqual(res["hops"][0]["token_out"], "BBB")
        for pid, diff in res["state_diff"].items():
            self.assertTrue(diff["invariant_holds"])
            self.assertGreaterEqual(diff["k_after"], diff["k_before"])
        # pool_a: received AAA (reserve0 up), paid BBB (reserve1 down)
        d = res["state_diff"]["pool_a"]
        self.assertEqual(d["reserve0_delta"], 12_345)
        self.assertEqual(d["reserve1_delta"], -res["out"])

    def test_build_tx_multi_hop_simulates(self):
        slot = 1008
        tx = self.dom.build_tx(slot, ftl.ROUTE_MULTI_HOP, token_in="AAA", amount_in=8_000)
        res = self.dom.simulate(tx, slot)
        self.assertTrue(res["pass"], res)
        self.assertEqual(len(res["hops"]), 2)
        self.assertEqual(res["token_out"], "CCC")
        self.assertEqual(res["hops"][0]["pool"], "pool_a")
        self.assertEqual(res["hops"][1]["pool"], "pool_b")
        self.assertEqual(res["hops"][1]["amount_in"], res["hops"][0]["amount_out"])
        # each hop charges its 30 bps fee on that pool's reserves
        for hop in res["hops"]:
            fee_free = ftl.swap_output(
                hop["amount_in"], hop["reserve_in_before"], hop["reserve_out_before"], 0
            )
            self.assertEqual(hop["amount_out"], ftl.swap_output(
                hop["amount_in"], hop["reserve_in_before"], hop["reserve_out_before"], 30
            ))
            self.assertLess(hop["amount_out"], fee_free)
        # multi-hop output is in CCC, distinct from the single-hop BBB output
        single = self.dom.simulate(
            self.dom.build_tx(slot, [ftl.ROUTE_SINGLE_HOP], amount_in=8_000), slot
        )
        self.assertEqual(single["token_out"], "BBB")
        self.assertEqual(res["hops"][0]["amount_out"], single["out"])

    def test_positive_result_payload_verifies_score_one(self):
        payload = self.dom.build_result_payload(self.es)
        self.assertEqual(payload["schema"], "ftl/result/1")
        self.assertEqual(payload["eval_set"], self.esh)
        self.assertEqual([c["slot"] for c in payload["cases"]], self.es["slots"])
        verdict = self.dom.verify_result_payload(payload, self.es, result_slot=self.max_slot)
        self.assertTrue(verdict["pass"])
        self.assertEqual(verdict["score"], 1.0)
        self.assertEqual(verdict["fraction"], 1.0)
        self.assertEqual(verdict["cases_passed"], ftl.EVAL_SET_COUNT)
        self.assertEqual(verdict["cases_total"], ftl.EVAL_SET_COUNT)
        self.assertEqual(verdict["eval_set"], self.esh)
        self.assertIsNone(verdict["reason"])
        for case in verdict["cases"]:
            self.assertTrue(case["pass"])
            self.assertTrue(case["k_invariants_hold"])
            self.assertGreater(case["out"], 0)

    def test_single_case_payload_supported(self):
        es1 = ftl.build_eval_set(name="single", slots=[1000])
        payload = self.dom.build_result_payload(es1)
        verdict = self.dom.verify_result_payload(
            payload, es1, result_slot=max(es1["slots"])
        )
        self.assertTrue(verdict["pass"])
        self.assertEqual(verdict["score"], 1.0)


class TestNegativeCases(unittest.TestCase):
    def setUp(self):
        self.dom = ftl.FTLDomain()
        self.es = ftl.default_eval_set()
        self.esh = ftl.eval_set_hash(self.es)
        self.max_slot = max(self.es["slots"])
        self.payload = self.dom.build_result_payload(self.es)

    def _check_mutation(self, mutation, expected_reason):
        bad = ftl.mutate_result_payload(self.dom, self.payload, 0, mutation)
        verdict = self.dom.verify_result_payload(bad, self.es, result_slot=self.max_slot)
        self.assertFalse(verdict["pass"], mutation)
        self.assertEqual(verdict["score"], 0.0, mutation)
        self.assertGreater(verdict["fraction"], 0.0)
        self.assertLess(verdict["fraction"], 1.0)
        self.assertEqual(verdict["reason"], expected_reason, mutation)
        self.assertEqual(verdict["cases_passed"], ftl.EVAL_SET_COUNT - 1)
        self.assertEqual([fc["reason"] for fc in verdict["failed_cases"]], [expected_reason])
        return verdict

    def test_bad_route_fails(self):
        self._check_mutation("bad_route", "bad_route")

    def test_expired_deadline_fails(self):
        self._check_mutation("expired_deadline", "expired_deadline")

    def test_insufficient_output_fails(self):
        self._check_mutation("insufficient_output", "insufficient_output")

    def test_wrong_slot_fails(self):
        bad = ftl.mutate_result_payload(self.dom, self.payload, 0, "wrong_slot")
        verdict = self.dom.verify_result_payload(bad, self.es, result_slot=self.max_slot)
        self.assertFalse(verdict["pass"])
        self.assertEqual(verdict["score"], 0.0)
        self.assertEqual(verdict["reason"], "wrong_slot")

    def test_nonce_replay_fails(self):
        self._check_mutation("nonce_replay", "nonce_replay")

    def test_state_diff_mismatch_fails(self):
        self._check_mutation("state_diff_mismatch", "state_diff_mismatch")

    def test_output_mismatch_fails(self):
        self._check_mutation("output_mismatch", "output_mismatch")

    def test_eval_set_mismatch_or_wrong_slots_fail(self):
        # Payload bound to a different eval set.
        other = ftl.build_eval_set(name="other", slots=self.es["slots"])
        p = dict(self.payload)
        p["eval_set"] = ftl.eval_set_hash(other)
        v = self.dom.verify_result_payload(p, self.es, result_slot=self.max_slot)
        self.assertFalse(v["pass"])
        self.assertEqual(v["reason"], "eval_set_mismatch")
        self.assertEqual(v["score"], 0.0)

        # Missing one eval slot.
        short = json.loads(json.dumps(self.payload))
        short["cases"] = short["cases"][:-1]
        v2 = self.dom.verify_result_payload(short, self.es, result_slot=self.max_slot)
        self.assertFalse(v2["pass"])
        self.assertEqual(v2["reason"], "eval_slot_mismatch")

        # Result cairn written before the eval slots are finalized.
        v3 = self.dom.verify_result_payload(self.payload, self.es, result_slot=self.max_slot - 1)
        self.assertFalse(v3["pass"])
        self.assertEqual(v3["reason"], "result_slot_before_eval")

    def test_unknown_pool_and_token_chain_are_bad_route(self):
        tx = self.dom.build_tx(1000, [ftl.ROUTE_SINGLE_HOP])
        tx2 = json.loads(json.dumps(tx))
        tx2["route"] = [{"pool": "pool_z", "token_in": "AAA", "token_out": "BBB"}]
        self.assertEqual(self.dom.simulate(tx2, 1000)["reason"], "bad_route")
        tx3 = json.loads(json.dumps(tx))
        tx3["route"] = [
            {"pool": "pool_b", "token_in": "BBB", "token_out": "CCC"},
            {"pool": "pool_a", "token_in": "BBB", "token_out": "AAA"},
        ]
        r3 = self.dom.simulate(tx3, 1000)
        self.assertFalse(r3["pass"])
        self.assertEqual(r3["reason"], "bad_route")

    def test_bad_schema_and_zero_amount(self):
        tx = self.dom.build_tx(1000, [ftl.ROUTE_SINGLE_HOP])
        tx2 = dict(tx)
        tx2["schema"] = "ftl/tx/0"
        self.assertEqual(self.dom.simulate(tx2, 1000)["reason"], "bad_schema")
        tx3 = dict(tx)
        tx3["amount_in"] = 0
        self.assertEqual(self.dom.simulate(tx3, 1000)["reason"], "bad_schema")


class TestCairnVerifyFlow(unittest.TestCase):
    def setUp(self):
        self.dom = ftl.FTLDomain()
        self.es = ftl.default_eval_set()
        self.esh = ftl.eval_set_hash(self.es)
        self.slot = max(self.es["slots"])
        self.payload = self.dom.build_result_payload(self.es)

    def _post_positive(self, bus, relay, worker, case_name="positive"):
        task = ftl.make_task_hash(case_name, self.esh, self.slot)
        flow = ftl.post_result_flow(
            bus, worker, task, self.payload, self.esh, self.slot, case_name=case_name
        )
        bus.pump(relay)
        return task, flow

    def test_end_to_end_positive_verify_cairn_moves_trust(self):
        bus, relay, keys, _ = make_bus(["worker", "verifier"])
        worker, verifier = keys["worker"], keys["verifier"]
        bond_all(bus, relay, keys)
        self.assertNotEqual(worker.pubkey_hex, verifier.pubkey_hex)
        self.assertEqual(bus.class_of(verifier.pubkey_hex), "swarm")

        task, flow = self._post_positive(bus, relay, worker)
        fv0 = bus.f_read()
        self.assertEqual(fv0["verify_evidence"], [])
        self.assertEqual(ftl.trust_of(fv0, worker.pubkey_hex), 0.0)

        ep = ftl.FTLVerifyEndpoint(bus, self.dom, verifier, self.es)
        out = ep.verify_result_post(flow["result_post"])
        self.assertTrue(out["verdict"]["pass"])
        self.assertEqual(out["score"], 1.0)
        self.assertEqual(out["eval_set"], self.esh)
        self.assertEqual(out["result_hash"], flow["result_hash"])

        # Verify cairn: qwg/cairn/1, kind verify, score + eval-set hash.
        cairn = ftl.validate_verify_cairn(out["verify_post"])
        self.assertEqual(cairn["schema"], "qwg/cairn/1")
        self.assertEqual(cairn["kind"], "verify")
        self.assertEqual(cairn["task"], task)
        self.assertEqual(cairn["prev"], flow["result_hash"])
        self.assertEqual(cairn["score"], {"value": 1.0, "eval_set": self.esh})
        self.assertEqual(out["verifier"], verifier.pubkey_hex)

        # Queued verify is not visible to f until a paid relay drains it.
        self.assertEqual(bus.f_read()["verify_evidence"], [])
        bus.pump(relay)
        fv1 = bus.f_read()
        self.assertEqual(len(fv1["verify_evidence"]), 1)
        ev = fv1["verify_evidence"][0]
        self.assertEqual(ev["schema"], "qwg/cairn/1")
        self.assertEqual(ev["kind"], "verify")
        self.assertEqual(ev["verifier"], verifier.pubkey_hex)
        self.assertEqual(ev["worker"], worker.pubkey_hex)
        self.assertNotEqual(ev["verifier"], ev["worker"])
        self.assertEqual(ev["score"], 1.0)
        self.assertEqual(ev["eval_set"], self.esh)
        self.assertAlmostEqual(ftl.trust_of(fv1, worker.pubkey_hex), 0.5)

    def test_negative_results_fail_verify_score_zero_trust_zero(self):
        for i, mutation in enumerate(ftl.MUTATIONS):
            with self.subTest(mutation=mutation):
                bus, relay, keys, _ = make_bus(["worker", "verifier"])
                worker, verifier = keys["worker"], keys["verifier"]
                bond_all(bus, relay, keys)
                bad_payload = ftl.mutate_result_payload(self.dom, self.payload, 0, mutation)
                task = ftl.make_task_hash(f"neg-{mutation}", self.esh, self.slot)
                flow = ftl.post_result_flow(
                    bus, worker, task, bad_payload, self.esh, self.slot,
                    value=1.0, case_name=mutation,
                )
                bus.pump(relay)
                ep = ftl.FTLVerifyEndpoint(bus, self.dom, verifier, self.es)
                out = ep.verify_result_post(flow["result_post"])
                self.assertFalse(out["verdict"]["pass"])
                self.assertEqual(out["score"], 0.0)
                self.assertEqual(out["verdict"]["reason"], mutation)
                self.assertLess(out["verdict"]["fraction"], 1.0)
                cairn = ftl.validate_verify_cairn(out["verify_post"])
                self.assertEqual(cairn["score"], {"value": 0.0, "eval_set": self.esh})
                bus.pump(relay)
                fv = bus.f_read()
                self.assertEqual(len(fv["verify_evidence"]), 1)
                self.assertEqual(fv["verify_evidence"][0]["score"], 0.0)
                self.assertEqual(ftl.trust_of(fv, worker.pubkey_hex), 0.0)

    def test_self_verify_is_ignored(self):
        bus, relay, keys, _ = make_bus(["worker", "verifier"])
        worker, verifier = keys["worker"], keys["verifier"]
        bond_all(bus, relay, keys)
        task, flow = self._post_positive(bus, relay, worker)
        bus.post_verify(worker, task, flow["result_hash"], self.esh, 1.0, self.slot)
        bus.pump(relay)
        fv = bus.f_read()
        self.assertEqual(fv["verify_evidence"], [])
        self.assertEqual(ftl.trust_of(fv, worker.pubkey_hex), 0.0)
        self.assertIn("self_verify", [i["reason"] for i in fv["ignored_cairns"]])
        # Control: different bonded verifier succeeds.
        ep = ftl.FTLVerifyEndpoint(bus, self.dom, verifier, self.es)
        ep.verify_result_post(flow["result_post"])
        bus.pump(relay)
        fv2 = bus.f_read()
        self.assertEqual(len(fv2["verify_evidence"]), 1)
        self.assertAlmostEqual(ftl.trust_of(fv2, worker.pubkey_hex), 0.5)

    def test_unbonded_and_legacy_staked_verifier_ignored_fresh_bond_enables(self):
        bus, relay, keys, _ = make_bus(["worker", "legacy_verifier", "fresh_verifier"])
        worker = keys["worker"]
        legacy_v = keys["legacy_verifier"]
        fresh_v = keys["fresh_verifier"]
        # Only the worker is bonded first.
        ftl.register_and_bond_all(bus, relay, [worker])
        task, flow = self._post_positive(bus, relay, worker)

        # Legacy stake is not a bond: class is staked_anonymous, bonded == 0.
        bus.ledger.credit_legacy_stake(legacy_v.pubkey_hex, 1000)
        self.assertEqual(bus.class_of(legacy_v.pubkey_hex), "staked_anonymous")
        self.assertEqual(bus.ledger.bonded(legacy_v.pubkey_hex), 0)
        self.assertEqual(bus.ledger.bond_records(legacy_v.pubkey_hex), [])
        bus.post_verify(legacy_v, task, flow["result_hash"], self.esh, 1.0, self.slot)
        bus.pump(relay)
        fv = bus.f_read()
        self.assertEqual(fv["verify_evidence"], [])
        self.assertIn("verifier_not_staked", [i["reason"] for i in fv["ignored_cairns"]])

        # Registered but unbonded verifier is also rejected.
        self.assertEqual(bus.class_of(fresh_v.pubkey_hex), "anonymous")
        bus.post_verify(fresh_v, task, flow["result_hash"], self.esh, 1.0, self.slot)
        bus.pump(relay)
        self.assertEqual(bus.f_read()["verify_evidence"], [])
        self.assertEqual(ftl.trust_of(bus.f_read(), worker.pubkey_hex), 0.0)

        # Fresh bond cairn makes the verifier swarm -> verify is accepted.
        bond_posts = bus.post_bond(fresh_v, 100, slot=0)
        bond_hash = g.cairn_hash_of_post(bond_posts)
        bus.pump(relay)
        self.assertEqual(bus.class_of(fresh_v.pubkey_hex), "swarm")
        self.assertEqual(bus.ledger.bonded(fresh_v.pubkey_hex), 100)
        self.assertEqual(bus.ledger.bond_cairns[bond_hash], fresh_v.pubkey_hex)
        ep = ftl.FTLVerifyEndpoint(bus, self.dom, fresh_v, self.es)
        ep.verify_result_post(flow["result_post"])
        bus.pump(relay)
        fv2 = bus.f_read()
        self.assertEqual(len(fv2["verify_evidence"]), 1)
        self.assertEqual(fv2["verify_evidence"][0]["verifier"], fresh_v.pubkey_hex)
        self.assertAlmostEqual(ftl.trust_of(fv2, worker.pubkey_hex), 0.5)

    def test_verify_eval_set_must_match_result(self):
        bus, relay, keys, _ = make_bus(["worker", "verifier"])
        worker, verifier = keys["worker"], keys["verifier"]
        bond_all(bus, relay, keys)
        task, flow = self._post_positive(bus, relay, worker)
        other_es = ftl.build_eval_set(name="other-eval", slots=self.es["slots"])
        other_hash = ftl.eval_set_hash(other_es)
        self.assertNotEqual(other_hash, self.esh)
        bus.post_verify(verifier, task, flow["result_hash"], other_hash, 1.0, self.slot)
        bus.pump(relay)
        fv = bus.f_read()
        self.assertEqual(fv["verify_evidence"], [])
        self.assertIn("verify_eval_set_mismatch", [i["reason"] for i in fv["ignored_cairns"]])
        self.assertEqual(ftl.trust_of(fv, worker.pubkey_hex), 0.0)

    def test_old_vouch_tip_ignored_only_fresh_verify_cairn_moves_trust(self):
        bus, relay, keys, _ = make_bus(["worker", "verifier"])
        worker, verifier = keys["worker"], keys["verifier"]
        legacy = g.key_from_seed("ftl/legacy-old", "legacy")
        vouch_text = json.dumps(
            {"kind": "vouch", "vouched": worker.pubkey_hex, "what": "verify",
             "score": {"value": 1.0, "eval_set": self.esh}},
            separators=(",", ":"),
        )
        tip_text = json.dumps(
            {"kind": "tip", "to": worker.pubkey_hex, "amount": 9999}, separators=(",", ":")
        )
        # Pre-schema legacy vouch + tip inscribed on the graph.
        pre_vouch = bus.graph.seed_legacy(vouch_text, legacy, bits=20, reason="legacy_vouch")
        pre_tip = bus.graph.seed_legacy(tip_text, legacy, bits=20, reason="legacy_tip")
        bus.ingest(pre_vouch)
        bus.ingest(pre_tip)

        bond_all(bus, relay, keys)
        task, flow = self._post_positive(bus, relay, worker)

        # Post-schema old-style vouch/tip + wrong-schema verify, still social.
        post_hashes = []
        for text in (
            vouch_text,
            tip_text,
            g.canonical_json(
                {"schema": "qwg/cairn/0", "kind": "verify", "task": task,
                 "prev": flow["result_hash"], "slot": self.slot,
                 "body": flow["body"], "score": {"value": 1.0, "eval_set": self.esh}}
            ).decode("utf-8"),
        ):
            p = g.make_post(text, legacy, bits=20)
            bus.graph._inscribe(p)
            bus.ingest(p)
            post_hashes.append(g.post_hash(p))

        fv_before = bus.f_read()
        self.assertEqual(fv_before["verify_evidence"], [])
        self.assertEqual(fv_before["trust"], {})
        self.assertGreaterEqual(fv_before["counts"]["legacy_ignored"], 2)
        self.assertGreaterEqual(fv_before["counts"]["non_cairn_ignored"], 5)
        old_hashes = {g.post_hash(pre_vouch), g.post_hash(pre_tip), *post_hashes}

        # Control: fresh qwg/cairn/1 verify cairn from a different bonded key.
        ep = ftl.FTLVerifyEndpoint(bus, self.dom, verifier, self.es)
        out = ep.verify_result_post(flow["result_post"])
        bus.pump(relay)
        fv_after = bus.f_read()
        self.assertEqual(len(fv_after["verify_evidence"]), 1)
        ev_hash = fv_after["verify_evidence"][0]["verify"]
        self.assertEqual(ev_hash, out["verify_hash"])
        self.assertEqual(old_hashes & {ev_hash}, set())
        self.assertEqual(fv_after["verify_evidence"][0]["score"], 1.0)
        self.assertAlmostEqual(ftl.trust_of(fv_after, worker.pubkey_hex), 0.5)
        self.assertEqual(len([v for v in fv_after["verify_evidence"] if v["verify"] in old_hashes]), 0)

    def test_queued_verify_not_visible_until_paid_relay(self):
        bus, relay, keys, _ = make_bus(["worker", "verifier"])
        worker, verifier = keys["worker"], keys["verifier"]
        bond_all(bus, relay, keys)
        task, flow = self._post_positive(bus, relay, worker)
        ep = ftl.FTLVerifyEndpoint(bus, self.dom, verifier, self.es)
        out = ep.verify_result_post(flow["result_post"])
        self.assertEqual(len(bus.graph.relay_queue), 1)
        self.assertEqual(bus.f_read()["verify_evidence"], [])
        # Relay without QWG_RELAY_PAY cannot drain.
        unpaid = g.RelayNode(coins=100, env={"QWG_RELAY": "1"}, graph=bus.graph)
        self.assertEqual(unpaid.drain(bus.graph), [])
        self.assertEqual(bus.f_read()["verify_evidence"], [])
        # Paid relay drains and ingests -> trust moves.
        bus.pump(relay)
        fv = bus.f_read()
        self.assertEqual(fv["verify_evidence"][0]["verify"], out["verify_hash"])
        self.assertAlmostEqual(ftl.trust_of(fv, worker.pubkey_hex), 0.5)

    def test_wrong_verify_is_retracted_and_slashed(self):
        bus, relay, keys, _ = make_bus(["worker", "bad", "sup1", "sup2"])
        worker, bad, sup1, sup2 = (keys[n] for n in ("worker", "bad", "sup1", "sup2"))
        bond_all(bus, relay, [worker, bad, sup1, sup2])
        bad_payload = ftl.mutate_result_payload(self.dom, self.payload, 0, "insufficient_output")
        task = ftl.make_task_hash("retract-case", self.esh, self.slot)
        flow = ftl.post_result_flow(
            bus, worker, task, bad_payload, self.esh, self.slot, case_name="retract"
        )
        bus.pump(relay)
        # Lying verifier posts verify with score 1.0 on a failing result.
        bad_verify = bus.post_verify(bad, task, flow["result_hash"], self.esh, 1.0, self.slot)
        bad_verify_hash = g.cairn_hash_of_post(bad_verify)
        bus.pump(relay)
        fv = bus.f_read()
        self.assertEqual(len(fv["verify_evidence"]), 1)
        self.assertAlmostEqual(ftl.trust_of(fv, worker.pubkey_hex), 0.5)

        # Two other staked verifiers (not bad, not worker) side with retract.
        r1 = bus.post_retract(
            sup1, task, bad_verify_hash, bad_verify_hash, 0.0, self.esh, self.slot,
            reason="simulation fails: insufficient_output",
        )
        bus.pump(relay)
        r1_hash = g.cairn_hash_of_post(r1)
        fv1 = bus.f_read()
        self.assertEqual(len(fv1["verify_evidence"]), 1)
        self.assertEqual(fv1["retracts"][bad_verify_hash]["supporters"], [sup1.pubkey_hex])
        self.assertFalse(fv1["retracts"][bad_verify_hash]["upheld"])
        self.assertEqual(bus.ledger.bonded(bad.pubkey_hex), 100)

        bus.post_retract(
            sup2, task, r1_hash, bad_verify_hash, 0.0, self.esh, self.slot,
            reason="simulation fails: insufficient_output",
        )
        bus.pump(relay)
        fv2 = bus.f_read()
        self.assertIn(bad_verify_hash, fv2["upheld_retracts"])
        self.assertEqual(fv2["verify_evidence"], [])
        self.assertEqual(bus.ledger.bonded(bad.pubkey_hex), 0)
        self.assertEqual(bus.ledger.slashed(bad.pubkey_hex), 100)
        self.assertEqual(ftl.trust_of(fv2, worker.pubkey_hex), 0.0)

    def test_local_latency_is_fast(self):
        t0 = time.perf_counter()
        tx = self.dom.build_tx(1000, [ftl.ROUTE_SINGLE_HOP])
        for _ in range(200):
            self.dom.simulate(tx, 1000)
        sim_ms = (time.perf_counter() - t0) * 1000 / 200
        self.assertLess(sim_ms, 20.0)
        t0 = time.perf_counter()
        for _ in range(50):
            self.dom.verify_result_payload(self.payload, self.es, result_slot=self.slot)
        verify_ms = (time.perf_counter() - t0) * 1000 / 50
        self.assertLess(verify_ms, 100.0)


if __name__ == "__main__":
    unittest.main()
