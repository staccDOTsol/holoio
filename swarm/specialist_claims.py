"""SPEC v0.31 specialist claims: one signed holo/cairn/1 claim per (base, family, seed); duplicates dropped."""
from __future__ import annotations
import hashlib, json
from .holo_cairn import canonical, sign_cairn, verify_cairn, cairn_hash

def claim_triple(base: str, family: str, seed: int) -> str:
    return hashlib.sha256(f"{base}|{family}|{int(seed)}".encode()).hexdigest()

def is_duplicate(existing_cairns: list[dict], base: str, family: str, seed: int) -> bool:
    target = claim_triple(base, family, seed)
    for c in existing_cairns:
        if c.get("kind") != "claim": continue
        if c.get("task") == target: return True
        # legacy/alternative: claim body carries triple in task; verified signature required
        if not verify_cairn(c): continue
    return False

def make_specialist_claim(base: str, family: str, seed: int, machine: str, key, slot: int, extra: dict | None = None) -> dict:
    payload = {"base": base, "family": family, "seed": int(seed), "machine": machine, "schema": "holoio/specialist_claim/1"}
    if extra: payload.update(extra)
    return sign_cairn({"kind": "claim", "task": claim_triple(base, family, seed), "prev": "0" * 64,
                       "slot": int(slot), "body": hashlib.sha256(canonical(payload)).hexdigest(), "lease": 150}, key)

def verify_specialist_claim(cairn: dict, base: str, family: str, seed: int) -> bool:
    return bool(verify_cairn(cairn) and cairn.get("kind") == "claim" and cairn.get("task") == claim_triple(base, family, seed))
