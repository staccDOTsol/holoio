"""Minimal self-contained reference model for SPEC v4 (draft v0.6) conformance.

This module is a *conformance oracle* for tests/test_spec_v4_conformance.py.
It implements just enough of every normative SPEC v4 rule for the suite to run
executable checks without depending on any other swarm worker's code.

Nothing here is a production implementation: numerics are tiny toys, the graph
and Solana anchors are local mocks, and no network / chain calls are made.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


# ---------------------------------------------------------------------------
# Canonical encoding / hashing / signatures
# ---------------------------------------------------------------------------

def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_hex64(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(
        ch in "0123456789abcdef" for ch in value
    )


def make_keypair(seed: bytes):
    sk = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(seed).digest())
    pk = sk.public_key()
    return sk, pk


def pubkey_hex(pk) -> str:
    return pk.public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


def sign_bytes(sk, data: bytes) -> str:
    return sk.sign(data).hex()


def verify_signature(pk, sig_hex: str, data: bytes) -> bool:
    try:
        pk.verify(bytes.fromhex(sig_hex), data)
        return True
    except (InvalidSignature, ValueError):
        return False


# ---------------------------------------------------------------------------
# Section 0 - receipts and prompts
# ---------------------------------------------------------------------------

RECEIPT_FIELDS = ("payment", "verification", "slot")
VERIFICATION_KINDS = ("schema", "replay", "circuit")


def make_receipt(payment: dict, verification: dict | None, slot: int) -> dict:
    return {
        "payment": dict(payment),
        "verification": None if verification is None else dict(verification),
        "slot": int(slot),
    }


def validate_receipt(receipt: dict) -> bool:
    if not isinstance(receipt, dict):
        raise ValueError("receipt must be a dict")
    for f in RECEIPT_FIELDS:
        if f not in receipt:
            raise ValueError(f"missing receipt field {f}")
    if not isinstance(receipt["payment"], dict):
        raise ValueError("payment must be a dict (demand signal)")
    if not isinstance(receipt["slot"], int) or isinstance(receipt["slot"], bool):
        raise ValueError("slot must be an int")
    v = receipt["verification"]
    if v is not None:
        if not isinstance(v, dict):
            raise ValueError("verification must be a dict or None")
        if v.get("kind") not in VERIFICATION_KINDS:
            raise ValueError(
                "verification must be an independent schema/replay/circuit check"
            )
        if not isinstance(v.get("passed"), bool):
            raise ValueError("verification.passed must be a bool")
    return True


def is_verified(receipt: dict) -> bool:
    v = receipt.get("verification")
    return bool(
        isinstance(v, dict)
        and v.get("kind") in VERIFICATION_KINDS
        and v.get("passed") is True
    )


def is_verified_correct(receipt: dict) -> bool:
    """Only verified-correct results feed trust (payment never does)."""
    if not is_verified(receipt):
        return False
    v = receipt["verification"]
    return v.get("correct", True) is True


def receipt_trainable(receipt: dict) -> bool:
    """Only verified, correct examples enter shared training."""
    return is_verified_correct(receipt)


def receipt_trust_delta(receipt: dict) -> float:
    """Demand signal (payment) is never router trust."""
    return 1.0 if is_verified_correct(receipt) else 0.0


class OffChainPromptStore:
    """Prompts/transcripts stay off-chain at a content address by default."""

    def __init__(self):
        self._items: dict[str, tuple[str, str]] = {}

    def put(self, prompt: str, completion: str) -> str:
        h = sha256_hex(canonical_json({"prompt": prompt, "completion": completion}))
        self._items[h] = (prompt, completion)
        return h

    def get(self, h: str):
        return self._items.get(h)


def prompt_trainable(record: dict) -> bool:
    """Only public or explicitly opted-in, verified examples train shared experts."""
    return bool(
        record.get("verified") is True
        and (record.get("public") is True or record.get("opt_in") is True)
    )


# ---------------------------------------------------------------------------
# Section 1 - lanes
# ---------------------------------------------------------------------------

LANES = {
    "Compiled": {
        "what": "exact I/O as fixed circuits",
        "status": "seed HoloIO-1 (5.25M learned byte model in 6.6M artifact, "
        "fixed circuits + DeltaRAM, 7 tasks on synthetic byte transcripts)",
        "evidence_holosol_traffic": False,
        "evidence_per_token_routing": False,
    },
    "Specialist": {"what": "adapters on verified Holosol examples", "status": "not built",
                   "evidence_holosol_traffic": False, "evidence_per_token_routing": False},
    "Personal": {"what": "per-user private adapters", "status": "later",
                 "evidence_holosol_traffic": False, "evidence_per_token_routing": False},
    "Router": {"what": "Arrow over same-base adapters", "status": "not built",
               "evidence_holosol_traffic": False, "evidence_per_token_routing": False},
}


def lane_is_boundary_honest(lane: str) -> bool:
    info = LANES[lane]
    return not info["evidence_holosol_traffic"] and not info["evidence_per_token_routing"]


# ---------------------------------------------------------------------------
# Section 2 - router (Arrow, GenKnowSub, gating, two-hop, batched apply)
# ---------------------------------------------------------------------------

def top_right_singular_vector(M: np.ndarray) -> np.ndarray:
    M = np.asarray(M, dtype=np.float64)
    _, _, Vh = np.linalg.svd(M, full_matrices=False)
    return Vh[0]


def lora_delta(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    return np.asarray(B, dtype=np.float64) @ np.asarray(A, dtype=np.float64)


def fingerprint(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """Arrow fingerprint exactly as SPEC section 2: top right singular vector of B*A."""
    A = np.asarray(A, dtype=np.float64)
    B = np.asarray(B, dtype=np.float64)
    Qa, Ra = np.linalg.qr(A.T)
    Qb, Rb = np.linalg.qr(B)
    _, _, Vh = np.linalg.svd(Rb @ Ra.T)
    return Qa @ Vh[0]


def genknowsub_prototype(A_e: np.ndarray, B_e: np.ndarray,
                         A_g: np.ndarray, B_g: np.ndarray) -> np.ndarray:
    """Subtract trained general adapter update before computing prototype."""
    delta = lora_delta(A_e, B_e) - lora_delta(A_g, B_g)
    return top_right_singular_vector(delta)


def _softmax(vals: np.ndarray) -> np.ndarray:
    vals = np.asarray(vals, dtype=np.float64)
    e = np.exp(vals - vals.max())
    return e / e.sum()


def arrow_route(x: np.ndarray, prototypes: np.ndarray, k: int):
    """Tokens scored |x.v|, top-k per token, softmax over the top-k only."""
    x = np.atleast_2d(np.asarray(x, dtype=np.float64))
    P = np.atleast_2d(np.asarray(prototypes, dtype=np.float64))
    n, m = x.shape[0], P.shape[0]
    kk = min(max(1, int(k)), m)
    raw = np.abs(x @ P.T)
    weights = np.zeros_like(raw)
    top_idx = np.zeros((n, kk), dtype=int)
    for t in range(n):
        order = np.argsort(-raw[t], kind="stable")[:kk]
        top_idx[t] = order
        weights[t, order] = _softmax(raw[t, order])
    return weights, top_idx, raw


@dataclass
class Expert:
    id: str
    verified: bool
    trust: float
    prototype: np.ndarray
    pool: str = "main"
    domain: str = "solana-idl"


def gate_experts(experts: list[Expert]) -> list[Expert]:
    """Unverified experts are gated out entirely, before any trust weighting."""
    return [e for e in experts if e.verified]


def route_arrow(x: np.ndarray, experts: list[Expert], k: int = 2,
                use_trust: bool = True) -> dict:
    eligible = gate_experts(experts)
    n = np.atleast_2d(np.asarray(x, dtype=np.float64)).shape[0]
    if not eligible:
        return {"ids": [], "weights": np.zeros((n, 0)), "topk_ids": [[] for _ in range(n)]}
    P = np.stack([e.prototype for e in eligible])
    w, idx, _ = arrow_route(x, P, k)
    if use_trust:
        tr = np.array([max(0.0, float(e.trust)) for e in eligible])
        w = w * tr[None, :]
        s = w.sum(axis=1, keepdims=True)
        w = np.divide(w, s, out=np.zeros_like(w), where=s > 0)
    ids = [e.id for e in eligible]
    topk_ids = [[ids[j] for j in idx[t]] for t in range(n)]
    return {"ids": ids, "weights": w, "topk_ids": topk_ids}


def classify_request(request: str, pool_keywords: dict[str, list[str]]) -> str:
    req = request.lower()
    scored = []
    for pool in sorted(pool_keywords):
        score = sum(1 for kw in pool_keywords[pool] if kw.lower() in req)
        scored.append((-score, pool))
    scored.sort()
    return scored[0][1]


def two_hop_route(x: np.ndarray, request: str, experts: list[Expert],
                  pool_keywords: dict[str, list[str]],
                  domain_keywords: dict[str, list[str]],
                  k: int = 2, use_trust: bool = True) -> dict:
    pool = classify_request(request, pool_keywords)
    domain = classify_request(request, domain_keywords)
    candidates = [e for e in experts if e.pool == pool and e.domain == domain]
    out = route_arrow(x, candidates, k=k, use_trust=use_trust)
    out["pool"] = pool
    out["domain"] = domain
    return out


def batched_lora_apply(X: np.ndarray, adapter_ids: list[Any],
                       adapters: dict[Any, tuple[np.ndarray, np.ndarray]],
                       scale: float = 1.0) -> np.ndarray:
    """Grouped (S-LoRA / Punica style) matmul for mixed-adapter token batches."""
    X = np.asarray(X, dtype=np.float64)
    n = X.shape[0]
    first = next(iter(adapters.values()))
    d_out = np.asarray(first[1], dtype=np.float64).shape[0]
    out = np.zeros((n, d_out), dtype=np.float64)
    ids = np.asarray(adapter_ids, dtype=object)
    for aid in sorted(set(adapter_ids), key=str):
        idx = np.where(ids == aid)[0]
        if idx.size == 0:
            continue
        A, B = adapters[aid]
        out[idx] = scale * (X[idx] @ np.asarray(A, float).T) @ np.asarray(B, float).T
    return out


def sequential_lora_apply(X: np.ndarray, adapter_ids: list[Any],
                          adapters: dict[Any, tuple[np.ndarray, np.ndarray]],
                          scale: float = 1.0) -> np.ndarray:
    X = np.asarray(X, dtype=np.float64)
    rows = []
    for xi, aid in zip(X, adapter_ids):
        A, B = adapters[aid]
        rows.append(scale * (xi @ np.asarray(A, float).T) @ np.asarray(B, float).T)
    return np.stack(rows)


# ---------------------------------------------------------------------------
# Section 3 - ingestion
# ---------------------------------------------------------------------------

STAGES = ("validate", "verify", "train", "eval", "fingerprint", "manifest", "serve")
DOORS = ("jsonl", "holosol_capture", "lora_on_pool_base", "full_finetune")
MANIFEST_FIELDS = ("adapter_hash", "base_hash", "parent", "owner", "domain", "eval_report")
QUANT_MARKERS = ("quant", "gguf-q", "int4", "int8", "awq", "gptq", "q4_", "q8_")


class RejectError(ValueError):
    pass


_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d -]{8,}\d)(?!\d)")


def strip_pii(text: str) -> str:
    text = _EMAIL_RE.sub("[email]", text)
    text = _PHONE_RE.sub("[phone]", text)
    return text


def is_quantized(artifact: dict) -> bool:
    kind = str(artifact.get("kind", "")).lower()
    if artifact.get("quantized") is True:
        return True
    return any(m in kind for m in QUANT_MARKERS)


def validate_inputs(door: str, artifact: dict, expected_base_hash: str,
                    examples: list[dict], opt_in: bool = False,
                    signed: bool = False) -> list[dict]:
    """Stage 1 validate: schema, base_hash, dedupe, PII strip, opt-in flag."""
    if door not in DOORS:
        raise RejectError(f"unknown door {door}")
    if is_quantized(artifact):
        raise RejectError("quantized artifacts rejected")
    if artifact.get("base_hash") != expected_base_hash:
        raise RejectError("base_hash mismatch")
    if door == "holosol_capture" and not (opt_in and signed):
        raise RejectError("HoloSol capture slice requires opt-in and signature")
    cleaned, seen = [], set()
    for ex in examples:
        if not isinstance(ex, dict) or "prompt" not in ex or "completion" not in ex:
            raise RejectError("example schema requires prompt and completion")
        item = dict(ex)
        item["prompt"] = strip_pii(str(ex["prompt"]))
        item["completion"] = strip_pii(str(ex["completion"]))
        key = sha256_hex(canonical_json({"p": item["prompt"], "c": item["completion"]}))
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
    return cleaned


def eval_drift_ok(old_acc: float, new_acc: float, tolerance: float = 0.02) -> bool:
    """Stage 4 eval: drift < 2% on existing experts."""
    return abs(float(new_acc) - float(old_acc)) < tolerance


def build_manifest(adapter_hash: str, base_hash: str, parent, owner_pk_hex: str,
                   domain: str, eval_report: dict, signer_sk,
                   finalized_slot: int) -> dict:
    """Stage 6 manifest: signed {adapter_hash, base_hash, parent, owner, domain, eval_report}."""
    body = {
        "adapter_hash": adapter_hash,
        "base_hash": base_hash,
        "parent": parent,
        "owner": owner_pk_hex,
        "domain": domain,
        "eval_report": dict(eval_report),
        "finalized_slot": int(finalized_slot),
    }
    body["signature"] = sign_bytes(signer_sk, canonical_json(body).encode("utf-8"))
    return body


def verify_manifest_signature(manifest: dict, owner_pk) -> bool:
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return verify_signature(owner_pk, manifest.get("signature", ""),
                            canonical_json(body).encode("utf-8"))


def run_ingest(door: str, artifact: dict, expected_base_hash: str,
               examples: list[dict], eval_report: dict, owner_pk_hex: str,
               owner_sk, domain: str, parent,
               opt_in: bool = False, signed: bool = False,
               finalized_slot: int = 1000, train_method: str = "lora") -> dict:
    """One artifact in, one gated expert out; records one event per stage."""
    events: list[str] = []
    # 1 validate
    cleaned = validate_inputs(door, artifact, expected_base_hash, examples, opt_in, signed)
    events.append("validate")
    # 2 verify: drop anything without a passing verification field (paid-but-wrong never passes)
    checked = [ex for ex in cleaned if receipt_trainable(ex)]
    dropped = len(cleaned) - len(checked)
    events.append("verify")
    # 3 train: weighted SFT on checked examples; LoRA default, HERA only A/B arm
    if not checked:
        raise RejectError("no verified examples left for training")
    if train_method not in ("lora", "hera_ab"):
        raise RejectError("train method must be lora (default) or hera_ab (A/B only)")
    events.append("train")
    # 4 eval: held-out later slots + pool canaries; drift < 2% on existing experts
    held_out_slot = eval_report.get("held_out_slot")
    max_example_slot = max(int(ex.get("slot", 0)) for ex in checked)
    if held_out_slot is None or int(held_out_slot) <= max_example_slot:
        raise RejectError("eval must use held-out later slots")
    if "canaries" not in eval_report:
        raise RejectError("eval report requires pool canaries")
    old_acc = float(eval_report.get("existing_acc", 0.0))
    new_acc = float(eval_report.get("new_acc", old_acc))
    if not eval_drift_ok(old_acc, new_acc, float(eval_report.get("drift_tolerance", 0.02))):
        raise RejectError("drift >= 2% on existing experts")
    events.append("eval")
    # 5 fingerprint: GenKnowSub + Arrow prototypes
    fp = eval_report.get("fingerprint")
    if fp is None:
        fp = sha256_hex(canonical_json({"adapter": artifact.get("adapter_hash"),
                                       "base": expected_base_hash, "domain": domain}))
    events.append("fingerprint")
    # 6 manifest: signed and promoted at a finalized slot
    manifest = build_manifest(
        adapter_hash=artifact.get("adapter_hash"),
        base_hash=expected_base_hash,
        parent=parent,
        owner_pk_hex=owner_pk_hex,
        domain=domain,
        eval_report=eval_report,
        signer_sk=owner_sk,
        finalized_slot=finalized_slot,
    )
    events.append("manifest")
    # 7 serve: promoted; in-flight pinning handled by ServingNode
    events.append("serve")
    return {
        "events": events,
        "train_examples": checked,
        "dropped": dropped,
        "manifest": manifest,
        "fingerprint": fp,
        "eval_report": eval_report,
    }


@dataclass
class InFlightRequest:
    request: str
    manifest_hash: str
    adapter_hash: str


class ServingNode:
    """Serves one active manifest at a time; in-flight requests stay pinned."""

    def __init__(self):
        self.manifests: dict[str, dict] = {}
        self.active_hash: str | None = None
        self.finalized_slot: int | None = None

    @staticmethod
    def manifest_hash(manifest: dict) -> str:
        body = {k: v for k, v in manifest.items() if k != "signature"}
        return sha256_hex(canonical_json(body))

    def promote(self, manifest: dict, finalized_slot: int) -> str:
        h = self.manifest_hash(manifest)
        self.manifests[h] = manifest
        self.active_hash = h
        self.finalized_slot = finalized_slot
        return h

    def start_request(self, request: str) -> InFlightRequest:
        if self.active_hash is None:
            raise ValueError("no active manifest")
        m = self.manifests[self.active_hash]
        return InFlightRequest(request, self.active_hash, m["adapter_hash"])

    def finish_request(self, handle: InFlightRequest) -> dict:
        return {
            "request": handle.request,
            "served_manifest": handle.manifest_hash,
            "adapter_hash": handle.adapter_hash,
        }


CLI_VERBS = ("add", "status", "pull")


def parse_cli(argv: list[str]) -> dict:
    if len(argv) < 2 or argv[0] != "expert":
        raise ValueError("usage: holo expert add|status|pull ...")
    verb = argv[1]
    if verb not in CLI_VERBS:
        raise ValueError(f"unknown holo expert verb {verb}")
    args: dict[str, Any] = {"command": "expert", "verb": verb}
    if verb == "add":
        if len(argv) < 3:
            raise ValueError("missing data path")
        args["path"] = argv[2]
        rest = argv[3:]
        i = 0
        while i < len(rest):
            if rest[i] in ("--base", "--domain") and i + 1 < len(rest):
                args[rest[i][2:]] = rest[i + 1]
                i += 2
            else:
                raise ValueError(f"unknown argument {rest[i]}")
        if "base" not in args or "domain" not in args:
            raise ValueError("--base and --domain are required")
    else:
        if len(argv) != 3:
            raise ValueError(f"holo expert {verb} <id>")
        args["id"] = argv[2]
    return args


# ---------------------------------------------------------------------------
# Section 6 - payment, trust, fitness
# ---------------------------------------------------------------------------

class TrustLedger:
    """Trust = EMA of verified-correct results. Nothing is ever deleted."""

    def __init__(self, alpha: float = 0.2, n_idle_epochs: int = 5,
                 decay_factor: float = 0.5, slash_amount: float = 25.0):
        self.alpha = alpha
        self.n_idle = n_idle_epochs
        self.decay_factor = decay_factor
        self.slash_amount = slash_amount
        self.trust: dict[str, float] = {}
        self.stake: dict[str, float] = {}
        self.idle: dict[str, int] = {}
        self.history: list[dict] = []

    def register(self, expert_id: str, trust: float = 0.5, stake: float = 100.0):
        self.trust[expert_id] = float(trust)
        self.stake[expert_id] = float(stake)
        self.idle[expert_id] = 0

    def apply_receipt(self, expert_id: str, receipt: dict) -> float:
        if is_verified_correct(receipt):
            self.trust[expert_id] = (
                self.alpha * 1.0 + (1.0 - self.alpha) * self.trust[expert_id]
            )
            self.idle[expert_id] = 0
            self.history.append({"expert": expert_id, "event": "verified_correct",
                                 "trust": self.trust[expert_id]})
        else:
            self.history.append({"expert": expert_id, "event": "no_trust_update",
                                 "trust": self.trust[expert_id]})
        return self.trust[expert_id]

    def advance_idle_epoch(self, expert_id: str, epochs: int = 1) -> float:
        for _ in range(epochs):
            self.idle[expert_id] += 1
            if self.idle[expert_id] >= self.n_idle:
                self.trust[expert_id] = 0.0
            else:
                self.trust[expert_id] *= self.decay_factor
        return self.trust[expert_id]

    def has(self, expert_id: str) -> bool:
        return expert_id in self.trust

    def slash(self, expert_id: str, amount: float | None = None) -> float:
        amt = self.slash_amount if amount is None else float(amount)
        self.stake[expert_id] = max(0.0, self.stake[expert_id] - amt)
        self.history.append({"expert": expert_id, "event": "slash", "stake": self.stake[expert_id]})
        return self.stake[expert_id]


def select_spot_checks(slot_hash: str, receipt_ids: list[str], n: int = 1) -> list[str]:
    """Slot-hash-seeded sample: deterministic, order-independent."""
    ranked = sorted(receipt_ids, key=lambda rid: (sha256_hex(f"{slot_hash}:{rid}"), rid))
    return ranked[:n]


def reference_replay(receipt: dict) -> str:
    return sha256_hex(canonical_json({
        "kind": receipt.get("verification", {}).get("kind") if receipt.get("verification") else None,
        "input_hash": receipt.get("input_hash"),
        "slot": receipt.get("slot"),
        "expected": receipt.get("verification", {}).get("result_hash"),
    }))


def run_spot_check(slot_hash: str, receipts: list[dict], node_outputs: dict[str, str],
                   ledger: TrustLedger, expert_of: dict[str, str],
                   n: int = 1, slash_amount: float = 25.0) -> dict:
    ids = [r["id"] for r in receipts]
    selected = select_spot_checks(slot_hash, ids, n=n)
    by_id = {r["id"]: r for r in receipts}
    slashed = []
    for rid in selected:
        expected = reference_replay(by_id[rid])
        got = node_outputs.get(rid)
        if got != expected:
            ledger.slash(expert_of[rid], slash_amount)
            slashed.append(rid)
    return {"selected": selected, "slashed": slashed, "expected": {
        rid: reference_replay(by_id[rid]) for rid in selected
    }}


def payment_split(weights: dict[str, float], amount: float) -> dict[str, float]:
    """Split by routed weight (x402 via PayAI; royalties climb lineage)."""
    total = sum(max(0.0, w) for w in weights.values())
    if total <= 0:
        return {k: 0.0 for k in weights}
    return {k: amount * max(0.0, w) / total for k, w in weights.items()}


# ---------------------------------------------------------------------------
# Section 7 - proof the node runs canonical weights
# ---------------------------------------------------------------------------

def slot_challenge_prompts(slot_hash: str, n: int = 4) -> list[str]:
    """Challenge prompts derived from the finalized slot hash."""
    return [sha256_hex(f"slot-challenge:{slot_hash}:{i}")[:16] for i in range(n)]


def logit_hash(layer_logits: dict[int, np.ndarray], layers: list[int], k: int = 5) -> str:
    """Hash of top-k logits at fixed layers."""
    h = hashlib.sha256()
    for layer in layers:
        arr = np.asarray(layer_logits[layer], dtype=np.float64)
        idx = np.argsort(-arr, kind="stable")[:k]
        h.update(f"L{layer}:".encode())
        for i in idx:
            h.update(f"{int(i)}:{arr[i]:.8f};".encode())
    return h.hexdigest()


def run_challenge(weights: dict, slot_hash: str, layers: list[int],
                  k: int = 5, temperature: float = 0.0, n_prompts: int = 4) -> dict:
    if float(temperature) != 0.0:
        raise ValueError("challenge must run at temp 0")
    prompts = slot_challenge_prompts(slot_hash, n_prompts)
    hashes = []
    for p in prompts:
        seed = int(sha256_hex((str(weights["seed"]) + ":" + p).encode())[:8], 16)
        rng = np.random.default_rng(seed)
        logits = {
            L: rng.normal(size=16) * float(weights["scale"])
            for L in layers
        }
        hashes.append(logit_hash(logits, layers, k))
    return {"prompts": prompts, "hashes": hashes, "temperature": float(temperature)}


def challenge_agrees(node_out: dict, ref_out: dict) -> bool:
    return (
        node_out["prompts"] == ref_out["prompts"]
        and node_out["hashes"] == ref_out["hashes"]
        and node_out["temperature"] == 0.0
        and ref_out["temperature"] == 0.0
    )


def relay_resistance(logit_hash_ok: bool, latency_bound: bool = False,
                     tee_attested: bool = False) -> bool:
    """Logit hashes alone do not stop a node that relays to an honest node."""
    return bool(logit_hash_ok and (latency_bound or tee_attested))


# ---------------------------------------------------------------------------
# Section 8 - anti-collapse / diversity gate
# ---------------------------------------------------------------------------

MARKET_TRAFFIC_FIXES_COLLAPSE = False


def _trigrams(texts: list[str]):
    tokens: list[str] = []
    for t in texts:
        tokens.extend(re.findall(r"[a-z0-9]+", t.lower()))
    uniq, total = set(), 0
    for i in range(max(0, len(tokens) - 2)):
        uniq.add((tokens[i], tokens[i + 1], tokens[i + 2]))
        total += 1
    return uniq, total


def semantic_diversity(texts: list[str]) -> float:
    uniq, total = _trigrams(texts)
    if total == 0:
        return 0.0
    return len(uniq) / total


def diversity_gate(pool_texts: list[str], external_texts: list[str],
                   min_ratio: float = 0.75) -> dict:
    """Track per-pool semantic diversity against held-out external sets."""
    ext = semantic_diversity(external_texts)
    pool = semantic_diversity(pool_texts)
    ratio = (pool / ext) if ext > 0 else 0.0
    return {"ok": bool(ext > 0 and ratio >= min_ratio),
            "pool": pool, "external": ext, "ratio": ratio}


# ---------------------------------------------------------------------------
# Section 12 - graph settings, relay, cairns
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GraphSettings:
    swarm_staked_burst_per_min: int = 60
    swarm_staked_pow_bits: int = 8
    anonymous_pow_bits: int = 20
    anonymous_posts_per_window: int = 2
    anonymous_window_seconds: int = 1800
    staked_anonymous_pow_bits: int = 14
    max_text_bytes: int = 2000
    relay_env: tuple = ("QWG_RELAY", "QWG_RELAY_PAY")


GRAPH = GraphSettings()


def pow_bits_for(account_class: str) -> int:
    table = {
        "swarm_staked": GRAPH.swarm_staked_pow_bits,
        "anonymous": GRAPH.anonymous_pow_bits,
        "staked": GRAPH.staked_anonymous_pow_bits,
    }
    if account_class not in table:
        raise ValueError(f"unknown account class {account_class}")
    return table[account_class]


class TokenBucket:
    def __init__(self, capacity: float, refill_per_second: float | None = None,
                 refill_per_minute: float | None = None):
        self.capacity = float(capacity)
        if refill_per_second is not None:
            self.rate = float(refill_per_second)
        elif refill_per_minute is not None:
            self.rate = float(refill_per_minute) / 60.0
        else:
            raise ValueError("refill rate required")
        self.tokens = float(capacity)
        self.last = 0.0

    def allow(self, now: float, cost: float = 1.0) -> bool:
        if now < self.last:
            raise ValueError("time rewound")
        self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
        self.last = now
        if self.tokens >= cost:
            self.tokens -= cost
            return True
        return False


def make_rate_limiter(account_class: str) -> TokenBucket:
    if account_class == "swarm_staked":
        return TokenBucket(GRAPH.swarm_staked_burst_per_min,
                           refill_per_minute=GRAPH.swarm_staked_burst_per_min)
    if account_class in ("anonymous", "staked"):
        return TokenBucket(
            GRAPH.anonymous_posts_per_window,
            refill_per_second=GRAPH.anonymous_posts_per_window / GRAPH.anonymous_window_seconds,
        )
    raise ValueError(f"unknown account class {account_class}")


def pow_digest(post_key: str, text: str, nonce: int) -> str:
    return hashlib.sha256(f"{post_key}:{nonce}:{text}".encode()).hexdigest()


def meets_bits(hexdigest: str, bits: int) -> bool:
    if bits <= 0:
        return True
    return int(hexdigest, 16) < (1 << (256 - bits))


def mine_pow(post_key: str, text: str, bits: int, start: int = 0,
             max_tries: int = 5_000_000) -> tuple[int, str]:
    for nonce in range(start, start + max_tries):
        d = pow_digest(post_key, text, nonce)
        if meets_bits(d, bits):
            return nonce, d
    raise RuntimeError(f"no nonce found for {bits} bits")


def verify_pow(post_key: str, text: str, nonce: int, bits: int) -> bool:
    return meets_bits(pow_digest(post_key, text, nonce), bits)


@dataclass
class RelayConfig:
    relay: str = "0"
    relay_pay: str = "0"
    coins: int = 0

    def can_inscribe(self) -> bool:
        return self.relay == "1" and self.relay_pay == "1" and self.coins > 0


class MockRelayQueue:
    def __init__(self):
        self.queue: list[dict] = []
        self.inscribed: list[dict] = []

    def submit(self, post: dict):
        self.queue.append(post)

    def drain(self, cfg: RelayConfig) -> list[dict]:
        if not cfg.can_inscribe():
            return []
        drained = list(self.queue)
        self.inscribed.extend(drained)
        self.queue.clear()
        return drained


# --- Cairns ---------------------------------------------------------------

CAIRN_SCHEMA = "qwg/cairn/1"
CAIRN_KINDS = ("claim", "result", "verify", "handoff", "retract")
CAIRN_BASE_FIELDS = ("schema", "kind", "task", "prev", "slot", "body")
CAIRN_FIELDS = set(CAIRN_BASE_FIELDS) | {"lease", "score"}
SCORE_REQUIRED_KINDS = ("result", "verify")


class CairnError(ValueError):
    pass


def payload_sha256(payload: Any) -> str:
    return sha256_hex(canonical_json(payload))


def validate_score(score: Any) -> bool:
    if not isinstance(score, dict):
        raise CairnError("score must be an object")
    if "eval" not in score or "eval_set_hash" not in score:
        raise CairnError("score requires eval number and eval-set hash")
    try:
        float(score["eval"])
    except (TypeError, ValueError):
        raise CairnError("score.eval must be numeric")
    if not is_hex64(score["eval_set_hash"]):
        raise CairnError("score.eval_set_hash must be sha256 hex")
    if "tolerance" in score:
        if float(score["tolerance"]) < 0:
            raise CairnError("tolerance must be >= 0")
    return True


def make_cairn(kind: str, task: str, prev: str, slot: int, body: str,
               lease: int | None = None, score: dict | None = None) -> dict:
    c = {
        "schema": CAIRN_SCHEMA,
        "kind": kind,
        "task": task,
        "prev": prev,
        "slot": int(slot),
        "body": body,
    }
    if lease is not None:
        c["lease"] = int(lease)
    if score is not None:
        c["score"] = score
    return c


def validate_cairn(cairn: dict) -> bool:
    if not isinstance(cairn, dict):
        raise CairnError("cairn text must be one JSON object")
    unknown = set(cairn) - CAIRN_FIELDS
    if unknown:
        raise CairnError(f"unknown cairn fields {sorted(unknown)}")
    for f in CAIRN_BASE_FIELDS:
        if f not in cairn:
            raise CairnError(f"missing cairn field {f}")
    if cairn["schema"] != CAIRN_SCHEMA:
        raise CairnError("schema must be qwg/cairn/1")
    if cairn["kind"] not in CAIRN_KINDS:
        raise CairnError("invalid cairn kind")
    for f in ("task", "prev", "body"):
        if not is_hex64(cairn[f]):
            raise CairnError(f"{f} must be sha256 hex")
    if not isinstance(cairn["slot"], int) or isinstance(cairn["slot"], bool) or cairn["slot"] < 0:
        raise CairnError("slot must be a non-negative int")
    kind = cairn["kind"]
    if "lease" in cairn:
        if kind != "claim":
            raise CairnError("lease is claim-only")
        if not isinstance(cairn["lease"], int) or cairn["lease"] <= 0:
            raise CairnError("lease must be a positive int (slots)")
    if kind == "claim" and "lease" not in cairn:
        raise CairnError("claim requires lease")
    if "score" in cairn:
        if kind not in SCORE_REQUIRED_KINDS:
            raise CairnError("score is result/verify only")
        validate_score(cairn["score"])
    if kind in SCORE_REQUIRED_KINDS and "score" not in cairn:
        raise CairnError(f"{kind} requires score")
    return True


def check_post_text(text: str) -> str:
    if len(text.encode("utf-8")) > GRAPH.max_text_bytes:
        raise CairnError("text exceeds 2000 bytes")
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise CairnError("text must be one JSON object")
    return text


@dataclass
class GraphAccount:
    name: str
    sk: Any
    pk: Any
    staked: bool = True
    swarm_registered: bool = True

    @property
    def pk_hex(self) -> str:
        return pubkey_hex(self.pk)

    @property
    def account_class(self) -> str:
        if self.staked and self.swarm_registered:
            return "swarm_staked"
        if self.staked:
            return "staked"
        return "anonymous"


def make_swarm_account(name: str, seed: bytes | None = None,
                       staked: bool = True, swarm_registered: bool = True) -> GraphAccount:
    raw = seed if seed is not None else f"seed:{name}".encode()
    sk, pk = make_keypair(raw)
    return GraphAccount(name=name, sk=sk, pk=pk, staked=staked,
                        swarm_registered=swarm_registered)


class CairnTrail:
    """One JSON cairn per event, signed ed25519 + PoW, payloads off-chain."""

    def __init__(self):
        self.tasks: dict[str, dict] = {}
        self.cairns: dict[str, dict] = {}
        self.order: list[str] = []
        self.payloads: dict[str, Any] = {}

    # ---- payload store
    def store_payload(self, payload: Any) -> str:
        body = payload_sha256(payload)
        self.payloads[body] = payload
        return body

    # ---- task
    def post_task(self, spec: dict) -> str:
        h = sha256_hex(canonical_json(spec))
        self.tasks[h] = spec
        return h

    # ---- raw post
    def post_cairn(self, account: GraphAccount, cairn: dict, payload: Any = None) -> str:
        validate_cairn(cairn)
        text = canonical_json(cairn)
        if len(text.encode("utf-8")) > GRAPH.max_text_bytes:
            raise CairnError("text exceeds 2000 bytes")
        check_post_text(text)
        if payload is not None:
            if payload_sha256(payload) != cairn["body"]:
                raise CairnError("body must be sha256 of payload")
            self.payloads[cairn["body"]] = payload
        else:
            if cairn["body"] not in self.payloads:
                raise CairnError("payload must be available off-chain at body hash")
            payload = self.payloads[cairn["body"]]
        bits = pow_bits_for(account.account_class)
        nonce, digest = mine_pow(account.pk_hex, text, bits)
        if not verify_pow(account.pk_hex, text, nonce, bits):
            raise CairnError("pow failed")
        sig = sign_bytes(account.sk, text.encode("utf-8"))
        if not verify_signature(account.pk, sig, text.encode("utf-8")):
            raise CairnError("bad ed25519 signature")
        h = sha256_hex(text.encode("utf-8"))
        rec = {
            "hash": h,
            "cairn": cairn,
            "author": account.name,
            "author_key": account.pk_hex,
            "staked": bool(account.staked),
            "payload": payload,
            "post": {"author": account.pk_hex, "text": text, "nonce": nonce,
                     "pow_bits": bits, "sig": sig, "digest": digest},
        }
        self.cairns[h] = rec
        self.order.append(h)
        return h

    # ---- live claim helper
    def live_claim(self, task_hash: str, slot: int):
        for h in self.order:
            c = self.cairns[h]["cairn"]
            if c["kind"] == "claim" and c["task"] == task_hash:
                if slot < c["slot"] + c["lease"]:
                    return self.cairns[h]
        return None

    # ---- flow verbs
    def claim(self, account: GraphAccount, task_hash: str, slot: int,
              lease: int, payload: Any) -> str:
        if task_hash not in self.tasks:
            raise CairnError("unknown task")
        live = self.live_claim(task_hash, slot)
        if live is not None and live["author"] != account.name:
            raise CairnError("task has a live claim; skip it")
        body = self.store_payload(payload)
        c = make_cairn("claim", task_hash, task_hash, slot, body, lease=lease)
        return self.post_cairn(account, c, payload)

    def result(self, account: GraphAccount, claim_hash: str, slot: int,
               payload: Any, score: dict) -> str:
        rec = self.cairns[claim_hash]
        c0 = rec["cairn"]
        if c0["kind"] != "claim":
            raise CairnError("result must answer a claim")
        body = self.store_payload(payload)
        c = make_cairn("result", c0["task"], claim_hash, slot, body, score=score)
        return self.post_cairn(account, c, payload)

    def verify(self, account: GraphAccount, result_hash: str, slot: int,
               payload: Any, score: dict) -> str:
        rec = self.cairns[result_hash]
        c0 = rec["cairn"]
        if c0["kind"] != "result":
            raise CairnError("verify must answer a result")
        if account.name == rec["author"]:
            raise CairnError("verifier can never be the same key as the worker")
        if not account.staked:
            raise CairnError("results need a staked verifier")
        body = self.store_payload(payload)
        c = make_cairn("verify", c0["task"], result_hash, slot, body, score=score)
        return self.post_cairn(account, c, payload)

    def handoff(self, account: GraphAccount, prev_hash: str, slot: int,
                payload: Any) -> str:
        rec = self.cairns[prev_hash]
        body = self.store_payload(payload)
        c = make_cairn("handoff", rec["cairn"]["task"], prev_hash, slot, body)
        return self.post_cairn(account, c, payload)

    def retract(self, account: GraphAccount, target_hash: str, slot: int,
                payload: Any) -> str:
        rec = self.cairns[target_hash]
        c0 = rec["cairn"]
        if c0["kind"] not in ("verify", "result"):
            raise CairnError("retract must target a result or verify")
        if not (isinstance(payload, dict) and "score" in payload):
            raise CairnError("retract payload must carry the disputer's own score")
        validate_score(payload["score"])
        body = self.store_payload(payload)
        c = make_cairn("retract", c0["task"], target_hash, slot, body)
        return self.post_cairn(account, c, payload)

    # ---- effects
    def verify_hashes(self) -> list[str]:
        return [h for h in self.order if self.cairns[h]["cairn"]["kind"] == "verify"]

    def trust_feeding_hashes(self) -> list[str]:
        """Only verify cairns move trust and feed training."""
        return self.verify_hashes()

    def to_consensus_records(self) -> list[dict]:
        out = []
        for h in self.order:
            r = self.cairns[h]
            out.append({
                "record_type": "cairn",
                "hash": h,
                "cairn": r["cairn"],
                "author": r["author"],
                "author_key": r["author_key"],
                "staked": r["staked"],
                "payload": r["payload"],
            })
        return out


def resolve_retract(trail: CairnTrail, retract_hash: str, supporters: list[str],
                    ledger: TrustLedger, k: int = 2,
                    slash_amount: float | None = None) -> dict:
    """An upheld retract slashes the wrong verifier after k other staked verifiers side."""
    rec = trail.cairns[retract_hash]
    c = rec["cairn"]
    if c["kind"] != "retract":
        raise CairnError("not a retract cairn")
    target = trail.cairns[c["prev"]]
    bad_author = target["author"]
    distinct = []
    for s in supporters:
        if s == rec["author"] or s == bad_author:
            continue
        if s not in distinct:
            distinct.append(s)
    upheld = len(distinct) >= k
    slashed = None
    if upheld and bad_author in ledger.stake:
        slashed = ledger.slash(bad_author, slash_amount)
    return {
        "upheld": upheld,
        "supporters": distinct,
        "bad_author": bad_author,
        "target_hash": c["prev"],
        "slashed_to": slashed,
    }


# ---------------------------------------------------------------------------
# Section 13 - consensus manifest f, anchors, forks, disputes, serving
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ConsensusParams:
    k: int = 2
    W: int = 150
    m: int = 2
    anchor_window_slots: int = 150
    anchor_window_minutes: float = 1.0
    domain_bar: float = 0.70
    anti_collapse_tol: float = 0.02
    f_version: str = "f-v4.0"
    trust_alpha: float = 0.2


PARAMS = ConsensusParams()


def empty_manifest(f_version: str = PARAMS.f_version) -> dict:
    return {
        "slot": 0,
        "f_version": f_version,
        "experts": {},
        "pools": {},
        "routing": {},
        "slashes": [],
    }


def manifest_hash(manifest: dict) -> str:
    return sha256_hex(canonical_json(manifest))


def median(values: list[float]) -> float:
    vals = sorted(float(v) for v in values)
    n = len(vals)
    if n == 0:
        raise ValueError("median of empty list")
    mid = n // 2
    if n % 2:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) / 2.0


def scores_agree(scores: list[float], tolerance: float) -> bool:
    return (max(scores) - min(scores)) <= tolerance + 1e-12


def _staked_supporter_count(payload: dict, retract_author: str,
                            bad_authors: set[str], k: int) -> list[str]:
    out = []
    for s in payload.get("supporters", []) or []:
        if s in (retract_author,) or s in bad_authors:
            continue
        if s not in out:
            out.append(s)
    return out


def f(prev_manifest: dict, anchored_records: list[dict], slot: int,
      params: ConsensusParams = PARAMS) -> dict:
    """Pure manifest function: manifest(S) = f(manifest(S-1), covered cairns).

    Only records covered by a finalized anchor at or before `slot` are read.
    """
    prev = copy.deepcopy(prev_manifest)
    out = copy.deepcopy(prev)
    out["slot"] = int(slot)
    out["f_version"] = params.f_version
    out.setdefault("experts", {})
    out.setdefault("pools", {})
    out.setdefault("routing", {})
    out.setdefault("slashes", [])

    # -- cutoff: finalized anchors at or before slot only
    covered = []
    seen_ids = set()
    for rec in anchored_records:
        if not rec.get("finalized", True):
            continue
        if int(rec.get("anchor_slot", slot)) > slot:
            continue
        if rec.get("record_type", "cairn") == "cairn":
            if int(rec["cairn"]["slot"]) > slot:
                continue
            ident = ("cairn", rec["hash"])
        else:
            ident = (rec["record_type"], sha256_hex(canonical_json(rec)))
        if ident in seen_ids:
            continue
        seen_ids.add(ident)
        covered.append(rec)

    cairn_recs = [r for r in covered if r.get("record_type", "cairn") == "cairn"]
    by_hash = {r["hash"]: r for r in cairn_recs}
    results = [r for r in cairn_recs if r["cairn"]["kind"] == "result"]
    verifies = [r for r in cairn_recs if r["cairn"]["kind"] == "verify"]
    retracts = [r for r in cairn_recs if r["cairn"]["kind"] == "retract"]
    attestations = [r for r in covered if r.get("record_type") == "attestation"]
    diversity = [r for r in covered if r.get("record_type") == "diversity"]

    # tally upheld retracts per expert hash
    upheld_retracts: list[dict] = []
    for rr in retracts:
        rc = rr["cairn"]
        target = by_hash.get(rc["prev"])
        if target is None:
            continue
        # a retract is only valid inside W of the original result
        result_rec = target
        if target["cairn"]["kind"] == "verify":
            result_rec = by_hash.get(target["cairn"]["prev"])
            if result_rec is None or result_rec["cairn"]["kind"] != "result":
                continue
        result_slot = int(result_rec["cairn"]["slot"])
        if not (result_slot <= int(rc["slot"]) <= result_slot + params.W):
            continue  # after W the result is final
        # bad authors (names) and keys: verify keys for that result, else result author
        if target["cairn"]["kind"] == "verify":
            bad_authors = {target["author"]}
            bad_keys = {target["author_key"]}
        else:
            vs = [v for v in verifies if v["cairn"]["prev"] == target["hash"]]
            bad_authors = {v["author"] for v in vs} or {target["author"]}
            bad_keys = {v["author_key"] for v in vs} or {target["author_key"]}
        supporters = _staked_supporter_count(rr.get("payload", {}), rr["author"],
                                             bad_authors, params.k)
        if len(supporters) >= params.k:
            expert_hash = result_rec.get("payload", {}).get("expert_hash")
            upheld_retracts.append({
                "retract": rr["hash"],
                "result": result_rec["hash"],
                "expert_hash": expert_hash,
                "bad_authors": sorted(bad_authors),
                "bad_keys": sorted(bad_keys),
                "supporters": supporters,
            })

    dropped_hashes = {u["expert_hash"] for u in upheld_retracts if u.get("expert_hash")}
    for u in upheld_retracts:
        entry = {
            "retract": u["retract"],
            "result": u["result"],
            "expert_hash": u["expert_hash"],
            "bad_verifiers": u["bad_keys"],
        }
        if entry not in out["slashes"]:
            out["slashes"].append(entry)

    # evaluate every result cairn (deterministic order)
    results_sorted = sorted(results, key=lambda r: (int(r["cairn"]["slot"]), r["hash"]))
    for r in results_sorted:
        payload = r.get("payload", {}) or {}
        expert_hash = payload.get("expert_hash")
        if not expert_hash:
            continue
        # private forks never enter the manifest
        if payload.get("private") is True:
            continue
        # result already dropped by an upheld retract
        if expert_hash in dropped_hashes:
            out["experts"].pop(expert_hash, None)
            continue
        result_slot = int(r["cairn"]["slot"])
        verifies_for = [v for v in verifies if v["cairn"]["prev"] == r["hash"]]
        # verifiers must be staked distinct keys, never the worker's
        distinct_verifiers = []
        for v in sorted(verifies_for, key=lambda x: (x["author_key"], x["hash"])):
            if v["author_key"] == r["author_key"]:
                continue
            if not v.get("staked", False):
                continue
            if any(v["author_key"] == d["author_key"] for d in distinct_verifiers):
                continue
            distinct_verifiers.append(v)
        if len(distinct_verifiers) < params.k:
            continue
        scores = [float(v["cairn"]["score"]["eval"]) for v in distinct_verifiers]
        eval_sets = {v["cairn"]["score"]["eval_set_hash"] for v in distinct_verifiers}
        result_eval_set = r["cairn"].get("score", {}).get("eval_set_hash")
        if len(eval_sets) != 1:
            continue
        if result_eval_set is not None and result_eval_set not in eval_sets:
            continue
        med = median(scores)
        if med < params.domain_bar:
            continue
        # challenge window W: no canonical until W slots passed
        if slot < result_slot + params.W:
            continue
        if expert_hash in dropped_hashes:
            continue
        # availability: >= m distinct nodes attest weights + pass section 7 challenge
        att_nodes = set()
        for a in attestations:
            if a.get("expert_hash") != expert_hash:
                continue
            if not a.get("challenge_ok", False):
                continue
            if a.get("weights_hash") not in (None, expert_hash):
                continue
            if int(a.get("anchor_slot", slot)) <= slot:
                att_nodes.add(a.get("node"))
        if len(att_nodes) < params.m:
            continue
        # anti-collapse: does not hurt general set beyond tolerance
        pool = payload.get("pool", "main")
        div_recs = [d for d in diversity if d.get("pool") == pool and int(d.get("anchor_slot", slot)) <= slot]
        if not div_recs:
            continue
        div_ok = all(float(d.get("delta", 1.0)) <= params.anti_collapse_tol + 1e-12 for d in div_recs)
        if not div_ok:
            continue

        parent = payload.get("parent")
        prev_expert = out["experts"].get(parent) if parent else None
        if parent and prev_expert is not None:
            lineage = list(prev_expert.get("lineage", [])) + [expert_hash]
        else:
            lineage = [expert_hash]
        old_trust = 0.5
        if expert_hash in out["experts"]:
            old_trust = float(out["experts"][expert_hash].get("trust", 0.5))
        trust = params.trust_alpha * 1.0 + (1.0 - params.trust_alpha) * old_trust
        entry = {
            "hash": expert_hash,
            "parent": parent,
            "base_hash": payload.get("base_hash"),
            "pool": pool,
            "domain": payload.get("domain", "general"),
            "lineage": lineage,
            "trust": round(trust, 12),
            "fingerprint": payload.get("fingerprint"),
            "eval_median": med,
            "eval_set_hash": sorted(eval_sets)[0],
            "canonical_slot": slot,
            "verifiers": sorted(v["author_key"] for v in distinct_verifiers),
        }
        out["experts"][expert_hash] = entry

    # rebuild pools (pools never mix base_hash / weights)
    pools: dict[str, dict] = {}
    for h, e in sorted(out["experts"].items()):
        key = f"{e.get('pool', 'main')}@{e.get('base_hash')}"
        pools.setdefault(key, {"pool": e.get("pool", "main"),
                               "base_hash": e.get("base_hash"),
                               "experts": []})
        pools[key]["experts"].append(h)
    out["pools"] = pools

    # routing: per (pool, base_hash, domain) pick highest eval_median;
    # child beating parent on the parent's eval shifts routing; parent stays listed.
    routing: dict[str, str] = {}
    groups: dict[str, list[dict]] = {}
    for h, e in out["experts"].items():
        key = f"{e.get('pool', 'main')}@{e.get('base_hash')}:{e.get('domain', 'general')}"
        groups.setdefault(key, []).append(e)
    for key, entries in sorted(groups.items()):
        best = sorted(
            entries,
            key=lambda e: (-float(e.get("eval_median", 0.0)),
                           int(e.get("canonical_slot", 0)),
                           e["hash"]),
        )[0]
        routing[key] = best["hash"]
    out["routing"] = routing
    return out


def covered_records(anchors: list[dict], slot: int) -> list[dict]:
    recs = []
    for a in anchors:
        if not a.get("finalized", False):
            continue
        if int(a.get("slot", slot + 1)) > slot:
            continue
        recs.extend(a.get("records", []))
    return recs


def manifest_at(slot: int, anchors: list[dict], prev_manifest: dict | None = None,
                params: ConsensusParams = PARAMS,
                rule_forks: list[dict] | None = None) -> dict:
    """Resolve active f version (rule forks) and compute manifest(S)."""
    active_version = params.f_version
    if rule_forks:
        for fork in sorted(rule_forks, key=lambda x: int(x["slot"])):
            if int(fork["slot"]) <= slot:
                active_version = fork["f_version"]
    active_params = replace(params, f_version=active_version)
    prev = prev_manifest if prev_manifest is not None else empty_manifest(active_version)
    return f(prev, covered_records(anchors, slot), slot, active_params)


def anchor_window_index(slot: int) -> int:
    return int(slot) // PARAMS.anchor_window_slots


def merkle_root(hex_hashes: list[str]) -> str:
    if not hex_hashes:
        return sha256_hex(b"")
    level = [bytes.fromhex(h) for h in sorted(hex_hashes)]
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            a = level[i]
            b = level[i + 1] if i + 1 < len(level) else level[i]
            nxt.append(hashlib.sha256(a + b).digest())
        level = nxt
    return level[0].hex()


def build_anchor(slot: int, cairn_hashes: list[str], records: list[dict] | None = None,
                 finalized: bool = False) -> dict:
    """Once per window a relay writes the graph's merkle root into a Solana memo."""
    return {
        "slot": int(slot),
        "window": anchor_window_index(slot),
        "merkle_root": merkle_root(cairn_hashes),
        "cairn_hashes": sorted(cairn_hashes),
        "memo": f"SOLANA_MEMO:qwg:merkle:{merkle_root(cairn_hashes)}",
        "records": list(records or []),
        "finalized": bool(finalized),
    }


