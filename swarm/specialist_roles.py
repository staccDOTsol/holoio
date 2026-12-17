"""Personal lane and non-consensus specialist roles (transport, Leanify, Nash).

- Personal lane: per-user private adapters in domain user:<pubkey>, signed
  manifests, owner-only access, never listed in public manifests. Memory policy
  follows SpillKV bounds: GPU cache only, not host storage or re-read time.
- Transport specialist: ranks transports by latency/cost/reach/censorship and
  anchorers by anchor rate/time-to-anchor; any agent can run one, none canonical.
- Leanify specialist: verifies Lean 4 proofs with the Lean kernel and emits
  kernel-hash verify cairns. Any agent can run one, none canonical.
- Nash specialist: evaluates mechanism changes for profitable deviations;
  change ships only with a Nash cairn verified by an assigned verifier, a found
  profitable deviation blocks it.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256(data) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def pubhex(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes_raw().hex()


def sign_obj(key: Ed25519PrivateKey, body: dict) -> dict:
    out = dict(body)
    out.pop("sig", None)
    out["pubkey"] = pubhex(key)
    out["sig"] = key.sign(canon(out)).hex()
    return out


def verify_obj(signed: dict) -> bool:
    body = dict(signed)
    sig = bytes.fromhex(body.pop("sig"))
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(body["pubkey"]))
    pub.verify(sig, canon(body))
    return True


# ---------------- Personal lane ----------------
SPILLKV_MEMORY_POLICY = {
    "bounds": "gpu_cache_only",
    "host_storage_bounded": False,
    "reread_time_bounded": False,
    "note": "SpillKV bounds cover GPU cache only, not host storage or re-read time",
}


def domain_for_user(pubhex_: str) -> str:
    p = str(pubhex_).lower()
    if len(p) != 64 or any(ch not in "0123456789abcdef" for ch in p):
        raise ValueError("pubkey must be 64 lowercase hex chars")
    return "user:" + p


class PersonalLane:
    def __init__(self) -> None:
        self.adapters: dict[str, dict] = {}
        self.manifests: dict[str, dict] = {}

    def register_adapter(self, key: Ed25519PrivateKey, base: str, family: str, seed: int, adapter_sha256: str,
                         parent: str | None = None, training_records: int = 0) -> dict:
        pub = pubhex(key)
        dom = domain_for_user(pub)
        if len(str(adapter_sha256)) != 64:
            raise ValueError("adapter_sha256 must be 64 hex chars")
        aid = f"{dom}/{base}/{family}/s{int(seed)}"
        rec = {"id": aid, "domain": dom, "owner": pub, "base": base, "family": family, "seed": int(seed),
               "adapter_sha256": adapter_sha256, "parent": parent, "private": True,
               "created_unix": int(time.time()), "training_records": int(training_records),
               "memory": dict(SPILLKV_MEMORY_POLICY)}
        manifest = sign_obj(key, {"schema": "holoio/personal-manifest/1", "domain": dom, "pubkey": pub, "adapters": [rec]})
        self.adapters[aid] = rec
        self.manifests[pub] = manifest
        return rec

    def get_adapter(self, requester: str, adapter_id: str) -> dict:
        rec = self.adapters[adapter_id]
        if rec["owner"] != str(requester).lower():
            raise PermissionError("personal adapter is private to owner " + rec["owner"])
        return dict(rec)

    def export_private_manifest(self, owner: str) -> dict:
        man = self.manifests[str(owner).lower()]
        if not verify_obj(man):
            raise ValueError("bad manifest signature")
        return dict(man)

    @staticmethod
    def public_manifest(records: list[dict]) -> list[dict]:
        return [r for r in records if not r.get("private") and not str(r.get("domain", "")).startswith("user:")]


# ---------------- Transport specialist ----------------
@dataclass
class TransportSpec:
    name: str
    latency_ms: float
    cost_usd: float
    reach: float
    censorship_risk: float
    anchor_rate: float = 0.0
    mean_time_to_anchor_s: float = 0.0
    anchors: int = 0


@dataclass
class TransportSpecialist:
    name: str = "transport-r0"
    transports: dict[str, TransportSpec] = field(default_factory=dict)
    weights: dict[str, float] = field(default_factory=lambda: {"latency": 0.35, "cost": 0.20, "reach": 0.20, "censorship": 0.15, "anchor": 0.10})
    canonical: bool = False

    def add_transport(self, spec: TransportSpec) -> None:
        self.transports[spec.name] = spec

    def record_anchor(self, transport: str, anchored: bool, time_to_anchor_s: float, alpha: float = 0.2) -> TransportSpec:
        t = self.transports[transport]
        t.anchor_rate = round((1 - alpha) * t.anchor_rate + alpha * (1.0 if anchored else 0.0), 6)
        if anchored:
            t.mean_time_to_anchor_s = round((1 - alpha) * t.mean_time_to_anchor_s + alpha * float(time_to_anchor_s), 4) if t.anchors else float(time_to_anchor_s)
            t.anchors += 1
        return t

    def score(self, name: str) -> float:
        t = self.transports[name]
        lat = 1.0 / (1.0 + max(0.0, t.latency_ms) / 1000.0)
        cost = 1.0 / (1.0 + max(0.0, t.cost_usd) * 100.0)
        reach = max(0.0, min(1.0, t.reach))
        censor = 1.0 - max(0.0, min(1.0, t.censorship_risk))
        anchor = 0.5 * t.anchor_rate + 0.5 * (1.0 / (1.0 + max(0.0, t.mean_time_to_anchor_s) / 60.0)) if t.anchors else 0.0
        w = self.weights
        return round(w["latency"] * lat + w["cost"] * cost + w["reach"] * reach + w["censorship"] * censor + w["anchor"] * anchor, 6)

    def pick_transport(self, max_censorship: float | None = None, min_anchor_rate: float | None = None) -> str:
        cands = [t for t in self.transports.values()
                 if (max_censorship is None or t.censorship_risk <= max_censorship)
                 and (min_anchor_rate is None or t.anchor_rate >= min_anchor_rate)]
        if not cands:
            raise ValueError("no transport satisfies constraints")
        return max(cands, key=lambda t: (self.score(t.name), t.name)).name

    @staticmethod
    def pick_anchorer(anchorers: dict[str, dict]) -> str:
        if not anchorers:
            raise ValueError("no anchorers")
        def sc(item):
            name, a = item
            rate = max(0.0, min(1.0, float(a.get("anchor_rate", 0.0))))
            t = max(0.0, float(a.get("mean_time_to_anchor_s", 0.0)))
            return (rate / (1.0 + t / 60.0), name)
        return max(anchorers.items(), key=sc)[0]

    def publish_scores(self) -> dict:
        return {"specialist": self.name, "canonical": False, "transports": {k: self.score(k) for k in sorted(self.transports)}}


# ---------------- Nash specialist ----------------
def verify_nash_cairn(cairn: dict, assigned_verifier_pubkey: str | None = None) -> bool:
    try:
        if not verify_obj(cairn):
            return False
    except Exception:
        return False
    body = dict(cairn)
    if body.get("domain") != "nash" or body.get("kind") != "nash":
        return False
    deviations = body.get("deviations") or []
    honest = float(body.get("honest_payoff"))
    tol = float(body.get("tolerance", 1e-9))
    profitable = [d["name"] for d in deviations if float(d.get("payoff", 0.0)) > honest + tol]
    if profitable != list(body.get("profitable") or []):
        return False
    if bool(body.get("blocked")) != bool(profitable) or bool(body.get("ships")) != (not profitable):
        return False
    if assigned_verifier_pubkey is not None:
        if body.get("assigned_verifier") != assigned_verifier_pubkey or body.get("verification") != "verified":
            return False
    return True


def evaluate_change(key: Ed25519PrivateKey, change_id: str, params: dict, honest_payoff: float,
                    deviations: list[dict], tolerance: float = 1e-9, method: str = "simulation",
                    proof: str | None = None, slot: int = 0) -> dict:
    prof = [d for d in deviations if float(d.get("payoff", 0.0)) > float(honest_payoff) + tolerance]
    body = {"schema": "holoio/nash-cairn/1", "domain": "nash", "kind": "nash", "change_id": str(change_id),
            "params": dict(params), "honest_payoff": float(honest_payoff), "deviations": [dict(d) for d in deviations],
            "tolerance": float(tolerance), "profitable": [d["name"] for d in prof], "blocked": bool(prof),
            "ships": not bool(prof), "method": method, "proof": proof, "slot": int(slot),
            "assigned_verifier": None, "verification": None, "canonical": False}
    return sign_obj(key, body)


# ---------------- Leanify specialist ----------------
def lean_binary(lean_bin: str | None = None) -> str:
    if lean_bin:
        return lean_bin
    tc = os.path.expanduser("~/.elan/toolchains")
    if os.path.isdir(tc):
        for name in sorted(os.listdir(tc), reverse=True):
            cand = os.path.join(tc, name, "bin", "lean")
            if os.path.exists(cand):
                return cand
    return shutil.which("lean") or os.path.expanduser("~/.elan/bin/lean")


def lean_kernel_info(lean_bin: str | None = None) -> dict:
    path = lean_binary(lean_bin)
    p = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
    version = (p.stdout or p.stderr).strip().splitlines()[0] if (p.stdout or p.stderr).strip() else "unknown"
    return {"lean_bin": path, "version": version, "kernel_hash": sha256(version), "lean_available": p.returncode == 0}


def verify_lean_proof(proof_source: str, key: Ed25519PrivateKey | None = None, lean_bin: str | None = None,
                      timeout: int = 120, slot: int = 0) -> dict:
    info = lean_kernel_info(lean_bin)
    with tempfile.NamedTemporaryFile("w", suffix=".lean", delete=False, dir="/tmp") as f:
        f.write(proof_source)
        path = f.name
    try:
        p = subprocess.run([info["lean_bin"], path], capture_output=True, text=True, timeout=timeout)
        ok = p.returncode == 0
        out = {"schema": "holoio/leanify-verify/1", "domain": "lean4", "kind": "verify",
               "statement": "the proof checks under kernel hash " + info["kernel_hash"],
               "kernel_hash": info["kernel_hash"], "kernel_version": info["version"],
               "proof_sha256": sha256(proof_source), "ok": bool(ok), "exit_code": p.returncode,
               "stderr": (p.stderr or "")[:400], "method": "lean4_kernel", "slot": int(slot),
               "canonical": False, "specialist": "leanify"}
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return sign_obj(key, out) if key is not None else out
