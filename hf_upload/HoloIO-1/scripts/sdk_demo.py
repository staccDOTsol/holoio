#!/usr/bin/env python3
"""Demo trace for the HoloIO Swarm Python SDK (SPEC section 3 SDK door).

Runs the deterministic mock ingestion pipeline end-to-end against a fresh JSON
backend and writes `results/sdk_demo.json` with:

  * a full successful job event trace (validate->verify->train->eval->
    fingerprint->manifest->serve),
  * rejected jobs (quant, base_hash mismatch, missing verification),
  * proof that a paid-but-wrong receipt never enters training,
  * signed manifest shape/hashes, artifact hashes and pulled artifact bytes,
  * manifest promotion at mock finalized slots + in-flight request pinning,
  * backend JSON persistence across a fresh client.

Usage:  $PY scripts/sdk_demo.py
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import swarm.sdk as sdk  # noqa: E402
from swarm.sdk import HoloClient  # noqa: E402

BASE = "sha256:" + "1a" * 32
BASE_B = "sha256:" + "2b" * 32
DOMAIN = "solana-idl"


def verified(prompt, completion, base_hash=BASE, **extra):
    rec = {
        "prompt": prompt,
        "completion": completion,
        "base_hash": base_hash,
        "opt_in": True,
        "verification": {
            "passed": True,
            "method": "schema_checker",
            "verifier": "verifier-node-1",
            "replay_log": "sha256:" + "e" * 64,
        },
    }
    rec.update(extra)
    return rec


def wrong_paid(prompt, completion, amount=25):
    return {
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
        "verification": {
            "passed": False,
            "method": "schema_checker",
            "verifier": "verifier-node-2",
            "reason": "schema_mismatch",
        },
    }


def write_jsonl(path: Path, records):
    path.write_text(
        "\n".join(json.dumps(r, sort_keys=True) for r in records) + "\n",
        encoding="utf-8",
    )
    return path


def rejection_trace(client, fn):
    """Run an add() expected to be rejected; return its persisted job trace."""
    try:
        fn()
    except sdk.ArtifactRejected as exc:
        job = client.status(exc.job_id)
        return {
            "exception": type(exc).__name__,
            "code": exc.code,
            "stage": exc.stage,
            "reason": exc.reason,
            "job_id": exc.job_id,
            "job_status": job.status,
            "stages": job.stages,
            "events": job.events,
            "error": job.error,
            "trained": "train" in job.stages,
            "expert_id": job.expert_id,
        }
    raise AssertionError("expected ArtifactRejected")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="holoio_sdk_demo_"))
    try:
        root = tmp / "backend"
        client = HoloClient(root, owner="alice")

        # ------------------------------------------------------------------
        # 1. Happy path: verified examples + one paid-but-wrong receipt.
        # ------------------------------------------------------------------
        good1 = verified("sum two u64 amounts", "return a.checked_add(b)")
        good2 = verified("derive PDA for user vault", "find_program_address(seeds, program_id)")
        good3 = verified("decode anchor IDL account", "borsh::from_slice(&data)")
        wrong = wrong_paid("PAID WRONG prompt", "wrong paid completion")
        data_path = write_jsonl(tmp / "data.jsonl", [good1, good2, wrong, good3])
        wrong_id = sdk.example_id(wrong["prompt"], wrong["completion"])
        good_ids = sorted(
            sdk.example_id(r["prompt"], r["completion"]) for r in (good1, good2, good3)
        )

        job = client.add(data_path, BASE, DOMAIN)  # CLI: holo expert add
        status = client.status(job.job_id)          # CLI: holo expert status
        pulled = client.pull(job.expert_id)         # CLI: holo expert pull

        manifest = job.manifest
        artifact_path = root / "artifacts" / (job.artifact_hash.split(":", 1)[1] + ".json")
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))

        # Paid-but-wrong proof: a clean backend trained on verified-only data
        # produces the exact same adapter hash.
        clean_root = tmp / "clean_backend"
        clean = HoloClient(clean_root, owner="alice")
        clean_path = write_jsonl(tmp / "clean.jsonl", [good1, good2, good3])
        clean_job = clean.add(clean_path, BASE, DOMAIN)

        # ------------------------------------------------------------------
        # 2. Rejections.
        # ------------------------------------------------------------------
        quant_job = rejection_trace(
            client,
            lambda: client.add(
                [verified("q prompt", "q completion", quant="q4_k_m")], BASE, DOMAIN
            ),
        )
        mismatch_job = rejection_trace(
            client,
            lambda: client.add(
                [verified("p1", "c1"), verified("p2", "c2", base_hash=BASE_B)],
                BASE, DOMAIN,
            ),
        )
        unverified_job = rejection_trace(
            client,
            lambda: client.add(
                [
                    {"prompt": "unverified", "completion": "none",
                     "base_hash": BASE, "opt_in": True},
                    wrong,
                ],
                BASE, DOMAIN,
            ),
        )
        wrong_only_job = rejection_trace(
            client, lambda: client.add([wrong], BASE, DOMAIN)
        )

        # ------------------------------------------------------------------
        # 3. Promotion of a newer manifest + in-flight request pinning.
        # ------------------------------------------------------------------
        expert1_id = job.expert_id
        m1 = manifest
        req1 = client.begin_request("swap tokens via jupiter", DOMAIN, BASE)
        # newer manifest promoted at a later finalized slot, parented to m1
        v2_path = write_jsonl(
            tmp / "v2.jsonl",
            [verified("route swap through pool", "route_v2(pool, amount, slippage)")],
        )
        job2 = client.add(v2_path, BASE, DOMAIN, parent=expert1_id)
        m2 = job2.manifest
        receipt1 = client.finish_request(req1["request_id"])
        req2 = client.begin_request("swap tokens via jupiter", DOMAIN, BASE)
        receipt2 = client.finish_request(req2["request_id"])
        req3 = client.begin_request("old slot pinned request", DOMAIN, BASE, pin_slot=m1["slot"])
        receipt3 = client.finish_request(req3["request_id"])

        # ------------------------------------------------------------------
        # 4. Persistence: reopen the JSON backend with a fresh client.
        # ------------------------------------------------------------------
        reopened = HoloClient(root, owner="alice")
        reopened_status = reopened.status(job.job_id)
        reopened_pull = reopened.pull(job.expert_id)
        state_json = json.loads((root / "state.json").read_text(encoding="utf-8"))

        # ------------------------------------------------------------------
        # 5. Assertions (all must be true for the demo to pass).
        # ------------------------------------------------------------------
        assertions = {
            "stages_ordered": job.stages == list(sdk.STAGES) and job.completed,
            "seven_ok_events": len(job.events) == 7
            and all(e["status"] == "ok" for e in job.events),
            "manifest_shape": all(f in manifest for f in sdk.MANIFEST_FIELDS),
            "manifest_signature_valid": sdk.verify_manifest(manifest),
            "signer_is_owner_key": manifest["signer"] == sdk.owner_public_key("alice"),
            "manager_manifest_hash": manifest["manifest_hash"] == job.manifest_hash,
            "artifact_hash_matches_disk": sdk.file_sha256(artifact_path) == job.artifact_hash,
            "pull_manifest_matches": pulled["manifest"] == manifest,
            "pull_artifact_hash_matches": pulled["adapter_hash"] == job.artifact_hash,
            "fingerprint_shape": len(job.fingerprint["prototype"]) == sdk.D_MODEL
            and job.fingerprint["prototype_hash"] == sdk.h256_obj(job.fingerprint["prototype"]),
            "eval_drift_under_2pct": job.eval_report["drift_vs_existing"]
            < sdk.DRIFT_TOLERANCE,
            "paid_but_wrong_dropped": wrong_id not in job.training_example_ids
            and wrong_id not in artifact["example_ids"]
            and any(
                d["example_id"] == wrong_id and d["reason"] == "verification_failed" and d["paid"]
                for d in job.dropped
            ),
            "training_ids_are_verified_only": job.training_example_ids == good_ids
            and artifact["example_ids"] == good_ids,
            "paid_wrong_does_not_change_adapter": clean_job.artifact_hash == job.artifact_hash,
            "paid_wrong_alone_never_trains": not wrong_only_job["trained"]
            and wrong_only_job["stages"] == ["validate", "verify"],
            "quant_rejected_at_validate": quant_job["code"] == "quant"
            and not quant_job["trained"]
            and quant_job["stages"] == ["validate"],
            "base_mismatch_rejected_at_validate": mismatch_job["code"] == "base_hash_mismatch"
            and not mismatch_job["trained"]
            and mismatch_job["stages"] == ["validate"],
            "missing_verification_rejected_at_verify": unverified_job["code"]
            == "missing_verification"
            and not unverified_job["trained"]
            and unverified_job["stages"] == ["validate", "verify"],
            "fresh_slot_for_new_manifest": m2["slot"] > m1["slot"],
            "parent_lineage": m2["parent"] == m1["manifest_hash"],
            "inflight_request_stays_on_old_manifest": receipt1["manifest_hash"]
            == m1["manifest_hash"]
            and receipt1["slot"] == m1["slot"]
            and receipt1["latest_pool_manifest_hash"] == m2["manifest_hash"]
            and receipt1["pinned_to_older_manifest"] is True
            and receipt1["served_manifest_hash"] == m1["manifest_hash"],
            "new_request_uses_new_manifest": receipt2["manifest_hash"] == m2["manifest_hash"]
            and receipt2["slot"] == m2["slot"]
            and receipt2["output_hash"] != receipt1["output_hash"],
            "older_slot_pin_serves_old_manifest": receipt3["manifest_hash"]
            == m1["manifest_hash"]
            and receipt3["slot"] == m1["slot"],
            "state_persisted_json": state_json["schema"] == sdk.STATE_SCHEMA
            and job.job_id in state_json["jobs"],
            "fresh_client_sees_status": reopened_status.manifest_hash == job.manifest_hash
            and reopened_status.stages == list(sdk.STAGES),
            "fresh_client_pull_verifies": reopened_pull["manifest"] == manifest
            and reopened_pull["signature_verified"] is True,
            "no_raw_prompt_in_state": "PAID WRONG prompt"
            not in (root / "state.json").read_text(encoding="utf-8"),
        }
        failed = [k for k, v in assertions.items() if not v]
        if failed:
            raise AssertionError(f"demo assertions failed: {failed}")

        # ------------------------------------------------------------------
        # 6. Assemble machine-readable trace.
        # ------------------------------------------------------------------
        event_trace = []
        for ev in job.events:
            event_trace.append(
                {
                    "seq": ev["seq"],
                    "stage": ev["stage"],
                    "status": ev["status"],
                    "detail": ev["detail"],
                }
            )

        out = {
            "worker": "w12_sdk_py",
            "spec": "SPEC section 3 doors: Python SDK",
            "sdk": {
                "module": "swarm/sdk.py",
                "client": "HoloClient(root, owner)",
                "verbs": {
                    "add": "HoloClient.add(path, base, domain, owner=None, parent=None) -> JobHandle",
                    "status": "HoloClient.status(job_id) -> JobHandle",
                    "pull": "HoloClient.pull(expert_id, dest=None) -> expert record",
                    "serving": "HoloClient.begin_request / finish_request (in-flight pinning)",
                },
                "stages": list(sdk.STAGES),
                "manifest_shape": list(sdk.MANIFEST_FIELDS),
                "pipeline": "deterministic self-contained mock (no real LoRA, no network)",
            },
            "inputs": {
                "base_hash": BASE,
                "domain": DOMAIN,
                "owner": "alice",
                "jsonl_records": 4,
                "verified_examples": 3,
                "paid_but_wrong_receipts": 1,
                "wrong_receipt_example_id": wrong_id,
            },
            "happy_path_job": {
                "job_id": job.job_id,
                "status": job.status,
                "stages": job.stages,
                "stage_events": event_trace,
                "expert_id": job.expert_id,
                "artifact_hash": job.artifact_hash,
                "artifact_path": str(artifact_path.relative_to(root)),
                "artifact_bytes": len(artifact_path.read_bytes()),
                "artifact_example_ids": artifact["example_ids"],
                "adapter_example_ids_match_verified": artifact["example_ids"] == good_ids,
                "training_example_ids": job.training_example_ids,
                "dropped": job.dropped,
                "eval_report": job.eval_report,
                "fingerprint": job.fingerprint,
                "manifest": manifest,
                "manifest_signature_valid": sdk.verify_manifest(manifest),
                "pulled_summary": {
                    "expert_id": pulled["expert_id"],
                    "adapter_hash": pulled["adapter_hash"],
                    "artifact_hash": pulled["artifact_hash"],
                    "slot": pulled["slot"],
                    "slot_finalized": pulled["slot_finalized"],
                    "signature_verified": pulled["signature_verified"],
                },
            },
            "paid_but_wrong": {
                "wrong_example_id": wrong_id,
                "dropped_entry": next(
                    (d for d in job.dropped if d["example_id"] == wrong_id), None
                ),
                "in_training_ids": wrong_id in job.training_example_ids,
                "in_artifact_example_ids": wrong_id in artifact["example_ids"],
                "clean_training_adapter_hash": clean_job.artifact_hash,
                "same_adapter_as_clean_training": clean_job.artifact_hash
                == job.artifact_hash,
                "wrong_only_job": wrong_only_job,
            },
            "rejections": {
                "quant": quant_job,
                "base_hash_mismatch": mismatch_job,
                "missing_verification": unverified_job,
            },
            "manifest_promotion_and_inflight_pinning": {
                "manifest_v1": {
                    "manifest_hash": m1["manifest_hash"],
                    "slot": m1["slot"],
                    "parent": m1["parent"],
                    "expert_id": expert1_id,
                },
                "manifest_v2": {
                    "manifest_hash": m2["manifest_hash"],
                    "slot": m2["slot"],
                    "parent": m2["parent"],
                    "expert_id": job2.expert_id,
                    "lineage": pulled_lineage(client, job2.expert_id),
                },
                "request_started_before_promotion": req1,
                "receipt_finished_after_promotion": receipt1,
                "request_started_after_promotion": req2,
                "receipt_after_promotion": receipt2,
                "request_pinned_to_old_slot": receipt3,
                "in_flight_stayed_on_v1": receipt1["manifest_hash"] == m1["manifest_hash"]
                and receipt1["latest_pool_manifest_hash"] == m2["manifest_hash"],
            },
            "persistence": {
                "backend_state_path": "state.json (temp root during demo)",
                "state_schema": state_json["schema"],
                "seq": state_json["seq"],
                "finalized_slot": state_json["finalized_slot"],
                "jobs": sorted(state_json["jobs"].keys()),
                "experts": sorted(state_json["experts"].keys()),
                "manifests": sorted(state_json["manifests"].keys()),
                "requests": sorted(state_json["requests"].keys()),
                "rejections": state_json["rejections"],
                "fresh_client_status_ok": reopened_status.manifest_hash
                == job.manifest_hash,
                "fresh_client_pull_ok": reopened_pull["signature_verified"],
            },
            "assertions": assertions,
        }

        results_dir = ROOT / "results"
        results_dir.mkdir(parents=True, exist_ok=True)
        out_path = results_dir / "sdk_demo.json"
        out_path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {out_path} ({out_path.stat().st_size} bytes)")
        print(f"happy job: {job.job_id} stages={job.stages} expert={job.expert_id}")
        print(f"manifest: slot={manifest['slot']} hash={manifest['manifest_hash']}")
        print(f"assertions: {sum(1 for v in assertions.values() if v)}/{len(assertions)} true")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def pulled_lineage(client, expert_id):
    return client.pull(expert_id)["lineage"]


if __name__ == "__main__":
    main()
