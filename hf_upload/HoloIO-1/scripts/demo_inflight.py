#!/usr/bin/env python3
"""End-to-end demo for w2_ingest: artifact doors, mock slot promotion, in-flight pinning.

Writes machine-readable evidence to results/w2_ingest_evidence.json.
Run with: /Users/stacc/holoio/.venv/bin/python scripts/demo_inflight.py
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from swarm import ingest as ing  # noqa: E402

HOME = ROOT / "results" / "demo_home"
OUT = ROOT / "results" / "w2_ingest_evidence.json"
BASE = ing.DEMO_BASE_HASH
SAMPLE = ROOT / "examples" / "sample_solana_idl.jsonl"


def make_dataset_b(path: Path) -> None:
    names = ["deposit", "swap", "route", "freeze", "thaw", "delegate", "revoke", "verify", "split", "merge", "claim", "settle"]
    lines = [json.dumps({"_meta": {"opt_in": True, "base_hash": BASE}})]
    for i, nm in enumerate(names):
        for k in range(2):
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
                        "verification": {"passed": True, "checker": "solana-idl-schema", "slot": 9500 + i},
                    }
                )
            )
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    if HOME.exists():
        shutil.rmtree(HOME)
    work = ROOT / "results" / "demo_tmp"
    work.mkdir(parents=True, exist_ok=True)
    evidence: dict = {"base_hash": BASE, "home": str(HOME)}

    # 1. jsonl door: dataset A -> expert A promoted at mock finalized slot 1000
    res_a = ing.add_expert(SAMPLE, base=BASE, domain="solana-idl", home=HOME, owner="did:holo:demo")
    a_id = res_a["expert_id"]
    ev_a = res_a["eval_report"]
    evidence["jsonl_door"] = {
        "expert_id": a_id,
        "adapter_hash": res_a["adapter_hash"],
        "manifest_hash": res_a["manifest_hash"],
        "promotion_slot": res_a["promotion_slot"],
        "stages": [s["stage"] for s in res_a["stages"]],
        "verify": res_a["verify"],
        "held_out": ev_a["held_out"],
        "canary": ev_a["canary"],
        "drift": ev_a["drift"],
        "gates": ev_a["gates"],
        "fingerprint_method": res_a["manifest"]["fingerprint"]["method"],
        "job_status": res_a["job"]["status"],
    }

    # 2. In-flight request starts and pins manifest A
    store = ing.SwarmStore(HOME)
    inflight = ing.ServeSession(store, "solana-idl")
    prompt = "solana-idl instruction 00: generate account struct for transfer"
    completion = (
        '{"name":"transfer","accounts":["from","to","authority","payer"],'
        '"args":[{"name":"amount","type":"u64"}]}'
    )
    score_a_before = inflight.score(prompt, completion)
    pred_a = inflight.predict_next("solana-idl instruction")

    # 3. Expert B added to same domain, promoted at next finalized slot (parent = A)
    ds_b = work / "dataset_b.jsonl"
    make_dataset_b(ds_b)
    res_b = ing.add_expert(ds_b, base=BASE, domain="solana-idl", home=HOME, owner="did:holo:demo")
    b_id = res_b["expert_id"]
    ev_b = res_b["eval_report"]

    # 4. New request pins B; in-flight stays on A
    new_req = ing.ServeSession(store, "solana-idl")
    score_b = new_req.score(prompt, completion)
    score_a_after = inflight.score(prompt, completion)
    receipt = inflight.finish({"check": "inflight_stayed_on_old_manifest"})

    evidence["promotion_and_inflight"] = {
        "expert_a": {
            "expert_id": a_id,
            "adapter_hash": res_a["adapter_hash"],
            "manifest_hash": res_a["manifest_hash"],
            "slot": res_a["promotion_slot"],
        },
        "expert_b": {
            "expert_id": b_id,
            "adapter_hash": res_b["adapter_hash"],
            "manifest_hash": res_b["manifest_hash"],
            "slot": res_b["promotion_slot"],
            "parent": res_b["manifest"]["parent"],
            "lineage": res_b["manifest"]["lineage"],
            "gates": ev_b["gates"],
            "held_out_rel_change": ev_b["held_out"]["relative_change"],
            "canary_drift": ev_b["canary"]["abs_drift"],
            "drift": ev_b["drift"]["abs_drift"],
        },
        "inflight_request": {
            "pinned_expert_id": receipt["expert_id"],
            "pinned_manifest_hash": receipt["manifest_hash"],
            "pinned_slot": receipt["slot"],
            "score_before_promotion": score_a_before,
            "score_after_promotion": score_a_after,
            "stayed_on_old_manifest": (
                receipt["manifest_hash"] == res_a["manifest_hash"]
                and receipt["expert_id"] == a_id
                and score_a_after["manifest_hash"] == res_a["manifest_hash"]
                and score_a_after["loss"] == score_a_before["loss"]
                and score_a_after["adapter_hash"] == res_a["adapter_hash"]
            ),
            "predict_next": pred_a,
            "finish_receipt": receipt,
        },
        "new_request_after_promotion": {
            "expert_id": new_req.expert_id,
            "manifest_hash": new_req.manifest_hash,
            "score": score_b,
            "uses_new_manifest": new_req.manifest_hash == res_b["manifest_hash"],
        },
        "slot_resolution": {
            "slot_1000": store.resolve_active("solana-idl", slot=res_a["promotion_slot"])["expert_id"],
            "slot_1001": store.resolve_active("solana-idl", slot=res_b["promotion_slot"])["expert_id"],
            "active_now": store.resolve_active("solana-idl")["expert_id"],
        },
        "slot_ledger": store.slot_ledger(),
    }

    # 5. LoRA file door: export the trained adapter and ingest it as a pre-trained artifact
    adapter = store.load_adapter(res_a["adapter_hash"])
    lora_path = work / "sample_lora.npz"
    ing.save_adapter(lora_path, adapter)
    res_lora = ing.add_expert(lora_path, base=BASE, domain="solana-idl-lora", home=HOME)
    evidence["lora_file_door"] = {
        "expert_id": res_lora["expert_id"],
        "adapter_hash": res_lora["adapter_hash"],
        "matches_source_adapter": res_lora["adapter_hash"] == res_a["adapter_hash"],
        "train_method": res_lora["train"]["method"],
        "training_skipped": res_lora["train"].get("skipped_training", False),
        "gates": res_lora["eval_report"]["gates"],
        "promotion_slot": res_lora["promotion_slot"],
        "source_hash": res_a["adapter_hash"],
    }

    # 6. Full fine-tune diff door: W_new = base W + rank-4 delta -> low-rank SVD fit
    model = ing.TinyByteLM.from_base_hash(BASE)
    rng = np.random.default_rng(11)
    u = rng.normal(0, 0.02, size=(ing.VOCAB_SIZE, 4))
    v = rng.normal(0, 0.02, size=(4, ing.D_MODEL))
    delta = u @ v
    diff_path = work / "sample_ft_diff.json"
    diff_path.write_text(
        json.dumps(
            {
                "kind": "full_ft_diff",
                "base_hash": BASE,
                "W_new": (model.W + delta).tolist(),
                "domain": "solana-idl-ft",
            }
        )
    )
    res_diff = ing.add_expert(diff_path, base=BASE, domain="solana-idl-ft", home=HOME, rank=4)
    fitted = ing.SwarmStore(HOME).load_adapter(res_diff["adapter_hash"])
    rel_err = float(np.linalg.norm(fitted.delta_W - delta) / np.linalg.norm(delta))
    evidence["full_ft_diff_door"] = {
        "expert_id": res_diff["expert_id"],
        "adapter_hash": res_diff["adapter_hash"],
        "train_method": res_diff["train"]["method"],
        "fit_rank": res_diff["train"]["rank"],
        "reported_fit_rel_error": res_diff["train"]["relative_fit_error"],
        "recomputed_fit_rel_error": round(rel_err, 8),
        "gates": res_diff["eval_report"]["gates"],
        "canary_drift": res_diff["eval_report"]["canary"]["abs_drift"],
        "drift": res_diff["eval_report"]["drift"]["abs_drift"],
        "promotion_slot": res_diff["promotion_slot"],
    }

    # 7. Signed capture slice door
    examples = [
        {
            "prompt": f"capture {i}: solana-idl instruction",
            "completion": '{"name":"ix%d","accounts":["from","to"]}' % i,
            "verification": {"passed": True, "checker": "schema", "slot": 500 + i},
        }
        for i in range(12)
    ]
    sl = ing.sign_capture_slice(examples, base_hash=BASE, opt_in=True)
    sl_path = work / "sample_capture_slice.json"
    sl_path.write_text(json.dumps(sl))
    res_sl = ing.add_expert(sl_path, base=BASE, domain="solana-idl-capture", home=HOME)
    evidence["capture_slice_door"] = {
        "expert_id": res_sl["expert_id"],
        "signature_verified": res_sl["stages"][0]["summary"]["signature"]["verified"],
        "mock": res_sl["stages"][0]["summary"]["signature"]["mock"],
        "kept": res_sl["verify"]["kept"],
        "gates": res_sl["eval_report"]["gates"],
        "promotion_slot": res_sl["promotion_slot"],
    }

    # 8. Rejections: quant + base mismatch, no expert emitted
    rejects = {}
    quant_path = work / "evil.q4_0.gguf"
    quant_path.write_bytes(b"GGUF" + b"\x00" * 16)
    try:
        ing.add_expert(quant_path, base=BASE, domain="rejected", home=HOME)
    except ing.IngestError as exc:
        rejects["quant"] = {"error": type(exc).__name__, "message": str(exc)}
    try:
        ing.add_expert(SAMPLE, base="0" * 64, domain="rejected", home=HOME)
    except ing.IngestError as exc:
        rejects["base_mismatch"] = {"error": type(exc).__name__, "message": str(exc)}
    evidence["rejections"] = rejects
    evidence["rejected_experts_registered"] = store.list_experts(domain="rejected")

    # 9. Pull checks for the active expert
    receipt_a = ing.pull_expert(a_id, home=HOME)
    evidence["pull"] = {
        "expert_id": receipt_a["expert_id"],
        "manifest_hash": receipt_a["manifest_hash"],
        "adapter_hash": receipt_a["adapter_hash"],
        "promotion_slot": receipt_a["promotion_slot"],
        "manifest_signature_verified": receipt_a["manifest_signature_verified"],
        "adapter_hash_verified": receipt_a["adapter_hash_verified"],
        "pulled_dir": receipt_a["pulled_dir"],
    }

    evidence["experts_in_store"] = store.list_experts()
    evidence["stages_ok"] = all(
        s["ok"] for r in (res_a, res_b, res_lora, res_diff, res_sl) for s in r["stages"]
    )
    evidence["all_gates_passed"] = all(
        r["eval_report"]["passed"] for r in (res_a, res_b, res_lora, res_diff, res_sl)
    )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(evidence, indent=2, sort_keys=True))

    # compact stdout summary
    print("jsonl door        :", a_id, "slot", res_a["promotion_slot"], "gates", ev_a["gates"])
    print(
        "  held-out loss   :",
        f"{ev_a['held_out']['base_loss']:.4f} -> {ev_a['held_out']['adapter_loss']:.4f}",
        f"({ev_a['held_out']['relative_change'] * 100:+.2f}%)",
    )
    print("  canary drift    :", f"{ev_a['canary']['signed_drift'] * 100:+.2f}% (<2% abs)")
    print("  drift           :", f"{ev_a['drift']['signed_drift'] * 100:+.2f}% (<2% abs)")
    print("promoted B        :", b_id, "slot", res_b["promotion_slot"], "parent", res_b["manifest"]["parent"])
    print("inflight stayed A :", evidence["promotion_and_inflight"]["inflight_request"]["stayed_on_old_manifest"])
    print("new request uses B:", evidence["promotion_and_inflight"]["new_request_after_promotion"]["uses_new_manifest"])
    print("lora file door    :", evidence["lora_file_door"])
    print("full-ft diff door :", evidence["full_ft_diff_door"])
    print("capture slice door:", evidence["capture_slice_door"])
    print("rejections        :", rejects)
    print("all stages ok     :", evidence["stages_ok"], "all gates passed:", evidence["all_gates_passed"])
    print("evidence written  :", OUT)


if __name__ == "__main__":
    main()
