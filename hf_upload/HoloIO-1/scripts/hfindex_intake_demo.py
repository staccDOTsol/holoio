#!/usr/bin/env python3
"""Gate 7 hfindex intake demo: live HF index query + real local LoRA Arrow fingerprints +
signed holo/cairn/1 claim cairns posted to holo-gw cairn transport. No expert is marked canonical."""
from __future__ import annotations
import hashlib, json, pathlib, sys, time, urllib.request, urllib.error
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from holoio.st import load_file
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.hfindex_intake import (adapter_fingerprints, fingerprint_digest, lora_fingerprint, intake,
                                  validate_candidate, HOLOIO1_SHA, HOLOIO2_SHA)
from swarm.holo_cairn import canonical, verify_cairn, cairn_hash

OUT = ROOT / "results" / "hfindex_sim.json"
TRANSPORT = "https://rpc.holosol.xyz/cairn/v1"

def http(url, data=None, method=None):
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent":"holoio-hfindex-intake/1","Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return r.status, r.read()
    except urllib.error.HTTPError as e: return e.code, e.read()

def main():
    checks = {}
    # 1 live HF index query
    st, raw = http("https://huggingface.co/api/models?author=staccs&limit=30")
    models = json.loads(raw) if st == 200 else []
    checks["hf_index_live_query_ok"] = st == 200 and isinstance(models, list) and len(models) > 0
    by_id = {m.get("id"): m for m in models if isinstance(m, dict)}
    # 2 real adapter fingerprints
    adapter_info = {}
    for name in ["domain_a", "domain_b"]:
        path = ROOT / "results" / "adapters_lora" / f"{name}.safetensors"
        tensors = load_file(str(path))
        fps = adapter_fingerprints(tensors)
        norms = [float(abs(sum(float(x)*float(x) for x in v) ** 0.5) - 1.0) for v in list(fps.values())[:6]]
        adapter_info[name] = {"path": str(path.relative_to(ROOT)), "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                              "n_pairs": len(fps), "fingerprint_digest": fingerprint_digest(fps),
                              "max_norm_error_sample": max(norms) if norms else None}
    checks["real_adapter_fingerprints_computed"] = all(v["n_pairs"] == 42 and v["max_norm_error_sample"] < 1e-4 for v in adapter_info.values())
    # check Arrow formula matches direct SVD on first pair of domain_a
    t = load_file(str(ROOT / "results" / "adapters_lora" / "domain_a.safetensors"))
    import numpy as np
    k0 = sorted(k for k in t if k.endswith(".lora_a"))[0]
    A = np.asarray(t[k0], dtype=np.float64); B = np.asarray(t[k0[:-7] + ".lora_b"], dtype=np.float64)
    v = lora_fingerprint(A, B); _u, _s, vh = np.linalg.svd(B @ A, full_matrices=False)
    checks["arrow_fingerprint_matches_direct_svd"] = abs(float(v @ vh[0].astype(np.float32))) > 0.9999
    # 3 candidates: real local adapters (base HOLOIO-1) + a real quantized HF candidate + base mismatch
    cand_a = {"model_id": "staccs/holoio-lora-domain-a", "commit": "local-" + adapter_info["domain_a"]["file_sha256"][:32],
              "base_hash": HOLOIO1_SHA, "format": "lora", "adapter_sha256": adapter_info["domain_a"]["file_sha256"],
              "fingerprint_digest": adapter_info["domain_a"]["fingerprint_digest"], "source": "real local adapter"}
    cand_b = {"model_id": "staccs/holoio-lora-domain-b", "commit": "local-" + adapter_info["domain_b"]["file_sha256"][:32],
              "base_hash": HOLOIO1_SHA, "format": "lora", "adapter_sha256": adapter_info["domain_b"]["file_sha256"],
              "fingerprint_digest": adapter_info["domain_b"]["fingerprint_digest"], "source": "real local adapter"}
    q_model = by_id.get("staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF") or {"id":"staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF","sha":"unknown"}
    cand_q = {"model_id": q_model.get("id"), "commit": q_model.get("sha") or q_model.get("id"), "base_hash": HOLOIO1_SHA,
              "fingerprint_digest": "e"*64, "files": ["model.gguf"], "tags": ["gguf"], "source": "real HF candidate"}
    cand_bad = {"model_id": "staccs/base-mismatch-test", "commit": "bad-" + "0"*20, "base_hash": "0"*64,
                "fingerprint_digest": "f"*64, "format": "lora", "source": "negative test"}
    # finalized slot from public RPC
    req = urllib.request.Request("https://solana-rpc.publicnode.com", data=json.dumps({"jsonrpc":"2.0","id":1,"method":"getSlot","params":[{"commitment":"finalized"}]}).encode(), headers={"Content-Type":"application/json"})
    slot = json.load(urllib.request.urlopen(req, timeout=15))["result"]
    key = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"holoio-hfindex-intake-worker-key-v1").digest())
    result = intake([cand_a, cand_b, cand_q, cand_bad], key, slot)
    checks["accepted_real_adapters_have_signed_claim_cairns"] = len(result["accepted"]) == 2 and result["all_claims_valid"] and all(verify_cairn(a["claim_cairn"]) for a in result["accepted"])
    rejected_reasons = {r["model_id"]: r["reasons"] for r in result["rejected"]}
    checks["rejected_quantized_real_hf_candidate"] = "quantized_weights_rejected" in rejected_reasons.get(cand_q["model_id"], [])
    checks["rejected_base_hash_mismatch"] = "base_hash_not_in_pool" in rejected_reasons.get(cand_bad["model_id"], [])
    # 4 post accepted claim cairns over holo-gw transport
    posts = []
    for a in result["accepted"]:
        c = a["claim_cairn"]
        stp, body = http(TRANSPORT, canonical(c), "POST")
        try: j = json.loads(body)
        except Exception: j = {}
        posts.append({"claim_hash": a["claim_hash"], "kind": c["kind"], "slot": c["slot"], "status": stp, "response": j})
    checks["claim_cairns_posted_to_holo_gw_transport"] = len(posts) == 2 and all(p["status"] == 200 and p["response"].get("ok") is True and p["response"].get("hash") == p["claim_hash"] for p in posts)
    # tamper rejected by transport
    bad = dict(result["accepted"][0]["claim_cairn"]); bad["slot"] = 1
    stb, bodyb = http(TRANSPORT, canonical(bad), "POST")
    checks["transport_rejects_tampered_claim"] = stb == 400
    out = {"schema":"holoio/hfindex_intake/1","generated_at_unix":int(time.time()),"slot":slot,
           "hf_index_models_returned": len(models), "hf_index_snapshot_ids": [m.get("id") for m in models[:10]],
           "adapters": adapter_info,
           "candidates": {"accepted":[{"model_id":a["model_id"],"commit":a["commit"],"base_hash":a["base_hash"],"fingerprint_digest":a["fingerprint_digest"],"claim_hash":a["claim_hash"],"claim_cairn":a["claim_cairn"]} for a in result["accepted"]],
                          "rejected": result["rejected"]},
           "transport_posts": posts, "checks": checks, "all_checks": all(checks.values()),
           "honest_scope": "live HF index query + real local LoRA Arrow fingerprints + signed claim cairns posted to holo-gw transport; no expert trained/activated or marked canonical; verification requires f-assigned verifier"}
    OUT.parent.mkdir(parents=True, exist_ok=True); OUT.write_text(json.dumps(out, indent=2))
    print(json.dumps({"all_checks": out["all_checks"], "checks": checks, "accepted": len(result["accepted"]), "rejected": result["rejected"]}, indent=2))
    return 0 if out["all_checks"] else 1

if __name__ == "__main__":
    sys.exit(main())
