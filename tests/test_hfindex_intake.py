"""Tests for hfindex candidate intake (REBUILD step 7).

Covers Arrow fingerprinting (SVD top right singular vector of B@A),
commit-sha expert identity + lineage-card parent parsing, local snapshot
intake (config + safetensors), quant/base mismatch rejection, expert-hash
dedupe, deterministic ordering, signed qwg/cairn/1 claim cairns and the mock
relay paid-node drain.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import random
import tempfile
import unittest

import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from holoio.st import load_file, save_file
from swarm.hfindex_intake import (
    ALLOWED_CAIRN_SCHEMAS,
    DEFAULT_LEASE_SLOTS,
    HOLOIO1_SHA,
    HOLOIO2_SHA,
    SWARM_BASE_HASHES,
    ClaimQueue,
    MockCairnRelay,
    MockRelayNode,
    adapter_fingerprints,
    arrow_scores,
    build_claim_cairn,
    enrich_candidate,
    eval_task_spec,
    fingerprint_digest,
    intake,
    intake_snapshot,
    lora_fingerprint,
    parse_lineage_parent,
    parse_model_card,
    validate_candidate,
)
from swarm.holo_cairn import cairn_hash, canonical, verify_cairn


def _hex(n: int) -> str:
    return f"{n:040x}" if n >= 0 else "0" * 40


def _write_adapter(directory: pathlib.Path, rng, layers, r=8, base_model="staccs/HoloIO-1",
                   parent=None, quantized=False, extra_config=None):
    directory.mkdir(parents=True, exist_ok=True)
    tensors = {}
    for layer, d_in in layers:
        A = rng.normal(size=(r, d_in)).astype(np.float32)
        B = rng.normal(size=(d_in * 2, r)).astype(np.float32)
        tensors[layer + ".lora_A.weight"] = A
        tensors[layer + ".lora_B.weight"] = B
    st_path = directory / "adapter_model.safetensors"
    save_file(tensors, str(st_path))
    cfg = {
        "peft_type": "LORA",
        "r": r,
        "lora_alpha": 16,
        "target_modules": ["q_proj", "v_proj"],
        "base_model_name_or_path": base_model,
    }
    if quantized:
        cfg["quantization_config"] = {"load_in_4bit": True, "bnb_4bit_quant_type": "nf4"}
    if extra_config:
        cfg.update(extra_config)
    (directory / "adapter_config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    card = ["---", "license: mit", f"base_model: {base_model}"]
    if parent:
        card.append(f"parent: {parent}")
    card += ["---", "", "# Mock LoRA adapter", ""]
    (directory / "README.md").write_text("\n".join(card), encoding="utf-8")
    return {
        "tensors": tensors,
        "st_path": st_path,
        "st_sha256": hashlib.sha256(st_path.read_bytes()).hexdigest(),
    }


class TestHfindexIntake(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.A = rng.normal(size=(8, 128)).astype(np.float32)
        self.B = rng.normal(size=(256, 8)).astype(np.float32)
        self.key = Ed25519PrivateKey.from_private_bytes(bytes([9]) * 32)
        self.meta = {"model_id": "org/new-adapter", "commit": "a" * 40,
                     "base_hash": HOLOIO1_SHA, "format": "lora"}

    def test_lora_fingerprint_matches_svd_and_normalized(self):
        v = lora_fingerprint(self.A, self.B)
        self.assertEqual(v.shape, (128,))
        self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=5)
        # right singular vector of B@A, sign-insensitive
        _U, _S, Vh = np.linalg.svd(self.B @ self.A, full_matrices=False)
        ref = Vh[0]
        self.assertGreater(abs(float(v @ ref)), 0.9999)
        self.assertTrue(np.allclose(v, lora_fingerprint(self.A, self.B)))

    def test_adapter_fingerprint_digest_and_scores(self):
        tensors = {"blocks.0.attn.q_proj.lora_a": self.A,
                   "blocks.0.attn.q_proj.lora_b": self.B}
        fps = adapter_fingerprints(tensors)
        dg = fingerprint_digest(fps)
        self.assertEqual(dg, fingerprint_digest(adapter_fingerprints(tensors)))
        sc = arrow_scores(fps, np.stack([fps["blocks.0.attn.q_proj"].copy(),
                                         -fps["blocks.0.attn.q_proj"].copy()]))
        s = sc["blocks.0.attn.q_proj"]
        self.assertEqual(s, [32767, -32767])

    def test_candidate_validation_rejects_quant_and_base_mismatch(self):
        self.assertEqual(validate_candidate(self.meta), [])
        self.assertIn("quantized_weights_rejected",
                      validate_candidate({**self.meta, "model_id": "org/x-GGUF"}))
        self.assertIn("quantized_weights_rejected",
                      validate_candidate({**self.meta, "tags": ["awq"]}))
        self.assertIn("base_hash_not_in_pool",
                      validate_candidate({**self.meta, "base_hash": "0" * 64}))
        self.assertIn("missing_base_hash",
                      validate_candidate({"model_id": "x", "commit": "c"}))

    def test_claim_cairn_signed_and_tamper_fails(self):
        cand = {"model_id": "org/new-adapter", "commit": "a" * 40,
                "base_hash": HOLOIO1_SHA, "adapter_sha256": "b" * 64,
                "fingerprint_digest": "c" * 64}
        c = build_claim_cairn(cand, self.key, 12345)
        self.assertTrue(verify_cairn(c))
        self.assertEqual(c["kind"], "claim")
        self.assertEqual(c["prev"], "0" * 64)
        self.assertEqual(c["slot"], 12345)
        self.assertEqual(c["lease"], 150)
        self.assertIn(c.get("schema"), ALLOWED_CAIRN_SCHEMAS)
        # qwg/cairn/1 shape: content-addressed task + payload body hashes
        self.assertRegex(c["task"], r"^[0-9a-f]{64}$")
        self.assertRegex(c["body"], r"^[0-9a-f]{64}$")
        self.assertLessEqual(len(canonical(c)), 2000)
        bad = dict(c)
        bad["slot"] = 1
        self.assertFalse(verify_cairn(bad))

    def test_intake_accepts_valid_rejects_bad_and_duplicate(self):
        cand = {"model_id": "org/new-adapter", "commit": "a" * 40,
                "base_hash": HOLOIO1_SHA, "adapter_sha256": "b" * 64,
                "fingerprint_digest": "c" * 64}
        res = intake([
            cand,
            cand,
            {"model_id": "org/quant-GGUF", "commit": "d" * 40,
             "base_hash": HOLOIO1_SHA, "fingerprint_digest": "e" * 64},
            {"model_id": "m", "commit": "f" * 40,
             "base_hash": "0" * 64, "fingerprint_digest": "g" * 64},
        ], self.key, 100)
        self.assertEqual(len(res["accepted"]), 1)
        self.assertTrue(res["all_claims_valid"])
        self.assertEqual(len(res["rejected"]), 3)
        self.assertIn("duplicate_candidate", res["rejected"][0]["reasons"])
        self.assertIn("quantized_weights_rejected", res["rejected"][1]["reasons"])
        self.assertEqual(res["accepted"][0]["claim_hash"],
                         cairn_hash(res["accepted"][0]["claim_cairn"]))


class TestHfindexIntakeExtended(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.from_private_bytes(bytes([23]) * 32)
        self.key2 = Ed25519PrivateKey.from_private_bytes(bytes([24]) * 32)

    def test_lora_fingerprint_variants_and_transposed_orientation(self):
        for seed in (1, 2):
            rng = np.random.default_rng(seed)
            A = rng.normal(size=(4, 64)).astype(np.float32)
            B = rng.normal(size=(96, 4)).astype(np.float32)
            v = lora_fingerprint(A, B)
            self.assertEqual(v.shape, (64,))
            self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=6)
            _U, _S, Vh = np.linalg.svd(B @ A, full_matrices=False)
            self.assertGreater(abs(float(v @ Vh[0])), 0.999)
            # transposed stored orientation yields the same canonical vector
            vt = lora_fingerprint(A.T, B.T)
            self.assertTrue(np.allclose(v, vt, atol=1e-5))
        # degenerate zero B stays a deterministic unit vector
        z = lora_fingerprint(np.ones((4, 16), dtype=np.float32),
                             np.zeros((32, 4), dtype=np.float32))
        self.assertEqual(z.shape, (16,))
        self.assertAlmostEqual(float(np.linalg.norm(z)), 1.0, places=6)
        self.assertTrue(np.allclose(z, lora_fingerprint(
            np.ones((4, 16), dtype=np.float32), np.zeros((32, 4), dtype=np.float32))))

    def test_adapter_fingerprints_peft_suffixes_and_ignores_other_tensors(self):
        rng = np.random.default_rng(11)
        A = rng.normal(size=(4, 32)).astype(np.float32)
        B = rng.normal(size=(64, 4)).astype(np.float32)
        tensors = {
            "base_model.model.blocks.0.attn.q_proj.lora_A.weight": A,
            "base_model.model.blocks.0.attn.q_proj.lora_B.weight": B,
            "base_model.model.blocks.0.attn.k_proj.lora_a.weight": A,
            "base_model.model.blocks.0.attn.k_proj.lora_b.weight": B,
            "base_model.model.blocks.0.attn.q_proj.modules_to_save.weight": B,
            "base_model.model.embed_tokens.weight": A,
        }
        fps = adapter_fingerprints(tensors)
        self.assertEqual(sorted(fps), [
            "base_model.model.blocks.0.attn.k_proj",
            "base_model.model.blocks.0.attn.q_proj",
        ])
        for v in fps.values():
            self.assertEqual(v.shape, (32,))
            self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=5)
        # digest changes if any layer vector changes
        d1 = fingerprint_digest(fps)
        changed = dict(fps)
        changed["base_model.model.blocks.0.attn.q_proj"] = -changed[
            "base_model.model.blocks.0.attn.q_proj"]
        self.assertNotEqual(d1, fingerprint_digest(changed))
        # arrow scores fixed-point int16 with mixed signs
        q = np.stack([fps["base_model.model.blocks.0.attn.q_proj"],
                      -fps["base_model.model.blocks.0.attn.q_proj"]])
        sc = arrow_scores(fps, q)
        self.assertEqual(sc["base_model.model.blocks.0.attn.q_proj"][0], 32767)
        self.assertEqual(sc["base_model.model.blocks.0.attn.q_proj"][1], -32767)
        self.assertEqual(sc["base_model.model.blocks.0.attn.k_proj"][0],
                         -sc["base_model.model.blocks.0.attn.k_proj"][1])

    def test_lineage_parent_parsing_card_variants(self):
        parent = "b" * 40
        variants = [
            f"---\nlicense: mit\nbase_model: staccs/HoloIO-1\nparent: {parent}\n---\n# card\n",
            f"---\nparent_hash: {parent}\n---\n",
            f"# Model\n\n- parent: {parent}\n",
            f"# Model\n\n| field | value |\n|---|---|\n| parent | {parent} |\n",
            f"Lineage: parent={parent}\n",
            f"derived_from: {parent}\n",
            json.dumps({"parent": parent, "base_model": "staccs/HoloIO-1"}),
            f"---\nlineage:\n  parent: {parent}\n---\n",
        ]
        for card in variants:
            self.assertEqual(parse_lineage_parent(card), parent, msg=card)
        self.assertEqual(parse_lineage_parent({"card": variants[0]}), parent)
        self.assertEqual(parse_lineage_parent({"tags": [f"parent:{parent}"]}), parent)
        self.assertEqual(parse_lineage_parent({"parent_hash": parent}), parent)
        self.assertIsNone(parse_lineage_parent("---\nlicense: mit\n---\n# no lineage\n"))
        self.assertIsNone(parse_lineage_parent({"parent": None}))
        parsed = parse_model_card(variants[0])
        self.assertEqual(parsed["parent"], parent)
        self.assertEqual(parsed["base_model"], "staccs/HoloIO-1")

    def test_quant_and_base_and_commit_validation_reasons(self):
        base = {"model_id": "org/ok-adapter", "commit": "a" * 40,
                "base_hash": HOLOIO1_SHA, "format": "lora", "tags": ["peft", "safetensors"]}
        self.assertEqual(validate_candidate(base), [])
        self.assertEqual(validate_candidate({**base, "base_hash": HOLOIO2_SHA}), [])
        # quant signals across model id, tags, files, format, config
        quant_cases = [
            {**base, "model_id": "org/foo-GGUF"},
            {**base, "tags": ["gguf"]},
            {**base, "tags": ["quantized"]},
            {**base, "tags": ["awq"]},
            {**base, "tags": ["base_model:quantized:Qwen/Qwen3-4B"]},
            {**base, "files": ["model-q4_0.gguf"]},
            {**base, "format": "awq"},
            {**base, "config": {"quantization_config": {"load_in_4bit": True}}},
            {**base, "config": {"load_in_8bit": True}},
        ]
        for cand in quant_cases:
            self.assertIn("quantized_weights_rejected",
                          validate_candidate(cand), msg=str(cand))
        # base hash mismatch against config or card or known base repo
        self.assertIn("base_hash_mismatch", validate_candidate(
            {**base, "config": {"base_hash": HOLOIO2_SHA}}))
        self.assertIn("base_hash_mismatch", validate_candidate(
            {**base, "base_model": "staccs/HoloIO-1", "base_hash": HOLOIO2_SHA}))
        # missing/invalid commit sha and unsupported format
        self.assertIn("missing_commit", validate_candidate({"model_id": "x", "base_hash": HOLOIO1_SHA}))
        self.assertIn("invalid_commit_sha", validate_candidate({**base, "commit": "not-a-sha"}))
        self.assertIn("unsupported_format", validate_candidate(
            {**base, "format": "merged-full-finetune"}))
        # missing model id
        self.assertIn("missing_model_id", validate_candidate({"commit": "a" * 40, "base_hash": HOLOIO1_SHA}))

    def test_snapshot_intake_reads_safetensors_config_dedupes_and_orders(self):
        rng = np.random.default_rng(123)
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            layers = [("blocks.0.attn.q_proj", 128), ("blocks.0.attn.v_proj", 64)]
            commit_a = _hex(0xA1)
            commit_b = _hex(0xB2)
            commit_c = _hex(0xC3)
            commit_q = _hex(0xD4)
            commit_m = _hex(0xE5)
            info_a = _write_adapter(root / "adapters" / "a", rng, layers, r=8,
                                    base_model="staccs/HoloIO-1", parent=None)
            info_b = _write_adapter(root / "adapters" / "b", rng, layers, r=4,
                                    base_model="staccs/HoloIO-1", parent=commit_a)
            info_c = _write_adapter(root / "adapters" / "c", rng, layers, r=8,
                                    base_model="staccs/HoloIO-2", parent=commit_b)
            models = [
                {"model_id": "org/adapter-a", "commit": commit_a,
                 "base_model": "staccs/HoloIO-1", "local_dir": "adapters/a",
                 "tags": ["peft", "lora", "safetensors"]},
                {"model_id": "org/adapter-b", "commit": commit_b,
                 "base_model": "staccs/HoloIO-1", "local_dir": "adapters/b",
                 "tags": ["peft", "lora"]},
                {"model_id": "org/adapter-c", "commit": commit_c,
                 "base_model": "staccs/HoloIO-2", "local_dir": "adapters/c",
                 "tags": ["lora"]},
                # same HF commit sha under another repo id -> dedupe by expert hash
                {"model_id": "org/adapter-a-mirror", "commit": commit_a,
                 "base_model": "staccs/HoloIO-1", "local_dir": "adapters/a"},
                # exact duplicate candidate
                {"model_id": "org/adapter-b", "commit": commit_b,
                 "base_model": "staccs/HoloIO-1", "local_dir": "adapters/b",
                 "tags": ["peft", "lora"]},
                # quantized repo (no local files needed)
                {"model_id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
                 "commit": commit_q, "base_hash": HOLOIO1_SHA,
                 "tags": ["gguf", "quantized"], "files": ["model.gguf"]},
                # base hash mismatch
                {"model_id": "org/base-mismatch", "commit": commit_m,
                 "base_hash": "0" * 64, "fingerprint_digest": "f" * 64,
                 "format": "lora"},
                # local dir says base HoloIO-1, candidate declares HoloIO-2 -> mismatch
                {"model_id": "org/wrong-base-claim", "commit": _hex(0xF6),
                 "base_hash": HOLOIO2_SHA, "base_model": "staccs/HoloIO-1",
                 "local_dir": "adapters/a", "format": "lora"},
                # missing adapter files
                {"model_id": "org/missing-files", "commit": _hex(0x17),
                 "base_model": "staccs/HoloIO-1", "local_dir": "adapters/nope",
                 "format": "lora"},
            ]
            snapshot = {
                "schema": "holoio/hfindex_snapshot/1",
                "source": "mock_local_hfindex",
                "bases": {"staccs/HoloIO-1": HOLOIO1_SHA, "staccs/HoloIO-2": HOLOIO2_SHA},
                "models": models,
            }
            snap_path = root / "snapshot.json"
            snap_path.write_text(json.dumps(snapshot), encoding="utf-8")

            slot = 350_000_123
            result = intake_snapshot(snap_path, self.key, slot, lease=150)
            self.assertTrue(result["all_claims_valid"])
            self.assertEqual(len(result["accepted"]), 3)
            by_repo = {a["model_id"]: a for a in result["accepted"]}
            self.assertEqual(set(by_repo), {"org/adapter-a", "org/adapter-b", "org/adapter-c"})
            # deterministic ordering by expert hash
            order = [a["expert_hash"] for a in result["accepted"]]
            self.assertEqual(order, sorted(order))
            self.assertEqual(order, sorted([commit_a, commit_b, commit_c]))

            # fingerprints computed from real local safetensors + config
            for name, info, r in (
                ("org/adapter-a", info_a, 8),
                ("org/adapter-b", info_b, 4),
                ("org/adapter-c", info_c, 8),
            ):
                entry = by_repo[name]
                fps = adapter_fingerprints(load_file(str(info["st_path"])))
                self.assertEqual(entry["n_pairs"], len(layers))
                self.assertEqual(entry["layers"], sorted(l for l, _ in layers))
                self.assertEqual(entry["fingerprint_digest"], fingerprint_digest(fps))
                self.assertEqual(entry["adapter_sha256"], info["st_sha256"])
                self.assertEqual(entry["r"], r)
                self.assertRegex(entry["fingerprint_digest"], r"^[0-9a-f]{64}$")
                # Arrow scores against its own layer fingerprint are int16 max
                for layer in sorted(fps):
                    sc = arrow_scores({layer: fps[layer]}, fps[layer])
                    self.assertEqual(sc[layer][0], 32767)
                    for val in sc[layer]:
                        self.assertGreaterEqual(val, -32767)
                        self.assertLessEqual(val, 32767)

            # lineage parent parsed from card
            self.assertEqual(by_repo["org/adapter-a"]["parent"], None)
            self.assertEqual(by_repo["org/adapter-b"]["parent"], commit_a)
            self.assertEqual(by_repo["org/adapter-c"]["parent"], commit_b)
            # base repo resolved to pinned sha from snapshot bases
            self.assertEqual(by_repo["org/adapter-a"]["base_hash"], HOLOIO1_SHA)
            self.assertEqual(by_repo["org/adapter-c"]["base_hash"], HOLOIO2_SHA)

            # claim cairns: qwg/cairn/1 shape, signed, slots/lease, task content hash
            task_hashes = set()
            for entry in result["accepted"]:
                c = entry["claim_cairn"]
                self.assertTrue(verify_cairn(c))
                self.assertEqual(c["kind"], "claim")
                self.assertEqual(c["prev"], "0" * 64)
                self.assertEqual(c["slot"], slot)
                self.assertEqual(c["lease"], DEFAULT_LEASE_SLOTS)
                self.assertIn(c.get("schema"), ALLOWED_CAIRN_SCHEMAS)
                self.assertEqual(entry["claim_hash"], cairn_hash(c))
                self.assertEqual(c["body"], entry["body"])
                self.assertEqual(c["task"], entry["task"])
                self.assertEqual(c["task"], entry["claim_cairn"]["task"])
                spec = eval_task_spec({
                    "model_id": entry["model_id"], "commit": entry["commit"],
                    "expert_hash": entry["expert_hash"], "base_hash": entry["base_hash"],
                    "format": entry.get("format"), "adapter_sha256": entry["adapter_sha256"],
                    "fingerprint_digest": entry["fingerprint_digest"],
                    "parent": entry["parent"], "r": entry["r"], "n_pairs": entry["n_pairs"],
                    "layers": entry["layers"],
                }, payload_sha256=entry["body"])
                canon_spec = canonical(spec)
                if isinstance(canon_spec, str):
                    canon_spec = canon_spec.encode("utf-8")
                self.assertEqual(c["task"], hashlib.sha256(canon_spec).hexdigest())
                task_hashes.add(c["task"])
            self.assertEqual(len(task_hashes), 3)
            # no expert canonical / trust fields on claims
            self.assertNotIn("trusted", result["accepted"][0]["claim_cairn"])

            # rejected candidates and reasons
            rejected = {(r["model_id"], tuple(r["reasons"])) for r in result["rejected"]}
            reasons_by_repo = {}
            for r in result["rejected"]:
                reasons_by_repo.setdefault(r["model_id"], []).append(r["reasons"])
            self.assertTrue(any("duplicate_expert_hash" in rs
                                for rs in reasons_by_repo["org/adapter-a-mirror"]))
            self.assertTrue(any("duplicate_candidate" in rs
                                for rs in reasons_by_repo["org/adapter-b"]))
            self.assertIn("quantized_weights_rejected",
                          reasons_by_repo["staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"][0])
            self.assertIn("base_hash_not_in_pool",
                          reasons_by_repo["org/base-mismatch"][0])
            self.assertIn("base_hash_mismatch",
                          reasons_by_repo["org/wrong-base-claim"][0])
            self.assertIn("missing_local_dir",
                          reasons_by_repo["org/missing-files"][0])
            self.assertEqual(len(result["rejected"]), len(models) - 3)

            # deterministic ordering: shuffled input yields identical accepted claims
            shuffled = list(models)
            random.Random(99).shuffle(shuffled)
            snap2 = dict(snapshot)
            snap2["models"] = shuffled
            result2 = intake_snapshot(snap2, self.key, slot, root=root, lease=150)
            self.assertEqual([a["expert_hash"] for a in result2["accepted"]], order)
            self.assertEqual([a["claim_hash"] for a in result2["accepted"]],
                             [a["claim_hash"] for a in result["accepted"]])

            # existing expert hashes are not re-queued
            res3 = intake_snapshot(snapshot, self.key, slot, root=root,
                                   existing_expert_hashes=[commit_a])
            self.assertNotIn("org/adapter-a",
                             [a["model_id"] for a in res3["accepted"]])
            rej_a = [r for r in res3["rejected"] if r["commit"] == commit_a]
            self.assertTrue(rej_a)
            self.assertTrue(all("duplicate_expert_hash" in r["reasons"] for r in rej_a))

    def test_queue_and_mock_relay_paid_node_drain(self):
        cands = [
            {"model_id": "org/adapter-a", "commit": "a" * 40,
             "base_hash": HOLOIO1_SHA, "adapter_sha256": "b" * 64,
             "fingerprint_digest": "c" * 64},
            {"model_id": "org/adapter-b", "commit": "1" * 40,
             "base_hash": HOLOIO2_SHA, "adapter_sha256": "d" * 64,
             "fingerprint_digest": "e" * 64},
        ]
        queue = ClaimQueue()
        res = intake(cands, self.key, 4400, lease=150, queue=queue)
        self.assertEqual(len(res["accepted"]), 2)
        self.assertEqual(len(queue), 2)
        self.assertEqual(queue.expert_hashes(), sorted(["a" * 40, "1" * 40]))
        self.assertEqual(queue.claim_hashes(), [e["claim_hash"] for e in res["accepted"]])
        # re-adding same result dedupes by expert hash
        before = len(queue)
        self.assertEqual(queue.add_result(res), 0)
        self.assertEqual(len(queue), before)

        relay = MockCairnRelay()
        posts = relay.post_claims(queue.claim_cairns())
        self.assertTrue(all(p["status"] == "queued" for p in posts))
        self.assertEqual(len(relay.queue), 2)
        self.assertEqual(len(relay.inscribed), 0)
        # duplicate post is rejected by hash without growing the queue
        dup = relay.post(queue.claim_cairns()[0])
        self.assertEqual(dup["status"], "duplicate")
        self.assertEqual(len(relay.queue), 2)

        # unpaid / non-paying nodes cannot drain (relays alone is not enough)
        for node in (
            MockRelayNode(name="relay-only", relays=True, relay_pay=False, coins=10),
            MockRelayNode(name="pay-no-coins", relays=True, relay_pay=True, coins=0),
            MockRelayNode(name="off", relays=False, relay_pay=True, coins=10),
            MockRelayNode.from_env({"QWG_RELAY": "1"}, name="env-no-pay"),
            MockRelayNode.from_env({"QWG_RELAY_PAY": "1"}, name="env-no-relay"),
        ):
            self.assertFalse(node.can_inscribe, msg=node.name)
            self.assertEqual(relay.drain(node), [])
            self.assertEqual(len(relay.queue), 2)
            self.assertEqual(len(relay.inscribed), 0)

        # paid node from env (QWG_RELAY=1 + QWG_RELAY_PAY=1 + coins) drains all
        paid = MockRelayNode.from_env(
            {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1", "QWG_COINS": "25"},
            name="paid-node",
        )
        self.assertTrue(paid.can_inscribe)
        moved = relay.drain(paid)
        self.assertEqual(len(moved), 2)
        self.assertEqual(len(relay.queue), 0)
        self.assertEqual(len(relay.inscribed), 2)
        self.assertEqual(sorted(relay.inscribed_hashes()),
                         sorted(e["claim_hash"] for e in res["accepted"]))
        self.assertTrue(all(verify_cairn(c) for c in relay.inscribed))

        # tampered claim never enters the relay
        bad = dict(res["accepted"][0]["claim_cairn"])
        bad["slot"] = 1
        self.assertFalse(verify_cairn(bad))
        with self.assertRaises(ValueError):
            relay.post(bad)

    def test_enrich_resolves_base_from_config_and_card(self):
        rng = np.random.default_rng(55)
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            layers = [("blocks.0.self_attn.q_proj", 32)]
            info = _write_adapter(root / "ad", rng, layers, r=4,
                                  base_model="staccs/HoloIO-1", parent="c" * 40)
            cand = {"model_id": "org/config-resolved", "commit": "9" * 40,
                    "local_dir": "ad", "tags": ["peft", "safetensors"]}
            enriched = enrich_candidate(cand, root=root)
            self.assertEqual(enriched["base_hash"], HOLOIO1_SHA)
            self.assertEqual(enriched["base_model"], "staccs/HoloIO-1")
            self.assertEqual(enriched["parent"], "c" * 40)
            self.assertEqual(enriched["adapter_sha256"], info["st_sha256"])
            self.assertEqual(enriched["fingerprint_digest"],
                             fingerprint_digest(adapter_fingerprints(info["tensors"])))
            self.assertEqual(enriched["format"], "lora")
            self.assertEqual(enriched["r"], 4)
            self.assertEqual(enriched["n_pairs"], 1)
            self.assertEqual(validate_candidate(enriched,
                                                pool=SWARM_BASE_HASHES), [])
            res = intake([cand], self.key2, 555, root=root)
            self.assertEqual(len(res["accepted"]), 1)
            self.assertTrue(res["all_claims_valid"])

            # base_model can be resolved from config on another swarm base
            _write_adapter(root / "ad2", rng, layers, r=4,
                           base_model="staccs/HoloIO-2", parent=None)
            cand2 = {"model_id": "org/config-resolved-2", "commit": "8" * 40,
                     "local_dir": "ad2"}
            enriched2 = enrich_candidate(cand2, root=root)
            self.assertEqual(enriched2["base_hash"], HOLOIO2_SHA)
            self.assertEqual(validate_candidate(enriched2), [])

            # quantized config is rejected even though files/safetensors read fine
            _write_adapter(root / "adq", rng, layers, r=4,
                           base_model="staccs/HoloIO-1", quantized=True)
            candq = {"model_id": "org/q-adapter", "commit": "7" * 40,
                     "local_dir": "adq"}
            resq = intake([candq], self.key2, 556, root=root)
            self.assertEqual(resq["accepted"], [])
            self.assertIn("quantized_weights_rejected", resq["rejected"][0]["reasons"])


if __name__ == "__main__":
    unittest.main()
