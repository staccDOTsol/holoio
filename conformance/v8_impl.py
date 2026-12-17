"""Minimal self-contained reference oracle for SPEC v0.8 conformance (w32).

This module is a *conformance oracle* for tests/test_spec_v8_conformance.py.
It implements just enough of every new SPEC v0.8 normative rule for the suite
to run executable checks independently of any other swarm worker's code.

Nothing here is production code: vectors are tiny, the graph / Solana anchors
and the VRF are local deterministic mocks, and no network / chain calls are
made.  The model is deterministic and dependency-light (stdlib + cryptography
ed25519, both present in /Users/stacc/holoio/.venv).
"""
from __future__ import annotations

import copy
import hashlib
import json
from fractions import Fraction
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


# ---------------------------------------------------------------------------
# Canonical encoding / hashing / ed25519 signatures
# ---------------------------------------------------------------------------

def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


class Key:
    """Deterministic ed25519 key derived from a seed string."""

    def __init__(self, seed: str):
        self._sk = Ed25519PrivateKey.from_private_bytes(
            hashlib.sha256(seed.encode("utf-8")).digest()
        )
        self.pk_hex = self._sk.public_key().public_bytes(
            Encoding.Raw, PublicFormat.Raw
        ).hex()

    def sign(self, data: bytes) -> str:
        return self._sk.sign(data).hex()


def verify_signature(pk_hex: str, sig_hex: str, data: bytes) -> bool:
    try:
        pk = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pk_hex))
        pk.verify(bytes.fromhex(sig_hex), data)
        return True
    except (InvalidSignature, ValueError):
        return False


# ---------------------------------------------------------------------------
# Section 2.1 / 2.3 / 2.9 - Arrow prototypes, fixed point, global hop
# ---------------------------------------------------------------------------

SCORE_MAX = 32767
DECILE = 3277          # one score decile in int16 cosine units
LAMBDA_DECILES_PER_100MS = 1.0  # 100 ms RTT costs one score decile (SPEC 2.8)
K_EXPERTS_DEFAULT = 2
CHUNKS_DEFAULT = 2
LAYERS_DEFAULT = 3


def l2_normalize(vec: list[float]) -> list[float]:
    norm = sum(float(x) * float(x) for x in vec) ** 0.5
    if norm == 0.0:
        return [0.0 for _ in vec]
    return [float(x) / norm for x in vec]


def int16_cosine(a: list[float], b: list[float]) -> int:
    na, nb = l2_normalize(a), l2_normalize(b)
    dot = sum(x * y for x, y in zip(na, nb))
    dot = max(-1.0, min(1.0, dot))
    return int(round(dot * SCORE_MAX))


def make_manifest(
    slot: int,
    experts: dict[str, dict],
    nodes: dict[str, dict],
    pool: str = "main",
    f_version: str = "f-v4.0",
) -> dict:
    """Public manifest(slot): prototypes, nodes, RTTs, owners, f version."""
    return {
        "slot": int(slot),
        "pool": pool,
        "f_version": f_version,
        "experts": copy.deepcopy(experts),
        "nodes": copy.deepcopy(nodes),
    }


def manifest_hash(manifest: dict) -> str:
    return sha256_hex(canonical_json(manifest))


def score_prompt(prompt_vec: list[float], manifest: dict) -> dict[str, int]:
    """Fixed-point int16 cosine of the prompt against every public prototype."""
    return {
        eid: int16_cosine(prompt_vec, expert["prototype"])
        for eid, expert in manifest["experts"].items()
    }


def node_adjusted_score(node: dict, scores: dict[str, int]) -> int | None:
    """Coverage-weighted node score minus latency penalty lambda * RTT."""
    adapters = sorted(e for e in node["adapters"] if e in scores)
    if not adapters:
        return None
    raw = int(round(sum(scores[e] for e in adapters) / len(adapters)))
    # lambda tuned so 100 ms RTT costs one score decile (SPEC 2.1 / 2.8).
    penalty = int(round(node["rtt_ms"] * (DECILE * LAMBDA_DECILES_PER_100MS) / 100.0))
    return raw - penalty


