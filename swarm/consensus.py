"""Swarm consensus over manifests (SPEC v3 section 13).

Self-contained reference implementation.  Consensus covers only the manifest:
the canonical expert list (hashes, lineage, trust, router fingerprints) at a
finalized Solana slot.  Weights and forks stay free.

Core recurrence (open, versioned rule function f):

    manifest(S) = f(manifest(S-1), cairns covered by a finalized anchor <= S)

``f`` is implemented by :func:`apply_step`; :func:`compute_manifest_at` computes
the manifest at any slot by replaying the deterministic event slots (anchors,
challenge-window deadlines and rule-fork activation slots).  All state is
canonical JSON so two independent nodes recompute the same manifest hash.

Only the standard library plus ``cryptography`` (Ed25519 signatures) is used.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import statistics
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

# ---------------------------------------------------------------------------
# Canonical JSON / hashing
# ---------------------------------------------------------------------------

CAIRN_SCHEMA = "qwg/cairn/1"
ANCHOR_SCHEMA = "qwg/anchor/1"
MANIFEST_SCHEMA = "qwg/manifest/1"
RECEIPT_SCHEMA = "qwg/receipt/1"

#: First-test open parameters (SPEC section 13).
DEFAULT_K = 2
DEFAULT_W = 150  # slots
DEFAULT_M = 2
DEFAULT_ANCHOR_WINDOW_MINUTES = 30
DEFAULT_SLOT_MS = 400  # ~0.4s Solana slot
DEFAULT_ANCHOR_WINDOW_SLOTS = (
    DEFAULT_ANCHOR_WINDOW_MINUTES * 60 * 1000 // DEFAULT_SLOT_MS
)  # 4500 slots = 30 min


class ConsensusError(Exception):
    """Raised for invalid consensus inputs."""


class AnchorError(ConsensusError):
    """Raised for invalid anchor/relay operations."""


def canonical_json(obj: Any) -> str:
    """Deterministic canonical JSON (sorted keys, no whitespace)."""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canonical_hash(obj: Any) -> str:
    return sha256_hex(canonical_json(obj))


def _round(x: float, ndigits: int = 6) -> float:
    v = round(float(x), ndigits)
    return 0.0 if v == 0 else v


def _json_copy(obj: Any) -> Any:
    """Round-trip through JSON to normalise tuples/mappings deterministically."""
    return json.loads(json.dumps(obj, allow_nan=False))


# ---------------------------------------------------------------------------
# Keys and cairns (minimal internal qwg/cairn/1 implementation)
# ---------------------------------------------------------------------------


def keypair(seed: str) -> Tuple[Ed25519PrivateKey, str]:
    """Deterministic Ed25519 keypair from a label (for tests/simulation)."""
    priv = Ed25519PrivateKey.from_private_bytes(
        bytes.fromhex(sha256_hex("qwg-key:" + seed))
    )
    pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    return priv, pub


def public_key_hex(priv: Ed25519PrivateKey) -> str:
    return priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


@dataclass(frozen=True)
class Cairn:
    """Minimal signed ``qwg/cairn/1`` marker.

    ``kind`` is claim | result | verify | handoff | retract, plus ``attest`` for
    the section-13 availability + section-7 logit-hash attestation.
    """

    kind: str
    task: str
    slot: int
    body: str
    key: str
    prev: Optional[str] = None
    lease: Optional[int] = None
    score: Optional[Dict[str, Any]] = None
    artifact: Optional[Dict[str, Any]] = None
    target: Optional[str] = None
    challenge: Optional[Dict[str, Any]] = None
    reason: Optional[str] = None
    sig: str = ""

    def to_dict(self, include_sig: bool = True) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "schema": CAIRN_SCHEMA,
            "kind": self.kind,
            "task": self.task,
            "slot": int(self.slot),
            "body": self.body,
            "key": self.key,
        }
        for name in ("prev", "lease", "score", "artifact", "target", "challenge", "reason"):
            val = getattr(self, name)
            if val is not None:
                d[name] = _json_copy(val)
        if include_sig:
            d["sig"] = self.sig
        return d

    def signing_bytes(self) -> bytes:
        return canonical_json(self.to_dict(include_sig=False)).encode("utf-8")

    @property
    def hash(self) -> str:
        return canonical_hash(self.to_dict(include_sig=True))

    def verify_signature(self) -> bool:
        try:
            pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(self.key))
            pub.verify(bytes.fromhex(self.sig), self.signing_bytes())
            return True
        except (InvalidSignature, ValueError, TypeError):
            return False

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Cairn":
        return cls(
            kind=d["kind"],
            task=d["task"],
            slot=int(d["slot"]),
            body=d["body"],
            key=d["key"],
            prev=d.get("prev"),
            lease=d.get("lease"),
            score=d.get("score"),
            artifact=d.get("artifact"),
            target=d.get("target"),
            challenge=d.get("challenge"),
            reason=d.get("reason"),
            sig=d.get("sig", ""),
        )


def make_cairn(priv: Ed25519PrivateKey, **fields: Any) -> Cairn:
    """Sign and return a cairn. ``key`` is derived from ``priv``."""
    key = public_key_hex(priv)
    if "key" in fields and fields["key"] != key:
        raise ConsensusError("cairn key does not match signing key")
    fields.pop("key", None)
    unsigned = Cairn(key=key, **fields)
    payload = unsigned.signing_bytes()
    sig = priv.sign(payload).hex()
    return replace(unsigned, sig=sig)


def payload_hash(text: str | bytes) -> str:
    return sha256_hex(text)


# ---------------------------------------------------------------------------
# Section 7 logit-hash challenge stub
# ---------------------------------------------------------------------------


def slot_hash(slot: int) -> str:
    return sha256_hex(f"qwg-solana-slot:{int(slot)}")


def challenge_seed(adapter_hash: str, result_slot: int) -> str:
    """Deterministic challenge seed derived from the finalized slot hash."""
    return canonical_hash(
        {
            "rule": "qwg/section7/1",
            "adapter_hash": adapter_hash,
            "slot_hash": slot_hash(result_slot),
        }
    )


def compute_logit_hash(weights_hash: str, seed: str, reference_kernel: str) -> str:
    """Section-7 logit-hash challenge stub (pinned reference kernel set).

    Real deployments hash top-k logits at fixed layers for temp-0 prompts
    derived from ``slot_hash`` on a pinned reference kernel (or CPU).  This
    deterministic stub keeps the exact-match semantics: weights that do not
    match the canonical hash produce a different logit hash.
    """
    return canonical_hash(
        {
            "rule": "qwg/section7/logit-stub/1",
            "weights_hash": weights_hash,
            "challenge_seed": seed,
            "reference_kernel": reference_kernel,
            "temp": 0,
            "top_k": 8,
            "layers": [0, 1, 2, -1],
        }
    )


def expected_logit_hash(adapter_hash: str, seed: str, reference_kernel: str) -> str:
    return compute_logit_hash(adapter_hash, seed, reference_kernel)


def make_attestation_challenge(
    adapter_hash: str,
    result_slot: int,
    reference_kernel: str,
    weights_hash: Optional[str] = None,
    holds_weights: bool = True,
    tested_slot: Optional[int] = None,
) -> Dict[str, Any]:
    seed = challenge_seed(adapter_hash, result_slot)
    wh = adapter_hash if weights_hash is None else weights_hash
    ch: Dict[str, Any] = {
        "adapter_hash": adapter_hash,
        "challenge_seed": seed,
        "reference_kernel": reference_kernel,
        "logit_hash": compute_logit_hash(wh, seed, reference_kernel),
        "holds_weights": bool(holds_weights),
    }
    if tested_slot is not None:
        ch["tested_slot"] = int(tested_slot)
    return ch


# ---------------------------------------------------------------------------
# Merkle root + mock Solana anchor store / relay
# ---------------------------------------------------------------------------


def merkle_root(leaves: Sequence[str]) -> str:
    """Deterministic sha256 binary merkle root over ordered leaf strings."""
    if not leaves:
        return sha256_hex(b"")
    level_b = [
        bytes.fromhex(sha256_hex(leaf.encode("utf-8"))) for leaf in leaves
    ]
    while len(level_b) > 1:
        if len(level_b) % 2 == 1:
            level_b.append(level_b[-1])
        nxt = []
        for i in range(0, len(level_b), 2):
            nxt.append(hashlib.sha256(level_b[i] + level_b[i + 1]).digest())
        level_b = nxt
    return level_b[0].hex()


@dataclass(frozen=True)
class Anchor:
    """A mock Solana memo anchoring the graph's merkle root for a window."""

    window: int
    slot: int
    merkle_root: str
    leaves: Tuple[str, ...]
    memo: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": ANCHOR_SCHEMA,
            "window": int(self.window),
            "slot": int(self.slot),
            "merkle_root": self.merkle_root,
            "leaves": list(self.leaves),
            "memo": self.memo,
        }


