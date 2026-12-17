"""SPEC v0.22 holo/cairn/1 signed JSON cairns on any transport + Merkle anchor leaf logic."""
from __future__ import annotations
import hashlib, json
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization

KINDS = ("claim", "result", "verify", "handoff", "retract")
MAX_BYTES = 2000

def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

def pubkey_hex(private_key: Ed25519PrivateKey) -> str:
    return private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()

def sign_cairn(fields: dict, private_key: Ed25519PrivateKey) -> dict:
    obj = dict(fields)
    if obj.get("kind") not in KINDS: raise ValueError("bad kind")
    obj["key"] = pubkey_hex(private_key)
    obj.pop("sig", None)
    if len(canonical(obj)) + 132 > MAX_BYTES + 132: pass
    obj["sig"] = private_key.sign(canonical(obj)).hex()
    raw = canonical(obj)
    if len(raw) > MAX_BYTES: raise ValueError(f"cairn exceeds {MAX_BYTES} bytes: {len(raw)}")
    return obj

def verify_cairn(obj: dict) -> bool:
    try:
        raw = canonical(obj)
        if len(raw) > MAX_BYTES: return False
        for f in ("kind","task","prev","slot","body","key","sig"):
            if f not in obj: return False
        if obj["kind"] not in KINDS or not isinstance(obj["slot"], int) or obj["slot"] < 0: return False
        unsigned = {k: v for k, v in obj.items() if k != "sig"}
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(obj["key"]))
        pub.verify(bytes.fromhex(obj["sig"]), canonical(unsigned))
        return True
    except Exception:
        return False

def cairn_hash(obj: dict) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()

def merkle_root(leaf_hashes: list[str]) -> str:
    leaves = sorted(set(leaf_hashes))
    if not leaves: return hashlib.sha256(b"").hexdigest()
    level = [bytes.fromhex(h) for h in leaves]
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            a = level[i]; b = level[i+1] if i+1 < len(level) else level[i]
            nxt.append(hashlib.sha256(a + b).digest())
        level = nxt
    return level[0].hex()

def manifest_from_cairns(cairns: list[dict]) -> dict:
    """Pure f-equivalent over a set of verified signed cairns: results with a verify by a distinct key."""
    valid = [c for c in cairns if verify_cairn(c)]
    by_hash = {cairn_hash(c): c for c in valid}
    results = {}
    for h, c in by_hash.items():
        if c["kind"] != "result": continue
        verifiers = sorted({v["key"] for v in by_hash.values() if v["kind"] == "verify" and v.get("prev") == h and v["key"] != c["key"]})
        results[h] = {"task": c["task"], "worker": c["key"], "verified_by": verifiers, "trusted": len(verifiers) >= 1}
    return {"cairn_hashes": sorted(by_hash), "results": results, "count": len(by_hash)}