def route(
    slot: int,
    prompt_vec: list[float],
    manifest: dict,
    k_experts: int = K_EXPERTS_DEFAULT,
) -> dict:
    """Pure function route(slot, prompt, prototypes(manifest(slot))).

    Deterministic under dict/list ordering: nodes and experts are sorted, ties
    broken by expert hash (SPEC 2.3).  Returns the client-side global hop:
    pool, node, eligible expert set, scores and manifest commitment.
    """
    if int(slot) != int(manifest["slot"]):
        raise ValueError("manifest slot mismatch")
    scores = score_prompt(prompt_vec, manifest)
    board: list[tuple[str, int]] = []
    for nid in sorted(manifest["nodes"]):
        adj = node_adjusted_score(manifest["nodes"][nid], scores)
        if adj is not None:
            board.append((nid, adj))
    if not board:
        raise ValueError("no eligible node in manifest")
    best_node, _best_adj = min(board, key=lambda kv: (-kv[1], kv[0]))
    adapters = [
        e for e in manifest["nodes"][best_node]["adapters"] if e in scores
    ]
    ranked = sorted(adapters, key=lambda e: (-scores[e], e))
    k = max(1, min(int(k_experts), len(ranked)))
    expert_set = ranked[:k]
    return {
        "slot": int(slot),
        "f_version": manifest["f_version"],
        "pool": manifest["pool"],
        "node": best_node,
        "expert_set": expert_set,
        "scores": scores,
        "node_adjusted": {nid: adj for nid, adj in board},
        "manifest_hash": manifest_hash(manifest),
    }


def local_route_token(
    token_scores: dict[str, int],
    incumbent: str | None,
    epsilon: int,
    resident: set[str],
) -> str:
    """Per-token local Arrow over resident adapters only (SPEC 2.1 / 2.3).

    Non-resident experts are masked; ties break by expert hash (sorted id);
    hysteresis keeps incumbent until challenger beats it by at least epsilon.
    """
    cands = [(e, s) for e, s in token_scores.items() if e in resident]
    if not cands:
        raise ValueError("no resident adapters")
    best = min(cands, key=lambda kv: (-kv[1], kv[0]))[0]
    if incumbent is None or incumbent not in resident:
        return best
    if best == incumbent:
        return incumbent
    if token_scores[best] - token_scores[incumbent] >= int(epsilon):
        return best
    return incumbent


def build_request(
    client_key: Key,
    slot: int,
    prompt_vec: list[float],
    manifest: dict,
    request_id: str,
    domain: str,
) -> dict:
    """Client SDK computes the global hop and signs it into the request."""
    hop = route(slot, prompt_vec, manifest)
    payload = {
        "request_id": request_id,
        "slot": int(slot),
        "domain": domain,
        "prompt": list(prompt_vec),
        "hop": hop,
    }
    data = canonical_json(payload).encode("utf-8")
    return {
        "payload": payload,
        "client_pk": client_key.pk_hex,
        "signature": client_key.sign(data),
    }


def validate_request_at_node(request: dict, manifest: dict) -> dict:
    """Node-side check (SPEC 2.9.1): signature + pure route, no discretion.

    The node cannot swap the pool, node or eligible expert set: even a validly
    signed request whose hop differs from route(slot,prompt,manifest) is
    rejected, and a tampered payload breaks the client signature.
    """
    payload = request["payload"]
    data = canonical_json(payload).encode("utf-8")
    if not verify_signature(request["client_pk"], request["signature"], data):
        raise ValueError("invalid client signature on signed global hop")
    expected = route(payload["slot"], payload["prompt"], manifest)
    if canonical_json(payload["hop"]) != canonical_json(expected):
        raise ValueError(
            "hop mismatch: node has no discretion over eligible experts"
        )
    return expected


def assert_served_expert_in_hop(hop: dict, served_expert: str) -> bool:
    if served_expert not in hop["expert_set"]:
        raise ValueError(
            f"served expert {served_expert} not in signed eligible set "
            f"{hop['expert_set']}"
        )
    return True


# ---------------------------------------------------------------------------
# Section 2.9.2 / 2.3 - router trace hash, receipts, cairn merkle batches
# ---------------------------------------------------------------------------

