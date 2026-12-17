"""Signed cairn primitives (compatible subset of ``swarm.holo_cairn``).

A cairn is a small (<2000 canonical bytes) signed JSON object.  The claim
schema used by hfindex intake is ``qwg/cairn/1`` (kind claim | result |
verify | handoff | retract, task content hash, prev hash, finalized slot,
payload body hash, lease on claims, score/eval_set on result/verify).

The implementation is deliberately tiny and dependency-light: Ed25519 from
``cryptography`` and canonical JSON (sorted keys, tight separators, UTF-8).
"""
from __future__ import annotations

import hashlib
import json
from statistics import median

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

CAIRN_SCHEMA = "qwg/cairn/1"
HOLO_SCHEMA = "holo/cairn/1"
ACCEPTED_SCHEMAS = (CAIRN_SCHEMA, HOLO_SCHEMA)
MAX_CAIRN_BYTES = 2000
KINDS = ("claim", "result", "verify", "handoff", "retract")


def canonical(obj) -> bytes:
    """Canonical JSON bytes: sorted keys, no whitespace, UTF-8."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _pubkey_hex(key) -> str:
    if isinstance(key, Ed25519PrivateKey):
        pub = key.public_key()
    elif isinstance(key, Ed25519PublicKey):
        pub = key
    else:
        pub = key.public_key()
    raw = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return raw.hex()


def sign_cairn(fields: dict, key: Ed25519PrivateKey) -> dict:
    """Add schema/key and an Ed25519 signature over canonical unsigned JSON."""
    if not isinstance(fields, dict):
        raise TypeError("cairn fields must be a dict")
    c = dict(fields)
    c.setdefault("schema", CAIRN_SCHEMA)
    c["key"] = _pubkey_hex(key)
    unsigned = canonical(c)
    sig = key.sign(unsigned).hex()
    c["sig"] = sig
    if len(canonical(c)) > MAX_CAIRN_BYTES:
        raise ValueError(f"cairn exceeds {MAX_CAIRN_BYTES} canonical bytes")
    return c


def verify_cairn(cairn: dict) -> bool:
    """Return True iff the object is a well-formed, untampered signed cairn.

    Accepts both the v0.50 spec schema ``holo/cairn/1`` and the legacy
    ``qwg/cairn/1`` schema used by older transports.
    """
    if not isinstance(cairn, dict):
        return False
    if cairn.get("schema") not in ACCEPTED_SCHEMAS:
        return False
    if cairn.get("kind") not in KINDS:
        return False
    for fld in ("task", "prev", "body"):
        if not isinstance(cairn.get(fld), str) or not cairn.get(fld):
            return False
    if not isinstance(cairn.get("slot"), int) or isinstance(cairn.get("slot"), bool):
        return False
    key_hex = cairn.get("key")
    sig_hex = cairn.get("sig")
    if not isinstance(key_hex, str) or not isinstance(sig_hex, str):
        return False
    try:
        if len(key_hex) != 64 or len(sig_hex) != 128:
            return False
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(key_hex))
        body = {k: v for k, v in cairn.items() if k != "sig"}
        if len(canonical(cairn)) > MAX_CAIRN_BYTES:
            return False
        pub.verify(bytes.fromhex(sig_hex), canonical(body))
        return True
    except Exception:
        return False


def cairn_hash(cairn: dict) -> str:
    """Content hash of a signed cairn (includes schema/key/sig)."""
    return hashlib.sha256(canonical(cairn)).hexdigest()


def merkle_root(hashes) -> str:
    """Deterministic sorted/deduped pairwise Merkle root over hex leaves."""
    leaves = sorted({str(h) for h in hashes})
    if not leaves:
        return hashlib.sha256(b"").hexdigest()
    level = leaves
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(hashlib.sha256((left + right).encode("utf-8")).hexdigest())
        level = nxt
    return level[0]


def manifest_from_cairns(cairns) -> dict:
    """Pure order-independent manifest projection.

    Only a ``verify`` cairn from a distinct key makes a ``result`` trusted.
    Same inputs in any order (or deduped union) give the same manifest.
    """
    by_hash = {}
    for c in cairns:
        if verify_cairn(c):
            by_hash[cairn_hash(c)] = c
    hashes = sorted(by_hash)
    results = {}
    for h in hashes:
        c = by_hash[h]
        if c.get("kind") != "result":
            continue
        verifies = []
        for vh in hashes:
            v = by_hash[vh]
            if v.get("kind") == "verify" and v.get("prev") == h and v.get("key") != c.get("key"):
                score = v.get("score")
                if isinstance(score, dict):
                    score = score.get("value")
                verifies.append((vh, v.get("key"), score))
        scores = [s for _, _, s in verifies if isinstance(s, (int, float))]
        results[h] = {
            "trusted": bool(verifies),
            "worker": c.get("key"),
            "verified_by": sorted({k for _, k, _ in verifies}),
            "verify_hashes": [vh for vh, _, _ in verifies],
            "median_score": median(scores) if scores else None,
        }
    return {
        "schema": "holo/manifest/1",
        "cairn_hashes": hashes,
        "results": results,
        "counts": {
            "claim": sum(1 for h in hashes if by_hash[h].get("kind") == "claim"),
            "result": sum(1 for h in hashes if by_hash[h].get("kind") == "result"),
            "verify": sum(1 for h in hashes if by_hash[h].get("kind") == "verify"),
            "handoff": sum(1 for h in hashes if by_hash[h].get("kind") == "handoff"),
            "retract": sum(1 for h in hashes if by_hash[h].get("kind") == "retract"),
        },
        "merkle_root": merkle_root(hashes),
    }