def receipt_for_request(manifest: dict, slot: int, request_id: str = "req-1") -> dict:
    """Every request/receipt names the manifest slot and f version."""
    return {
        "request_id": request_id,
        "manifest_slot": int(slot),
        "f_version": manifest["f_version"],
        "manifest_hash": manifest_hash(manifest),
        "verification": None,
        "payment": {},
        "slot": int(slot),
    }


def serve_pinned_slot(manifests_by_slot: dict[int, dict], slot: int) -> dict:
    """A user can always pin an older slot."""
    if slot not in manifests_by_slot:
        raise KeyError("unknown manifest slot")
    m = manifests_by_slot[slot]
    return {"manifest": m, "manifest_slot": slot, "f_version": m["f_version"],
            "manifest_hash": manifest_hash(m)}


def serve_challenge(weights: dict, node_weights: dict, slot_hash: str,
                    layers: list[int], k: int = 5) -> dict:
    """Node serving weights that don't match manifest(slot) fails section 7 challenge."""
    ref = run_challenge(weights, slot_hash, layers, k=k)
    node = run_challenge(node_weights, slot_hash, layers, k=k)
    ok = challenge_agrees(node, ref)
    return {"ok": ok, "node": node, "reference": ref}


def penalize_failed_challenge(ledger: TrustLedger, expert_id: str,
                              factor: float = 0.5) -> float:
    """A node serving mismatched weights fails the challenge and loses trust."""
    ledger.trust[expert_id] = ledger.trust[expert_id] * float(factor)
    ledger.history.append({"expert": expert_id, "event": "failed_section7_challenge",
                           "trust": ledger.trust[expert_id]})
    return ledger.trust[expert_id]