class MockSolanaFinalizedStore:
    """Mock finalized slot store: finality fixes ordering and cutoff."""

    def __init__(self, head_slot: int = 0, finalized_slot: int = 0) -> None:
        self.head_slot = int(head_slot)
        self.finalized_slot = int(finalized_slot)

    def set_head(self, slot: int) -> None:
        slot = int(slot)
        if slot < self.head_slot:
            raise ConsensusError("head slot cannot move backwards")
        self.head_slot = slot

    def finalize(self, slot: int) -> None:
        slot = int(slot)
        if slot > self.head_slot:
            raise ConsensusError("cannot finalize beyond head slot")
        if slot < self.finalized_slot:
            raise ConsensusError("finalized slot cannot move backwards")
        self.finalized_slot = slot

    def is_finalized(self, slot: int) -> bool:
        return int(slot) <= self.finalized_slot

    def slot_hash(self, slot: int) -> str:
        return slot_hash(slot)


@dataclass
class MockGraph:
    """Off-chain graph of signed cairns (content-addressed by cairn hash)."""

    cairns: Dict[str, Cairn] = field(default_factory=dict)

    def post(self, cairn: Cairn) -> str:
        if not cairn.verify_signature():
            raise ConsensusError("invalid cairn signature")
        h = cairn.hash
        if h in self.cairns:
            raise ConsensusError("duplicate cairn")
        self.cairns[h] = cairn
        return h

    def get(self, cairn_hash: str) -> Cairn:
        return self.cairns[cairn_hash]

    def all(self) -> List[Cairn]:
        return [self.cairns[h] for h in sorted(self.cairns)]


class MockAnchorRelay:
    """Once per 30-min window, write the graph merkle root into a Solana memo.

    Cairns that miss a window (relay did not run, or were posted after the
    window's anchor) stay unanchored and roll into the next anchor.
    """

    def __init__(self, store: MockSolanaFinalizedStore, window_slots: int) -> None:
        if window_slots <= 0:
            raise ValueError("window_slots must be positive")
        self.store = store
        self.window_slots = int(window_slots)
        self.anchors: List[Anchor] = []
        self.anchored: set[str] = set()
        self.windows: set[int] = set()

    def window_for(self, slot: int) -> int:
        return int(slot) // self.window_slots

    def write_anchor(self, now_slot: int, graph: MockGraph) -> Anchor:
        now_slot = int(now_slot)
        if now_slot > self.store.head_slot:
            raise AnchorError("anchor slot beyond mock chain head")
        window = self.window_for(now_slot)
        if window in self.windows:
            raise AnchorError(f"anchor already written for window {window}")
        pending = [
            c
            for c in graph.cairns.values()
            if c.hash not in self.anchored and c.slot <= now_slot
        ]
        pending.sort(key=lambda c: (c.slot, c.hash))
        leaves = tuple(c.hash for c in pending)
        root = merkle_root(leaves)
        anchor = Anchor(
            window=window,
            slot=now_slot,
            merkle_root=root,
            leaves=leaves,
            memo=f"{ANCHOR_SCHEMA}:{window}:{root}",
        )
        self.anchors.append(anchor)
        self.windows.add(window)
        for h in leaves:
            self.anchored.add(h)
        return anchor


