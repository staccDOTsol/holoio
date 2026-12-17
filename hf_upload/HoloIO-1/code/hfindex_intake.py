"""Gate 7 hfindex intake: HF candidate metadata -> Arrow LoRA fingerprint -> signed holo/cairn/1 claim cairn.

Honest scope: metadata validation + deterministic Arrow fingerprint from real LoRA A/B tensors +
signed claim cairn posting to a cairn transport. It does not train or mark any expert canonical;
verification/trust still need an f-assigned verifier (SPEC v0.23 8/15.1).
"""
from __future__ import annotations
import hashlib, json
import numpy as np
from .holo_cairn import sign_cairn, verify_cairn, cairn_hash, canonical

HOLOIO1_SHA = "4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f"
HOLOIO2_SHA = "a25e76defa24ef5ab4e678c726c262b7fcf8f97a281f52bc1fe0baa123434890"
ALLOWED_BASE_HASHES = {HOLOIO1_SHA, HOLOIO2_SHA}
QUANT_MARKERS = ("gguf", "awq", "gptq", "bnb", "4bit", "8bit", "int4", "int8", "qlora_quant")


def lora_fingerprint(A, B) -> np.ndarray:
    """Arrow prototype (right singular vector) of B @ A for LoRA A=(r,d_in), B=(d_out,r).
    Matches SPEC 2 formula: QR(A.T), QR(B), SVD(Rb @ Ra.T), Qa @ Vh[0]; L2-normalized float32."""
    A = np.asarray(A, dtype=np.float64); B = np.asarray(B, dtype=np.float64)
    if A.ndim != 2 or B.ndim != 2 or A.shape[0] != B.shape[1]:
        raise ValueError(f"bad LoRA shapes A={A.shape} B={B.shape}; expected A=(r,d_in), B=(d_out,r)")
    Qa, Ra = np.linalg.qr(A.T)
    _Qb, Rb = np.linalg.qr(B)
    _U, _S, Vh = np.linalg.svd(Rb @ Ra.T, full_matrices=False)
    v = Qa @ Vh[0]
    n = float(np.linalg.norm(v))
    if n == 0 or not np.isfinite(n): raise ValueError("zero/non-finite fingerprint")
    return (v / n).astype(np.float32)


def adapter_fingerprints(tensors: dict) -> dict:
    """Compute ARROW prototypes for every lora_a/lora_b pair in an adapter tensor dict."""
    out = {}
    keys = sorted(k for k in tensors if k.endswith(".lora_a"))
    for ka in keys:
        kb = ka[:-len(".lora_a")] + ".lora_b"
        if kb not in tensors: raise ValueError(f"missing pair {kb}")
        vec = lora_fingerprint(np.asarray(tensors[ka]), np.asarray(tensors[kb]))
        out[ka[:-len(".lora_a")]] = vec
    if not out: raise ValueError("no lora_a/lora_b tensors")
    return out


def fingerprint_digest(fps: dict) -> str:
    h = hashlib.sha256()
    for name in sorted(fps):
        v = np.asarray(fps[name], dtype=np.float32)
        q = np.clip(np.round(v * 32767.0), -32768, 32767).astype("<i2")
        h.update(name.encode()); h.update(q.tobytes())
    return h.hexdigest()


def arrow_scores(prototypes: dict, tokens: np.ndarray) -> dict:
    """int16 fixed-point cosine scores per name; tokens shape (T, d) or (d,). Ties broken by name."""
    X = np.asarray(tokens, dtype=np.float32)
    if X.ndim == 1: X = X[None, :]
    norms = np.linalg.norm(X, axis=1, keepdims=True); norms = np.where(norms == 0, 1.0, norms)
    Xn = X / norms
    out = {}
    for name in sorted(prototypes):
        v = np.asarray(prototypes[name], dtype=np.float32); vn = np.linalg.norm(v) or 1.0
        cos = Xn @ (v / vn)
        scores = np.clip(np.round(cos * 32767.0), -32768, 32767).astype(np.int16)
        out[name] = [int(s) for s in scores]
    return out


def is_quantized(meta: dict) -> bool:
    text = " ".join([str(meta.get("model_id", "")), str(meta.get("name", "")), " ".join(meta.get("tags", []) or []), " ".join(meta.get("files", []) or [])]).lower()
    return any(m in text for m in QUANT_MARKERS) or meta.get("quantized") is True


def validate_candidate(meta: dict, allowed_base_hashes=ALLOWED_BASE_HASHES) -> list[str]:
    errs = []
    for f in ("model_id", "commit", "base_hash"):
        if not meta.get(f): errs.append(f"missing_{f}")
    if meta.get("base_hash") and meta["base_hash"] not in allowed_base_hashes:
        errs.append("base_hash_not_in_pool")
    if is_quantized(meta):
        errs.append("quantized_weights_rejected")
    if meta.get("format") not in (None, "safetensors", "lora"):
        errs.append("format_not_allowed")
    return errs


def build_claim_cairn(candidate: dict, private_key, slot: int) -> dict:
    task = hashlib.sha256(f"{candidate['model_id']}@{candidate['commit']}".encode()).hexdigest()
    meta = {"model_id": candidate["model_id"], "commit": candidate["commit"], "base_hash": candidate["base_hash"],
            "adapter_sha256": candidate.get("adapter_sha256"), "fingerprint_digest": candidate.get("fingerprint_digest")}
    body = hashlib.sha256(canonical(meta)).hexdigest()
    cairn = sign_cairn({"kind": "claim", "task": task, "prev": "0" * 64, "slot": int(slot), "body": body, "lease": 150}, private_key)
    if not verify_cairn(cairn): raise ValueError("claim cairn failed verification")
    return cairn


def intake(candidates: list[dict], private_key, slot: int, allowed_base_hashes=ALLOWED_BASE_HASHES) -> dict:
    accepted = []; rejected = []; seen = set()
    for cand in candidates:
        errs = validate_candidate(cand, allowed_base_hashes)
        if not cand.get("fingerprint_digest"): errs.append("missing_fingerprint")
        task_key = f"{cand.get('model_id')}@{cand.get('commit')}"
        if task_key in seen: errs.append("duplicate_candidate")
        seen.add(task_key)
        if errs:
            rejected.append({"model_id": cand.get("model_id"), "commit": cand.get("commit"), "reasons": errs})
            continue
        cairn = build_claim_cairn(cand, private_key, slot)
        accepted.append({"model_id": cand["model_id"], "commit": cand["commit"], "base_hash": cand["base_hash"],
                         "fingerprint_digest": cand["fingerprint_digest"], "claim_cairn": cairn, "claim_hash": cairn_hash(cairn),
                         "claim_valid": verify_cairn(cairn)})
    return {"accepted": accepted, "rejected": rejected, "all_claims_valid": all(a["claim_valid"] for a in accepted) and len(accepted) > 0}
