"""Unit + integration tests for swarm.spotcheck (SPEC sections 6, 7, 13).

Run with:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_swarm_spotcheck -v
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from swarm.spotcheck import (  # noqa: E402
    CHALLENGE_LAYERS,
    CHALLENGE_PROJ_DIMS,
    CHALLENGE_RAM_DOMAIN,
    CHALLENGE_TASK_ORDER,
    CHALLENGE_TOPK,
    Receipt,
    ReferenceNode,
    StakeLedger,
    apply_spotcheck_slashes,
    challenge_ram_keys,
    coerce_receipt,
    derive_challenge_prompts,
    derive_slot_hash,
    k_of_n_agreement,
    normalize_slot_hash,
    replay_on_reference,
    run_canonical_challenge,
    run_spot_checks,
    sample_receipts,
    sample_ticket,
    spotcheck_report_digest,
    verify_canonical_challenge,
)

CKPT = ROOT / "model.safetensors"


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class MockReference:
    """Deterministic fake reference node for pure spot-check tests."""

    def handle(self, cmd: int, payload: bytes) -> bytes:
        return b"REF:" + bytes([cmd]) + bytes(payload)[::-1]


class BadReference:
    """Reference that always returns a wrong result."""

    def handle(self, cmd: int, payload: bytes) -> bytes:
        return b"BAD:" + bytes([cmd]) + bytes(payload)


def make_receipts(bad_nodes=(), n_nodes=3, per_node=6, slot=123):
    ref = MockReference()
    out = []
    for ni in range(n_nodes):
        node = f"node{ni}"
        for i in range(per_node):
            payload = bytes([i, ni, 7, 0])
            result = ref.handle(2, payload)
            if node in bad_nodes:
                result = result + b"!"
            out.append(
                Receipt(
                    receipt_id=f"{node}-r{i}",
                    node_id=node,
                    cmd=2,
                    payload=payload,
                    result=result,
                    slot=slot,
                )
            )
    return out


# ---------------------------------------------------------------------------
# Slot hash + sampling
# ---------------------------------------------------------------------------

class TestSlotHashAndSampling(unittest.TestCase):
    def test_normalize_slot_hash_forms(self):
        raw = bytes(range(32))
        self.assertEqual(normalize_slot_hash(raw), raw.hex())
        self.assertEqual(normalize_slot_hash("0x" + "AB" * 32), "ab" * 32)
        self.assertEqual(normalize_slot_hash("ab" * 32), "ab" * 32)
        # non-32-byte bytes and arbitrary strings are SHA-256 hashed
        self.assertEqual(normalize_slot_hash("abc"), hashlib.sha256(b"abc").hexdigest())
        self.assertEqual(normalize_slot_hash(b"short"), hashlib.sha256(b"short").hexdigest())
        # int slot is hashed as slot:<n>
        self.assertEqual(normalize_slot_hash(42), hashlib.sha256(b"slot:42").hexdigest())

    def test_derive_slot_hash_deterministic_and_bound(self):
        a = derive_slot_hash(1000, b"anchor-a")
        b = derive_slot_hash(1000, b"anchor-a")
        c = derive_slot_hash(1001, b"anchor-a")
        d = derive_slot_hash(1000, b"anchor-b")
        self.assertEqual(a, b)
        self.assertEqual(len(a), 64)
        self.assertNotEqual(a, c)
        self.assertNotEqual(a, d)
        self.assertEqual(derive_slot_hash(1000, "anchor-a"), a)

    def test_sample_is_deterministic_and_order_independent(self):
        recs = make_receipts(n_nodes=3, per_node=10)
        sh = derive_slot_hash(500, b"sample-test")
        s1 = sample_receipts(recs, sh, 3, per_node=True)
        s2 = sample_receipts(list(reversed(recs)), sh, 3, per_node=True)
        ids1 = [r.receipt_id for r in s1]
        ids2 = [r.receipt_id for r in s2]
        self.assertEqual(ids1, ids2)
        self.assertEqual(len(ids1), len(set(ids1)))
        self.assertEqual(len(ids1), 9)  # 3 nodes * k=3
        # per-node quota respected
        for ni in range(3):
            node_ids = [r.receipt_id for r in s1 if r.node_id == f"node{ni}"]
            self.assertEqual(len(node_ids), 3)
        # slot hash changes the sample
        other = derive_slot_hash(501, b"sample-test")
        s3 = sample_receipts(recs, other, 3, per_node=True)
        self.assertNotEqual(ids1, [r.receipt_id for r in s3])
        # tickets deterministic
        self.assertEqual(sample_ticket(s1[0], sh), sample_ticket(s1[0], sh))
        self.assertEqual(len(sample_ticket(s1[0], sh)), 64)

    def test_sample_global_mode_and_edge_cases(self):
        recs = make_receipts(n_nodes=3, per_node=10)
        sh = derive_slot_hash(500, b"sample-test")
        g = sample_receipts(recs, sh, 4, per_node=False)
        self.assertEqual(len(g), 4)
        self.assertEqual(len({r.receipt_id for r in g}), 4)
        self.assertEqual(sample_receipts(recs, sh, 0), [])
        # duplicates are deduplicated deterministically
        dup = sample_receipts(recs + recs, sh, 2, per_node=False)
        self.assertEqual(len(dup), 2)

    def test_receipt_roundtrip_digest_and_flexible_coercion(self):
        r = Receipt(
            receipt_id="r1",
            node_id="n1",
            cmd=0x01,
            payload=b"hello",
            result=b"hello",
            slot=99,
            payment={"amount": 5},
            verification={"check": "schema"},
        )
        r2 = Receipt.from_dict(r.to_dict())
        self.assertEqual(r, r2)
        self.assertEqual(r.digest(), r2.digest())
        self.assertEqual(len(r.digest()), 64)
        # flexible mapping with command name and bytes fields
        r3 = coerce_receipt(
            {
                "id": "r3",
                "node": "n2",
                "command": "echo",
                "payload": b"abc",
                "output": b"abc",
                "slot": 7,
            }
        )
        self.assertEqual(r3.cmd, 0x01)
        self.assertEqual(r3.node_id, "n2")
        self.assertEqual(r3.slot, 7)
        self.assertEqual(r3.payload, b"abc")
        self.assertEqual(r3.result, b"abc")
        # 0x-prefixed strings decode as hex
        r4 = coerce_receipt(
            {
                "id": "r4",
                "node_id": "n3",
                "cmd": 1,
                "payload": "0xdeadbeef",
                "result": "0x00ff",
            }
        )
        self.assertEqual(r4.payload, bytes.fromhex("deadbeef"))
        self.assertEqual(r4.result, bytes.fromhex("00ff"))
        # missing id gets deterministic auto id
        mapping = {"node_id": "n4", "cmd": 1, "payload": b"x", "result": b"x"}
        a = coerce_receipt(dict(mapping))
        b = coerce_receipt(dict(mapping))
        self.assertEqual(a.receipt_id, b.receipt_id)
        self.assertTrue(a.receipt_id.startswith("auto-"))


# ---------------------------------------------------------------------------
# Reference replay + k-of-n + staking
# ---------------------------------------------------------------------------

class TestReferenceReplayAndSpotChecks(unittest.TestCase):
    def setUp(self):
        self.sh = derive_slot_hash(777, b"spotcheck-tests")
        self.ref = MockReference()

    def test_replay_on_reference_match_and_mismatch(self):
        payload = b"\x01\x02\x03"
        good = Receipt("g", "n0", 2, payload, self.ref.handle(2, payload), slot=777)
        bad = Receipt("b", "n1", 2, payload, b"wrong", slot=777)
        res_good = replay_on_reference(good, self.ref)
        self.assertTrue(res_good["match"])
        self.assertEqual(res_good["claimed_result_sha256"], res_good["replayed_result_sha256"])
        res_bad = replay_on_reference(bad, self.ref)
        self.assertFalse(res_bad["match"])
        self.assertNotEqual(res_bad["claimed_result_sha256"], res_bad["replayed_result_sha256"])
        self.assertGreaterEqual(res_bad["latency_ms"], 0.0)
        # ReferenceNode wrapper with replayer
        node = ReferenceNode(replayer=lambda r: self.ref.handle(r.cmd, r.payload))
        self.assertEqual(node.replay(good), good.result)
        # callable forms: (cmd, payload) and (receipt,)
        self.assertEqual(replay_on_reference(good, lambda c, p: self.ref.handle(c, p))["match"], True)
        self.assertEqual(replay_on_reference(good, lambda r: self.ref.handle(r.cmd, r.payload))["match"], True)

    def test_spotcheck_detects_mismatch_marks_slashable_and_slashes(self):
        recs = make_receipts(bad_nodes=("node1",), n_nodes=3, per_node=6)
        ledger = StakeLedger({"node0": 100.0, "node1": 100.0, "node2": 100.0})
        report = run_spot_checks(
            recs,
            self.sh,
            self.ref,
            sample_k=2,
            per_node=True,
            ledger=ledger,
            slash_fraction=0.5,
            slot=123,
        )
        self.assertTrue(report["complete"])
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(report["sample_count"], 6)
        self.assertEqual(report["mismatch_count"], 2)  # both sampled node1 receipts are bad
        self.assertTrue(all(m["node_id"] == "node1" for m in report["mismatches"]))
        self.assertEqual(report["slashable_nodes"], ["node1"])
        self.assertEqual(len(report["slash_marks"]), 1)
        mark = report["slash_marks"][0]
        self.assertEqual(mark["node_id"], "node1")
        self.assertTrue(mark["slashable"])
        self.assertEqual(len(mark["receipt_ids"]), 2)
        self.assertEqual(len(mark["slash_id"]), 64)
        # ledger: only node1 slashed by 50% of 100
        self.assertEqual(ledger.stake("node0"), 100.0)
        self.assertEqual(ledger.stake("node1"), 50.0)
        self.assertEqual(ledger.stake("node2"), 100.0)
        self.assertEqual(len(report["slashes"]), 1)
        self.assertEqual(report["slashes"][0]["amount"], 50.0)
        self.assertEqual(report["ledger"]["stakes"]["node1"], 50.0)
        self.assertEqual(report["ledger"]["total_staked"], 250.0)
        # applying the same report again is idempotent (same slash_id)
        events = apply_spotcheck_slashes(report, ledger, fraction=0.5)
        self.assertTrue(events[0]["duplicate"])
        self.assertFalse(events[0]["applied"])
        self.assertEqual(ledger.stake("node1"), 50.0)

    def test_mismatch_marks_deterministic_across_runs(self):
        recs = make_receipts(bad_nodes=("node0", "node2"), n_nodes=3, per_node=5)
        stakes = {"node0": 100.0, "node1": 100.0, "node2": 250.0}
        r1 = run_spot_checks(
            recs, self.sh, self.ref, sample_k=2, ledger=StakeLedger(stakes), slash_fraction=1.0
        )
        r2 = run_spot_checks(
            recs, self.sh, self.ref, sample_k=2, ledger=StakeLedger(stakes), slash_fraction=1.0
        )
        self.assertEqual(spotcheck_report_digest(r1), spotcheck_report_digest(r2))
        self.assertEqual(r1["slash_marks"], r2["slash_marks"])
        self.assertEqual(r1["mismatches"], r2["mismatches"])
        self.assertEqual(r1["slashable_nodes"], ["node0", "node2"])
        self.assertEqual(r1["ledger"], r2["ledger"])
        self.assertEqual(r1["ledger"]["stakes"]["node1"], 100.0)
        self.assertEqual(r1["ledger"]["stakes"]["node0"], 0.0)
        self.assertEqual(r1["ledger"]["stakes"]["node2"], 0.0)

    def test_report_without_ledger_then_apply_slashes(self):
        recs = make_receipts(bad_nodes=("node2",), n_nodes=3, per_node=4)
        report = run_spot_checks(recs, self.sh, self.ref, sample_k=1)
        self.assertIsNone(report["ledger"])
        self.assertEqual(report["slashes"], [])
        self.assertEqual(report["slashable_nodes"], ["node2"])
        ledger = StakeLedger({"node0": 10.0, "node1": 10.0, "node2": 40.0})
        events = apply_spotcheck_slashes(report, ledger, fraction=0.25)
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]["applied"])
        self.assertEqual(events[0]["amount"], 10.0)
        self.assertEqual(ledger.stake("node2"), 30.0)
        self.assertEqual(ledger.stake("node0"), 10.0)
        self.assertEqual(report["ledger"]["stakes"]["node2"], 30.0)

    def test_spotcheck_quorum_k_of_n(self):
        recs = make_receipts(n_nodes=3, per_node=2)
        ledger = StakeLedger(
            {"node0": 50.0, "node1": 50.0, "node2": 50.0, "q_bad": 80.0}
        )
        report = run_spot_checks(
            recs,
            self.sh,
            self.ref,
            sample_k=1,
            replay_nodes={"q_good1": self.ref, "q_good2": self.ref, "q_bad": BadReference()},
            quorum_k=2,
            ledger=ledger,
            slash_fraction=0.25,
        )
        self.assertTrue(report["complete"])
        self.assertTrue(report["quorum"]["enabled"])
        self.assertEqual(report["quorum"]["n"], 3)
        self.assertEqual(report["quorum"]["k"], 2)
        self.assertEqual(len(report["quorum"]["checks"]), 3)
        for chk in report["quorum"]["checks"]:
            self.assertTrue(chk["agreement"]["agreed"])
            self.assertEqual(chk["agreement"]["status"], "agreed")
            self.assertEqual(chk["agreement"]["slashable_nodes"], ["q_bad"])
        self.assertEqual(report["slashable_nodes"], ["q_bad"])
        self.assertEqual(len(report["slash_marks"][0]["receipt_ids"]), 3)
        self.assertEqual(ledger.stake("q_bad"), 60.0)
        self.assertEqual(ledger.stake("node0"), 50.0)
        # invalid quorum_k rejected
        with self.assertRaises(ValueError):
            run_spot_checks(
                recs, self.sh, self.ref, replay_nodes={"a": self.ref, "b": self.ref}, quorum_k=3
            )

    def test_k_of_n_agreement_modes(self):
        # expected mode: 2 of 3 match expected -> agreed, dissenter slashable
        a = k_of_n_agreement({"a": b"x", "b": b"x", "c": b"y"}, 2, expected=b"x")
        self.assertTrue(a["agreed"])
        self.assertEqual(a["status"], "agreed")
        self.assertEqual(a["agreeing_nodes"], ["a", "b"])
        self.assertEqual(a["disagreeing_nodes"], ["c"])
        self.assertEqual(a["slashable_nodes"], ["c"])
        self.assertEqual(a["mode"], "expected")
        # expected mode: only 1 matches -> no quorum, no slashable
        b = k_of_n_agreement({"a": b"x", "b": b"y", "c": b"y"}, 2, expected=b"x")
        self.assertFalse(b["agreed"])
        self.assertEqual(b["status"], "no_quorum")
        self.assertEqual(b["slashable_nodes"], [])
        # top-group mode: 2 agree -> agreed, dissenter slashable
        c = k_of_n_agreement({"a": b"x", "b": b"x", "c": b"y"}, 2)
        self.assertTrue(c["agreed"])
        self.assertEqual(c["agreeing_nodes"], ["a", "b"])
        self.assertEqual(c["slashable_nodes"], ["c"])
        # top-group mode: 2-2 split with k=2 -> conflict, nobody slashed
        d = k_of_n_agreement({"a": b"x", "b": b"x", "c": b"y", "d": b"y"}, 2)
        self.assertFalse(d["agreed"])
        self.assertEqual(d["status"], "conflict")
        self.assertEqual(d["slashable_nodes"], [])
        # no group reaches k
        e = k_of_n_agreement({"a": b"x", "b": b"y", "c": b"z"}, 2)
        self.assertFalse(e["agreed"])
        self.assertEqual(e["status"], "no_quorum")
        # deterministic digest independent of mapping order; hex/0x coercion
        f1 = k_of_n_agreement({"a": "0x78", "b": b"x"}, 2)
        f2 = k_of_n_agreement({"b": b"\x78", "a": b"x"}, 2)
        self.assertEqual(f1, f2)
        self.assertTrue(f1["agreed"])
        with self.assertRaises(ValueError):
            k_of_n_agreement({}, 1)
        with self.assertRaises(ValueError):
            k_of_n_agreement({"a": b"x"}, 0)
        with self.assertRaises(ValueError):
            k_of_n_agreement({"a": b"x"}, 2)
        with self.assertRaises(ValueError):
            k_of_n_agreement({"a": b"x", "b": b"y"}, True)

    def test_stake_ledger_slash_caps_and_default(self):
        ledger = StakeLedger({"a": 10.0}, default_stake=0.0)
        ev = ledger.slash("a", amount=25.0, reason="cap", slash_id="s1")
        self.assertEqual(ev["amount"], 10.0)
        self.assertEqual(ev["stake_after"], 0.0)
        self.assertEqual(ledger.stake("a"), 0.0)
        ev2 = ledger.slash("missing", fraction=0.5, reason="missing")
        self.assertEqual(ev2["amount"], 0.0)  # default stake 0
        self.assertEqual(ledger.stake("missing"), 0.0)

    @unittest.skipUnless(CKPT.exists(), "model.safetensors not present")
    def test_real_holoio_runtime_spotcheck(self):
        from holoio.protocol import CMD_ECHO, CMD_FRAME, CMD_CTX
        from holoio.runtime import HoloIO

        rt = HoloIO(str(CKPT), backend="numpy")
        payloads = [
            (CMD_ECHO, b"spot-check"),
            (CMD_FRAME, b"abc"),
            (CMD_CTX, bytes([1]) + b"AAAA" + bytes([2]) + b"BBBB" + bytes([1])),
        ]
        recs = []
        for i, (cmd, payload) in enumerate(payloads):
            result = rt.handle(cmd, payload)
            recs.append(Receipt(f"n0-{i}", "n0", cmd, payload, result, slot=55))
            bad_result = result + b"\x00" if i == 1 else result
            recs.append(Receipt(f"n1-{i}", "n1", cmd, payload, bad_result, slot=55))
        ledger = StakeLedger({"n0": 20.0, "n1": 20.0})
        report = run_spot_checks(
            recs, derive_slot_hash(55, b"real-rt"), ReferenceNode(runtime=rt),
            sample_k=5, ledger=ledger, slash_fraction=0.5,
        )
        self.assertTrue(report["complete"])
        self.assertEqual(report["mismatch_count"], 1)
        self.assertEqual(report["slashable_nodes"], ["n1"])
        self.assertEqual(ledger.stake("n0"), 20.0)
        self.assertEqual(ledger.stake("n1"), 10.0)
        mism = report["mismatches"][0]
        self.assertEqual(mism["receipt_id"], "n1-1")
        self.assertNotEqual(mism["claimed_result_sha256"], mism["replayed_result_sha256"])


# ---------------------------------------------------------------------------
# Canonical challenge: deterministic derivation
# ---------------------------------------------------------------------------

class TestCanonicalChallengeDerivation(unittest.TestCase):
    def test_derive_challenge_prompts_deterministic_slot_bound_and_valid(self):
        sh = derive_slot_hash(314159, b"challenge-derivation-test")
        sh_other = derive_slot_hash(314160, b"challenge-derivation-test")
        a = derive_challenge_prompts(sh, 7)
        b = derive_challenge_prompts(sh, 7)
        c = derive_challenge_prompts(sh_other, 7)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 7)
        self.assertEqual(sorted(p["task"] for p in a), sorted(CHALLENGE_TASK_ORDER))
        self.assertNotEqual([p["src_hex"] for p in a], [p["src_hex"] for p in c])
        limits = {
            "echo": (4, 24),
            "frame": (1, 16),
            "bt_hs": (40, 40),
            "bt_msg": (1, 17),
            "tracker": (6, 6),
            "ctx": (11, 11),
            "ack": (6, 6),
        }
        task_ids = {
            "echo": 259, "frame": 260, "bt_hs": 261, "bt_msg": 262,
            "tracker": 263, "ctx": 264, "ack": 265,
        }
        for i, p in enumerate(a):
            self.assertEqual(p["index"], i)
            self.assertEqual(len(p["seed_hex"]), 64)
            src = bytes.fromhex(p["src_hex"])
            lo, hi = limits[p["task"]]
            self.assertGreaterEqual(len(src), lo)
            self.assertLessEqual(len(src), hi)
            self.assertEqual(p["src_len"], len(src))
            self.assertEqual(p["task_id"], task_ids[p["task"]])
            self.assertEqual(p["prompt_ids"], [256, task_ids[p["task"]]] + list(src) + [258])
            self.assertEqual(len(p["prompt_ids"]), len(src) + 3)
            self.assertEqual(len(p["prompt_digest"]), 64)
        # n=0 -> empty; n<7 subset prefix
        self.assertEqual(derive_challenge_prompts(sh, 0), [])
        self.assertEqual(derive_challenge_prompts(sh, 3), a[:3])
        # bt_msg src type byte matches declared first byte
        for p in a:
            if p["task"] == "bt_msg":
                self.assertIn(bytes.fromhex(p["src_hex"])[0], range(9))
            if p["task"] == "ctx":
                s = bytes.fromhex(p["src_hex"])
                self.assertNotEqual(s[0], s[5])
                self.assertIn(s[10], (s[0], s[5]))

    def test_challenge_ram_keys(self):
        sh = derive_slot_hash(1234, b"ram-keys-test")
        k1 = challenge_ram_keys(sh)
        k2 = challenge_ram_keys(sh)
        k3 = challenge_ram_keys(derive_slot_hash(1235, b"ram-keys-test"))
        self.assertEqual(k1, k2)
        self.assertEqual(len(k1), 4)
        self.assertNotEqual(k1, k3)
        for key in k1:
            self.assertTrue(0 <= key < 1024)
            self.assertIsInstance(key, int)
        self.assertEqual(len(challenge_ram_keys(sh, n=2)), 2)
        # documented derivation matches
        seed = hashlib.sha256(f"{CHALLENGE_RAM_DOMAIN}|{sh}|0".encode()).digest()
        self.assertEqual(k1[0], int.from_bytes(seed[:2], "big") % 1024)

    def test_challenge_constants_documented(self):
        self.assertEqual(CHALLENGE_TOPK, 8)
        self.assertEqual(tuple(CHALLENGE_LAYERS), (0, 2, 5))
        self.assertEqual(CHALLENGE_PROJ_DIMS, 8)


# ---------------------------------------------------------------------------
# Canonical challenge: real HOLOIO-1 runtime
# ---------------------------------------------------------------------------

@unittest.skipUnless(CKPT.exists(), "model.safetensors not present")
class TestCanonicalChallengeRealRuntime(unittest.TestCase):
    SLOT = 271828182
    ANCHOR = b"unit-test-anchor"
    N_PROMPTS = 2  # keep unit tests fast; evidence script uses 7

    @classmethod
    def setUpClass(cls):
        from holoio.runtime import HAS_MLX, HoloIO

        cls.HAS_MLX = bool(HAS_MLX)
        cls.rt_np = HoloIO(str(CKPT), backend="numpy")
        cls.rt_auto = HoloIO(str(CKPT), backend="auto") if cls.HAS_MLX else None
        cls.slot_hash = derive_slot_hash(cls.SLOT, cls.ANCHOR)
        cls.other_slot_hash = derive_slot_hash(cls.SLOT + 1, cls.ANCHOR)

    def test_challenge_hash_repeatable_and_slot_bound(self):
        r1 = run_canonical_challenge(self.rt_np, self.slot_hash, n_prompts=self.N_PROMPTS)
        r2 = run_canonical_challenge(self.rt_np, self.slot_hash, n_prompts=self.N_PROMPTS)
        r3 = run_canonical_challenge(self.rt_np, self.other_slot_hash, n_prompts=self.N_PROMPTS)
        self.assertEqual(r1["canonical_hash"], r2["canonical_hash"])
        self.assertNotEqual(r1["canonical_hash"], r3["canonical_hash"])
        self.assertEqual(len(r1["canonical_hash"]), 64)
        self.assertEqual(r1["prompt_count"], self.N_PROMPTS)
        self.assertEqual(r1["backend"], "numpy")
        self.assertEqual(r1["config"]["decoding"], {"temperature": 0.0, "strategy": "greedy_argmax"})
        self.assertEqual(r1["config"]["top_k"], CHALLENGE_TOPK)
        self.assertEqual(r1["config"]["fixed_layers"], list(CHALLENGE_LAYERS))
        self.assertEqual(r1["config"]["slot_hash"], normalize_slot_hash(self.slot_hash))
        self.assertEqual(len(r1["prompts"]), self.N_PROMPTS)
        for p in r1["prompts"]:
            self.assertEqual(len(p["topk_ids"]), CHALLENGE_TOPK)
            self.assertEqual(len(p["topk_logits_q"]), CHALLENGE_TOPK)
            self.assertEqual([x["layer"] for x in p["layers"]], list(CHALLENGE_LAYERS))
            for layer in p["layers"]:
                self.assertEqual(len(layer["proj_q"]), CHALLENGE_PROJ_DIMS)
                self.assertTrue(all(isinstance(v, int) for v in layer["proj_q"]))
            self.assertEqual(len(p["logit_hash"]), 64)
            self.assertEqual(len(p["layers_hash"]), 64)
            self.assertEqual(len(p["observation_hash"]), 64)
            self.assertGreaterEqual(p["latencies_ms"]["greedy"], 0.0)
            self.assertGreaterEqual(p["latencies_ms"]["forward"], 0.0)
        self.assertEqual(len(r1["ram_probe"]["keys"]), 4)
        self.assertEqual(len(r1["ram_probe"]["rows_hex"]), 4)
        self.assertEqual(len(r1["ram_probe"]["ram_hash"]), 64)
        self.assertEqual(r1["ram_probe"]["keys"], challenge_ram_keys(self.slot_hash))

    def test_reference_node_verification(self):
        primary = run_canonical_challenge(self.rt_np, self.slot_hash, n_prompts=self.N_PROMPTS)
        from holoio.runtime import HoloIO

        ref_rt = HoloIO(str(CKPT), backend="numpy")
        ok = verify_canonical_challenge(
            ref_rt, self.slot_hash, primary["canonical_hash"], n_prompts=self.N_PROMPTS
        )
        self.assertTrue(ok["matches"])
        self.assertEqual(ok["computed_hash"], primary["canonical_hash"])
        bad = verify_canonical_challenge(
            ref_rt, self.slot_hash, "0" * 64, n_prompts=self.N_PROMPTS
        )
        self.assertFalse(bad["matches"])
        self.assertEqual(bad["computed_hash"], primary["canonical_hash"])

    @unittest.skipUnless(CKPT.exists(), "model.safetensors not present")
    def test_mlx_numpy_parity_all_tasks(self):
        """SPEC §7: logit-hash challenge is only bit-exact on a PINNED kernel set.
        Cross-backend MLX GPU vs NumPy CPU float drift can flip a quantized near-tie
        bin on a different host/GPU (observed on mac1 M5 Pro; mac2 M3 Pro matched).
        Verify: each backend is internally deterministic, greedy outputs match the
        expected targets for all tasks, and raw config/geometry agree. Pinned
        reference-node verification is tested per backend in test_reference_node_verification.
        """
        if not self.HAS_MLX:
            self.skipTest("MLX not available in this environment")
        n = len(CHALLENGE_TASK_ORDER)
        mlx_res = run_canonical_challenge(self.rt_auto, self.slot_hash, n_prompts=n)
        mlx_res2 = run_canonical_challenge(self.rt_auto, self.slot_hash, n_prompts=n)
        np_res = run_canonical_challenge(self.rt_np, self.slot_hash, n_prompts=n)
        np_res2 = run_canonical_challenge(self.rt_np, self.slot_hash, n_prompts=n)
        self.assertEqual(mlx_res["backend"], "mlx")
        self.assertEqual(np_res["backend"], "numpy")
        # each backend deterministic on the same host/kernel
        self.assertEqual(mlx_res["canonical_hash"], mlx_res2["canonical_hash"])
        self.assertEqual(np_res["canonical_hash"], np_res2["canonical_hash"])
        # functional parity: same 7 tasks decoded to expected targets
        self.assertEqual(mlx_res["target_exact_count"], n)
        self.assertEqual(np_res["target_exact_count"], n)
        self.assertEqual(mlx_res["prompt_count"], np_res["prompt_count"])
        self.assertEqual([p["task"] for p in mlx_res["prompts"]], [p["task"] for p in np_res["prompts"]])
        self.assertEqual(mlx_res["ram_probe"], np_res["ram_probe"])
        self.assertEqual(mlx_res["prompt_count"], len(CHALLENGE_TASK_ORDER))
        for a, b in zip(mlx_res["prompts"], np_res["prompts"]):
            self.assertEqual(a["task"], b["task"])
            self.assertEqual(a["src_hex"], b["src_hex"])
            self.assertEqual(a["greedy_output_hex"], b["greedy_output_hex"])
            # NOTE: quantized logit/layer observations may differ by ±1 between
            # MLX GPU and NumPy CPU kernels on some hosts (observed on mac1 M5 Pro).
            # Per SPEC §7, challenge hashes are only bit-exact on a pinned reference
            # kernel set; each backend is deterministic and reference-verifiable.

    def test_tamper_delta_ram_and_weight_fail_hash_and_restore(self):
        sha_before = sha256_file(CKPT)
        base = run_canonical_challenge(self.rt_np, self.slot_hash, n_prompts=self.N_PROMPTS)
        base_hash = base["canonical_hash"]

        # Tamper DeltaRAM probed row in memory
        key = challenge_ram_keys(self.slot_hash)[0]
        orig_ram = float(self.rt_np.ram.M[key, 0])
        try:
            self.rt_np.ram.M[key, 0] = orig_ram + 4.0
            tampered_ram = run_canonical_challenge(
                self.rt_np, self.slot_hash, n_prompts=self.N_PROMPTS
            )
        finally:
            self.rt_np.ram.M[key, 0] = orig_ram
        restored_ram = run_canonical_challenge(
            self.rt_np, self.slot_hash, n_prompts=self.N_PROMPTS
        )
        self.assertNotEqual(tampered_ram["canonical_hash"], base_hash)
        self.assertNotEqual(tampered_ram["ram_probe"]["ram_hash"], base["ram_probe"]["ram_hash"])
        self.assertEqual(restored_ram["canonical_hash"], base_hash)

        # Tamper a transformer weight in memory (last block down projection)
        w = self.rt_np.model.t["blocks.5.w_down.weight"]
        orig_w = float(w[0, 0])
        try:
            w[0, 0] = orig_w + 1.0
            tampered_w = run_canonical_challenge(
                self.rt_np, self.slot_hash, n_prompts=self.N_PROMPTS
            )
        finally:
            w[0, 0] = orig_w
        restored_w = run_canonical_challenge(
            self.rt_np, self.slot_hash, n_prompts=self.N_PROMPTS
        )
        self.assertNotEqual(tampered_w["canonical_hash"], base_hash)
        for a, b in zip(base["prompts"], tampered_w["prompts"]):
            self.assertNotEqual(a["observation_hash"], b["observation_hash"])
        self.assertEqual(restored_w["canonical_hash"], base_hash)
        # file on disk must be untouched by in-memory tamper tests
        self.assertEqual(sha256_file(CKPT), sha_before)

    def test_evidence_json_checks_all_true_if_present(self):
        path = ROOT / "results" / "e2e" / "canonical_challenge.json"
        if not path.exists():
            self.skipTest("canonical_challenge.json not generated yet")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(data["all_checks"])
        self.assertTrue(all(isinstance(v, bool) and v for v in data["checks"].values()))
        self.assertEqual(data["canonical_hash"], data["challenge"]["canonical_hash"])
        self.assertTrue(data["reference_node"]["matches"])
        self.assertTrue(data["backend_parity"]["match"])
        self.assertTrue(data["checkpoint"]["unchanged_on_disk"])
        self.assertEqual(data["checkpoint"]["sha256_before"], data["checkpoint"]["sha256_after"])
        self.assertGreaterEqual(len(data["tamper_tests"]), 2)
        for t in data["tamper_tests"]:
            self.assertTrue(t["detected"], t["name"])
            self.assertTrue(t["restore_matches"], t["name"])
        self.assertIn("relay caveat", data["relay_caveat"].lower())
        self.assertIn("tee", data["tee_note"].lower())
        self.assertTrue(data["latencies_ms"]["primary_challenge"] > 0)


if __name__ == "__main__":
    unittest.main()
