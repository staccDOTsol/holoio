#!/usr/bin/env python3
"""REBUILD step 7 hfindex intake simulation (offline mock hfindex snapshot).

Builds local mock LoRA adapters (adapter_config.json + safetensors + lineage
model card), writes a mock hfindex snapshot JSON, runs intake:
  * reads config + safetensors, computes Arrow fingerprints (SVD top right
    singular vector of B@A per layer),
  * expert hash = HF commit sha, lineage parent parsed from the model card,
  * rejects quantized repos and base_hash mismatches, dedupes by expert hash,
  * signs qwg/cairn/1 claim cairns (kind claim, task content hash, slot, lease),
  * queues them and drains only with a paid mock relay node.

Optionally performs a read-only HF API query for public ``staccs/*`` models
(no auth, no writes); the offline simulation does not depend on it.  No expert
is marked canonical and no trust moves in this simulation.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import random
import sys
import time

import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from holoio.st import load_file, save_file  # noqa: E402
from swarm.hfindex_intake import (  # noqa: E402
    ALLOWED_CAIRN_SCHEMAS,
    DEFAULT_LEASE_SLOTS,
    HOLOIO1_SHA,
    HOLOIO2_SHA,
    SWARM_BASE_REPOS,
    ClaimQueue,
    MockCairnRelay,
    MockRelayNode,
    adapter_fingerprints,
    arrow_scores,
    fetch_hfindex_snapshot,
    fingerprint_digest,
    intake_snapshot,
    lora_fingerprint,
    normalize_bases,
    parse_lineage_parent,
)
from swarm.holo_cairn import cairn_hash, canonical, verify_cairn  # noqa: E402

RESULTS = ROOT / "results"
OUT = RESULTS / "hfindex_sim.json"
SNAPSHOT_PATH = RESULTS / "hfindex_snapshot.json"
ADAPTER_ROOT = RESULTS / "hfindex_mock_adapters"

SIM_SLOT = 350_000_123  # simulated finalized slot; offline sim only
LEASE = DEFAULT_LEASE_SLOTS
KEY = Ed25519PrivateKey.from_private_bytes(
    hashlib.sha256(b"holoio-hfindex-intake-worker-key-v1").digest()
)


def _write_mock_adapter(directory: pathlib.Path, seed: int, layers, r: int,
                        base_model: str, parent: str | None):
    directory.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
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
        "lora_alpha": 2 * r,
        "target_modules": [layer.rsplit(".", 1)[-1] for layer, _ in layers],
        "base_model_name_or_path": base_model,
    }
    (directory / "adapter_config.json").write_text(
        json.dumps(cfg, indent=2, sort_keys=True), encoding="utf-8"
    )
    card = ["---", "license: mit", f"base_model: {base_model}"]
    if parent:
        card.append(f"parent: {parent}")
    card += ["---", "", "# Mock LoRA adapter", "", "Offline intake simulation fixture.", ""]
    (directory / "README.md").write_text("\n".join(card), encoding="utf-8")
    return {
        "tensors": tensors,
        "st_path": st_path,
        "st_sha256": hashlib.sha256(st_path.read_bytes()).hexdigest(),
        "card_text": "\n".join(card),
    }


def _hex(n: int) -> str:
    return f"{n:040x}"


def main() -> int:
    RESULTS.mkdir(parents=True, exist_ok=True)
    ADAPTER_ROOT.mkdir(parents=True, exist_ok=True)

    layers_a = [("blocks.0.attn.q_proj", 128), ("blocks.0.attn.v_proj", 64)]
    layers_b = layers_a
    layers_c = [("blocks.0.mlp.up_proj", 96), ("blocks.0.mlp.down_proj", 48)]

    commit_a = _hex(0xA11CE001)
    commit_b = _hex(0xB0B002)
    commit_c = _hex(0xC0FFEE03)

    info_a = _write_mock_adapter(
        ADAPTER_ROOT / "domain_a", 7, layers_a, 8, "staccs/HoloIO-1", None
    )
    info_b = _write_mock_adapter(
        ADAPTER_ROOT / "domain_b", 8, layers_b, 4, "staccs/HoloIO-1", commit_a
    )
    info_c = _write_mock_adapter(
        ADAPTER_ROOT / "holoio2_spec", 9, layers_c, 8, "staccs/HoloIO-2", commit_b
    )

    snapshot = {
        "schema": "holoio/hfindex_snapshot/1",
        "source": "mock_local_hfindex_snapshot",
        "crawl_note": "offline fixture mirroring hfindex crawl shape; not a live crawl",
        "bases": {
            "staccs/HoloIO-1": HOLOIO1_SHA,
            "staccs/HoloIO-2": HOLOIO2_SHA,
        },
        "models": [
            {
                "model_id": "org/holoio-lora-domain-a",
                "commit": commit_a,
                "base_model": "staccs/HoloIO-1",
                "local_dir": "hfindex_mock_adapters/domain_a",
                "tags": ["peft", "lora", "safetensors"],
                "files": ["adapter_config.json", "adapter_model.safetensors"],
            },
            {
                "model_id": "org/holoio-lora-domain-b",
                "commit": commit_b,
                "base_model": "staccs/HoloIO-1",
                "local_dir": "hfindex_mock_adapters/domain_b",
                "tags": ["peft", "lora", "safetensors"],
                "files": ["adapter_config.json", "adapter_model.safetensors"],
            },
            {
                "model_id": "org/holoio2-specialist-c",
                "commit": commit_c,
                "base_model": "staccs/HoloIO-2",
                "local_dir": "hfindex_mock_adapters/holoio2_spec",
                "tags": ["peft", "lora", "safetensors"],
                "files": ["adapter_config.json", "adapter_model.safetensors"],
            },
            {
                # mirror repo/alias carrying the same HF commit sha -> dedupe
                "model_id": "org/holoio-lora-domain-a-mirror",
                "commit": commit_a,
                "base_model": "staccs/HoloIO-1",
                "local_dir": "hfindex_mock_adapters/domain_a",
                "tags": ["lora"],
            },
            {
                # quantized repo -> reject
                "model_id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
                "commit": _hex(0xDEAD0004),
                "base_hash": HOLOIO1_SHA,
                "tags": ["gguf", "quantized", "3-bit"],
                "files": ["Qwen3.5-9B-Ablit-Qwencoin-Q4_K_M.gguf"],
            },
            {
                # base hash not in swarm pool -> reject
                "model_id": "org/base-mismatch-adapter",
                "commit": _hex(0xBAD00005),
                "base_hash": "0" * 64,
                "format": "lora",
                "fingerprint_digest": "f" * 64,
            },
        ],
    }
    SNAPSHOT_PATH.write_text(json.dumps(snapshot, indent=2, sort_keys=True), encoding="utf-8")

    queue = ClaimQueue()
    result = intake_snapshot(
        SNAPSHOT_PATH,
        KEY,
        SIM_SLOT,
        lease=LEASE,
        root=RESULTS,
        queue=queue,
        return_fingerprints=True,
    )
    accepted = result["accepted"]
    rejected = result["rejected"]
    by_repo = {a["model_id"]: a for a in accepted}

    # --- adapter / fingerprint verification --------------------------------
    adapters = {}
    fingerprints_ok = True
    arrow_ok = True
    for entry in accepted:
        info_map = {
            "org/holoio-lora-domain-a": info_a,
            "org/holoio-lora-domain-b": info_b,
            "org/holoio2-specialist-c": info_c,
        }
        info = info_map[entry["model_id"]]
        st_path = info["st_path"]
        tensors = load_file(str(st_path))
        fps = adapter_fingerprints(tensors)
        dg = fingerprint_digest(fps)
        file_sha = hashlib.sha256(st_path.read_bytes()).hexdigest()
        norms = [abs(float(np.linalg.norm(v)) - 1.0) for v in fps.values()]
        adapters[entry["model_id"]] = {
            "file": str(st_path.relative_to(ROOT)),
            "file_sha256": file_sha,
            "n_pairs": len(fps),
            "layers": sorted(fps),
            "r": entry["r"],
            "fingerprint_digest": dg,
            "max_norm_error": max(norms) if norms else None,
        }
        if not (
            dg == entry["fingerprint_digest"]
            and file_sha == entry["adapter_sha256"]
            and len(fps) == len(entry["layers"])
            and max(norms) < 1e-5
        ):
            fingerprints_ok = False
        # Arrow scores int16 per layer against own prototype
        for layer in sorted(fps):
            sc = arrow_scores({layer: fps[layer]}, fps[layer])[layer]
            if sc[0] != 32767 or any(z < -32767 or z > 32767 for z in sc):
                arrow_ok = False
    # direct SVD comparison on first layer of first accepted adapter
    first_tensors = load_file(str(info_a["st_path"]))
    first_layer = sorted(adapter_fingerprints(first_tensors))[0]
    A = np.asarray(first_tensors[first_layer + ".lora_A.weight"], dtype=np.float64)
    B = np.asarray(first_tensors[first_layer + ".lora_B.weight"], dtype=np.float64)
    v = lora_fingerprint(A, B)
    _U, _S, Vh = np.linalg.svd(B @ A, full_matrices=False)
    svd_alignment = min(1.0, abs(float(v @ Vh[0])))

    # --- claim cairn checks ------------------------------------------------
    claims_ok = True
    task_hashes = set()
    body_hashes = set()
    for entry in accepted:
        c = entry["claim_cairn"]
        ok = (
            verify_cairn(c)
            and c.get("schema") in ALLOWED_CAIRN_SCHEMAS
            and c.get("kind") == "claim"
            and c.get("prev") == "0" * 64
            and c.get("slot") == SIM_SLOT
            and c.get("lease") == LEASE
            and isinstance(c.get("task"), str) and len(c["task"]) == 64
            and isinstance(c.get("body"), str) and len(c["body"]) == 64
            and entry["claim_hash"] == cairn_hash(c)
            and len(canonical(c)) <= 2000
            and "trusted" not in c and "canonical" not in c
        )
        claims_ok = claims_ok and ok
        task_hashes.add(c["task"])
        body_hashes.add(c["body"])
    tampered = dict(accepted[0]["claim_cairn"])
    tampered["slot"] = 1
    tamper_fails = not verify_cairn(tampered)

    # --- deterministic ordering under shuffled snapshot -------------------
    snap_from_disk = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    shuffled_models = list(snap_from_disk["models"])
    random.Random(4242).shuffle(shuffled_models)
    snapshot_shuffled = dict(snap_from_disk)
    snapshot_shuffled["models"] = shuffled_models
    res_shuffled = intake_snapshot(snapshot_shuffled, KEY, SIM_SLOT, lease=LEASE, root=RESULTS)
    deterministic_ok = (
        [a["expert_hash"] for a in res_shuffled["accepted"]]
        == [a["expert_hash"] for a in accepted]
        and [a["claim_hash"] for a in res_shuffled["accepted"]]
        == [a["claim_hash"] for a in accepted]
        and [a["model_id"] for a in res_shuffled["accepted"]]
        == [a["model_id"] for a in accepted]
    )

    # --- rejection reasons -------------------------------------------------
    reasons_by_repo = {}
    for r in rejected:
        reasons_by_repo.setdefault(r["model_id"], []).extend(r["reasons"])
    dedupe_ok = (
        len({a["expert_hash"] for a in accepted}) == len(accepted) == 3
        and any("duplicate" in x for x in reasons_by_repo.get("org/holoio-lora-domain-a-mirror", []))
    )
    quant_ok = "quantized_weights_rejected" in reasons_by_repo.get(
        "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", []
    )
    base_ok = "base_hash_not_in_pool" in reasons_by_repo.get(
        "org/base-mismatch-adapter", []
    )
    lineage_ok = (
        by_repo["org/holoio-lora-domain-a"].get("parent") is None
        and by_repo["org/holoio-lora-domain-b"].get("parent") == commit_a
        and by_repo["org/holoio2-specialist-c"].get("parent") == commit_b
        and parse_lineage_parent((ADAPTER_ROOT / "domain_b" / "README.md").read_text(encoding="utf-8"))
        == commit_a
    )
    expert_identity_ok = all(
        a["expert_hash"] == a["commit"]
        and len(a["expert_hash"]) == 40
        and all(ch in "0123456789abcdef" for ch in a["expert_hash"])
        for a in accepted
    )
    base_resolution_ok = (
        by_repo["org/holoio-lora-domain-a"]["base_hash"] == HOLOIO1_SHA
        and by_repo["org/holoio-lora-domain-b"]["base_hash"] == HOLOIO1_SHA
        and by_repo["org/holoio2-specialist-c"]["base_hash"] == HOLOIO2_SHA
    )

    # --- queue + mock relay ------------------------------------------------
    queue_before = len(queue)
    added_again = queue.add_result(result)
    queue_ok = (
        queue_before == 3
        and added_again == 0
        and queue.expert_hashes() == sorted(a["expert_hash"] for a in accepted)
        and queue.claim_hashes() == [e["claim_hash"] for e in result["accepted"]]
    )

    relay = MockCairnRelay()
    posts = relay.post_claims(queue.claim_cairns())
    relay_queued = len(relay.queue)
    dup_status = relay.post(queue.claim_cairns()[0])["status"]
    unpaid_nodes = {
        "relays_only": MockRelayNode(name="relays_only", relays=True, relay_pay=False, coins=100),
        "pay_no_coins": MockRelayNode(name="pay_no_coins", relays=True, relay_pay=True, coins=0),
        "no_relays": MockRelayNode(name="no_relays", relays=False, relay_pay=True, coins=100),
        "env_no_pay": MockRelayNode.from_env({"QWG_RELAY": "1"}, name="env_no_pay"),
        "env_no_relay": MockRelayNode.from_env({"QWG_RELAY_PAY": "1"}, name="env_no_relay"),
    }
    unpaid_drained = {}
    for name, node in unpaid_nodes.items():
        unpaid_drained[name] = len(relay.drain(node))
    paid_node = MockRelayNode.from_env(
        {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1", "QWG_COINS": "25"},
        name="paid-node",
    )
    moved = relay.drain(paid_node)
    paid_drained = len(moved)
    inscribed_hashes = relay.inscribed_hashes()
    relay_ok = (
        all(p["status"] == "queued" for p in posts)
        and relay_queued == 3
        and dup_status == "duplicate"
        and all(v == 0 for v in unpaid_drained.values())
        and paid_node.can_inscribe
        and paid_drained == 3
        and len(relay.queue) == 0
        and sorted(inscribed_hashes) == sorted(e["claim_hash"] for e in accepted)
        and all(verify_cairn(c) for c in relay.inscribed)
    )
    tampered_relay_rejected = False
    try:
        relay.post(tampered)
    except ValueError:
        tampered_relay_rejected = True

    # --- optional read-only HF API query (never required offline) ----------
    live_hf = {
        "attempted": True,
        "method": "GET https://huggingface.co/api/models?author=staccs (read-only, no auth, no writes)",
        "ok": False,
    }
    try:
        live_snap = fetch_hfindex_snapshot(author="staccs", limit=100, timeout=8.0)
        live_bases = normalize_bases(live_snap)
        live_hf.update({
            "ok": True,
            "models_returned": len(live_snap.get("models", [])),
            "queried_at_unix": live_snap.get("queried_at_unix"),
            "live_swarm_bases": {
                k: live_bases.get(k) for k in SWARM_BASE_REPOS
            },
            "matches_pinned_constants": {
                "staccs/HoloIO-1": live_bases.get("staccs/HoloIO-1") == HOLOIO1_SHA,
                "staccs/HoloIO-2": live_bases.get("staccs/HoloIO-2") == HOLOIO2_SHA,
            },
            "sample_model_ids": [m.get("model_id") for m in live_snap.get("models", [])[:5]],
            "used_as_gate": False,
            "note": "read-only index query only; offline snapshot sim drives all checks",
        })
    except Exception as exc:  # noqa: BLE001
        live_hf["error"] = f"{type(exc).__name__}: {exc}"[:200]
        live_hf["note"] = "network unavailable or HF API error; offline sim unaffected"

    checks = {
        "mock_snapshot_written_and_loaded": SNAPSHOT_PATH.exists()
        and result["snapshot"]["n_models"] == len(snapshot["models"]),
        "safetensors_and_config_read_for_all_accepted": fingerprints_ok and len(accepted) == 3,
        "arrow_fingerprint_matches_direct_svd": svd_alignment > 0.9999,
        "expert_hash_is_hf_commit_sha": expert_identity_ok,
        "base_repo_resolved_to_pinned_sha": base_resolution_ok,
        "lineage_parent_parsed_from_card": lineage_ok,
        "dedupe_by_expert_hash": dedupe_ok,
        "quantized_rejected": quant_ok,
        "base_hash_mismatch_rejected": base_ok,
        "claims_signed_qwg_cairn_1_shape": claims_ok and len(task_hashes) == 3 and len(body_hashes) == 3,
        "claim_tamper_fails_verify": tamper_fails,
        "deterministic_ordering_shuffled_snapshot": deterministic_ok,
        "arrow_scores_int16": arrow_ok,
        "queue_dedupes_and_orders_by_expert_hash": queue_ok,
        "mock_relay_paid_node_drains": relay_ok,
        "relay_rejects_tampered_claim": tampered_relay_rejected,
        "no_expert_marked_canonical": all(
            "trusted" not in a["claim_cairn"] and "canonical" not in a["claim_cairn"]
            for a in accepted
        ),
    }

    accepted_out = []
    for a in accepted:
        accepted_out.append({
            "model_id": a["model_id"],
            "repo": a["repo"],
            "commit": a["commit"],
            "expert_hash": a["expert_hash"],
            "base_hash": a["base_hash"],
            "base_model": a["base_model"],
            "format": a["format"],
            "parent": a["parent"],
            "r": a["r"],
            "n_pairs": a["n_pairs"],
            "layers": a["layers"],
            "adapter_sha256": a["adapter_sha256"],
            "fingerprint_digest": a["fingerprint_digest"],
            "task": a["task"],
            "body": a["body"],
            "claim_hash": a["claim_hash"],
            "claim_cairn": a["claim_cairn"],
        })
    rejected_out = [
        {
            "model_id": r.get("model_id"),
            "commit": r.get("commit"),
            "base_hash": r.get("base_hash"),
            "reasons": r.get("reasons"),
        }
        for r in rejected
    ]
    out = {
        "schema": "holoio/hfindex_intake_sim/1",
        "generated_at_unix": int(time.time()),
        "slot": SIM_SLOT,
        "slot_source": "simulated_finalized_slot_offline",
        "lease": LEASE,
        "bases": dict(SWARM_BASE_REPOS),
        "snapshot_path": str(SNAPSHOT_PATH.relative_to(ROOT)),
        "snapshot_source": snapshot["source"],
        "adapters": adapters,
        "arrow_fingerprint": {
            "formula": "top right singular vector of B@A per layer (reduced QR + SVD)",
            "first_layer": first_layer,
            "svd_alignment": svd_alignment,
            "score_encoding": "int16 fixed-point cosine in [-32767, 32767]",
        },
        "accepted": accepted_out,
        "rejected": rejected_out,
        "counts": result["counts"],
        "order": result["order"],
        "relay": {
            "queued": relay_queued,
            "duplicate_post_status": dup_status,
            "unpaid_drained": unpaid_drained,
            "paid_node": paid_node.name,
            "paid_drained": paid_drained,
            "inscribed_hashes": inscribed_hashes,
            "tampered_rejected": tampered_relay_rejected,
            "queue_empty_after_drain": len(relay.queue) == 0,
        },
        "live_hf": live_hf,
        "checks": checks,
        "all_checks": all(checks.values()),
        "honest_scope": (
            "Offline mock-hfindex snapshot simulation: real local safetensors/config reads, "
            "Arrow fingerprints, signed qwg/cairn/1 claim cairns and mock relay paid-node drain. "
            "Optional read-only HF API query records public index reachability only (no auth, no writes). "
            "No expert is trained, activated, canonical, or trusted; canonicality still needs result + "
            "verify cairns from a distinct f-assigned verifier. Offline sims never count as live deployment."
        ),
    }
    OUT.write_text(json.dumps(out, indent=2, sort_keys=False), encoding="utf-8")
    print(json.dumps({
        "all_checks": out["all_checks"],
        "checks": checks,
        "accepted": [a["model_id"] for a in accepted_out],
        "rejected": rejected_out,
        "live_hf_ok": live_hf["ok"],
        "out": str(OUT.relative_to(ROOT)),
    }, indent=2))
    return 0 if out["all_checks"] else 1


if __name__ == "__main__":
    sys.exit(main())