# ---------------------------------------------------------------------------
# Consensus parameters and versioned rule function f
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConsensusParams:
    k: int = DEFAULT_K
    W: int = DEFAULT_W
    m: int = DEFAULT_M
    anchor_window_slots: int = DEFAULT_ANCHOR_WINDOW_SLOTS
    anchor_window_minutes: int = DEFAULT_ANCHOR_WINDOW_MINUTES
    slot_ms: int = DEFAULT_SLOT_MS
    domains: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    genesis_stakes: Mapping[str, int] = field(default_factory=dict)
    reference_kernel: str = "cpu-ref-v1"
    retract_supporters: int = DEFAULT_K
    slash_fraction: float = 1.0
    f_version: str = "f1"  # highest f version this node supports
    rule_forks: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def with_fork(self, new_version: str, activates_at_slot: int) -> "ConsensusParams":
        forks = {k: dict(v) for k, v in self.rule_forks.items()}
        forks[new_version] = {"activates_at_slot": int(activates_at_slot)}
        return replace(self, f_version=new_version, rule_forks=forks)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "k": self.k,
            "W": self.W,
            "m": self.m,
            "anchor_window_minutes": self.anchor_window_minutes,
            "slot_ms": self.slot_ms,
            "anchor_window_slots": self.anchor_window_slots,
            "reference_kernel": self.reference_kernel,
            "retract_supporters": self.retract_supporters,
            "slash_fraction": self.slash_fraction,
            "domains": _json_copy(dict(self.domains)),
            "f_version": self.f_version,
            "rule_forks": _json_copy(dict(self.rule_forks)),
        }

    def config_hash(self) -> str:
        """Hash of rules/config shared by nodes (excludes node upgrade state)."""
        core = {
            "k": self.k,
            "W": self.W,
            "m": self.m,
            "anchor_window_minutes": self.anchor_window_minutes,
            "slot_ms": self.slot_ms,
            "anchor_window_slots": self.anchor_window_slots,
            "reference_kernel": self.reference_kernel,
            "retract_supporters": self.retract_supporters,
            "slash_fraction": self.slash_fraction,
            "domains": _json_copy(dict(self.domains)),
        }
        return canonical_hash(core)


#: Versioned rule tables.  f2 is a rule fork that activates at a named slot:
#: it halves the allowed anti-collapse tolerance (stricter general-set guard)
#: and is visible to receipts as a different f_version.
F_VERSION_RULES: Dict[str, Dict[str, Any]] = {
    "f1": {"trust_ema_alpha": 1.0, "anti_collapse_tolerance_scale": 1.0},
    "f2": {"trust_ema_alpha": 0.5, "anti_collapse_tolerance_scale": 0.5},
}
SUPPORTED_F_VERSIONS = ("f1", "f2")


def resolve_f_version(slot: int, params: ConsensusParams) -> str:
    """Effective f version for a node at ``slot``.

    Nodes that did not upgrade (``params.f_version == "f1"``) always compute the
    old manifest.  Upgraded nodes switch to ``f2`` at the named activation slot.
    """
    supported = params.f_version
    if supported not in SUPPORTED_F_VERSIONS:
        raise ConsensusError(f"unknown f version: {supported}")
    if supported == "f1":
        return "f1"
    # f2 or later: check each fork activation in order.
    effective = "f1"
    for ver in SUPPORTED_F_VERSIONS:
        if ver == "f1" or SUPPORTED_F_VERSIONS.index(ver) > SUPPORTED_F_VERSIONS.index(supported):
            continue
        fork = params.rule_forks.get(ver)
        if fork is None:
            if ver == supported:
                effective = ver
            continue
        act = fork.get("activates_at_slot", 0)
        if int(slot) >= int(act):
            effective = ver
    return effective


def params_summary(params: ConsensusParams) -> Dict[str, Any]:
    return {
        "k": params.k,
        "W": params.W,
        "m": params.m,
        "anchor_window_minutes": params.anchor_window_minutes,
        "anchor_window_slots": params.anchor_window_slots,
        "reference_kernel": params.reference_kernel,
    }


def _stakes_dict(params: ConsensusParams) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for key in sorted(params.genesis_stakes):
        val = int(params.genesis_stakes[key])
        if val < 0:
            raise ConsensusError("negative stake")
        out[str(key)] = val
    return out


def _compute_manifest_hash(state: Dict[str, Any]) -> str:
    body = {k: v for k, v in state.items() if k != "manifest_hash"}
    return canonical_hash(body)


def genesis_manifest(params: ConsensusParams, slot: int = 0) -> Dict[str, Any]:
    state: Dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "slot": int(slot),
        "f_version": resolve_f_version(slot, params),
        "config_hash": params.config_hash(),
        "params": params_summary(params),
        "experts": {},
        "pools": {},
        "stakes": _stakes_dict(params),
        "slashed": {},
        "pending": {},
        "retracts": {},
        "rejected": {},
    }
    state["manifest_hash"] = _compute_manifest_hash(state)
    return state


# ---------------------------------------------------------------------------
# Canonicality helpers
# ---------------------------------------------------------------------------


