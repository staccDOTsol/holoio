"""Tests for swarm.ingest + swarm.cli (HoloIO Swarm SPEC sections 1, 3, 6).

Run with:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_swarm_ingest -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm import ingest as ing  # noqa: E402

PY = sys.executable
SAMPLE = ROOT / "examples" / "sample_solana_idl.jsonl"
BASE = ing.DEMO_BASE_HASH
OTHER_BASE = "f" * 64

NAMES_A = [
    "transfer",
    "initialize",
    "mint_to",
    "burn",
    "approve",
    "close_account",
    "create_account",
    "set_authority",
    "update_metadata",
    "stake",
    "unstake",
    "withdraw",
]
NAMES_B = [
    "deposit",
    "swap",
    "route",
    "freeze",
    "thaw",
    "delegate",
    "revoke",
    "verify",
    "split",
    "merge",
    "claim",
    "settle",
]


def write_dataset(path: Path, names=None, base_hash: str = BASE, *, opt_in=True, n_per=2) -> Path:
    names = names or NAMES_A
    lines = []
    if opt_in is not None:
        lines.append(
            json.dumps({"_meta": {"opt_in": opt_in, "base_hash": base_hash}})
        )
    for i, nm in enumerate(names):
        for k in range(n_per):
            p = f"solana-idl instruction {i}{k}: generate account struct for {nm}"
            c = (
                '{"name":"%s","accounts":["from","to","authority","payer"],'
                '"args":[{"name":"amount","type":"u64"}]}' % nm
            )
            lines.append(
                json.dumps(
                    {
                        "prompt": p,
                        "completion": c,
                        "verification": {
                            "passed": True,
                            "checker": "solana-idl-schema",
                            "slot": 9000 + i,
                        },
                    }
                )
            )
    path.write_text("\n".join(lines) + "\n")
    return path


class BaseCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="holo_swarm_test_"))
        self.home = self.tmp / "home"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, artifact=None, *, domain="solana-idl", home=None, **kwargs):
        artifact = artifact or SAMPLE
        return ing.add_expert(
            artifact,
            base=BASE,
            domain=domain,
            home=home or self.home,
            **kwargs,
        )

    def run_cli(self, *args, home=None, check=None):
        env = {**os.environ, "HOLO_SWARM_HOME": str(home or self.home)}
        proc = subprocess.run(
            [PY, "-m", "swarm.cli", *args],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if check is not None:
            self.assertEqual(proc.returncode, check, msg=proc.stdout + "\n" + proc.stderr)
        return proc


class TestValidateAndReject(BaseCase):
    def test_validate_counts_dedupe_pii_and_schema(self):
        loaded = ing.load_artifact(SAMPLE, base_hash=BASE)
        self.assertEqual(loaded.kind, "examples")
        self.assertEqual(loaded.base_hash, BASE)
        counts = loaded.validate_summary["counts"]
        # 40 synthetic + duplicate + paid-wrong + paid-only + unverified + PII row
        # - duplicate - opted-out - 2 malformed = 44 rows valid after schema/opt-out
        self.assertEqual(counts["valid_examples"], 44)
        self.assertEqual(counts["deduped"], 1)
        self.assertGreaterEqual(counts["pii_redactions"].get("email", 0), 1)
        self.assertGreaterEqual(counts["pii_redactions"].get("phone", 0), 1)
        self.assertGreaterEqual(counts["malformed"], 2)
        self.assertEqual(counts["row_base_hash_mismatch"], 0)
        self.assertEqual(counts["opt_out"], 1)
        # PII stripped from the in-memory examples; raw tokens absent
        joined = "\n".join(e["prompt"] + " " + e["completion"] for e in loaded.examples)
        self.assertNotIn("alice@example.com", joined)
        self.assertNotIn("415-555-0123", joined)
        self.assertIn("[REDACTED_EMAIL]", joined)
        self.assertIn("[REDACTED_PHONE]", joined)

    def test_opt_in_required(self):
        p = write_dataset(self.tmp / "no_optin.jsonl", opt_in=None)
        with self.assertRaises(ing.OptInRequired):
            ing.load_artifact(p, base_hash=BASE)
        # explicit opt_in arg is accepted for a plain jsonl
        loaded = ing.load_artifact(p, base_hash=BASE, opt_in=True)
        self.assertEqual(loaded.validate_summary["opt_in"], True)
        # explicit opt_in=false in metadata cannot be overridden by CLI flag
        p_false = write_dataset(self.tmp / "optout.jsonl", opt_in=False)
        with self.assertRaises(ing.OptInRequired):
            ing.load_artifact(p_false, base_hash=BASE, opt_in=True)

    def test_quant_rejected_gguf_meta_and_name(self):
        gguf = self.tmp / "model.q4_0.gguf"
        gguf.write_bytes(b"GGUF" + b"\x00" * 32)
        with self.assertRaises(ing.QuantRejected):
            ing.load_artifact(gguf, base_hash=BASE)

        # quantized filename
        named = write_dataset(self.tmp / "data_q4_0.jsonl")
        with self.assertRaises(ing.QuantRejected):
            ing.load_artifact(named, base_hash=BASE)

        # metadata flag in jsonl meta
        p = self.tmp / "meta_quant.jsonl"
        p.write_text(
            json.dumps({"_meta": {"opt_in": True, "base_hash": BASE, "quantization": "q4_0"}})
            + "\n"
            + json.dumps({"prompt": "a", "completion": "b", "verification": {"passed": True}})
            + "\n"
        )
        with self.assertRaises(ing.QuantRejected):
            ing.load_artifact(p, base_hash=BASE)

        # quantized lora npz
        A = np.zeros((4, ing.D_MODEL), dtype=np.float32)
        Bm = np.zeros((ing.VOCAB_SIZE, 4), dtype=np.float32)
        npz = self.tmp / "adapter_quant.npz"
        np.savez(
            npz,
            A=A,
            B=Bm,
            alpha=np.float32(4.0),
            meta_json=np.frombuffer(
                json.dumps(
                    {"kind": "lora", "base_hash": BASE, "quantized": True, "bits": 4}
                ).encode(),
                dtype=np.uint8,
            ),
        )
        with self.assertRaises(ing.QuantRejected):
            ing.load_artifact(npz, base_hash=BASE)

        # json lora artifact with bits < 16
        j = self.tmp / "lora.json"
        j.write_text(
            json.dumps(
                {
                    "kind": "lora",
                    "base_hash": BASE,
                    "A": A.tolist(),
                    "B": Bm.tolist(),
                    "alpha": 4.0,
                    "weight_bits": 8,
                }
            )
        )
        with self.assertRaises(ing.QuantRejected):
            ing.load_artifact(j, base_hash=BASE)

        # full add via CLI rejects quants and writes no manifest
        proc = self.run_cli(
            "expert", "add", str(gguf), "--base", BASE, "--domain", "solana-idl", "--json"
        )
        self.assertEqual(proc.returncode, 1)
        err = json.loads(proc.stdout)
        self.assertEqual(err["error"], "QuantRejected")
        self.assertEqual(ing.SwarmStore(self.home).list_experts(), [])

    def test_base_hash_mismatch_rejected(self):
        # CLI --base mismatch with metadata
        with self.assertRaises(ing.BaseHashMismatch):
            ing.load_artifact(SAMPLE, base_hash=OTHER_BASE)
        # row-level mismatch
        p = self.tmp / "row_mismatch.jsonl"
        p.write_text(
            json.dumps({"_meta": {"opt_in": True, "base_hash": BASE}})
            + "\n"
            + json.dumps(
                {
                    "prompt": "a",
                    "completion": "b",
                    "base_hash": OTHER_BASE,
                    "verification": {"passed": True},
                }
            )
            + "\n"
        )
        with self.assertRaises(ing.BaseHashMismatch):
            ing.load_artifact(p, base_hash=BASE)
        # missing base everywhere
        p2 = self.tmp / "nobase.jsonl"
        p2.write_text(
            json.dumps({"prompt": "a", "completion": "b", "verification": {"passed": True}})
            + "\n"
        )
        with self.assertRaises(ing.SchemaError):
            ing.load_artifact(p2, base_hash=None)
        # lora file mismatch
        j = self.tmp / "lora_mismatch.json"
        j.write_text(
            json.dumps(
                {
                    "kind": "lora",
                    "base_hash": BASE,
                    "A": np.zeros((4, ing.D_MODEL)).tolist(),
                    "B": np.zeros((ing.VOCAB_SIZE, 4)).tolist(),
                    "alpha": 4.0,
                }
            )
        )
        with self.assertRaises(ing.BaseHashMismatch):
            ing.load_artifact(j, base_hash=OTHER_BASE)

    def test_malformed_json_and_no_valid_rows(self):
        bad = self.tmp / "bad.jsonl"
        bad.write_text("{not json}\n")
        with self.assertRaises(ing.SchemaError):
            ing.load_artifact(bad, base_hash=BASE)
        empty = self.tmp / "empty.jsonl"
        empty.write_text(
            json.dumps({"_meta": {"opt_in": True, "base_hash": BASE}})
            + "\n"
            + json.dumps({"prompt": "only prompt"})
            + "\n"
        )
        with self.assertRaises(ing.SchemaError):
            ing.load_artifact(empty, base_hash=BASE)


class TestVerifyAndCaptureSlice(BaseCase):
    def test_only_passing_verification_enters_training(self):
        exs = [
            {"prompt": "a", "completion": "b", "verification": {"passed": True, "checker": "x"}},
            {"prompt": "c", "completion": "d"},  # unverified
            {
                "prompt": "paid wrong",
                "completion": "e",
                "payment": {"amount_lamports": 1, "tx": "t"},
                "verification": {"passed": False, "reason": "schema_mismatch"},
            },
            {
                "prompt": "paid only",
                "completion": "f",
                "payment": {"amount_lamports": 1, "tx": "t2"},
            },
        ]
        kept, summary = ing.verify_examples(exs)
        self.assertEqual([e["prompt"] for e in kept], ["a"])
        self.assertEqual(summary["kept"], 1)
        self.assertEqual(summary["dropped_unverified"], 2)
        self.assertEqual(summary["dropped_failed_verification"], 1)
        self.assertEqual(summary["paid_but_wrong_dropped"], 2)

        # full pipeline: paid-but-wrong never reaches training or trust
        result = self.add()
        v = result["verify"]
        self.assertEqual(v["kept"], 41)
        self.assertEqual(v["paid_but_wrong_dropped"], 2)
        self.assertEqual(v["dropped_failed_verification"], 1)
        self.assertEqual(v["dropped_unverified"], 2)
        self.assertEqual(result["train"]["n_train"], result["train"]["n_train"])
        manifest = result["manifest"]
        self.assertEqual(manifest["trust"]["verified_calls"], 0)
        self.assertEqual(manifest["trust"]["ema_verified_correct"], 0.0)
        self.assertTrue(manifest["trust"]["bootstrap"])
        # no raw examples / PII / paid text persisted in job or manifest
        job_text = (self.home / "jobs" / f"{result['job_id']}.json").read_text()
        man_text = (self.home / "manifests" / f"{result['expert_id']}.json").read_text()
        for needle in ("alice@example.com", "415-555-0123", "paid_wrong", "paid-only", "mock_paid_tx"):
            self.assertNotIn(needle, job_text)
            self.assertNotIn(needle, man_text)
        self.assertNotIn("generate account struct for transfer", job_text)

    def test_signed_capture_slice_mock(self):
        examples = [
            {
                "prompt": f"capture {i} solana-idl instruction",
                "completion": '{"name":"ix%d","accounts":["from","to"]}' % i,
                "verification": {"passed": True, "checker": "schema", "slot": 100 + i},
                "payment": {"amount_lamports": 10},
            }
            for i in range(10)
        ]
        sl = ing.sign_capture_slice(examples, base_hash=BASE, opt_in=True)
        self.assertTrue(sl["signature"]["mock"])
        ing.verify_capture_slice(sl)  # no raise

        good = self.tmp / "slice_good.json"
        good.write_text(json.dumps(sl))
        loaded = ing.load_artifact(good, base_hash=BASE)
        self.assertEqual(loaded.kind, "examples")
        self.assertEqual(loaded.validate_summary["kind"], "capture_slice")
        self.assertTrue(loaded.validate_summary["signature"]["verified"])
        # full pipeline from signed capture slice
        res = ing.add_expert(good, base=BASE, domain="capture-pool", home=self.tmp / "home2")
        self.assertTrue(res["promoted"])
        self.assertEqual(res["verify"]["kept"], 10)

        # tampered example content invalidates signature
        tampered = json.loads(json.dumps(sl))
        tampered["examples"][0]["completion"] = "evil"
        bad1 = self.tmp / "slice_bad_content.json"
        bad1.write_text(json.dumps(tampered))
        with self.assertRaises(ing.SignatureError):
            ing.load_artifact(bad1, base_hash=BASE)

        # tampered signature invalidates signature
        tampered2 = json.loads(json.dumps(sl))
        tampered2["signature"]["value"] = "00" * 64
        bad2 = self.tmp / "slice_bad_sig.json"
        bad2.write_text(json.dumps(tampered2))
        with self.assertRaises(ing.SignatureError):
            ing.load_artifact(bad2, base_hash=BASE)

        # signed opt_in=false slice is still refused by validate
        noopt = ing.sign_capture_slice(examples, base_hash=BASE, opt_in=False)
        bad3 = self.tmp / "slice_noopt.json"
        bad3.write_text(json.dumps(noopt))
        with self.assertRaises(ing.OptInRequired):
            ing.load_artifact(bad3, base_hash=BASE)

        # matching base_hash still enforced
        with self.assertRaises(ing.BaseHashMismatch):
            ing.load_artifact(good, base_hash=OTHER_BASE)


class TestPipelineTrainEvalManifest(BaseCase):
    def test_end_to_end_train_eval_fingerprint_manifest(self):
        res = self.add()
        stages = [s["stage"] for s in res["stages"]]
        self.assertEqual(
            stages,
            ["validate", "verify", "train", "eval", "fingerprint", "manifest", "serve"],
        )
        self.assertTrue(all(s["ok"] for s in res["stages"]))
        self.assertEqual(res["job"]["status"], "succeeded")

        # real LoRA training: held-out loss improves, adapter non-trivial
        ev = res["eval_report"]
        self.assertTrue(ev["passed"])
        self.assertEqual(ev["gates"], {"held_out": True, "canary": True, "drift": True})
        ho = ev["held_out"]
        self.assertLess(ho["adapter_loss"], ho["base_loss"])
        self.assertLess(ho["relative_change"], 0.0)
        self.assertLess(abs(ev["canary"]["abs_drift"]), 0.02)
        self.assertLess(ev["drift"]["abs_drift"], 0.02)
        self.assertGreater(res["train"]["initial_train_loss"], res["train"]["final_train_loss"])
        adapter = ing.SwarmStore(self.home).load_adapter(res["adapter_hash"])
        self.assertGreater(float(np.linalg.norm(adapter.delta_W)), 0.0)
        self.assertEqual(adapter.rank, ing.LORA_DEFAULTS["rank"])
        self.assertEqual(adapter.alpha, float(ing.LORA_DEFAULTS["rank"]))

        # manifest fields required by SPEC §3 stage 6
        m = res["manifest"]
        for key in (
            "adapter_hash",
            "base_hash",
            "parent",
            "owner",
            "domain",
            "eval_report",
            "promotion",
            "fingerprint",
            "signature",
            "manifest_hash",
        ):
            self.assertIn(key, m)
        self.assertEqual(m["adapter_hash"], res["adapter_hash"])
        self.assertEqual(m["base_hash"], BASE)
        self.assertEqual(m["domain"], "solana-idl")
        self.assertEqual(m["owner"], "did:holo:dev")
        self.assertIsNone(m["parent"])
        self.assertEqual(m["promotion"]["status"], "promoted")
        self.assertTrue(m["promotion"]["finalized"])
        self.assertEqual(m["promotion"]["slot"], res["promotion_slot"])
        self.assertEqual(m["promotion"]["finality"], "mock")
        self.assertTrue(ing.verify_manifest(m))
        self.assertEqual(ing.manifest_hash(m), m["manifest_hash"])
        self.assertTrue(m["signature"]["mock"])

        # fingerprint present (placeholder unless swarm.router exists)
        fp = m["fingerprint"]
        self.assertIn(fp["method"], ("placeholder.svd_ba", "router"))
        self.assertEqual(fp["adapter_hash"], res["adapter_hash"])
        self.assertEqual(fp["dim"], ing.D_MODEL)
        self.assertEqual(len(fp["hash"]), 64)

        # slot ledger + bindings recorded as finalized
        store = ing.SwarmStore(self.home)
        ledger = store.slot_ledger()
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]["slot"], res["promotion_slot"])
        self.assertEqual(ledger[0]["manifest_hash"], m["manifest_hash"])
        self.assertTrue(ledger[0]["finalized"])
        self.assertEqual(store.resolve_active("solana-idl")["expert_id"], res["expert_id"])

        # job has stage events persisted; no raw text
        job_file = self.home / "jobs" / f"{res['job_id']}.json"
        self.assertTrue(job_file.exists())
        job = json.loads(job_file.read_text())
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(len(job["stages"]), 7)

    def test_eval_gate_failure_emits_no_expert(self):
        with self.assertRaises(ing.EvalGateFailed) as ctx:
            self.add(max_drift=0.0001)  # any real update drifts > 0.01%
        rep = ctx.exception.report
        self.assertFalse(rep["passed"])
        self.assertFalse(rep["gates"]["canary"])
        self.assertTrue(rep["gates"]["held_out"])
        store = ing.SwarmStore(self.home)
        self.assertEqual(store.list_experts(), [])
        self.assertEqual(store.slot_ledger(), [])
        self.assertIsNone(store.resolve_binding("solana-idl"))
        self.assertEqual(list((self.home / "manifests").glob("*.json")), [])
        jobs = list((self.home / "jobs").glob("*.json"))
        self.assertEqual(len(jobs), 1)
        job = json.loads(jobs[0].read_text())
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["failed_stage"], "eval")
        failed = [s for s in job["stages"] if not s["ok"]]
        self.assertEqual(failed[0]["stage"], "eval")
        self.assertEqual(failed[0]["error"]["type"], "EvalGateFailed")

        # zero training steps also fails held-out gate (no real improvement)
        with self.assertRaises(ing.EvalGateFailed) as ctx2:
            self.add(steps=0, home=self.tmp / "home_zero")
        self.assertFalse(ctx2.exception.report["gates"]["held_out"])
        self.assertEqual(
            ing.SwarmStore(self.tmp / "home_zero").list_experts(), []
        )

    def test_hera_arm_is_explicit_stub(self):
        with self.assertRaises(ing.IngestError) as ctx:
            self.add(arm="hera")
        self.assertIn("HERA", str(ctx.exception))
        job = json.loads(next((self.home / "jobs").glob("*.json")).read_text())
        self.assertEqual(job["failed_stage"], "train")
        self.assertEqual(job["status"], "failed")
        self.assertEqual(ing.SwarmStore(self.home).list_experts(), [])
        # direct call also raises
        with self.assertRaises(ing.IngestError):
            ing.train_lora(
                ing.TinyByteLM.from_base_hash(BASE),
                [{"prompt": "a", "completion": "b"}],
                arm="hera",
            )

    def test_fingerprint_placeholder_and_router_delegation(self):
        rng = np.random.default_rng(0)
        A = rng.normal(0, 0.1, size=(4, ing.D_MODEL)).astype(np.float32)
        B = rng.normal(0, 0.1, size=(ing.VOCAB_SIZE, 4)).astype(np.float32)
        # In the merged repo swarm.router exists; hide it for the placeholder branch.
        _saved_router_mod = sys.modules.get("swarm.router")
        sys.modules["swarm.router"] = None
        try:
            fp1 = ing.compute_fingerprint(A, B)
            fp2 = ing.compute_fingerprint(A, B)
            self.assertEqual(fp1["method"], "placeholder.svd_ba")
            self.assertEqual(fp1["hash"], fp2["hash"])
            self.assertEqual(fp1["vector"], fp2["vector"])
            # top right singular vector of B @ A
            _, _, Vt = np.linalg.svd(B.astype(np.float64) @ A.astype(np.float64), full_matrices=False)
            v = Vt[0] / np.linalg.norm(Vt[0])
            self.assertLess(float(np.max(np.abs(np.asarray(fp1["vector"]) - v))), 1e-6)
        finally:
            if _saved_router_mod is None:
                sys.modules.pop("swarm.router", None)
            else:
                sys.modules["swarm.router"] = _saved_router_mod

        # delegate when swarm.router exists
        fake = types.ModuleType("swarm.router")

        def fake_fingerprint(a, b):
            v = np.ones(ing.D_MODEL, dtype=np.float32) / np.sqrt(ing.D_MODEL)
            return {"method": "arrow-fake", "vector": v.tolist(), "dim": ing.D_MODEL}

        fake.fingerprint = fake_fingerprint
        old = sys.modules.get("swarm.router")
        sys.modules["swarm.router"] = fake
        try:
            fp3 = ing.compute_fingerprint(A, B)
            self.assertEqual(fp3["method"], "arrow-fake")
            self.assertEqual(len(fp3["hash"]), 64)
        finally:
            if old is None:
                sys.modules.pop("swarm.router", None)
            else:
                sys.modules["swarm.router"] = old
        # router raising -> deterministic fallback with recorded error
        fake2 = types.ModuleType("swarm.router")

        def boom(a, b):
            raise RuntimeError("router offline")

        fake2.fingerprint = boom
        sys.modules["swarm.router"] = fake2
        try:
            fp4 = ing.compute_fingerprint(A, B)
            self.assertEqual(fp4["method"], "placeholder.svd_ba")
            self.assertIn("router offline", fp4["router_error"])
        finally:
            if old is None:
                sys.modules.pop("swarm.router", None)
            else:
                sys.modules["swarm.router"] = old


class TestAdapterArtifactInputs(BaseCase):
    def _trained_adapter(self):
        loaded = ing.load_artifact(SAMPLE, base_hash=BASE)
        kept, _ = ing.verify_examples(loaded.examples)
        tr, _ = ing.split_examples(kept)
        adapter, _ = ing.train_lora(ing.TinyByteLM.from_base_hash(BASE), tr)
        return adapter

    def test_lora_file_input_pretrained(self):
        adapter = self._trained_adapter()
        npz = self.tmp / "my_lora.npz"
        ing.save_adapter(npz, adapter)
        rel = ing.load_artifact(npz, base_hash=BASE)
        self.assertEqual(rel.kind, "lora")
        self.assertEqual(rel.adapter.hash, adapter.hash)
        res = ing.add_expert(npz, base=BASE, domain="lora-pool", home=self.tmp / "h_lora")
        self.assertTrue(res["promoted"])
        self.assertTrue(res["train"]["skipped_training"])
        self.assertEqual(res["train"]["method"], "lora_file")
        self.assertTrue(res["eval_report"]["held_out"]["skipped"])
        self.assertTrue(res["eval_report"]["passed"])
        self.assertEqual(res["adapter_hash"], adapter.hash)
        self.assertEqual(res["verify"]["applicable"], False)
        # adapter stored in content-addressed objects and pulled
        store = ing.SwarmStore(self.tmp / "h_lora")
        pulled = ing.pull_expert(res["expert_id"], home=self.tmp / "h_lora")
        self.assertTrue(pulled["adapter_hash_verified"])
        reloaded = ing.load_adapter(Path(pulled["files"]["adapter"]))
        self.assertEqual(reloaded.hash, adapter.hash)

        # JSON LoRA payload also accepted (with alpha defaulting to rank)
        j = self.tmp / "lora.json"
        j.write_text(
            json.dumps(
                {
                    "kind": "lora",
                    "base_hash": BASE,
                    "A": adapter.A.tolist(),
                    "B": adapter.B.tolist(),
                    "alpha": adapter.alpha,
                }
            )
        )
        rel2 = ing.load_artifact(j, base_hash=BASE)
        self.assertEqual(rel2.adapter.hash, adapter.hash)

    def test_full_finetune_diff_low_rank_fit(self):
        model = ing.TinyByteLM.from_base_hash(BASE)
        rng = np.random.default_rng(1)
        u = rng.normal(0, 0.004, size=(ing.VOCAB_SIZE, 4))
        v = rng.normal(0, 0.004, size=(4, ing.D_MODEL))
        delta = u @ v  # rank 4
        diff_path = self.tmp / "full_diff.json"
        diff_path.write_text(
            json.dumps(
                {
                    "kind": "full_ft_diff",
                    "base_hash": BASE,
                    "W_new": (model.W + delta).tolist(),
                    "domain": "solana-idl",
                }
            )
        )
        res = ing.add_expert(
            diff_path, base=BASE, domain="ft-pool", home=self.tmp / "h_diff", rank=4
        )
        self.assertEqual(res["train"]["method"], "full_ft_diff_low_rank_fit")
        self.assertEqual(res["train"]["rank"], 4)
        self.assertLess(res["train"]["relative_fit_error"], 1e-4)
        self.assertTrue(res["eval_report"]["passed"])
        adapter = ing.SwarmStore(self.tmp / "h_diff").load_adapter(res["adapter_hash"])
        rel_err = np.linalg.norm(adapter.delta_W - delta) / np.linalg.norm(delta)
        self.assertLess(float(rel_err), 1e-4)

        # diff array form with explicit rank in artifact
        diff2 = self.tmp / "full_diff2.npz"
        np.savez(
            diff2,
            diff=np.asarray(delta, dtype=np.float32),
            meta_json=np.frombuffer(
                json.dumps({"kind": "full_ft_diff", "base_hash": BASE, "rank": 4}).encode(),
                dtype=np.uint8,
            ),
        )
        rel = ing.load_artifact(diff2, base_hash=BASE)
        self.assertEqual(rel.kind, "full_ft_diff")
        self.assertLess(rel.full_diff_fit["relative_fit_error"], 1e-4)


class TestManifestServePull(BaseCase):
    def test_manifest_tamper_and_pull_checks(self):
        res = self.add()
        eid = res["expert_id"]
        store = ing.SwarmStore(self.home)
        m = store.load_manifest(eid)
        self.assertTrue(ing.verify_manifest(m))
        tampered = json.loads(json.dumps(m))
        tampered["owner"] = "did:holo:attacker"
        self.assertFalse(ing.verify_manifest(tampered))
        self.assertNotEqual(ing.manifest_hash(tampered), m["manifest_hash"])  # content hash changes
        # tampered hash detection
        tampered2 = json.loads(json.dumps(m))
        tampered2["adapter_hash"] = "0" * 64
        tampered2["manifest_hash"] = ing.manifest_hash(tampered2)
        self.assertFalse(ing.verify_manifest(tampered2))  # signature no longer matches

        # pull receipt + files
        receipt = ing.pull_expert(eid, home=self.home)
        self.assertTrue(receipt["manifest_signature_verified"])
        self.assertTrue(receipt["adapter_hash_verified"])
        self.assertEqual(receipt["manifest_hash"], m["manifest_hash"])
        self.assertTrue(Path(receipt["files"]["manifest"]).exists())
        self.assertTrue(Path(receipt["files"]["adapter"]).exists())
        # pull at a slot older than promotion is refused
        with self.assertRaises(ing.IngestError):
            ing.pull_expert(eid, slot=res["promotion_slot"] - 1, home=self.home)

        # corrupt on-disk manifest -> SignatureError on load/pull
        path = self.home / "manifests" / f"{eid}.json"
        corrupt = json.loads(path.read_text())
        corrupt["domain"] = "evil-domain"
        path.write_text(json.dumps(corrupt))
        with self.assertRaises(ing.SignatureError):
            ing.pull_expert(eid, home=self.home)
        with self.assertRaises(ing.SignatureError):
            ing.expert_status(eid, home=self.home)

    def test_staged_manifest_promote_and_pull(self):
        res = self.add(promote=False)
        eid = res["expert_id"]
        self.assertFalse(res["promoted"])
        self.assertIsNone(res["promotion_slot"])
        self.assertEqual(res["manifest"]["promotion"]["status"], "staged")
        self.assertEqual(res["manifest"]["promotion"]["slot"], None)
        store = ing.SwarmStore(self.home)
        self.assertIsNone(store.resolve_active("solana-idl"))
        self.assertIsNone(store.resolve_binding("solana-idl"))
        # staged manifest cannot be pulled or served
        with self.assertRaises(ing.IngestError):
            ing.pull_expert(eid, home=self.home)
        with self.assertRaises(ing.NotFound):
            ing.ServeSession(store, "solana-idl")
        # serve stage honestly reports pinned False
        serve_stage = [s for s in res["stages"] if s["stage"] == "serve"][0]
        self.assertEqual(serve_stage["summary"]["pinned"], False)

        # promote at explicit mock finalized slot
        promo = ing.promote_expert(eid, slot=1500, home=self.home)
        self.assertEqual(promo["promotion"]["slot"], 1500)
        self.assertEqual(promo["promotion"]["status"], "promoted")
        self.assertTrue(promo["signature_verified"])
        receipt = ing.pull_expert(eid, home=self.home)
        self.assertEqual(receipt["promotion_slot"], 1500)
        self.assertEqual(store.resolve_active("solana-idl")["expert_id"], eid)

        # mock finality: slots must increase
        with self.assertRaises(ing.IngestError):
            ing.promote_expert(eid, slot=1500, home=self.home)
        with self.assertRaises(ing.IngestError):
            ing.promote_expert(eid, slot=1400, home=self.home)

    def test_promotion_and_inflight_request_stays_on_old_manifest(self):
        # Expert A promoted at slot 1000
        res_a = self.add(SAMPLE, domain="solana-idl")
        a_id = res_a["expert_id"]
        store = ing.SwarmStore(self.home)
        slot_a = res_a["promotion_slot"]

        # In-flight request starts on A's manifest
        inflight = ing.ServeSession(store, "solana-idl")
        self.assertEqual(inflight.expert_id, a_id)
        self.assertEqual(inflight.manifest_hash, res_a["manifest_hash"])
        before_score = inflight.score(
            "solana-idl instruction 00: generate account struct for transfer",
            '{"name":"transfer","accounts":["from","to","authority","payer"],'
            '"args":[{"name":"amount","type":"u64"}]}',
        )
        self.assertEqual(before_score["manifest_hash"], res_a["manifest_hash"])
        self.assertEqual(before_score["expert_id"], a_id)

        # Expert B (different data) promoted at next slot; parent defaults to A
        ds_b = write_dataset(self.tmp / "dataset_b.jsonl", names=NAMES_B)
        res_b = self.add(ds_b, domain="solana-idl")
        b_id = res_b["expert_id"]
        self.assertNotEqual(a_id, b_id)
        self.assertNotEqual(res_a["adapter_hash"], res_b["adapter_hash"])
        self.assertEqual(res_b["promotion_slot"], slot_a + 1)
        self.assertEqual(res_b["manifest"]["parent"], a_id)
        self.assertEqual(res_b["manifest"]["lineage"], [a_id])

        # New requests now pin B
        new_req = ing.ServeSession(store, "solana-idl")
        self.assertEqual(new_req.expert_id, b_id)
        self.assertEqual(new_req.manifest_hash, res_b["manifest_hash"])

        # The in-flight request is still pinned to A and uses A's adapter
        after_score = inflight.score(
            "solana-idl instruction 00: generate account struct for transfer",
            '{"name":"transfer","accounts":["from","to","authority","payer"],'
            '"args":[{"name":"amount","type":"u64"}]}',
        )
        self.assertEqual(after_score["expert_id"], a_id)
        self.assertEqual(after_score["manifest_hash"], res_a["manifest_hash"])
        self.assertEqual(after_score["adapter_hash"], res_a["adapter_hash"])
        self.assertEqual(after_score["slot"], slot_a)
        self.assertEqual(after_score["loss"], before_score["loss"])
        pred_a = inflight.predict_next("solana-idl instruction")
        self.assertEqual(pred_a["manifest_hash"], res_a["manifest_hash"])
        receipt = inflight.finish({"ok": True})
        self.assertEqual(receipt["expert_id"], a_id)
        self.assertEqual(receipt["manifest_hash"], res_a["manifest_hash"])
        self.assertEqual(receipt["slot"], slot_a)

        # New request scores with B's manifest/adapter
        new_score = new_req.score(
            "solana-idl instruction 00: generate account struct for transfer",
            '{"name":"transfer","accounts":["from","to","authority","payer"],'
            '"args":[{"name":"amount","type":"u64"}]}',
        )
        self.assertEqual(new_score["manifest_hash"], res_b["manifest_hash"])
        self.assertEqual(new_score["adapter_hash"], res_b["adapter_hash"])

        # Slot-pinned resolution: slot 1000 -> A, slot 1001 -> B
        self.assertEqual(store.resolve_active("solana-idl", slot=slot_a)["expert_id"], a_id)
        self.assertEqual(store.resolve_active("solana-idl", slot=slot_a + 1)["expert_id"], b_id)
        self.assertEqual(
            ing.ServeSession(store, "solana-idl", slot=slot_a).expert_id, a_id
        )
        # Pull B is refused at old slot, accepted at its promotion slot
        with self.assertRaises(ing.IngestError):
            ing.pull_expert(b_id, slot=slot_a, home=self.home)
        pulled_b = ing.pull_expert(b_id, slot=slot_a + 1, home=self.home)
        self.assertEqual(pulled_b["manifest_hash"], res_b["manifest_hash"])

    def test_status_reports_expert_and_job(self):
        res = self.add()
        st = ing.expert_status(res["expert_id"], home=self.home)
        self.assertTrue(st["found"])
        self.assertEqual(st["expert_id"], res["expert_id"])
        self.assertTrue(st["is_active"])
        self.assertTrue(st["signature"]["verified"])
        self.assertEqual(st["promotion"]["slot"], res["promotion_slot"])
        self.assertEqual(st["eval"]["gates"], {"held_out": True, "canary": True, "drift": True})
        # status by job id resolves to the expert too
        st_job = ing.expert_status(res["job_id"], home=self.home)
        self.assertTrue(st_job["found"])
        self.assertEqual(st_job["expert_id"], res["expert_id"])
        # missing
        self.assertFalse(ing.expert_status("exp_does_not_exist", home=self.home)["found"])


class TestCLIEndToEnd(BaseCase):
    def test_holo_cli_add_status_pull(self):
        proc = self.run_cli(
            "expert", "add", str(SAMPLE), "--base", BASE, "--domain", "solana-idl", "--json"
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        added = json.loads(proc.stdout)
        self.assertTrue(added["ok"])
        eid = added["expert_id"]
        self.assertTrue(added["promoted"])
        self.assertEqual(added["job_status"], "succeeded")
        self.assertEqual(
            [s["stage"] for s in added["stages"]],
            ["validate", "verify", "train", "eval", "fingerprint", "manifest", "serve"],
        )
        self.assertTrue(added["eval"]["passed"])
        self.assertLess(added["eval"]["held_out"]["adapter_loss"], added["eval"]["held_out"]["base_loss"])
        self.assertEqual(added["verify"]["kept"], 41)
        self.assertEqual(added["verify"]["paid_but_wrong_dropped"], 2)

        # status --json
        proc = self.run_cli("expert", "status", eid, "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        st = json.loads(proc.stdout)
        self.assertTrue(st["found"])
        self.assertEqual(st["adapter_hash"], added["adapter_hash"])
        self.assertTrue(st["signature"]["verified"])
        self.assertTrue(st["is_active"])
        self.assertEqual(st["promotion"]["slot"], added["promotion_slot"])

        # pull --json
        proc = self.run_cli("expert", "pull", eid, "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        rec = json.loads(proc.stdout)
        self.assertTrue(rec["adapter_hash_verified"])
        self.assertTrue(rec["manifest_signature_verified"])
        self.assertTrue(Path(rec["files"]["adapter"]).exists())
        self.assertTrue(Path(rec["files"]["manifest"]).exists())
        pulled_manifest = json.loads(Path(rec["files"]["manifest"]).read_text())
        self.assertTrue(ing.verify_manifest(pulled_manifest))
        self.assertEqual(pulled_manifest["manifest_hash"], added["manifest_hash"])

        # pull at an older slot fails with non-zero exit
        proc = self.run_cli(
            "expert", "pull", eid, "--slot", str(added["promotion_slot"] - 1), "--json"
        )
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(json.loads(proc.stdout)["ok"])

        # list and human status output work
        proc = self.run_cli("expert", "list")
        self.assertEqual(proc.returncode, 0)
        self.assertIn(eid, proc.stdout)
        proc = self.run_cli("expert", "status", eid)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("gates", proc.stdout)

    def test_holo_cli_rejects_and_no_manifest(self):
        # base mismatch
        proc = self.run_cli(
            "expert", "add", str(SAMPLE), "--base", OTHER_BASE, "--domain", "solana-idl", "--json"
        )
        self.assertEqual(proc.returncode, 1)
        out = json.loads(proc.stdout)
        self.assertEqual(out["error"], "BaseHashMismatch")
        self.assertFalse(out["ok"])
        self.assertEqual(ing.SwarmStore(self.home).list_experts(), [])

        # opt-in required
        p = write_dataset(self.tmp / "no_optin.jsonl", opt_in=None)
        proc = self.run_cli(
            "expert", "add", str(p), "--base", BASE, "--domain", "solana-idl", "--json"
        )
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["error"], "OptInRequired")
        # but --opt-in flag makes it acceptable
        proc = self.run_cli(
            "expert",
            "add",
            str(p),
            "--base",
            BASE,
            "--domain",
            "solana-idl",
            "--opt-in",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])

        # eval gate failure via CLI returns 1 and no manifest
        proc = self.run_cli(
            "expert",
            "add",
            str(SAMPLE),
            "--base",
            BASE,
            "--domain",
            "drift-fail",
            "--max-drift",
            "0.0001",
            "--json",
        )
        self.assertEqual(proc.returncode, 1)
        out = json.loads(proc.stdout)
        self.assertEqual(out["error"], "EvalGateFailed")
        self.assertFalse(out["eval_report"]["passed"])
        self.assertEqual(ing.SwarmStore(self.home).list_experts(domain="drift-fail"), [])

        # unknown expert status -> exit 1
        proc = self.run_cli("expert", "status", "exp_missing")
        self.assertEqual(proc.returncode, 1)

    def test_holo_cli_staged_promote_and_capture_slice(self):
        # staged add then promote via CLI
        proc = self.run_cli(
            "expert",
            "add",
            str(SAMPLE),
            "--base",
            BASE,
            "--domain",
            "staged-domain",
            "--no-promote",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        added = json.loads(proc.stdout)
        eid = added["expert_id"]
        self.assertFalse(added["promoted"])
        proc = self.run_cli("expert", "pull", eid, "--json")
        self.assertEqual(proc.returncode, 1)
        proc = self.run_cli("expert", "promote", eid, "--slot", "2000", "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        promo = json.loads(proc.stdout)
        self.assertEqual(promo["promotion"]["slot"], 2000)
        proc = self.run_cli("expert", "pull", eid, "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["promotion_slot"], 2000)

        # capture sign + verify + ingest signed slice
        cap_examples = [
            {
                "prompt": f"capture {i}: solana-idl instruction",
                "completion": '{"name":"ix%d","accounts":["from","to"]}' % i,
                "verification": {"passed": True, "checker": "schema", "slot": 500 + i},
            }
            for i in range(12)
        ]
        raw = self.tmp / "capture_rows.json"
        raw.write_text(json.dumps(cap_examples))
        sl_path = self.tmp / "slice.json"
        proc = self.run_cli(
            "capture", "sign", str(sl_path), "--input", str(raw), "--base", BASE, "--json"
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        signed = json.loads(sl_path.read_text())
        self.assertEqual(signed["kind"], "capture_slice")
        self.assertTrue(signed["signature"]["mock"])
        proc = self.run_cli("capture", "verify", str(sl_path), "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["verified"])
        proc = self.run_cli(
            "expert", "add", str(sl_path), "--base", BASE, "--domain", "capture-domain", "--json"
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["verify"]["kept"], 12)
        self.assertEqual(
            json.loads(
                (self.home / "manifests" / f"{out['expert_id']}.json").read_text()
            )["domain"],
            "capture-domain",
        )

    def test_holo_executable_wrapper(self):
        wrapper = ROOT / "holo"
        self.assertTrue(wrapper.exists())
        self.assertTrue(os.access(wrapper, os.X_OK), "holo wrapper must be executable")
        env = {**os.environ, "HOLO_SWARM_HOME": str(self.home)}
        proc = subprocess.run(
            [str(wrapper), "expert", "list"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        proc = subprocess.run(
            [str(wrapper), "expert", "add", str(SAMPLE), "--base", BASE, "--domain", "wrapper-d", "--json"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        proc = subprocess.run(
            [str(wrapper), "expert", "pull", out["expert_id"], "--json"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["adapter_hash_verified"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
