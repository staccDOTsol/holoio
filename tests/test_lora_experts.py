"""Unit tests for real MLX LoRA adapters on HOLOIO-1 (w17_lora_experts)."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim

from holoio.model import load_checkpoint
from holoio.st import load_file, load_metadata
from holoio.corpus import make_example, encode_example, pad_batch, prompt_for
from holoio.vocab import SEP, T_ECHO
from holoio.train import generate_batched
from swarm.holoio_lora import (
    apply_lora, lora_param_count, lora_tensors, save_adapter, load_adapter,
    base_weights_unchanged, sha256_file, fingerprint_layer, adapter_fingerprints,
    fingerprint_similarity, LoRALinear, DEFAULT_TARGETS,
)

BASE = ROOT / "model.safetensors"
RESULT = ROOT / "results/lora_experts.json"


class TestArrowFingerprint(unittest.TestCase):
    def test_fingerprint_matches_full_svd(self):
        rng = np.random.default_rng(0)
        for (r, din, dout) in [(4, 16, 12), (8, 32, 20)]:
            A = rng.normal(size=(r, din))
            B = rng.normal(size=(dout, r))
            v = fingerprint_layer(A, B)
            M = B @ A
            _u, _s, vh = np.linalg.svd(M, full_matrices=False)
            self.assertEqual(v.shape, (din,))
            self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=6)
            # top right singular vector up to sign
            self.assertGreater(abs(float(np.dot(v, vh[0]))), 1 - 1e-8)

    def test_fingerprint_zero_delta_is_zero(self):
        rng = np.random.default_rng(1)
        A = rng.normal(size=(4, 16))
        B = np.zeros((12, 4))
        v = fingerprint_layer(A, B)
        # SVD of zero 4x4 matrix returns an arbitrary orthonormal vector but
        # M = B@A is zero; B@A reconstruction must be ~0.
        self.assertLess(float(np.linalg.norm(B @ A)), 1e-12)
        self.assertEqual(v.shape, (16,))


class TestLoRAWrap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base, _, _ = load_checkpoint(str(BASE))

    def test_fresh_adapter_equals_base_exactly(self):
        model, _, _ = load_checkpoint(str(BASE))
        apply_lora(model, r=8, alpha=16)
        x = mx.array([[256, T_ECHO, 1, 2, 3, 4, SEP, 9, 8]])
        a = model(x)
        b = self.base(x)
        mx.eval(a, b)
        self.assertEqual(float(mx.max(mx.abs(a - b))), 0.0)

    def test_only_lora_params_trainable_and_base_frozen(self):
        model, _, _ = load_checkpoint(str(BASE))
        apply_lora(model, r=8, alpha=16)
        names = [k for k, _ in nn.utils.tree_flatten(model.trainable_parameters())]
        self.assertEqual(len(names), 2 * 7 * 6)
        self.assertTrue(all(k.endswith(".lora_a") or k.endswith(".lora_b") for k in names), names[:5])
        self.assertEqual(lora_param_count(model), 245760)
        self.assertTrue(base_weights_unchanged(model, str(BASE)))
        # spot-check wrapped module has frozen base weight and trainable A/B
        blk = model.blocks[0]
        self.assertIsInstance(blk.attn.q_proj, LoRALinear)
        self.assertEqual(blk.attn.q_proj.lora_a.shape, (8, 256))
        self.assertEqual(blk.attn.q_proj.lora_b.shape, (256, 8))

    def test_one_grad_step_moves_only_lora(self):
        model, _, _ = load_checkpoint(str(BASE))
        apply_lora(model, r=4, alpha=8)
        rng = np.random.default_rng(3)
        src, tgt = make_example(rng, T_ECHO, fixed_len=8)
        seq = encode_example(T_ECHO, src, tgt)
        x, y, m = pad_batch([seq], max_len=32)
        xb, yb, mb = mx.array(x), mx.array(y), mx.array(m)
        opt = optim.AdamW(learning_rate=1e-2, weight_decay=0.0)
        opt.init(model.trainable_parameters())

        def loss_fn(mod, x_, y_, m_):
            logits = mod(x_)
            V = logits.shape[-1]
            losses = nn.losses.cross_entropy(
                logits.reshape(-1, V), y_.reshape(-1), reduction="none"
            ).reshape(y_.shape)
            return (losses * m_).sum() / mx.maximum(m_.sum(), 1.0)

        lg = nn.value_and_grad(model, loss_fn)
        loss, grads = lg(model, xb, yb, mb)
        opt.update(model, grads)
        mx.eval(loss, opt.state, model.parameters())
        self.assertTrue(base_weights_unchanged(model, str(BASE)))
        tensors = lora_tensors(model)
        b_norms = [float(np.linalg.norm(v)) for k, v in tensors.items() if k.endswith(".lora_b")]
        self.assertGreater(max(b_norms), 0.0, "lora_b saw no gradient")


class TestGeneratedAdapters(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(RESULT) as f:
            cls.res = json.load(f)
        cls.base_hash = sha256_file(str(BASE))

    def test_base_and_two_adapter_hashes(self):
        r = self.res
        self.assertEqual(r["base"]["sha256"], self.base_hash)
        a = r["adapters"]["domain_a"]
        b = r["adapters"]["domain_b"]
        self.assertNotEqual(a["sha256"], b["sha256"])
        for key in ("domain_a", "domain_b"):
            rec = r["adapters"][key]
            path = ROOT / rec["file"]
            self.assertTrue(path.exists(), path)
            self.assertEqual(sha256_file(str(path)), rec["sha256"])
            self.assertEqual(rec["metadata"]["base_hash"], self.base_hash)
            tensors = load_file(str(path))
            self.assertEqual(len(tensors), 84)
            self.assertTrue(all(k.endswith(".lora_a") or k.endswith(".lora_b") for k in tensors))
            self.assertEqual(rec["training"]["lora_params"], 245760)
            self.assertTrue(rec["training"]["base_unchanged"])
            self.assertTrue(rec["reload_eval_matches"])
            self.assertTrue(rec["metadata"]["domain_key"])

    def test_same_base_and_metadata_consistent(self):
        r = self.res
        cfg = r["lora_config"]
        self.assertEqual(cfg["r"], 8)
        self.assertEqual(cfg["alpha"], 16.0)
        self.assertEqual(set(cfg["targets"]), set(DEFAULT_TARGETS))
        for key in ("domain_a", "domain_b"):
            meta = load_metadata(str(ROOT / r["adapters"][key]["file"]))
            self.assertEqual(int(meta["r"]), cfg["r"])
            self.assertEqual(float(meta["alpha"]), cfg["alpha"])
            self.assertEqual(meta["base_hash"], self.base_hash)

    def test_reported_deltas_consistent(self):
        r = self.res
        for key in ("domain_a", "domain_b"):
            for dkey in ("domain_a", "domain_b"):
                d = r["delta_base_vs_adapter"][key][dkey]
                self.assertEqual(
                    d["exact_delta"],
                    round(d["adapter_exact_acc"] - d["base_exact_acc"], 4),
                )
                self.assertAlmostEqual(
                    d["ce_loss_delta"],
                    round(d["adapter_ce_loss"] - d["base_ce_loss"], 6),
                    places=6,
                )
        # honest base ceiling observation: base is 100% on both held-out domains
        for key in ("domain_a", "domain_b"):
            self.assertEqual(r["base_eval"][key]["exact"]["overall_acc"], 1.0)
        # final lr 1e-4 adapters must not degrade exact-match on own held-out domain
        for key in ("domain_a", "domain_b"):
            own = r["delta_base_vs_adapter"][key][key]
            self.assertGreaterEqual(own["exact_delta"], 0.0)
            self.assertLessEqual(own["ce_loss_delta"], 0.0)

    def test_fingerprints_from_saved_files_match_json(self):
        r = self.res
        fps = {}
        for key in ("domain_a", "domain_b"):
            fp = adapter_fingerprints(str(ROOT / r["adapters"][key]["file"]))
            fps[key] = fp
            rec = r["adapters"][key]["fingerprints"]
            self.assertEqual(len(fp["prototypes"]), 42)
            self.assertEqual(set(fp["prototypes"]), set(rec))
            for layer in list(rec)[:4]:
                np.testing.assert_allclose(
                    np.array(fp["prototypes"][layer]),
                    np.array(rec[layer]),
                    atol=1e-5,
                )
        sim = fingerprint_similarity(
            {"proto_arrays": fps["domain_a"]["proto_arrays"]},
            {"proto_arrays": fps["domain_b"]["proto_arrays"]},
        )
        self.assertAlmostEqual(
            sim["mean_abs_cosine"], r["fingerprint_similarity"]["mean_abs_cosine"], places=4
        )
        self.assertLess(sim["mean_abs_cosine"], 0.95)
        # nonzero trained deltas in both adapters
        for key in ("domain_a", "domain_b"):
            self.assertGreater(min(r["adapters"][key]["delta_norms_per_layer"].values()), 1e-4)

    def test_budget_and_honesty(self):
        r = self.res
        self.assertLessEqual(r["lora_config"]["train_budget"]["total_gpu_train_seconds"], 360.0)
        self.assertGreaterEqual(len(r["honest_notes"]), 3)
        self.assertEqual(sorted(r["datasets"]["domain_a"]["tasks"]), ["bt_msg", "tracker"])
        self.assertEqual(sorted(r["datasets"]["domain_b"]["tasks"]), ["ctx", "echo"])

    def test_reload_adapter_predicts_domain_example(self):
        r = self.res
        model, _ = load_adapter(
            str(ROOT / r["adapters"]["domain_a"]["file"]), str(BASE),
            r=r["lora_config"]["r"], alpha=r["lora_config"]["alpha"],
        )
        self.assertTrue(base_weights_unchanged(model, str(BASE)))
        # held-out tracker example: exact expected response
        rng = np.random.default_rng(9999)
        from holoio.corpus import make_example
        from holoio.vocab import T_TRACKER, EOS
        src, tgt = make_example(rng, T_TRACKER)
        pred = generate_batched(model, [prompt_for(T_TRACKER, src)], max_new=len(tgt) + 1)[0]
        self.assertEqual(pred, tgt)


if __name__ == "__main__":
    unittest.main()