def _parse_score(score: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(score, Mapping):
        return None
    if "value" not in score or "eval_set_hash" not in score:
        return None
    try:
        value = float(score["value"])
        tol = float(score.get("tolerance", 0.0))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or not math.isfinite(tol) or tol < 0:
        return None
    esh = score.get("eval_set_hash")
    if not isinstance(esh, str) or not esh:
        return None
    return {"value": value, "tol": tol, "eval_set_hash": esh}


def _within_band(a: float, b: float, tol_a: float, tol_b: float) -> bool:
    return abs(a - b) <= max(tol_a, tol_b) + 1e-12


def _valid_verifies_for(
    pending: Mapping[str, Any],
    stakes: Mapping[str, int],
    params: ConsensusParams,
    domain_cfg: Optional[Mapping[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Return valid distinct verify cairns that support a pending result."""
    result_hash = pending["result_hash"]
    worker = pending["worker"]
    result_score = _parse_score(pending.get("score"))
    if result_score is None:
        return []
    if domain_cfg is not None and domain_cfg.get("eval_set_hash") is not None:
        if result_score["eval_set_hash"] != domain_cfg["eval_set_hash"]:
            return []
    selected: Dict[str, Dict[str, Any]] = {}
    for v in sorted(pending.get("verifies", []), key=lambda x: x.get("sig", "")):
        key = v.get("key")
        if not isinstance(key, str) or key == worker:
            continue
        if int(stakes.get(key, 0)) <= 0:
            continue
        if v.get("kind") != "verify" or v.get("prev") != result_hash:
            continue
        sc = _parse_score(v.get("score"))
        if sc is None:
            continue
        if sc["eval_set_hash"] != result_score["eval_set_hash"]:
            continue
        if not _within_band(sc["value"], result_score["value"], sc["tol"], result_score["tol"]):
            continue
        if key in selected:
            continue
        selected[key] = {**v, "_score": sc}
    return [selected[k] for k in sorted(selected)]


def _valid_attest_keys(
    pending: Mapping[str, Any],
    stakes: Mapping[str, int],
    params: ConsensusParams,
) -> List[str]:
    result_hash = pending["result_hash"]
    worker = pending["worker"]
    artifact = pending.get("artifact") or {}
    adapter_hash = artifact.get("adapter_hash")
    result_slot = pending["result_slot"]
    if not isinstance(adapter_hash, str) or not adapter_hash:
        return []
    seed = challenge_seed(adapter_hash, result_slot)
    expected = expected_logit_hash(adapter_hash, seed, params.reference_kernel)
    keys: set[str] = set()
    for a in pending.get("attestations", []):
        key = a.get("key")
        if not isinstance(key, str) or key == worker:
            continue
        if int(stakes.get(key, 0)) <= 0:
            continue
        if a.get("kind") != "attest" or a.get("prev") != result_hash:
            continue
        ch = a.get("challenge") or {}
        if not isinstance(ch, Mapping):
            continue
        if not ch.get("holds_weights"):
            continue
        if ch.get("adapter_hash") != adapter_hash:
            continue
        if ch.get("reference_kernel") != params.reference_kernel:
            continue
        if ch.get("challenge_seed") != seed:
            continue
        if ch.get("logit_hash") != expected:
            continue
        keys.add(key)
    return sorted(keys)


def _retract_conflicts(
    retract: Mapping[str, Any], result_score: Mapping[str, Any]
) -> bool:
    sc = _parse_score(retract.get("score"))
    if sc is None:
        return False
    if sc["eval_set_hash"] != result_score["eval_set_hash"]:
        return False
    return not _within_band(
        sc["value"], result_score["value"], sc["tol"], result_score["tol"]
    )


def _resolve_retract_for_pending(
    result_hash: str,
    pending: Dict[str, Any],
    retracts: Mapping[str, List[Dict[str, Any]]],
    state: Dict[str, Any],
    slot: int,
    params: ConsensusParams,
    domain_cfg: Optional[Mapping[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Close the W window for one pending result; uphold a retract if supported.

    Returns an upheld-dispute record if the candidate is dropped and slashed.
    """
    deadline = int(pending["result_slot"]) + int(params.W)
    if pending.get("window_closed"):
        return None
    if slot < deadline:
        return None
    pending["window_closed"] = True
    pending["window_closed_slot"] = slot

    result_score = _parse_score(pending.get("score"))
    candidates = [
        r
        for r in retracts.get(result_hash, [])
        if int(r.get("slot", 10**18)) <= deadline
    ]
    # Bad verifiers = currently staked verifiers that supported the result.
    valid_verifies = _valid_verifies_for(pending, state["stakes"], params, domain_cfg)
    bad_verifiers = sorted({v["key"] for v in valid_verifies})
    worker = pending["worker"]

    if result_score is None:
        state["retracts"].pop(result_hash, None)
        return None

    eligible: List[Dict[str, Any]] = []
    for r in candidates:
        key = r.get("key")
        if not isinstance(key, str) or key == worker or key in bad_verifiers:
            continue
        if not _retract_conflicts(r, result_score):
            continue
        if not isinstance(r.get("body"), str) or not r["body"]:
            continue
        eligible.append(r)
    eligible.sort(key=lambda r: (int(r.get("slot", 0)), r.get("sig", "")))
    needed = int(params.retract_supporters)
    upheld = False
    supporters: List[str] = []
    initiator = None
    if eligible:
        initiator = eligible[0]
        initiator_key = initiator["key"]
        supporters = [initiator_key]
        other_keys: set[str] = set()
        for r in eligible[1:]:
            key = r["key"]
            if key in other_keys or key == initiator_key:
                continue
            if int(state["stakes"].get(key, 0)) <= 0:
                continue
            if key in bad_verifiers or key == worker:
                continue
            other_keys.add(key)
            supporters.append(key)
        if len(other_keys) >= needed:
            upheld = True

    state["retracts"].pop(result_hash, None)
    if not upheld:
        return None

    # Slash bad verifiers' stake.
    slashed_now: List[Dict[str, Any]] = []
    frac = float(params.slash_fraction)
    for key in bad_verifiers:
        amount = int(state["stakes"].get(key, 0))
        if amount <= 0:
            continue
        if frac >= 1.0:
            slash = amount
        else:
            slash = max(1, min(amount, int(round(amount * frac))))
        state["stakes"][key] = amount - slash
        state["slashed"][key] = int(state["slashed"].get(key, 0)) + slash
        slashed_now.append({"key": key, "amount": slash})
    record = {
        "reason": "retract_upheld",
        "result_hash": result_hash,
        "artifact_hash": (pending.get("artifact") or {}).get("adapter_hash"),
        "slot": int(slot),
        "result_slot": int(pending["result_slot"]),
        "deadline": deadline,
        "initiator": initiator["key"] if initiator else None,
        "supporters": sorted(supporters),
        "slashed_verifiers": slashed_now,
        "retract_slot": int(initiator["slot"]) if initiator else None,
    }
    state["rejected"][result_hash] = record
    return record


def _evaluate_canonicality(
    pending: Mapping[str, Any],
    state: Mapping[str, Any],
    slot: int,
    params: ConsensusParams,
    rules: Mapping[str, Any],
) -> Dict[str, Any]:
    """Evaluate section-13 canonicality for one pending result.

    Returns ``{"status": "ok"|"wait"|"permanent", "reason": ..., ...}``.
    """
    result_hash = pending["result_hash"]
    worker = pending["worker"]
    artifact = pending.get("artifact") or {}
    adapter_hash = artifact.get("adapter_hash")
    domain = artifact.get("domain")
    result_slot = int(pending["result_slot"])
    deadline = result_slot + int(params.W)

    if slot < deadline:
        return {"status": "wait", "reason": "challenge_window_open"}

    if not isinstance(adapter_hash, str) or not adapter_hash:
        return {"status": "permanent", "reason": "missing_adapter_hash"}
    if not isinstance(domain, str) or domain not in params.domains:
        return {"status": "permanent", "reason": "unknown_domain"}
    domain_cfg = params.domains[domain]
    bar = float(domain_cfg.get("bar", 0.0))
    general_baseline = float(domain_cfg.get("general_baseline", 0.0))
    ac_tol = float(domain_cfg.get("anti_collapse_tolerance", 0.0))
    ac_scale = float(rules.get("anti_collapse_tolerance_scale", 1.0))
    ac_allowed = ac_tol * ac_scale

    result_score = _parse_score(pending.get("score"))
    if result_score is None:
        return {"status": "permanent", "reason": "missing_result_score"}
    if domain_cfg.get("eval_set_hash") is not None:
        if result_score["eval_set_hash"] != domain_cfg["eval_set_hash"]:
            return {"status": "permanent", "reason": "eval_set_hash_mismatch"}

    # --- verification: k distinct staked keys, never the worker key ---
    valid_verifies = _valid_verifies_for(pending, state["stakes"], params, domain_cfg)
    if len(valid_verifies) < int(params.k):
        return {
            "status": "wait",
            "reason": "insufficient_verifiers",
            "valid": len(valid_verifies),
            "needed": int(params.k),
        }
    scores = sorted(v["_score"]["value"] for v in valid_verifies)
    median_score = _round(statistics.median(scores))
    if median_score + 1e-12 < bar:
        return {
            "status": "wait",
            "reason": "median_below_bar",
            "median_score": median_score,
            "bar": _round(bar),
        }

    # --- availability: m nodes hold weights + answer section-7 challenge ---
    attest_keys = _valid_attest_keys(pending, state["stakes"], params)
    if len(attest_keys) < int(params.m):
        return {
            "status": "wait",
            "reason": "availability_insufficient",
            "valid": len(attest_keys),
            "needed": int(params.m),
        }

    # --- anti-collapse vs general set ---
    general_score = artifact.get("general_score")
    try:
        general_val = float(general_score)
    except (TypeError, ValueError):
        return {"status": "permanent", "reason": "missing_general_score"}
    if not math.isfinite(general_val):
        return {"status": "permanent", "reason": "missing_general_score"}
    if general_val + 1e-12 < general_baseline - ac_allowed:
        return {
            "status": "permanent",
            "reason": "anti_collapse_fail",
            "general_score": _round(general_val),
            "threshold": _round(general_baseline - ac_allowed),
        }

    # --- router fingerprint required in manifest ---
    fp = artifact.get("router_fingerprint")
    if not isinstance(fp, (list, tuple)) or not fp:
        return {"status": "permanent", "reason": "missing_router_fingerprint"}
    try:
        fp_norm = [_round(float(x)) for x in fp]
    except (TypeError, ValueError):
        return {"status": "permanent", "reason": "bad_router_fingerprint"}
    if not all(math.isfinite(x) for x in fp_norm):
        return {"status": "permanent", "reason": "bad_router_fingerprint"}

    pool = artifact.get("pool")
    base_hash = artifact.get("base_hash")
    if not isinstance(pool, str) or not pool or not isinstance(base_hash, str) or not base_hash:
        return {"status": "permanent", "reason": "missing_pool_or_base"}
    pools = state["pools"]
    if pool in pools and pools[pool].get("base_hash") != base_hash:
        return {"status": "permanent", "reason": "pool_base_mismatch"}

    # --- fork parent / lineage ---
    parent = artifact.get("parent")
    lineage: List[str] = []
    if parent is not None:
        if not isinstance(parent, str) or not parent or parent == adapter_hash:
            return {"status": "permanent", "reason": "bad_parent"}
        experts = state["experts"]
        if parent in experts:
            pe = experts[parent]
            if pe.get("pool") != pool or pe.get("base_hash") != base_hash:
                return {"status": "permanent", "reason": "parent_pool_mismatch"}
            lineage = list(pe.get("lineage", [])) + [parent]
        elif parent in state["rejected"]:
            return {"status": "permanent", "reason": "parent_rejected"}
        else:
            return {"status": "wait", "reason": "parent_not_canonical", "parent": parent}

    return {
        "status": "ok",
        "adapter_hash": adapter_hash,
        "domain": domain,
        "domain_cfg": domain_cfg,
        "median_score": median_score,
        "result_score": result_score,
        "valid_verifies": valid_verifies,
        "attest_keys": attest_keys,
        "general_score": _round(general_val),
        "router_fingerprint": fp_norm,
        "pool": pool,
        "base_hash": base_hash,
        "parent": parent,
        "lineage": lineage,
        "deadline": deadline,
        "logit_hash": expected_logit_hash(
            adapter_hash,
            challenge_seed(adapter_hash, result_slot),
            params.reference_kernel,
        ),
    }


def _canonicalize(
    pending: Mapping[str, Any],
    ev: Mapping[str, Any],
    state: Dict[str, Any],
    slot: int,
    rules: Mapping[str, Any],
) -> None:
    artifact = pending["artifact"]
    adapter_hash = ev["adapter_hash"]
    pool = ev["pool"]
    base_hash = ev["base_hash"]
    domain = ev["domain"]
    parent = ev["parent"]

    pools = state["pools"]
    if pool not in pools:
        pools[pool] = {
            "base_hash": base_hash,
            "experts": [],
            "routing": {},
        }
    pool_entry = pools[pool]
    if adapter_hash not in pool_entry["experts"]:
        pool_entry["experts"].append(adapter_hash)
        pool_entry["experts"].sort()

    trust = _round(ev["median_score"])
    meta: Dict[str, Any] = {
        "hash": adapter_hash,
        "parent": parent,
        "base_hash": base_hash,
        "pool": pool,
        "domain": domain,
        "owner": pending["worker"],
        "lineage": list(ev["lineage"]),
        "trust": trust,
        "median_score": ev["median_score"],
        "eval_set_hash": ev["result_score"]["eval_set_hash"],
        "general_score": ev["general_score"],
        "router_fingerprint": ev["router_fingerprint"],
        "result_slot": int(pending["result_slot"]),
        "result_cairn": pending["result_hash"],
        "canonical_slot": int(slot),
        "challenge_window_end": int(ev["deadline"]),
        "verifiers": sorted(v["key"] for v in ev["valid_verifies"]),
        "availability_attestations": list(ev["attest_keys"]),
        "logit_hash": ev["logit_hash"],
    }

    state["experts"][adapter_hash] = meta

    routing = pool_entry["routing"]
    if parent is not None:
        parent_meta = state["experts"][parent]
        beats_parent = (
            ev["median_score"] > float(parent_meta.get("median_score", 0.0)) + 1e-12
            and ev["result_score"]["eval_set_hash"] == parent_meta.get("eval_set_hash")
        )
        if beats_parent:
            routing[domain] = adapter_hash
        elif domain not in routing:
            routing[domain] = adapter_hash
    else:
        if domain not in routing:
            routing[domain] = adapter_hash


# ---------------------------------------------------------------------------
# Pure transition f(prev_manifest, new_cairns, slot, params)
# ---------------------------------------------------------------------------


def apply_step(
    prev_manifest: Mapping[str, Any],
    new_cairns: Sequence[Cairn],
    slot: int,
    params: ConsensusParams,
) -> Dict[str, Any]:
    """Pure versioned transition f for one slot."""
    slot = int(slot)
    state: Dict[str, Any] = copy.deepcopy(
        {k: v for k, v in prev_manifest.items() if k != "manifest_hash"}
    )
    f_version = resolve_f_version(slot, params)
    rules = F_VERSION_RULES[f_version]
    state["schema"] = MANIFEST_SCHEMA
    state["slot"] = slot
    state["f_version"] = f_version
    state["config_hash"] = params.config_hash()
    state["params"] = params_summary(params)

    # Deterministic ingestion order.
    ordered = sorted(
        [c for c in new_cairns if c.verify_signature()],
        key=lambda c: (c.slot, c.hash),
    )

    # Phase 1: ingest results into pending.
    for c in ordered:
        if c.kind != "result":
            continue
        d = c.to_dict()
        artifact = c.artifact or {}
        if artifact.get("private") is True:
            # Private fork: never enters the manifest, earns no routing or trust.
            continue
        if c.hash in state["pending"] or c.hash in state["rejected"]:
            continue
        adapter_hash = artifact.get("adapter_hash")
        if isinstance(adapter_hash, str) and adapter_hash in state["experts"]:
            continue
        extra: Dict[str, Any] = {}
        if not isinstance(adapter_hash, str) or not adapter_hash:
            extra["reason"] = "missing_adapter_hash"
        state["pending"][c.hash] = {
            "result_hash": c.hash,
            "result_cairn": d,
            "result_slot": int(c.slot),
            "worker": c.key,
            "artifact": _json_copy(artifact),
            "score": _json_copy(c.score) if c.score is not None else None,
            "task": c.task,
            "verifies": [],
            "attestations": [],
            "window_closed": False,
            "reason": extra.get("reason"),
        }

    # Phase 2: attach verifies, availability attestations and retracts.
    for c in ordered:
        if c.kind == "verify":
            target = c.prev
            pend = state["pending"].get(target)
            if pend is not None:
                pend["verifies"].append(c.to_dict())
                pend["verifies"].sort(key=lambda x: x.get("sig", ""))
        elif c.kind == "attest":
            target = c.prev
            pend = state["pending"].get(target)
            if pend is not None:
                pend["attestations"].append(c.to_dict())
                pend["attestations"].sort(key=lambda x: x.get("sig", ""))
        elif c.kind == "retract":
            target = c.target or c.prev
            pend = state["pending"].get(target)
            if pend is not None and not pend.get("window_closed"):
                deadline = int(pend["result_slot"]) + int(params.W)
                if int(c.slot) <= deadline:
                    state["retracts"].setdefault(target, []).append(c.to_dict())
                    state["retracts"][target].sort(key=lambda x: x.get("sig", ""))

    # Phase 3: close challenge windows and resolve retracts.
    for result_hash in sorted(list(state["pending"].keys())):
        pend = state["pending"].get(result_hash)
        if pend is None:
            continue
        if not pend.get("window_closed") and slot >= int(pend["result_slot"]) + int(params.W):
            artifact = pend.get("artifact") or {}
            domain_cfg = params.domains.get(artifact.get("domain"))
            upheld = _resolve_retract_for_pending(
                result_hash, pend, state["retracts"], state, slot, params, domain_cfg
            )
            if upheld is not None:
                state["pending"].pop(result_hash, None)
                state["retracts"].pop(result_hash, None)

    # Phase 4: evaluate ready pending results (iterate so parents can resolve
    # before children in the same slot).
    changed = True
    passes = 0
    while changed and passes <= len(state["pending"]) + 1:
        changed = False
        passes += 1
        for result_hash in sorted(
            list(state["pending"].keys()),
            key=lambda h: (int(state["pending"][h]["result_slot"]), h),
        ):
            pend = state["pending"].get(result_hash)
            if pend is None or not pend.get("window_closed"):
                continue
            if slot < int(pend["result_slot"]) + int(params.W):
                continue
            ev = _evaluate_canonicality(pend, state, slot, params, rules)
            status = ev["status"]
            if status == "ok":
                _canonicalize(pend, ev, state, slot, rules)
                state["pending"].pop(result_hash, None)
                state["retracts"].pop(result_hash, None)
                changed = True
            elif status == "permanent":
                state["rejected"][result_hash] = {
                    "reason": ev["reason"],
                    "artifact_hash": (pend.get("artifact") or {}).get("adapter_hash"),
                    "slot": slot,
                    "result_slot": int(pend["result_slot"]),
                }
                state["pending"].pop(result_hash, None)
                state["retracts"].pop(result_hash, None)
                changed = True
            else:
                new_reason = ev.get("reason")
                if pend.get("reason") != new_reason:
                    pend["reason"] = new_reason
                    changed = True

    state["manifest_hash"] = _compute_manifest_hash(state)
    return state


def _valid_anchors(
    anchors: Sequence[Anchor],
    cairns_by_hash: Mapping[str, Cairn],
    cutoff_slot: int,
) -> List[Anchor]:
    """Filter anchors: finalized <= cutoff, valid merkle root, leaves present."""
    out: List[Anchor] = []
    for a in anchors:
        if int(a.slot) > cutoff_slot:
            continue
        if not isinstance(a.leaves, (list, tuple)):
            continue
        if merkle_root(list(a.leaves)) != a.merkle_root:
            continue
        ok = True
        for h in a.leaves:
            c = cairns_by_hash.get(h)
            if c is None or not c.verify_signature() or int(c.slot) > int(a.slot):
                ok = False
                break
        if not ok:
            continue
        out.append(a)
    out.sort(key=lambda a: (int(a.slot), int(a.window), a.merkle_root))
    return out


def compute_manifest_at(
    slot: int,
    params: ConsensusParams,
    cairns: Iterable[Cairn],
    anchors: Iterable[Anchor],
    finalized_slot: Optional[int] = None,
) -> Dict[str, Any]:
    """Pure computation of manifest(slot) from cairns + finalized anchor memos.

    ``anchors`` are only read when their Solana memo slot is <= both ``slot`` and
    ``finalized_slot`` (finality fixes the cutoff).  Cairns in later anchors are
    invisible; a missed window simply has no anchor and rolls to the next.
    """
    slot = int(slot)
    if slot < 0:
        raise ConsensusError("slot must be non-negative")
    if finalized_slot is None:
        finalized_slot = slot
    cutoff = min(slot, int(finalized_slot))

    cairns_by_hash: Dict[str, Cairn] = {}
    for c in cairns:
        if not c.verify_signature():
            continue
        h = c.hash
        cairns_by_hash[h] = c

    valid_anchors = _valid_anchors(list(anchors), cairns_by_hash, cutoff)

    # New cairns by anchor slot.
    anchor_events: Dict[int, Dict[str, Cairn]] = {}
    covered_results: Dict[str, Cairn] = {}
    for a in valid_anchors:
        bucket = anchor_events.setdefault(int(a.slot), {})
        for h in a.leaves:
            c = cairns_by_hash[h]
            bucket[h] = c
            if c.kind == "result":
                covered_results[h] = c

    # Event slots: anchors, challenge-window deadlines, rule activations, final.
    events: set[int] = {slot}
    for s in anchor_events:
        if s > 0:
            events.add(s)
    W = int(params.W)
    for a in valid_anchors:
        for h in a.leaves:
            c = cairns_by_hash[h]
            if c.kind == "result":
                deadline = int(c.slot) + W
                if int(a.slot) < deadline <= slot:
                    events.add(deadline)
    for ver, fork in params.rule_forks.items():
        if ver in SUPPORTED_F_VERSIONS:
            act = int(fork.get("activates_at_slot", 0))
            if 0 < act <= slot:
                events.add(act)

    prev = genesis_manifest(params, slot=0)
    if slot == 0:
        # Include anchors formally stamped at slot 0, if any.
        new_at_zero = list(anchor_events.get(0, {}).values())
        if new_at_zero:
            return apply_step(prev, new_at_zero, 0, params)
        return prev

    for ev_slot in sorted(events):
        if ev_slot <= 0:
            continue
        new_cairns: List[Cairn] = list(anchor_events.get(ev_slot, {}).values())
        prev = apply_step(prev, new_cairns, ev_slot, params)
    # Ensure the manifest reports the requested slot even if no event landed there.
    if int(prev["slot"]) != slot:
        prev = apply_step(prev, [], slot, params)
    return prev


# ---------------------------------------------------------------------------
# Node: holds its own view of cairns + anchors, recomputes manifests
# ---------------------------------------------------------------------------


class ConsensusNode:
    """An independent node with its own cairn/anchor view and manifest cache."""

    def __init__(
        self,
        params: ConsensusParams,
        cairns: Iterable[Cairn] = (),
        anchors: Iterable[Anchor] = (),
        finalized_slot: int = 0,
        name: str = "node",
    ) -> None:
        self.name = name
        self.params = params
        self.cairns: Dict[str, Cairn] = {}
        for c in cairns:
            if c.verify_signature():
                self.cairns[c.hash] = c
        self.anchors: List[Anchor] = list(anchors)
        self.finalized_slot = int(finalized_slot)
        self._cache: Dict[int, Dict[str, Any]] = {}

    @classmethod
    def from_graph(
        cls,
        params: ConsensusParams,
        graph: MockGraph,
        relay: MockAnchorRelay,
        store: Optional[MockSolanaFinalizedStore] = None,
        finalized_slot: Optional[int] = None,
        name: str = "node",
    ) -> "ConsensusNode":
        if finalized_slot is None:
            if store is None:
                raise ValueError("provide store or finalized_slot")
            finalized_slot = store.finalized_slot
        return cls(
            params=params,
            cairns=graph.cairns.values(),
            anchors=relay.anchors,
            finalized_slot=finalized_slot,
            name=name,
        )

    def set_finalized(self, slot: int) -> None:
        slot = int(slot)
        if slot < self.finalized_slot:
            raise ConsensusError("finalized slot cannot move backwards")
        self.finalized_slot = slot
        self._cache.clear()

    def add_anchor(self, anchor: Anchor) -> None:
        self.anchors.append(anchor)
        self._cache.clear()

    def add_cairn(self, cairn: Cairn) -> None:
        self.cairns[cairn.hash] = cairn
        self._cache.clear()

    def manifest_at(self, slot: int) -> Dict[str, Any]:
        slot = int(slot)
        if slot not in self._cache:
            self._cache[slot] = compute_manifest_at(
                slot,
                self.params,
                self.cairns.values(),
                self.anchors,
                finalized_slot=self.finalized_slot,
            )
        return copy.deepcopy(self._cache[slot])

    def serve(
        self,
        expert_hash: str,
        request_id: str,
        node_key: Optional[str] = None,
        pinned_slot: Optional[int] = None,
        weights_hash: Optional[str] = None,
        payment: Optional[Mapping[str, Any]] = None,
        verification: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Serve from the manifest at ``pinned_slot`` (or the finalized head).

        A node still on an old manifest can serve a pinned older slot; the
        receipt always names the manifest slot and f version it served from.
        """
        target_slot = self.finalized_slot if pinned_slot is None else int(pinned_slot)
        manifest = self.manifest_at(target_slot)
        return build_receipt(
            manifest,
            expert_hash=expert_hash,
            node_key=node_key or self.name,
            request_id=request_id,
            weights_hash=weights_hash,
            payment=payment,
            verification=verification,
        )


# ---------------------------------------------------------------------------
# Receipts + serving challenge / trust
# ---------------------------------------------------------------------------


def build_receipt(
    manifest: Mapping[str, Any],
    expert_hash: str,
    node_key: str,
    request_id: str,
    weights_hash: Optional[str] = None,
    payment: Optional[Mapping[str, Any]] = None,
    verification: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a serving receipt naming manifest slot + f version."""
    experts = manifest.get("experts", {})
    if expert_hash not in experts:
        raise ConsensusError(f"expert {expert_hash} not canonical in manifest slot {manifest.get('slot')}")
    receipt: Dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "request_id": str(request_id),
        "node": str(node_key),
        "expert_hash": expert_hash,
        "manifest_slot": int(manifest["slot"]),
        "f_version": manifest["f_version"],
        "manifest_hash": manifest["manifest_hash"],
        "weights_hash": weights_hash or expert_hash,
        "payment": _json_copy(dict(payment)) if payment else {"mode": "mock", "amount": 0},
        "verification": _json_copy(dict(verification)) if verification else {"mode": "pending", "verified": False},
    }
    return receipt


def verify_receipt(receipt: Mapping[str, Any], manifest: Mapping[str, Any]) -> bool:
    if receipt.get("schema") != RECEIPT_SCHEMA:
        return False
    if int(receipt.get("manifest_slot", -1)) != int(manifest.get("slot", -2)):
        return False
    if receipt.get("f_version") != manifest.get("f_version"):
        return False
    if receipt.get("manifest_hash") != manifest.get("manifest_hash"):
        return False
    return receipt.get("expert_hash") in manifest.get("experts", {})


class ServingTrust:
    """Minimal node trust ledger tied to section-7 weight challenges.

    Honest weights pass the logit-hash challenge; mismatched weights fail and
    the node loses its trust (set to 0).
    """

    def __init__(self, reference_kernel: str = "cpu-ref-v1") -> None:
        self.reference_kernel = reference_kernel
        self.trust: Dict[str, float] = {}
        self.history: List[Dict[str, Any]] = []

    def trust_of(self, node_key: str) -> float:
        return float(self.trust.get(node_key, 1.0))

    def check_challenge(
        self,
        node_key: str,
        adapter_hash: str,
        weights_hash: str,
        slot: int,
    ) -> Dict[str, Any]:
        seed = challenge_seed(adapter_hash, int(slot))
        expected = compute_logit_hash(adapter_hash, seed, self.reference_kernel)
        got = compute_logit_hash(weights_hash, seed, self.reference_kernel)
        ok = got == expected
        if ok:
            prev = self.trust.get(node_key, 1.0)
            self.trust[node_key] = _round(0.5 * prev + 0.5 * 1.0)
        else:
            self.trust[node_key] = 0.0
        rec = {
            "node": node_key,
            "adapter_hash": adapter_hash,
            "tested_slot": int(slot),
            "weights_hash": weights_hash,
            "reference_kernel": self.reference_kernel,
            "challenge_seed": seed,
            "expected_logit_hash": expected,
            "got_logit_hash": got,
            "ok": ok,
            "trust": self.trust[node_key],
        }
        self.history.append(rec)
        return rec


__all__ = [
    "CAIRN_SCHEMA",
    "ANCHOR_SCHEMA",
    "MANIFEST_SCHEMA",
    "RECEIPT_SCHEMA",
    "DEFAULT_K",
    "DEFAULT_W",
    "DEFAULT_M",
    "DEFAULT_ANCHOR_WINDOW_MINUTES",
    "DEFAULT_ANCHOR_WINDOW_SLOTS",
    "F_VERSION_RULES",
    "SUPPORTED_F_VERSIONS",
    "ConsensusError",
    "AnchorError",
    "canonical_json",
    "canonical_hash",
    "sha256_hex",
    "keypair",
    "public_key_hex",
    "payload_hash",
    "Cairn",
    "make_cairn",
    "slot_hash",
    "challenge_seed",
    "compute_logit_hash",
    "expected_logit_hash",
    "make_attestation_challenge",
    "merkle_root",
    "Anchor",
    "MockSolanaFinalizedStore",
    "MockGraph",
    "MockAnchorRelay",
    "ConsensusParams",
    "resolve_f_version",
    "genesis_manifest",
    "apply_step",
    "compute_manifest_at",
    "ConsensusNode",
    "build_receipt",
    "verify_receipt",
    "ServingTrust",
]