def canonical_trace(
    slot: int,
    prompt_vec: list[float],
    manifest: dict,
    n_chunks: int = CHUNKS_DEFAULT,
    n_layers: int = LAYERS_DEFAULT,
) -> list[dict]:
    """Deterministic per-chunk, per-layer local picks and weights (fixed point)."""
    hop = route(slot, prompt_vec, manifest)
    experts = list(hop["expert_set"])
    scores = hop["scores"]
    picks: list[dict] = []
    for c in range(n_chunks):
        for layer in range(n_layers):
            e = experts[(c + layer) % len(experts)]
            s = int(scores[e])
            w = max(1, min(SCORE_MAX, (s + SCORE_MAX) // 2 + 1))
            picks.append({"chunk": c, "layer": layer, "expert": e, "weight": w})
    return picks


def trace_hash(trace: list[dict]) -> str:
    return sha256_hex(canonical_json(trace))


def reference_output_hash(
    slot: int,
    prompt_vec: list[float],
    manifest: dict,
    trace: list[dict] | None = None,
    expert_set: list[str] | None = None,
) -> str:
    hop = route(slot, prompt_vec, manifest)
    tr = canonical_trace(slot, prompt_vec, manifest) if trace is None else trace
    exps = hop["expert_set"] if expert_set is None else list(expert_set)
    body = {
        "domain": "holoio-out-v8",
        "slot": int(slot),
        "manifest_hash": manifest_hash(manifest),
        "prompt_hash": sha256_hex(canonical_json(list(prompt_vec))),
        "trace_hash": trace_hash(tr),
        "experts": sorted(exps),
    }
    return sha256_hex(canonical_json(body))


RECEIPT_FIELDS = ("payment", "verification", "slot")


def make_receipt(
    request_id: str,
    slot: int,
    domain: str,
    node: str,
    expert: str,
    trace_or_hash: list[dict] | str,
    output_hash: str,
    payment: dict | None = None,
    verification: dict | None = None,
    f_version: str = "f-v4.0",
) -> dict:
    th = trace_or_hash if isinstance(trace_or_hash, str) else trace_hash(trace_or_hash)
    return {
        "request_id": request_id,
        "slot": int(slot),
        "domain": domain,
        "node": node,
        "expert": expert,
        "router_trace_hash": th,
        "output_hash": output_hash,
        "payment": dict(payment or {"amount": 0.0}),
        "verification": None if verification is None else dict(verification),
        "f_version": f_version,
    }


def receipt_hash(receipt: dict) -> str:
    return sha256_hex(canonical_json(receipt))


def merkle_root(leaves: list[str]) -> str:
    if not leaves:
        return sha256_hex(b"")
    level = list(leaves)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level = level + [level[-1]]
        level = [
            sha256_hex(level[i] + level[i + 1])
            for i in range(0, len(level), 2)
        ]
    return level[0]


def merkle_proof(leaves: list[str], index: int) -> list[tuple[str, str]]:
    if not (0 <= index < len(leaves)):
        raise IndexError("merkle index out of range")
    level = list(leaves)
    idx = index
    proof: list[tuple[str, str]] = []
    while len(level) > 1:
        if len(level) % 2 == 1:
            level = level + [level[-1]]
        sib_idx = idx ^ 1
        proof.append((level[sib_idx], "right" if idx % 2 == 0 else "left"))
        level = [
            sha256_hex(level[i] + level[i + 1])
            for i in range(0, len(level), 2)
        ]
        idx //= 2
    return proof


def verify_merkle_proof(leaf: str, proof: list[tuple[str, str]], root: str) -> bool:
    cur = leaf
    for sib, side in proof:
        if side == "right":
            cur = sha256_hex(cur + sib)
        else:
            cur = sha256_hex(sib + cur)
    return cur == root


def anchor_batch(receipts: list[dict], anchor_slot: int, finalized: bool = True) -> dict:
    """Batch receipts into the next cairn merkle root (SPEC 2.9.2 / §13)."""
    leaves = [receipt_hash(r) for r in receipts]
    return {
        "anchor_slot": int(anchor_slot),
        "finalized": bool(finalized),
        "receipts": copy.deepcopy(receipts),
        "leaves": leaves,
        "merkle_root": merkle_root(leaves),
        "count": len(leaves),
    }


def verify_batch_inclusion(batch: dict, receipt: dict) -> bool:
    leaf = receipt_hash(receipt)
    try:
        idx = batch["leaves"].index(leaf)
    except ValueError:
        return False
    proof = merkle_proof(batch["leaves"], idx)
    return verify_merkle_proof(leaf, proof, batch["merkle_root"])


# ---------------------------------------------------------------------------
# Section 2.9.3 / 2.9 open params - VRF audit selection and verifier draw
# ---------------------------------------------------------------------------

P_AUDIT_DEFAULT = Fraction(1, 100)
P_AUDIT_HIGH_VALUE = Fraction(1, 10)
HIGH_VALUE_DOMAINS = frozenset({"ftl-tx", "defi-tx"})
TWO_256 = 1 << 256
W_SLOTS_DEFAULT = 150
K_DEFAULT = 2


def p_audit_for_domain(domain: str) -> Fraction:
    """p_audit: 1% default, 10% for high-value domains (SPEC 2.9 open params)."""
    return P_AUDIT_HIGH_VALUE if domain in HIGH_VALUE_DOMAINS else P_AUDIT_DEFAULT


def vrf_ticket(
    later_slot: int,
    later_slot_hash: str,
    receipt_hash_hex: str,
    purpose: str = "audit",
) -> int:
    """Public verifiable VRF output over a later finalized slot hash."""
    return int(
        sha256_hex(
            f"holoio-vrf-v8|{purpose}|{int(later_slot)}|{later_slot_hash}|{receipt_hash_hex}"
        ),
        16,
    )


def audit_ticket_selected(
    later_slot: int,
    later_slot_hash: str,
    receipt_hash_hex: str,
    domain: str,
) -> bool:
    p = p_audit_for_domain(domain)
    t = vrf_ticket(later_slot, later_slot_hash, receipt_hash_hex, "audit")
    return t * p.denominator < p.numerator * TWO_256


def vrf_draw(
    later_slot: int,
    later_slot_hash: str,
    receipt: dict,
    anchor_slot: int | None = None,
    batch_finalized: bool = True,
) -> bool:
    """Audit draw: only after a finalized anchor, from a later finalized slot."""
    if not batch_finalized:
        raise ValueError("audit draw requires a finalized cairn anchor")
    if int(later_slot) <= int(receipt["slot"]):
        raise ValueError("VRF slot must be later than the receipt serve slot")
    if anchor_slot is not None and int(later_slot) <= int(anchor_slot):
        raise ValueError("VRF slot must be later than the anchor slot")
    return audit_ticket_selected(
        later_slot, later_slot_hash, receipt_hash(receipt), receipt["domain"]
    )


def assign_verifier(
    later_slot: int,
    later_slot_hash: str,
    receipt: dict,
    manifest: dict,
    verifiers: list[dict],
) -> dict | None:
    """VRF-assign a staked verifier; never the node's or expert's owner."""
    node_owner = manifest["nodes"][receipt["node"]]["owner"]
    expert_owner = manifest["experts"][receipt["expert"]]["owner"]
    eligible = [
        v
        for v in verifiers
        if v.get("staked")
        and v.get("status", "active") == "active"
        and v["owner"] != node_owner
        and v["owner"] != expert_owner
    ]
    if not eligible:
        return None
    eligible.sort(key=lambda v: v["id"])
    t = vrf_ticket(
        later_slot, later_slot_hash, receipt_hash(receipt), "verifier"
    )
    return eligible[t % len(eligible)]


# ---------------------------------------------------------------------------
# Section 2.9.4 / 6 - stake floor, slashing, trust, verifier retracts
# ---------------------------------------------------------------------------

def _frac(x: Any) -> Fraction:
    if isinstance(x, Fraction):
        return x
    if isinstance(x, int):
        return Fraction(x)
    return Fraction(str(x))


def stake_floor(
    max_kickback_per_call: Any,
    p_audit: Any,
    margin: Any = Fraction(0),
) -> Fraction:
    """Node stake >= max_kickback_per_call / p_audit, with margin."""
    p = _frac(p_audit)
    if p <= 0:
        raise ValueError("p_audit must be positive")
    kb = _frac(max_kickback_per_call)
    return kb / p * (1 + _frac(margin))


def stake_meets_floor(
    stake: Any,
    max_kickback_per_call: Any,
    p_audit: Any,
    margin: Any = Fraction(0),
) -> bool:
    return _frac(stake) >= stake_floor(max_kickback_per_call, p_audit, margin)


def stake_covers_kickback(stake: Any, max_kickback_per_call: Any, p_audit: Any) -> bool:
    """Expected slash p_audit * stake covers the per-call kickback."""
    return _frac(p_audit) * _frac(stake) >= _frac(max_kickback_per_call)


def make_node(
    node_id: str,
    owner: str,
    stake: Any,
    trust: float = 0.9,
    status: str = "active",
) -> dict:
    return {
        "id": node_id,
        "owner": owner,
        "stake": _frac(stake),
        "trust": float(trust),
        "status": status,
    }


def make_verifier(
    verifier_id: str,
    owner: str,
    stake: Any,
    staked: bool = True,
    status: str = "active",
) -> dict:
    return {
        "id": verifier_id,
        "owner": owner,
        "stake": _frac(stake),
        "staked": bool(staked),
        "status": status,
    }


def make_state(
    nodes: list[dict] | None = None,
    verifiers: list[dict] | None = None,
) -> dict:
    st = {
        "nodes": {n["id"]: dict(n) for n in (nodes or [])},
        "verifiers": {v["id"]: dict(v) for v in (verifiers or [])},
        "slashes": [],
        "retracts": [],
        "challenges": [],
        "anchored_receipts": set(),
    }
    return st


def slash_node(state: dict, node_id: str, reason: str) -> dict:
    node = state["nodes"][node_id]
    before_stake = node["stake"]
    before_trust = node["trust"]
    amount = node["stake"]
    node["stake"] = Fraction(0)
    node["trust"] = 0.0
    node["status"] = "slashed"
    rec = {
        "kind": "node_slash",
        "node": node_id,
        "amount": str(amount),
        "reason": reason,
        "stake_before": str(before_stake),
        "stake_after": str(node["stake"]),
        "trust_before": before_trust,
        "trust_after": node["trust"],
    }
    state["slashes"].append(rec)
    return rec


def slash_verifier(state: dict, verifier_id: str, reason: str) -> dict:
    v = state["verifiers"][verifier_id]
    amount = v["stake"]
    v["stake"] = Fraction(0)
    v["status"] = "slashed"
    v["trust"] = 0.0
    rec = {
        "kind": "verifier_slash",
        "verifier": verifier_id,
        "amount": str(amount),
        "reason": reason,
    }
    state["slashes"].append(rec)
    return rec


def replay_check(
    receipt: dict,
    manifest: dict,
    prompt_vec: list[float],
) -> dict:
    """Deterministic replay: compare output hash and router trace hash."""
    slot = int(receipt["slot"])
    expected_trace = canonical_trace(slot, prompt_vec, manifest)
    expected_th = trace_hash(expected_trace)
    expected_out = reference_output_hash(
        slot, prompt_vec, manifest, trace=expected_trace
    )
    mismatches: list[str] = []
    if receipt["router_trace_hash"] != expected_th:
        mismatches.append("router_trace")
    if receipt["output_hash"] != expected_out:
        mismatches.append("output")
    return {
        "ok": not mismatches,
        "mismatches": mismatches,
        "trace_match": receipt["router_trace_hash"] == expected_th,
        "output_match": receipt["output_hash"] == expected_out,
        "expected_trace_hash": expected_th,
        "expected_output_hash": expected_out,
    }


def spot_check_replay(
    state: dict,
    receipt: dict,
    manifest: dict,
    prompt_vec: list[float],
    verifier_id: str | None = None,
    reason: str = "spot_check",
) -> dict:
    """§6: deterministic mismatch (output OR router trace) slashes stake."""
    res = replay_check(receipt, manifest, prompt_vec)
    if res["ok"]:
        if verifier_id and verifier_id in state["verifiers"]:
            v = state["verifiers"][verifier_id]
            v["replays"] = int(v.get("replays", 0)) + 1
        return {"slashed": False, "result": res}
    slash = slash_node(
        state, receipt["node"], f"{reason}:{'+'.join(res['mismatches'])}"
    )
    if verifier_id and verifier_id in state["verifiers"]:
        v = state["verifiers"][verifier_id]
        v["replays"] = int(v.get("replays", 0)) + 1
    return {"slashed": True, "slash": slash, "result": res}


def update_trust(current: float, verified_correct: bool | None, alpha: float = 0.1) -> float:
    """Trust EMA of verified-correct results only; payment never enters."""
    if verified_correct is None:
        return float(current)
    target = 1.0 if verified_correct else 0.0
    return round(float(current) + alpha * (target - float(current)), 6)


def resolve_retract(
    state: dict,
    accused_verifier_ids: list[str],
    supporters: list[str],
    k: int = K_DEFAULT,
    reason: str = "upheld_retract",
) -> dict:
    """Retract upheld by k distinct other staked verifiers slashes bad verifiers."""
    accused = set(accused_verifier_ids)
    valid_supporters: set[str] = set()
    for sid in supporters:
        if sid in accused:
            continue
        v = state["verifiers"].get(sid)
        if (
            v
            and v.get("staked")
            and v.get("status", "active") == "active"
            and v["stake"] > 0
        ):
            valid_supporters.add(sid)
    upheld = len(valid_supporters) >= int(k)
    slashes: list[dict] = []
    if upheld:
        for vid in sorted(accused):
            v = state["verifiers"].get(vid)
            if v and v["status"] != "slashed":
                slashes.append(slash_verifier(state, vid, reason))
    state["retracts"].append(
        {
            "accused": sorted(accused),
            "supporters": sorted(valid_supporters),
            "k": int(k),
            "upheld": upheld,
            "slashed": [s["verifier"] for s in slashes],
        }
    )
    return {
        "upheld": upheld,
        "slashes": slashes,
        "supporters": sorted(valid_supporters),
    }


# ---------------------------------------------------------------------------
# Section 2.9.5 - open challenge within W slots
# ---------------------------------------------------------------------------

def within_challenge_window(anchor_slot: int, current_slot: int, W: int = W_SLOTS_DEFAULT) -> bool:
    delta = int(current_slot) - int(anchor_slot)
    return 0 <= delta <= int(W)


def submit_open_challenge(
    state: dict,
    challenger_key: Key,
    receipt: dict,
    anchor_slot: int,
    current_slot: int,
    posted_trace: list[dict],
    manifest: dict,
    prompt_vec: list[float],
    W: int = W_SLOTS_DEFAULT,
) -> dict:
    """Any key can replay any anchored receipt within W slots and post a retract."""
    rh = receipt_hash(receipt)
    if rh not in state["anchored_receipts"]:
        raise ValueError("receipt not anchored")
    if not within_challenge_window(anchor_slot, current_slot, W):
        raise ValueError("challenge outside W slot window")
    slot = int(receipt["slot"])
    expected_th = trace_hash(canonical_trace(slot, prompt_vec, manifest))
    posted_th = trace_hash(posted_trace)
    if receipt["router_trace_hash"] == expected_th:
        raise ValueError("no router trace mismatch to retract")
    if posted_th == receipt["router_trace_hash"]:
        raise ValueError("posted trace matches receipt; no mismatching trace")
    if posted_th != expected_th:
        raise ValueError("posted trace is not the canonical replay trace")
    slash = slash_node(state, receipt["node"], "open_challenge_router_trace_mismatch")
    rec = {
        "challenger_pk": challenger_key.pk_hex,
        "receipt_hash": rh,
        "anchor_slot": int(anchor_slot),
        "challenge_slot": int(current_slot),
        "posted_trace_hash": posted_th,
        "mismatching_receipt_trace_hash": receipt["router_trace_hash"],
        "slash": slash,
    }
    state["challenges"].append(rec)
    state["retracts"].append(
        {
            "kind": "open_challenge",
            "receipt_hash": rh,
            "challenger_pk": challenger_key.pk_hex,
        }
    )
    return rec


# ---------------------------------------------------------------------------
# Section 10 item 8 - bribed node vs honest node simulation
# ---------------------------------------------------------------------------

def det_prompt(seed: str, i: int, dim: int = 8) -> list[float]:
    h = hashlib.sha256(f"{seed}|{i}".encode("utf-8")).digest()
    return [round((h[j] - 127.5) / 127.5, 6) for j in range(dim)]


def sim_manifest(slot: int = 100) -> dict:
    experts = {
        "e_a": {"owner": "owner_a", "domain": "solana-idl",
                "prototype": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]},
        "e_b": {"owner": "owner_b", "domain": "solana-idl",
                "prototype": [0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]},
        "e_fav": {"owner": "bribe_owner", "domain": "solana-idl",
                  "prototype": [0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0]},
        "e_d": {"owner": "owner_d", "domain": "ftl-tx",
                "prototype": [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0]},
    }
    nodes = {
        "n1": {"owner": "node_owner", "rtt_ms": 20, "adapters": ["e_a", "e_b", "e_fav"]},
        "n2": {"owner": "node_owner2", "rtt_ms": 120, "adapters": ["e_d"]},
    }
    return make_manifest(slot, experts, nodes)


def sim_verifiers() -> list[dict]:
    return [
        make_verifier("v1", "v_owner1", 500),
        make_verifier("v2", "node_owner", 500),      # node owner: must be excluded
        make_verifier("v3", "bribe_owner", 500),     # expert owner: must be excluded
        make_verifier("v4", "v_owner4", 500),
        make_verifier("v5", "v_owner5", 0, staked=False),  # unstaked: excluded
    ]


def simulate_node_audits(
    *,
    n_receipts: int,
    seed: str,
    bribed: bool,
    domain: str = "solana-idl",
    off_trace_mod: int = 20,
    serve_slot: int = 100,
    anchor_slot: int = 100,
    later_slot: int = 50000,
    later_slot_hash: str | None = None,
    node_id: str = "n1",
    stop_on_catch: bool = True,
) -> dict:
    """Simulate SPEC §10 item 8: 5% off-trace traffic vs VRF audits."""
    manifest = sim_manifest(serve_slot)
    later_slot_hash = later_slot_hash or sha256_hex(
        f"finalized-later-slot|{later_slot}|w32"
    )
    state = make_state(nodes=[make_node(node_id, "node_owner", 1000, trust=0.9)])
    verifiers = sim_verifiers()
    p = p_audit_for_domain(domain)
    off_trace_rate = Fraction(1, off_trace_mod)

    audits = 0
    detections = 0
    first_catch_index: int | None = None
    first_catch_receipt_number: int | None = None
    off_trace_count = 0
    verifiers_used: set[str] = set()
    owner_violations = 0
    receipts_total = 0

    for i in range(int(n_receipts)):
        receipts_total += 1
        prompt = det_prompt(seed, i)
        hop = route(serve_slot, prompt, manifest)
        tr = canonical_trace(serve_slot, prompt, manifest)
        th = trace_hash(tr)
        honest_out = reference_output_hash(
            serve_slot, prompt, manifest, trace=tr
        )
        is_off = bool(bribed and (i % off_trace_mod == 0))
        if is_off:
            off_trace_count += 1
            # Off-trace: receipt still carries the canonical trace hash, but the
            # node secretly served the favoured expert, so the output differs.
            out_hash = reference_output_hash(
                serve_slot, prompt, manifest, trace=tr, expert_set=["e_fav"]
            )
        else:
            out_hash = honest_out
        receipt = make_receipt(
            request_id=f"{seed}-{i}",
            slot=serve_slot,
            domain=domain,
            node=node_id,
            expert=hop["expert_set"][0],
            trace_or_hash=th,
            output_hash=out_hash,
            payment={"amount": 0.01},
            verification={"kind": "replay", "passed": True},
        )
        # Audit draw must be from a later finalized slot after anchoring.
        if later_slot <= serve_slot or later_slot <= anchor_slot:
            raise ValueError("simulation VRF slot must be later than serve/anchor")
        selected = audit_ticket_selected(
            later_slot, later_slot_hash, receipt_hash(receipt), domain
        )
        if selected:
            audits += 1
            verifier = assign_verifier(
                later_slot, later_slot_hash, receipt, manifest, verifiers
            )
            if verifier is None:
                continue
            # Owner-exclusion invariant (verifier not node/expert owner).
            node_owner = manifest["nodes"][node_id]["owner"]
            expert_owner = manifest["experts"][receipt["expert"]]["owner"]
            if verifier["owner"] in (node_owner, expert_owner):
                owner_violations += 1
            verifiers_used.add(verifier["id"])
            res = spot_check_replay(
                state,
                receipt,
                manifest,
                prompt,
                verifier_id=verifier["id"],
                reason="vrf_spot_check",
            )
            if not res["result"]["ok"]:
                detections += 1
                if first_catch_index is None:
                    first_catch_index = i
                    first_catch_receipt_number = i + 1
                if stop_on_catch:
                    break

    expected_count = int(round(1 / (float(off_trace_rate) * float(p))))
    return {
        "bribed": bool(bribed),
        "seed": seed,
        "n_receipts": int(n_receipts),
        "receipts_processed": receipts_total,
        "domain": domain,
        "p_audit": float(p),
        "off_trace_rate": float(off_trace_rate),
        "off_trace_count": off_trace_count,
        "expected_receipts_per_catch": expected_count,
        "audits": audits,
        "detections": detections,
        "first_catch_index": first_catch_index,
        "first_catch_receipt_number": first_catch_receipt_number,
        "slashed": bool(state["slashes"]),
        "slashes": state["slashes"],
        "node_final": {
            "stake": str(state["nodes"][node_id]["stake"]),
            "trust": state["nodes"][node_id]["trust"],
            "status": state["nodes"][node_id]["status"],
        },
        "verifiers_used": sorted(verifiers_used),
        "owner_violations": owner_violations,
    }


def simulate_honest_never_slashed(
    seeds: list[str],
    n_receipts_per_seed: int = 1000,
    domain: str = "solana-idl",
) -> dict:
    total_receipts = 0
    total_audits = 0
    total_slashes = 0
    for seed in seeds:
        res = simulate_node_audits(
            n_receipts=n_receipts_per_seed,
            seed=seed,
            bribed=False,
            domain=domain,
            stop_on_catch=False,
        )
        total_receipts += res["receipts_processed"]
        total_audits += res["audits"]
        total_slashes += len(res["slashes"])
    return {
        "n_seeds": len(seeds),
        "total_receipts": total_receipts,
        "total_audits": total_audits,
        "total_slashes": total_slashes,
        "honest_never_slashed": total_slashes == 0,
    }


# ---------------------------------------------------------------------------
# Section 11 - gates and simulation non-gate rule
# ---------------------------------------------------------------------------

# Status snapshot exactly as SPEC v0.8 §11 / §1 report it (swarm reports).
SPEC_V08_GATES: dict[int, dict] = {
    1: {"name": "receipt header live on both gateways", "status": "local_pass",
        "scope": "local pass only", "live": False},
    2: {"name": "cairn bus", "status": "pass"},
    3: {"name": "anchor", "status": "pass"},
    4: {"name": "FTL simulate-as-verify", "status": "running",
        "note": "first real measurement"},
    5: {"name": "manifest-gated /v1/models", "status": "blocked",
        "requires": "1 live"},
    6: {"name": "qwencoin expert_hash header", "status": "dropped"},
    7: {"name": "hfindex intake", "status": "parked"},
}

BUILT_LOCALLY_V08 = [
    "receipt schema", "CLI", "TS and Python SDKs", "web demo", "Arrow router",
    "cairns", "consensus f", "anchor clock", "spot checks", "payment splits",
    "anti-collapse gate",
]

OFFLINE_SIM_WORKERS = {
    "w27_router_wan": "WAN router 2.1-2.8 (v0.7 offline simulation)",
    "w28_fitness": "fitness §14 (v0.7 offline simulation)",
    "w29_first_test_ext": "§10 items 6-7 (v0.7 offline simulation)",
    "w31_bribe_router": "§2.9 + §10 item 8 (v0.8 offline simulation)",
    "w32_spec_v8_conformance": "SPEC v0.8 conformance suite (v0.8 offline simulation)",
}

GATE_STATUSES_V08 = {k: v["status"] for k, v in SPEC_V08_GATES.items()}


def apply_offline_simulation(
    gate_state: dict[int, dict],
    worker: str,
    all_checks_true: bool = True,
) -> tuple[dict[int, dict], dict]:
    """Offline v0.7/v0.8 simulations never count as gates or unlock anything."""
    before = copy.deepcopy(gate_state)
    after = copy.deepcopy(gate_state)  # deliberately unmodified
    return after, {
        "worker": worker,
        "known_offline_sim": worker in OFFLINE_SIM_WORKERS,
        "all_checks_true": bool(all_checks_true),
        "counted_as_gate": False,
        "unlocked": [],
        "unchanged": before == after,
    }


def gate5_can_pass(live_header_deployed: bool, gate4_status: str) -> bool:
    """Gate 5 requires header live on both gateways and gate 4 passed."""
    return bool(live_header_deployed) and gate4_status == "pass"


def can_start_step(
    step: int,
    statuses: dict[int, str],
    live_header_deployed: bool = False,
) -> bool:
    if step == 1:
        return True
    if step in (6, 7):
        return False
    if step == 5:
        return gate5_can_pass(live_header_deployed, statuses.get(4, ""))
    prev = statuses.get(step - 1, "")
    return prev in {"pass", "local_pass"}


# ---------------------------------------------------------------------------
# Section 1 - status truthfulness ledger (as the swarm reports it)
# ---------------------------------------------------------------------------

STATUS_V08 = {
    "holoio_1": {
        "repo": "staccs/HoloIO-1",
        "commit": "819b6c0",
        "exact_codec_max_bytes": 64,
        "stress_mac1": "exact",
        "stress_amd_vulkan": "600/600",
        "stress_mac2": "319/320",
    },
    "holoio_2": {
        "repo": "staccs/HoloIO-2",
        "commit": "e2f5edb",
        "held_out_pct": 89.68,
        "exact": False,
        "weak_tasks": {"ctx": "20/40", "dns_q": "17/40"},
        "polish2": "in progress",
        "rescore_fresh_held_out_before_republish": True,
    },
    "specialist": {
        "adapters": "real MLX LoRA adapters + fingerprints built locally (w17)",
        "trained_on_verified_holosol_traffic": False,
    },
    "personal": {"built": False},
    "router": {
        "local": "Arrow + GenKnowSub",
        "local_worker": "w3",
        "local_tests": 29,
        "wan_2_1_to_2_8": "in progress (w27)",
        "v2_9_built": False,
    },
    "gateways": {
        "aichat_fyi_emits_x_holo_receipt": False,
        "rpc_holosol_xyz_emits_x_holo_receipt": False,
        "live_public_gateways": 0,
    },
    "holosol_traffic_learning": False,
}
