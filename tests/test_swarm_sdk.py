"""Tests for the HoloIO Swarm Python SDK (worker w12_sdk_py).

Run with:  $PY -m unittest tests.test_swarm_sdk -v
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

import swarm.sdk as sdk
from swarm.sdk import (
    DRIFT_TOLERANCE,
    MANIFEST_FIELDS,
    STAGES,
    ArtifactRejected,
    BaseHashMismatch,
    HoloClient,
    ManifestVerificationError,
    MissingVerification,
    NoManifestAvailable,
    QuantizedArtifactRejected,
    SchemaRejected,
    UnknownExpert,
    UnknownJob,
    UnknownRequest,
    canonical_json,
    example_id,
    file_sha256,
    h256_obj,
    owner_public_key,
    verify_manifest,
)

BASE = "sha256:" + "1a" * 32
BASE_B = "sha256:" + "2b" * 32
DOMAIN = "solana-idl"


def verified(prompt, completion, *, verifier="verifier-node-1", method="schema_checker",
             base_hash=BASE, **extra):
    rec = {
        "prompt": prompt,
        "completion": completion,
        "base_hash": base_hash,
        "opt_in": True,
        "verification": {
            "passed": True,
            "method": method,
            "verifier": verifier,
            "replay_log": "sha256:" + "e" * 64,
        },
    }
    rec.update(extra)
    return rec


def wrong_paid(prompt="PAID WRONG prompt", completion="wrong paid completion",
               amount=25, **extra):
    rec = {
        "prompt": prompt,
        "completion": completion,
        "base_hash": BASE,
        "opt_in": True,
        "paid": {
            "amount_usdc": amount,
            "receipt": "x402:receipt-0001",
            "payer": "buyer-wallet",
            "rail": "PayAI",
        },
        # payment happened, verification FAILED: must never train
        "verification": {
            "passed": False,
            "method": "schema_checker",
            "verifier": "verifier-node-2",
            "reason": "schema_mismatch",
        },
    }
    rec.update(extra)
    return rec


class SdkTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="holoio_sdk_test_")
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "backend"
        self.client = HoloClient(self.root, owner="alice")

    def tearDown(self):
        self._tmp.cleanup()

    def write_jsonl(self, records, name="data.jsonl"):
        path = self.tmp / name
        path.write_text(
            "\n".join(json.dumps(r, sort_keys=True) for r in records) + "\n",
            encoding="utf-8",
        )
        return path

    def three_verified(self):
        return [
            verified("sum two u64 amounts", "return a.checked_add(b)"),
            verified("derive PDA for user vault", "find_program_address(seeds, program_id)"),
            verified("decode anchor IDL account", "borsh::from_slice(&data)"),
        ]


class TestAddStatusPull(SdkTestBase):
    def test_add_happy_path_stages_hashes_signed_manifest(self):
        records = self.three_verified()
        path = self.write_jsonl(records)
        job = self.client.add(path, BASE, DOMAIN)

        self.assertIsInstance(job, sdk.JobHandle)
        self.assertEqual(job.status, "completed")
        self.assertTrue(job.completed)
        self.assertFalse(job.rejected)
        # ordered stage events validate->verify->train->eval->fingerprint->manifest->serve
        self.assertEqual(job.stages, list(STAGES))
        events = job.events
        self.assertEqual([e["stage"] for e in events], list(STAGES))
        self.assertTrue(all(e["status"] == "ok" for e in events))
        self.assertEqual([e["seq"] for e in events], list(range(1, 8)))
        # handle is iterable over stage events
        self.assertEqual([e["stage"] for e in job], list(STAGES))
        self.assertEqual(job.stage_statuses["verify"], "ok")

        # artifact hashed, bytes on disk match adapter_hash
        artifact_hash = job.artifact_hash
        self.assertTrue(artifact_hash.startswith("sha256:"))
        hexhash = artifact_hash.split(":", 1)[1]
        artifact_path = self.root / "artifacts" / f"{hexhash}.json"
        self.assertTrue(artifact_path.exists())
        self.assertEqual(file_sha256(artifact_path), artifact_hash)
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        expected_ids = sorted(example_id(r["prompt"], r["completion"]) for r in records)
        self.assertEqual(artifact["example_ids"], expected_ids)
        self.assertEqual(job.training_example_ids, expected_ids)
        self.assertEqual(job.event("train")["detail"]["adapter_hash"], artifact_hash)

        # signed manifest shape + signature
        manifest = job.manifest
        for field in MANIFEST_FIELDS:
            self.assertIn(field, manifest)
        self.assertEqual(
            set(MANIFEST_FIELDS),
            {"adapter_hash", "base_hash", "parent", "owner", "domain", "eval_report", "slot"},
        )
        self.assertEqual(manifest["adapter_hash"], artifact_hash)
        self.assertEqual(manifest["base_hash"], BASE)
        self.assertIsNone(manifest["parent"])
        self.assertEqual(manifest["owner"], "alice")
        self.assertEqual(manifest["domain"], DOMAIN)
        self.assertEqual(manifest["slot"], 1001)
        self.assertEqual(manifest["manifest_hash"], job.manifest_hash)
        self.assertEqual(manifest["manifest_hash"], h256_obj(sdk.manifest_body(manifest)))
        self.assertEqual(manifest["signer"], owner_public_key("alice"))
        self.assertTrue(verify_manifest(manifest))

        # eval report: real held-out loss improvement + canaries + drift < 2%
        report = manifest["eval_report"]
        self.assertEqual(report, job.eval_report)
        self.assertTrue(report["eval_set_hash"].startswith("sha256:"))
        self.assertTrue(report["canary_passed"])
        self.assertTrue(report["passed"])
        self.assertEqual(report["gates"], {"held_out": True, "canary": True, "drift": True, "pool_drift": True})
        self.assertLess(report["held_out"]["adapter_loss"], report["held_out"]["base_loss"])
        self.assertIsNotNone(report["held_out_accuracy"])
        self.assertLess(report["drift_vs_existing"], DRIFT_TOLERANCE)
        self.assertEqual(report["drift_vs_existing"], 0.0)
        self.assertIsNone(report["baseline"])

        # fingerprint stage output (real SVD of trained delta_W)
        fp = job.fingerprint
        self.assertEqual(fp["method"], sdk.FINGERPRINT_METHOD)
        self.assertEqual(len(fp["prototype"]), sdk.D_MODEL)
        self.assertEqual(fp["prototype_hash"], h256_obj(fp["prototype"]))
        self.assertEqual(fp["adapter_hash"], h256_obj(artifact))
        self.assertGreater(fp["update_frobenius"], 0.0)
        self.assertEqual(artifact["format"], sdk.ARTIFACT_FORMAT)
        self.assertGreater(artifact["train_steps"], 0)

        # status from a fresh client (state persisted as JSON)
        state_path = self.root / "state.json"
        self.assertTrue(state_path.exists())
        persisted = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["schema"], sdk.STATE_SCHEMA)
        self.assertIn(job.job_id, persisted["jobs"])
        self.assertIn(job.expert_id, persisted["experts"])

        client2 = HoloClient(self.root, owner="alice")
        status = client2.status(job.job_id)
        self.assertEqual(status.job_id, job.job_id)
        self.assertEqual(status.stages, list(STAGES))
        self.assertEqual(status.manifest, manifest)
        self.assertEqual(status.manifest_hash, job.manifest_hash)
        self.assertEqual(status.expert_id, job.expert_id)
        # CLI verb aliases
        self.assertEqual(client2.expert_status(job.job_id).status, "completed")

        # pull: signed manifest + artifact, bytes hash matches
        dest = self.tmp / "pulled.json"
        pulled = client2.pull(job.expert_id, dest=dest)
        self.assertEqual(pulled["manifest"], manifest)
        self.assertEqual(pulled["manifest_hash"], job.manifest_hash)
        self.assertEqual(pulled["adapter_hash"], artifact_hash)
        self.assertEqual(pulled["artifact_hash"], artifact_hash)
        self.assertEqual(pulled["base_hash"], BASE)
        self.assertEqual(pulled["domain"], DOMAIN)
        self.assertEqual(pulled["slot"], 1001)
        self.assertTrue(pulled["slot_finalized"])
        self.assertTrue(pulled["signature_verified"])
        self.assertEqual(pulled["eval_report"], report)
        self.assertEqual(pulled["fingerprint"], fp)
        self.assertEqual(dest.read_bytes(), artifact_path.read_bytes())
        self.assertEqual(file_sha256(dest), artifact_hash)
        self.assertEqual(client2.expert_pull(job.expert_id)["manifest_hash"], job.manifest_hash)

        # unknown ids raise
        with self.assertRaises(UnknownJob):
            client2.status("job_9999")
        with self.assertRaises(UnknownExpert):
            client2.pull("exp_missing")

    def test_pipeline_is_deterministic_across_fresh_backends(self):
        records = self.three_verified()
        path = self.write_jsonl(records)
        client_b = HoloClient(self.tmp / "backend_b", owner="alice")
        job_a = self.client.add(path, BASE, DOMAIN)
        job_b = client_b.add(path, BASE, DOMAIN)

        self.assertEqual(job_a.events, job_b.events)
        self.assertEqual(job_a.artifact_hash, job_b.artifact_hash)
        self.assertEqual(job_a.manifest, job_b.manifest)
        self.assertEqual(job_a.fingerprint, job_b.fingerprint)
        self.assertEqual(job_a.eval_report, job_b.eval_report)
        self.assertEqual(job_a.expert_id, job_b.expert_id)
        self.assertEqual(
            (self.root / "artifacts").joinpath(
                job_a.artifact_hash.split(":", 1)[1] + ".json"
            ).read_bytes(),
            (client_b.root / "artifacts").joinpath(
                job_b.artifact_hash.split(":", 1)[1] + ".json"
            ).read_bytes(),
        )

    def test_list_experts_manifests_and_idempotent_readd(self):
        path = self.write_jsonl(self.three_verified())
        j1 = self.client.add(path, BASE, DOMAIN)
        experts = self.client.list_experts()
        self.assertEqual(len(experts), 1)
        self.assertEqual(experts[0]["expert_id"], j1.expert_id)
        self.assertEqual(experts[0]["slot"], 1001)
        manifests = self.client.list_manifests()
        self.assertEqual(len(manifests), 1)
        self.assertEqual(manifests[0]["manifest_hash"], j1.manifest_hash)

        # same data again: idempotent, same expert/manifest/slot (no dup slot)
        j2 = self.client.add(path, BASE, DOMAIN)
        self.assertEqual(j2.expert_id, j1.expert_id)
        self.assertEqual(j2.manifest_hash, j1.manifest_hash)
        self.assertEqual(j2.manifest["slot"], 1001)
        self.assertTrue(j2.event("manifest")["detail"]["reused_existing"])
        self.assertEqual(len(self.client.list_experts()), 1)
        self.assertEqual(self.client.finalized_slot(), 1001)


class TestRejections(SdkTestBase):
    def test_reject_quant_record(self):
        rec = verified("quantized prompt", "quantized completion", quant="q4_k_m")
        with self.assertRaises(QuantizedArtifactRejected) as ctx:
            self.client.add([rec], BASE, DOMAIN)
        err = ctx.exception
        self.assertEqual(err.code, "quant")
        self.assertEqual(err.stage, "validate")
        job = self.client.status(err.job_id)
        self.assertTrue(job.rejected)
        self.assertEqual(job.stages, ["validate"])
        self.assertNotIn("train", job.stages)
        self.assertEqual(job.event("validate")["status"], "rejected")
        self.assertEqual(job.error["code"], "quant")
        self.assertIsNone(job.expert_id)
        self.assertEqual(self.client.list_experts(), [])
        self.assertEqual(self.client.list_manifests(), [])
        rej = self.client.list_rejections()
        self.assertEqual(rej[-1]["code"], "quant")
        self.assertEqual(rej[-1]["job_id"], err.job_id)

    def test_reject_quant_by_format_field_and_file_name(self):
        # format field says gguf/q4
        rec = verified("p", "c", format="gguf-q4_k_m")
        with self.assertRaises(QuantizedArtifactRejected):
            self.client.add([rec], BASE, DOMAIN)

        # quantized file name is rejected before parsing
        bad_path = self.tmp / "model.q4_k_m.gguf"
        bad_path.write_bytes(b"\x00not really a gguf")
        with self.assertRaises(QuantizedArtifactRejected) as ctx:
            self.client.add(bad_path, BASE, DOMAIN)
        self.assertEqual(self.client.status(ctx.exception.job_id).stages, ["validate"])

        # safetensors-style quant marker
        rec2 = verified("p", "c", dtype="int4")
        with self.assertRaises(QuantizedArtifactRejected):
            self.client.add([rec2], BASE, DOMAIN)
        self.assertEqual(self.client.list_experts(), [])

    def test_reject_base_hash_mismatch(self):
        recs = [
            verified("p1", "c1", base_hash=BASE),
            verified("p2", "c2", base_hash=BASE_B),  # mismatched pool
        ]
        with self.assertRaises(BaseHashMismatch) as ctx:
            self.client.add(recs, BASE, DOMAIN)
        err = ctx.exception
        self.assertEqual(err.code, "base_hash_mismatch")
        self.assertEqual(err.stage, "validate")
        self.assertEqual(err.detail["record_base_hash"], BASE_B)
        self.assertEqual(err.detail["expected_base_hash"], BASE)
        job = self.client.status(err.job_id)
        self.assertEqual(job.stages, ["validate"])
        self.assertEqual(job.event("validate")["status"], "rejected")
        self.assertEqual(self.client.list_experts(), [])
        self.assertEqual(self.client.list_manifests(), [])

    def test_reject_missing_verification_never_trains(self):
        recs = [
            {"prompt": "unverified prompt", "completion": "unverified completion",
             "base_hash": BASE, "opt_in": True},
            {"prompt": "failed prompt", "completion": "failed completion",
             "base_hash": BASE, "opt_in": True,
             "verification": {"passed": False, "method": "schema_checker",
                              "verifier": "verifier-node-2"}},
        ]
        with self.assertRaises(MissingVerification) as ctx:
            self.client.add(recs, BASE, DOMAIN)
        err = ctx.exception
        self.assertEqual(err.code, "missing_verification")
        self.assertEqual(err.stage, "verify")
        job = self.client.status(err.job_id)
        self.assertTrue(job.rejected)
        self.assertEqual(job.stages, ["validate", "verify"])
        self.assertNotIn("train", job.stages)
        self.assertEqual(job.training_example_ids, [])
        self.assertIsNone(job.artifact_hash)
        self.assertIsNone(job.manifest)
        self.assertIsNone(job.expert_id)
        self.assertEqual(job.event("verify")["status"], "rejected")
        dropped_ids = {d["example_id"]: d["reason"] for d in job.dropped}
        self.assertEqual(
            dropped_ids,
            {
                example_id("unverified prompt", "unverified completion"): "missing_verification",
                example_id("failed prompt", "failed completion"): "verification_failed",
            },
        )
        # nothing trained, nothing promoted, no artifact written
        snap = self.client.snapshot()
        self.assertEqual(snap["experts"], {})
        self.assertEqual(snap["manifests"], {})
        self.assertEqual(snap["artifacts"], {})
        self.assertEqual(list((self.root / "artifacts").iterdir()), [])
        self.assertEqual(self.client.list_rejections()[-1]["code"], "missing_verification")

    def test_paid_but_wrong_never_enters_training(self):
        good1 = verified("verified task A", "ok answer A")
        good2 = verified("verified task B", "ok answer B")
        wrong = wrong_paid()
        # legacy "verified": true flag with no verification field + payment
        legacy = {
            "prompt": "legacy paid claim", "completion": "legacy answer",
            "base_hash": BASE, "opt_in": True, "verified": True,
            "paid": {"amount_usdc": 3, "receipt": "x402:receipt-legacy"},
        }
        path = self.write_jsonl([good1, good2, wrong, legacy])
        job = self.client.add(path, BASE, DOMAIN)

        self.assertEqual(job.status, "completed")
        wrong_id = example_id(wrong["prompt"], wrong["completion"])
        legacy_id = example_id(legacy["prompt"], legacy["completion"])
        good_ids = sorted(
            [example_id(good1["prompt"], good1["completion"]),
             example_id(good2["prompt"], good2["completion"])]
        )
        self.assertEqual(job.stages, list(STAGES))
        self.assertEqual(job.training_example_ids, good_ids)
        self.assertNotIn(wrong_id, job.training_example_ids)
        self.assertNotIn(legacy_id, job.training_example_ids)

        verify_ev = job.event("verify")["detail"]
        self.assertEqual(verify_ev["verified"], 2)
        self.assertEqual(verify_ev["dropped_unverified"], 2)
        self.assertEqual(verify_ev["paid_but_unverified_dropped"], 2)
        self.assertEqual(verify_ev["verified_example_ids"], good_ids)

        dropped_by_id = {d["example_id"]: d for d in job.dropped}
        self.assertEqual(dropped_by_id[wrong_id]["reason"], "verification_failed")
        self.assertTrue(dropped_by_id[wrong_id]["paid"])
        self.assertEqual(dropped_by_id[legacy_id]["reason"], "missing_verification")
        self.assertTrue(dropped_by_id[legacy_id]["paid"])

        # adapter trained exactly on the two verified examples
        artifact_path = self.root / "artifacts" / (
            job.artifact_hash.split(":", 1)[1] + ".json"
        )
        artifact_text = artifact_path.read_text(encoding="utf-8")
        artifact = json.loads(artifact_text)
        self.assertEqual(artifact["example_ids"], good_ids)
        self.assertEqual(artifact["n_examples"], 2)
        self.assertNotIn(wrong_id, artifact_text)
        self.assertNotIn(legacy_id, artifact_text)
        self.assertNotIn("PAID WRONG prompt", artifact_text)
        # state.json never carries raw prompts / PII
        state_text = (self.root / "state.json").read_text(encoding="utf-8")
        self.assertNotIn("PAID WRONG prompt", state_text)
        self.assertNotIn(wrong_id, json.dumps(artifact["example_ids"]))

        # a clean backend trained on good1+good2 only yields the same artifact:
        # the paid-but-wrong receipt provably never touched training.
        clean = HoloClient(self.tmp / "clean_backend", owner="alice")
        clean_job = clean.add([good1, good2], BASE, DOMAIN)
        self.assertEqual(clean_job.artifact_hash, job.artifact_hash)
        self.assertEqual(clean_job.eval_report, job.eval_report)

        # reordered records on the same backend: identical expert, no double count
        job2 = self.client.add([wrong, good2, good1], BASE, DOMAIN)
        self.assertEqual(job2.expert_id, job.expert_id)
        self.assertEqual(job2.manifest_hash, job.manifest_hash)

        # paid-but-wrong alone is rejected outright (no train stage)
        with self.assertRaises(MissingVerification) as ctx:
            self.client.add([wrong], BASE, DOMAIN)
        rej_job = self.client.status(ctx.exception.job_id)
        self.assertEqual(rej_job.stages, ["validate", "verify"])
        self.assertNotIn("train", rej_job.stages)

    def test_self_verification_dropped(self):
        rec = verified("self verified", "answer", verifier="alice")  # owner == alice
        with self.assertRaises(MissingVerification) as ctx:
            self.client.add([rec], BASE, DOMAIN)
        job = self.client.status(ctx.exception.job_id)
        reasons = [d["reason"] for d in job.dropped]
        self.assertIn("self_verification", reasons)
        self.assertEqual(job.training_example_ids, [])

    def test_schema_rejections(self):
        # missing completion
        with self.assertRaises(SchemaRejected) as ctx:
            self.client.add([{"prompt": "only prompt", "base_hash": BASE}], BASE, DOMAIN)
        self.assertEqual(ctx.exception.code, "schema")
        self.assertEqual(self.client.status(ctx.exception.job_id).stages, ["validate"])

        # non-dict record
        with self.assertRaises(SchemaRejected):
            self.client.add(["not-an-object"], BASE, DOMAIN)

        # empty file
        empty = self.tmp / "empty.jsonl"
        empty.write_text("", encoding="utf-8")
        with self.assertRaises(SchemaRejected):
            self.client.add(empty, BASE, DOMAIN)

        # missing base arg
        with self.assertRaises(SchemaRejected):
            self.client.add([verified("p", "c")], "", DOMAIN)

        # unknown parent
        with self.assertRaises(SchemaRejected) as ctx:
            self.client.add([verified("p", "c")], BASE, DOMAIN, parent="exp_nope")
        self.assertIn("parent", str(ctx.exception))

        # invalid jsonl line
        bad = self.tmp / "bad.jsonl"
        bad.write_text('{"prompt": "p", "completion": "c"}\n{not json}\n', encoding="utf-8")
        with self.assertRaises(SchemaRejected):
            self.client.add(bad, BASE, DOMAIN)

        self.assertEqual(self.client.list_experts(), [])

    def test_all_opt_out_rejected_at_validate(self):
        recs = [verified("p1", "c1", opt_in=False), verified("p2", "c2", opt_in=False)]
        with self.assertRaises(SchemaRejected) as ctx:
            self.client.add(recs, BASE, DOMAIN)
        job = self.client.status(ctx.exception.job_id)
        self.assertEqual(job.stages, ["validate"])
        self.assertEqual(job.event("validate")["detail"]["dropped_not_opted_in"], 2)


class TestPrivacyDedupe(SdkTestBase):
    def test_pii_strip_opt_in_dedupe(self):
        rec1 = verified("email me at alice@example.com for the IDL", "call +1 555-123-4567 now")
        rec_dup = verified("email me at alice@example.com for the IDL", "call +1 555-123-4567 now")
        rec_opt_out = verified("private prompt", "private completion", opt_in=False)
        job = self.client.add([rec1, rec_dup, rec_opt_out], BASE, DOMAIN)

        val = job.event("validate")["detail"]
        self.assertEqual(val["n_records"], 3)
        self.assertEqual(val["accepted"], 1)
        self.assertEqual(val["dropped_duplicate"], 1)
        self.assertEqual(val["dropped_not_opted_in"], 1)
        self.assertGreaterEqual(val["pii_redactions"], 2)
        self.assertEqual(val["quant_check"], "pass")
        self.assertEqual(val["base_hash_check"], "pass")
        self.assertEqual(job.event("verify")["detail"]["verified"], 1)

        stripped_id = example_id("email me at alice@example.com for the IDL",
                                 "call +1 555-123-4567 now")
        self.assertEqual(job.training_example_ids, [stripped_id])

        # raw PII never persisted in backend state or artifact
        state_text = (self.root / "state.json").read_text(encoding="utf-8")
        artifact_text = (
            self.root / "artifacts" / (job.artifact_hash.split(":", 1)[1] + ".json")
        ).read_text(encoding="utf-8")
        for blob in (state_text, artifact_text):
            self.assertNotIn("alice@example.com", blob)
            self.assertNotIn("555-123-4567", blob)
            self.assertNotIn("private prompt", blob)

    def test_strip_pii_helper(self):
        clean, n = sdk.strip_pii("mail bob@example.org or +1 415-555-0199")
        self.assertEqual(n, 2)
        self.assertNotIn("bob@example.org", clean)
        self.assertNotIn("415-555-0199", clean)
        self.assertIn("[redacted-email]", clean)
        self.assertIn("[redacted-phone]", clean)


class TestManifestSigningAndLineage(SdkTestBase):
    def test_manifest_tamper_detection(self):
        job = self.client.add([verified("p", "c")], BASE, DOMAIN)
        manifest = job.manifest
        self.assertTrue(verify_manifest(manifest))

        tampered = copy.deepcopy(manifest)
        tampered["eval_report"]["canary"]["adapter_loss"] += 0.05
        self.assertFalse(verify_manifest(tampered))

        tampered2 = copy.deepcopy(manifest)
        tampered2["signature"] = "00" * 64
        self.assertFalse(verify_manifest(tampered2))

        tampered3 = copy.deepcopy(manifest)
        tampered3["slot"] = manifest["slot"] + 1
        self.assertFalse(verify_manifest(tampered3))

        tampered4 = copy.deepcopy(manifest)
        tampered4["owner"] = "mallory"
        self.assertFalse(verify_manifest(tampered4))

        tampered5 = copy.deepcopy(manifest)
        tampered5["adapter_hash"] = "sha256:" + "0" * 64
        self.assertFalse(verify_manifest(tampered5))

        # a tampered stored manifest is refused at pull / request time
        state = self.client.snapshot()
        mh = manifest["manifest_hash"]
        state["manifests"][mh]["eval_report"]["held_out_accuracy"] = 0.99
        state["experts"][job.expert_id]["manifest"]["eval_report"]["held_out_accuracy"] = 0.99
        state["experts"][job.expert_id]["manifest"]["signature"] = "00" * 64
        (self.root / "state.json").write_bytes(canonical_json(state))
        fresh = HoloClient(self.root, owner="alice")
        with self.assertRaises(ManifestVerificationError):
            fresh.pull(job.expert_id)
        with self.assertRaises(ManifestVerificationError):
            fresh.begin_request("hello", DOMAIN, BASE)

    def test_lineage_parent_and_slot_progression(self):
        j1 = self.client.add([verified("task one", "answer one")], BASE, DOMAIN)
        self.assertEqual(j1.manifest["slot"], 1001)
        self.assertIsNone(j1.manifest["parent"])

        j2 = self.client.add(
            [verified("task two", "answer two")], BASE, DOMAIN, parent=j1.expert_id
        )
        self.assertEqual(j2.manifest["slot"], 1002)
        self.assertEqual(j2.manifest["parent"], j1.manifest_hash)
        self.assertNotEqual(j2.manifest_hash, j1.manifest_hash)
        base_eval = j1.eval_report["held_out_accuracy"]
        self.assertIsNone(base_eval)
        self.assertEqual(
            j2.eval_report["baseline"]["parent_held_out_accuracy"], base_eval
        )
        self.assertIsNone(j2.eval_report["baseline"]["delta"])
        self.assertLess(j2.eval_report["drift_vs_existing"], DRIFT_TOLERANCE)
        checked_ids = [c["expert_id"] for c in j2.eval_report["drift_checked_experts"]]
        self.assertIn(j1.expert_id, checked_ids)
        pulled = self.client.pull(j2.expert_id)
        self.assertEqual(pulled["lineage"], [j1.manifest_hash])
        self.assertEqual(pulled["parent"], j1.manifest_hash)

        # parent may also be given as a manifest hash
        j3 = self.client.add(
            [verified("task three", "answer three")], BASE, DOMAIN, parent=j2.manifest_hash
        )
        self.assertEqual(j3.manifest["parent"], j2.manifest_hash)
        self.assertEqual(j3.manifest["slot"], 1003)
        self.assertEqual(self.client.pull(j3.expert_id)["lineage"],
                         [j1.manifest_hash, j2.manifest_hash])

    def test_advance_slot_makes_manifest_slot_finalized(self):
        start = self.client.finalized_slot()
        self.assertEqual(start, 1000)
        self.assertEqual(self.client.advance_slot(4), 1004)
        job = self.client.add([verified("p", "c")], BASE, DOMAIN)
        self.assertEqual(job.manifest["slot"], 1005)
        self.assertEqual(self.client.finalized_slot(), 1005)
        self.assertTrue(int(job.manifest["slot"]) <= self.client.finalized_slot())


class TestInFlightPinning(SdkTestBase):
    def test_in_flight_request_stays_on_manifest_it_started_on(self):
        j1 = self.client.add([verified("version one task", "v1 answer")], BASE, DOMAIN)
        m1 = j1.manifest
        self.assertEqual(m1["slot"], 1001)

        # request starts now -> pinned to m1
        req1 = self.client.begin_request("swap tokens via jupiter", DOMAIN, BASE)
        self.assertEqual(req1["status"], "in_flight")
        self.assertEqual(req1["manifest_hash"], m1["manifest_hash"])
        self.assertEqual(req1["slot"], 1001)
        self.assertEqual(req1["expert_id"], j1.expert_id)
        self.assertIsNone(req1["output_hash"])

        # raw prompt is not persisted, only its hash
        state_text = (self.root / "state.json").read_text(encoding="utf-8")
        self.assertNotIn("swap tokens via jupiter", state_text)

        # a newer manifest is promoted at a later finalized slot
        j2 = self.client.add(
            [verified("version two task", "v2 answer")], BASE, DOMAIN, parent=j1.expert_id
        )
        m2 = j2.manifest
        self.assertEqual(m2["slot"], 1002)
        self.assertGreater(m2["slot"], m1["slot"])
        self.assertNotEqual(m2["manifest_hash"], m1["manifest_hash"])

        # in-flight request finishes on m1, not on the newly promoted m2
        receipt = self.client.finish_request(req1["request_id"])
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["manifest_hash"], m1["manifest_hash"])
        self.assertEqual(receipt["served_manifest_hash"], m1["manifest_hash"])
        self.assertEqual(receipt["slot"], 1001)
        self.assertEqual(receipt["served_slot"], 1001)
        self.assertEqual(receipt["latest_pool_manifest_hash"], m2["manifest_hash"])
        self.assertEqual(receipt["latest_pool_slot"], 1002)
        self.assertTrue(receipt["pinned_to_older_manifest"])
        self.assertTrue(receipt["output_hash"].startswith("sha256:"))
        # output is real generated bytes from the pinned manifest's adapter
        self.assertIsInstance(receipt["output"], str)
        self.assertEqual(receipt["output_hash"], sdk.h256(receipt["output"]))
        self.assertEqual(receipt["output_hash"], receipt["output_hash"])

        # finish is idempotent on the already-completed receipt
        again = self.client.finish_request(req1["request_id"])
        self.assertEqual(again, receipt)

        # new requests resolve the newest promoted manifest (m2)
        req2 = self.client.begin_request("swap tokens via jupiter", DOMAIN, BASE)
        self.assertEqual(req2["manifest_hash"], m2["manifest_hash"])
        self.assertEqual(req2["slot"], 1002)
        receipt2 = self.client.finish_request(req2["request_id"])
        self.assertEqual(receipt2["manifest_hash"], m2["manifest_hash"])
        self.assertEqual(receipt2["slot"], 1002)
        self.assertFalse(receipt2["pinned_to_older_manifest"])
        self.assertNotEqual(receipt2["output_hash"], receipt["output_hash"])

        # a user can always pin an older slot explicitly
        req3 = self.client.begin_request("old slot request", DOMAIN, BASE, pin_slot=1001)
        self.assertEqual(req3["manifest_hash"], m1["manifest_hash"])
        self.assertEqual(req3["slot"], 1001)
        receipt3 = self.client.finish_request(req3["request_id"])
        self.assertEqual(receipt3["manifest_hash"], m1["manifest_hash"])

        # explicit expert_id pins that expert's manifest regardless of newer pool slot
        req4 = self.client.begin_request("expert one request", DOMAIN, BASE,
                                         expert_id=j1.expert_id)
        self.assertEqual(req4["manifest_hash"], m1["manifest_hash"])

        # requests persisted and visible to a fresh client
        fresh = HoloClient(self.root, owner="alice")
        self.assertEqual(fresh.get_request(req1["request_id"])["output_hash"],
                         receipt["output_hash"])
        self.assertEqual(fresh.get_request(req1["request_id"])["slot"], 1001)

        # error cases
        with self.assertRaises(NoManifestAvailable):
            self.client.begin_request("too early", DOMAIN, BASE, pin_slot=999)
        with self.assertRaises(NoManifestAvailable):
            self.client.begin_request("unknown domain", "unknown-domain", BASE)
        with self.assertRaises(UnknownRequest):
            self.client.finish_request("req_9999")
        with self.assertRaises(UnknownExpert):
            self.client.begin_request("bad expert", DOMAIN, BASE, expert_id="exp_nope")

    def test_other_base_pool_does_not_leak(self):
        j1 = self.client.add([verified("base A task", "answer A", base_hash=BASE)],
                             BASE, DOMAIN)
        with self.assertRaises(NoManifestAvailable):
            self.client.begin_request("b request", DOMAIN, BASE_B)
        j2 = self.client.add([verified("base B task", "answer B", base_hash=BASE_B)],
                             BASE_B, DOMAIN)
        self.assertEqual(j2.manifest["slot"], 1002)
        req_b = self.client.begin_request("b request", DOMAIN, BASE_B)
        self.assertEqual(req_b["manifest_hash"], j2.manifest_hash)
        req_a = self.client.begin_request("a request", DOMAIN, BASE)
        self.assertEqual(req_a["manifest_hash"], j1.manifest_hash)


if __name__ == "__main__":
    unittest.main()
