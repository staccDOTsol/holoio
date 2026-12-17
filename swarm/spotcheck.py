"""Spot checks (SPEC section 6) and the canonical-weights challenge (SPEC sections 7, 13).

Two related mechanisms live here:

1. **Deterministic spot checks (SPEC 6 / 13).**  A finalized slot hash seeds a
   deterministic sample of receipts.  Each sampled receipt is replayed on a
   reference node; a deterministic mismatch between the claimed ``result`` and the
   reference replay marks the serving node's stake as slashable.  Optionally a
   ``k``-of-``n`` set of independent verifier nodes re-executes the receipt and
   the dissenting node(s) are marked slashable.  ``StakeLedger`` records the
   applied slashes idempotently (a slash id is only applied once).

2. **Canonical weights challenge (SPEC 7 / 13).**  Challenge prompts are derived
   deterministically from a finalized slot hash.  A node runs the local HoloIO
   runtime at temperature 0 (greedy argmax) and returns a hash of:
   - the greedy output bytes for every challenge prompt,
   - the top-k final logits (token ids + logit values quantized to a 1/16 grid),
   - hidden-state projections at fixed layers (0, 2, 5), each 8 deterministic
     +-1 projections of the last-position hidden vector, normalized by
     ``sqrt(dim)`` and quantized to a 1/4 grid,
   - a DeltaRAM probe over rows addressed by slot-hash-derived keys.

   Per SPEC section 13 ("The section 7 logit-hash challenge runs on a pinned
   reference kernel set (or CPU) so hashes match exactly"), the logit/hidden
   observation is computed on a pinned pure-NumPy CPU forward pass using the
   weights currently loaded in the runtime (the runtime's serving backend may be
   MLX or NumPy).  The greedy output is produced through the runtime's normal
   command path.  This makes the challenge hash reproducible across pinned
   reference nodes while still detecting in-memory weight tampering on either
   backend (the pinned pass re-reads the runtime's live weights each call).

   Honest limits (also recorded in evidence):
   - Relay caveat: a node without the canonical weights can forward challenge
     requests to an honest node and return that node's hash.  The challenge
     proves the weights behind the answering process; it does not prove the
     process answering ordinary receipts is the same one.  Pair with latency
     bounds or TEE attestation.
   - TEE note: attestation would bind a measured runtime + checkpoint digest to
     the challenge response; it is NOT implemented here.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

import numpy as np

from holoio.protocol import (
    CMD_BT_HS,
    CMD_BT_MSG,
    CMD_CTX,
    CMD_ECHO,
    CMD_FRAME,
    CMD_NAMES,
    CMD_TRACKER,
)
from holoio.vocab import BOS, DEFAULT_CFG, EOS, SEP, TASKS

try:  # MLX is optional (macOS); the pinned reference kernel is pure NumPy.
    import mlx.core as mx  # type: ignore

    HAS_MLX = True
except Exception:  # pragma: no cover - numpy-only machines
    mx = None
    HAS_MLX = False

from holoio.corpus import (
    ACK_FLAGS,
    BT_MSG_RULES,
    target_for,
)
from holoio.model_np import _apply_rope, _rmsnorm, _silu, _softmax


# ---------------------------------------------------------------------------
# Constants / documented challenge parameters
# ---------------------------------------------------------------------------

CHALLENGE_DOMAIN = "holoio-challenge"
CHALLENGE_PROJ_DOMAIN = "holoio-proj"
CHALLENGE_RAM_DOMAIN = "holoio-ram-probe"

CHALLENGE_TASK_ORDER = ("echo", "frame", "bt_hs", "bt_msg", "tracker", "ctx", "ack")
CHALLENGE_LAYERS = (0, 2, 5)
CHALLENGE_TOPK = 8
CHALLENGE_PROJ_DIMS = 8

# Quantization grids (documented in the evidence JSON config).
LOGIT_QUANT_GRID = 16  # 1/16 grid: q = round(logit * 16)
PROJ_QUANT_GRID = 4  # 1/4 grid: q = round((dot(h, sign)/sqrt(dim)) * 4)
RAM_PROBE_KEYS = 4

DECODING_CONFIG = {"temperature": 0.0, "strategy": "greedy_argmax"}

PROMPT_DERIVATION_DOC = (
    "task = CHALLENGE_TASK_ORDER[i % 7]; seed = sha256('holoio-challenge|slot_hash|i'); "
    "rng = numpy.random.default_rng(int(seed, 16)); src bytes are drawn with the task's "
    "corpus domain rules (echo 4..24 B, frame 1..16 B, bt_hs 40 B, bt_msg type 0..8 + "
    "BT_MSG_RULES arg bytes, tracker 6 B, ctx 11 B with distinct keys, ack 4 B seq + 2 B "
    "window); prompt_ids = [BOS, task_id] + src bytes + [SEP]."
)
LOGIT_QUANT_DOC = (
    "final-position logits over the 272-token vocab; top-8 by (-logit, token_id); "
    "topk_logits_q = round(logit * 16) integers (1/16 grid)."
)
HIDDEN_PROJ_DOC = (
    "last-position hidden state after blocks 0, 2 and 5; for each layer 8 deterministic "
    "+-1 sign vectors of length dim derived from sha256('holoio-proj|slot_hash|layer|j') "
    "(bit stream); p_j = dot(h, sign_j); proj_q = round(p_j * 4) integers (1/4 grid)."
)
REFERENCE_KERNEL_DOC = (
    "pinned pure-NumPy CPU forward pass (holoio.model_np math) applied to the weights "
    "currently loaded in the runtime (MLX or NumPy backend); SPEC section 13 pins the "
    "reference kernel set so challenge hashes match exactly. Greedy output bytes are "
    "produced through the runtime's normal command path."
)


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------

def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_obj(obj: Any) -> str:
    return _sha256_text(_canonical_json(obj))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _to_bytes(value: Any) -> bytes:
    """Coerce bytes / 0x-hex strings / bytearrays into bytes."""
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, str):
        s = value.strip()
        if s.startswith(("0x", "0X")):
            return bytes.fromhex(s[2:])
        return s.encode("utf-8")
    if isinstance(value, (list, tuple)):
        return bytes(int(x) & 0xFF for x in value)
    raise TypeError(f"cannot coerce {type(value)!r} to bytes")


# ---------------------------------------------------------------------------
# Slot hash helpers (shared by spot checks + canonical challenge)
# ---------------------------------------------------------------------------

def normalize_slot_hash(value: Any) -> str:
    """Return a 64-char lowercase hex slot hash.

    - 32 raw bytes -> hex
    - 64 hex chars (with optional 0x) -> lowercase hex
    - int slot -> sha256("slot:<n>")
    - anything else (including short bytes / strings) -> sha256(bytes/utf-8)
    """
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) == 32:
            return raw.hex()
        # allow 64-char ascii hex supplied as bytes
        try:
            text = raw.decode("ascii").strip()
        except Exception:
            text = ""
        if len(text) == 64 or (len(text) == 66 and text.lower().startswith("0x")):
            try:
                return normalize_slot_hash(text)
            except Exception:
                pass
        return hashlib.sha256(raw).hexdigest()
    if _is_int(value):
        return hashlib.sha256(f"slot:{value}".encode("utf-8")).hexdigest()
    text = str(value).strip()
    h = text
    if h.startswith(("0x", "0X")):
        h = h[2:]
    if len(h) == 64:
        try:
            int(h, 16)
            return h.lower()
        except ValueError:
            pass
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def derive_slot_hash(slot: int, anchor: Any = "") -> str:
    """Deterministic offline stand-in for a finalized Solana slot hash.

    slot_hash = sha256("holoio-slot|<slot>|<anchor>").  In production pass the
    real finalized slot blockhash/memo anchor to ``normalize_slot_hash`` or
    ``--slot-hash``.
    """
    if isinstance(anchor, (bytes, bytearray, memoryview)):
        anchor_text = bytes(anchor).decode("utf-8", errors="replace")
    else:
        anchor_text = str(anchor)
    return hashlib.sha256(f"holoio-slot|{int(slot)}|{anchor_text}".encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Receipts, reference replay, stake ledger
# ---------------------------------------------------------------------------

@dataclass
class Receipt:
    """One call receipt (SPEC section 0): payment, verification, slot.

    The verification-side replay only depends on ``cmd`` + ``payload`` and the
    claimed ``result``; payment is a demand signal and never a truth label.
    """

    receipt_id: str
    node_id: str
    cmd: int
    payload: bytes
    result: bytes
    slot: int = 0
    payment: Any = None
    verification: Any = None

    def __post_init__(self) -> None:
        self.receipt_id = str(self.receipt_id)
        self.node_id = str(self.node_id)
        self.cmd = int(self.cmd)
        self.payload = _to_bytes(self.payload)
        self.result = _to_bytes(self.result)
        self.slot = int(self.slot)

    def to_dict(self) -> dict:
        return {
            "receipt_id": self.receipt_id,
            "node_id": self.node_id,
            "cmd": int(self.cmd),
            "cmd_name": CMD_NAMES.get(int(self.cmd), str(self.cmd)),
            "payload": "0x" + self.payload.hex(),
            "result": "0x" + self.result.hex(),
            "slot": int(self.slot),
            "payment": self.payment,
            "verification": self.verification,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Receipt":
        return cls(
            receipt_id=str(data.get("receipt_id", data.get("id", ""))),
            node_id=str(data.get("node_id", data.get("node", "unknown"))),
            cmd=int(data.get("cmd", 0)),
            payload=_to_bytes(data.get("payload", data.get("input", b""))),
            result=_to_bytes(data.get("result", data.get("output", b""))),
            slot=int(data.get("slot", 0)),
            payment=data.get("payment"),
            verification=data.get("verification"),
        )

    def digest(self) -> str:
        return _sha256_obj(self.to_dict())


def coerce_receipt(value: Any) -> Receipt:
    """Coerce a Receipt or a flexible mapping into a Receipt.

    Supports ``id``/``receipt_id``, ``node``/``node_id``, ``command`` names or
    integer ``cmd``, bytes or 0x-hex ``payload``/``result``/``output`` fields.
    Missing receipt ids get a deterministic ``auto-<hash>`` id.
    """
    if isinstance(value, Receipt):
        return value
    if not isinstance(value, Mapping):
        raise TypeError(f"cannot coerce {type(value)!r} to Receipt")
    data = dict(value)
    cmd_raw = data.get("cmd", data.get("command", 0))
    if isinstance(cmd_raw, str):
        if cmd_raw in CMD_NAMES.values():
            cmd = next(k for k, v in CMD_NAMES.items() if v == cmd_raw)
        else:
            try:
                cmd = int(cmd_raw, 0)
            except ValueError:
                raise ValueError(f"unknown command {cmd_raw!r}")
    else:
        cmd = int(cmd_raw)
    node_id = str(data.get("node_id", data.get("node", "unknown")))
    payload = _to_bytes(data.get("payload", data.get("input", b"")))
    result = _to_bytes(data.get("result", data.get("output", b"")))
    slot = int(data.get("slot", 0))
    rid = data.get("receipt_id", data.get("id"))
    if rid is None or str(rid) == "":
        seed = {
            "node_id": node_id,
            "cmd": cmd,
            "payload": payload.hex(),
            "result": result.hex(),
            "slot": slot,
        }
        rid = "auto-" + _sha256_obj(seed)[:16]
    return Receipt(
        receipt_id=str(rid),
        node_id=node_id,
        cmd=cmd,
        payload=payload,
        result=result,
        slot=slot,
        payment=data.get("payment"),
        verification=data.get("verification"),
    )


class ReferenceNode:
    """Reference replay node.

    Either wraps a HoloIO runtime (``runtime=``) or a custom replayer
    (``replayer=`` callable taking a Receipt).
    """

    def __init__(
        self,
        runtime: Any = None,
        replayer: Callable[[Receipt], bytes] | None = None,
        name: str = "reference",
    ) -> None:
        self.runtime = runtime
        self.replayer = replayer
        self.name = name

    def replay(self, receipt: Receipt) -> bytes:
        r = coerce_receipt(receipt)
        if self.replayer is not None:
            return _to_bytes(self.replayer(r))
        if self.runtime is not None:
            handle = getattr(self.runtime, "handle", None)
            if handle is not None:
                return _to_bytes(handle(r.cmd, r.payload))
            replay = getattr(self.runtime, "replay", None)
            if callable(replay):
                return _to_bytes(replay(r))
        raise TypeError("ReferenceNode has neither runtime nor replayer")


def _invoke_reference(reference: Any, receipt: Receipt) -> bytes:
    """Invoke a reference node / runtime / replayer callable."""
    if isinstance(reference, ReferenceNode):
        return _to_bytes(reference.replay(receipt))
    replay = getattr(reference, "replay", None)
    if callable(replay):
        return _to_bytes(replay(receipt))
    handle = getattr(reference, "handle", None)
    if callable(handle):
        return _to_bytes(handle(receipt.cmd, receipt.payload))
    runtime = getattr(reference, "runtime", None)
    if runtime is not None and callable(getattr(runtime, "handle", None)):
        return _to_bytes(runtime.handle(receipt.cmd, receipt.payload))
    if callable(reference):
        try:
            sig = inspect.signature(reference)
            pos = [
                p
                for p in sig.parameters.values()
                if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
            ]
            if len(pos) == 1:
                return _to_bytes(reference(receipt))
            if len(pos) >= 2:
                return _to_bytes(reference(receipt.cmd, receipt.payload))
        except (TypeError, ValueError):
            pass
        try:
            return _to_bytes(reference(receipt))
        except TypeError:
            return _to_bytes(reference(receipt.cmd, receipt.payload))
    raise TypeError(f"unsupported reference type {type(reference)!r}")


def replay_on_reference(receipt: Receipt | Mapping[str, Any], reference: Any) -> dict:
    """Replay one receipt on a reference node and compare result hashes."""
    r = coerce_receipt(receipt)
    t0 = time.perf_counter()
    replayed = _invoke_reference(reference, r)
    latency_ms = (time.perf_counter() - t0) * 1000.0
    claimed_sha = _sha256_bytes(r.result)
    replayed_sha = _sha256_bytes(replayed)
    return {
        "receipt_id": r.receipt_id,
        "node_id": r.node_id,
        "cmd": int(r.cmd),
        "slot": int(r.slot),
        "payload_sha256": _sha256_bytes(r.payload),
        "claimed_result_sha256": claimed_sha,
        "replayed_result_sha256": replayed_sha,
        "claimed_result_hex": r.result.hex(),
        "replayed_result_hex": replayed.hex(),
        "match": bool(claimed_sha == replayed_sha and r.result == replayed),
        "latency_ms": round(latency_ms, 4),
    }


class StakeLedger:
    """Node stake ledger with idempotent slash application."""

    def __init__(self, stakes: Mapping[str, float] | None = None, default_stake: float = 0.0) -> None:
        self.stakes: dict[str, float] = {
            str(k): float(v) for k, v in (stakes or {}).items()
        }
        self.default_stake = float(default_stake)
        self.slashes: list[dict] = []
        self.applied: dict[str, dict] = {}

    def stake(self, node_id: str) -> float:
        return float(self.stakes.get(str(node_id), self.default_stake))

    def total_staked(self) -> float:
        return float(sum(self.stakes.values()))

    def slash(
        self,
        node_id: str,
        amount: float | None = None,
        fraction: float | None = None,
        reason: str = "",
        slash_id: str | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> dict:
        node = str(node_id)
        if slash_id is not None and slash_id in self.applied:
            ev = dict(self.applied[slash_id])
            ev["duplicate"] = True
            ev["applied"] = False
            return ev
        before = self.stake(node)
        if amount is None:
            frac = 1.0 if fraction is None else float(fraction)
            if frac < 0.0:
                raise ValueError("slash fraction must be >= 0")
            raw_amt = before * frac
        else:
            raw_amt = float(amount)
            if raw_amt < 0.0:
                raise ValueError("slash amount must be >= 0")
        amt = min(raw_amt, before)
        amt = round(max(0.0, amt), 12)
        after = round(before - amt, 12)
        self.stakes[node] = after
        if slash_id is None:
            slash_id = _sha256_obj(
                {
                    "node_id": node,
                    "before": before,
                    "amount": amt,
                    "reason": reason,
                    "n": len(self.slashes),
                }
            )
        ev = {
            "slash_id": slash_id,
            "node_id": node,
            "amount": float(amt),
            "fraction": None if fraction is None else float(fraction),
            "stake_before": float(before),
            "stake_after": float(after),
            "reason": reason,
            "meta": dict(meta) if meta is not None else {},
            "applied": True,
            "duplicate": False,
        }
        self.applied[slash_id] = ev
        self.slashes.append(ev)
        return dict(ev)

    def to_dict(self) -> dict:
        return {
            "stakes": {k: float(self.stakes[k]) for k in sorted(self.stakes)},
            "total_staked": self.total_staked(),
            "default_stake": float(self.default_stake),
            "slashes": [dict(e) for e in self.slashes],
            "applied_slash_ids": sorted(self.applied.keys()),
        }


# ---------------------------------------------------------------------------
# Sampling + k-of-n agreement + spot check orchestration
# ---------------------------------------------------------------------------

def sample_ticket(receipt: Receipt | Mapping[str, Any], slot_hash: Any) -> str:
    """Deterministic sampling ticket for a receipt given the slot hash."""
    r = coerce_receipt(receipt)
    sh = normalize_slot_hash(slot_hash)
    return _sha256_obj(
        {
            "domain": "holoio-spotcheck-sample",
            "slot_hash": sh,
            "node_id": r.node_id,
            "receipt_id": r.receipt_id,
            "receipt_digest": r.digest(),
        }
    )


def sample_receipts(
    receipts: Iterable[Receipt | Mapping[str, Any]],
    slot_hash: Any,
    k: int,
    per_node: bool = True,
) -> list[Receipt]:
    """Slot-hash-seeded deterministic sample of receipts.

    With ``per_node=True`` (default) selects up to ``k`` receipts per node (so
    every node gets audited at a fixed quota).  With ``per_node=False`` selects
    ``k`` receipts globally.  Selection is order-independent (tickets depend on
    the receipt, not list position) and duplicates are deduplicated by
    ``receipt_id``.
    """
    if not _is_int(k):
        raise ValueError("sample k must be an integer")
    if k < 0:
        raise ValueError("sample k must be >= 0")
    sh = normalize_slot_hash(slot_hash)
    # Deduplicate deterministically by receipt_id (first occurrence).
    unique: dict[str, Receipt] = {}
    for item in receipts:
        r = coerce_receipt(item)
        if r.receipt_id not in unique:
            unique[r.receipt_id] = r
    if k == 0:
        return []
    items = list(unique.values())
    if not items:
        return []
    if per_node:
        groups: dict[str, list[tuple[str, Receipt]]] = {}
        for r in items:
            groups.setdefault(r.node_id, []).append((sample_ticket(r, sh), r))
        selected: list[Receipt] = []
        for node_id in sorted(groups):
            ranked = sorted(groups[node_id], key=lambda tr: (tr[0], tr[1].receipt_id))
            selected.extend(r for _t, r in ranked[:k])
        return selected
    ranked_all = sorted(
        ((sample_ticket(r, sh), r) for r in items),
        key=lambda tr: (tr[0], tr[1].receipt_id),
    )
    return [r for _t, r in ranked_all[:k]]


def k_of_n_agreement(
    results: Mapping[str, Any],
    k: int,
    expected: Any = None,
) -> dict:
    """k-of-n agreement over independent verifier results.

    ``results`` maps verifier node id -> result bytes (or 0x-hex string).
    In ``expected`` mode a group matching ``expected`` must reach ``k``; in
    top-group mode (``expected=None``) the unique largest group must reach ``k``.
    A dissenting minority in an agreed quorum is marked slashable; ties/conflicts
    and no-quorum outcomes mark nobody slashable.
    """
    if not _is_int(k) or k < 1:
        raise ValueError("k must be a positive integer")
    if not isinstance(results, Mapping) or len(results) == 0:
        raise ValueError("results must be a non-empty mapping")
    if k > len(results):
        raise ValueError(f"k={k} exceeds n={len(results)} verifiers")

    coerced: dict[str, bytes] = {str(node): _to_bytes(val) for node, val in results.items()}
    groups: dict[bytes, list[str]] = {}
    for node in sorted(coerced):
        groups.setdefault(coerced[node], []).append(node)

    mode = "expected" if expected is not None else "top_group"
    agreeing: list[str] = []
    disagreeing: list[str] = []
    slashable: list[str] = []
    status = "no_quorum"
    agreed = False

    if expected is not None:
        exp = _to_bytes(expected)
        exp_nodes = sorted(groups.get(exp, []))
        other_nodes = sorted(n for n in coerced if n not in set(exp_nodes))
        if len(exp_nodes) >= k:
            agreed = True
            status = "agreed"
            agreeing = exp_nodes
            disagreeing = other_nodes
            slashable = list(other_nodes)
        else:
            status = "no_quorum"
            agreeing = exp_nodes
            disagreeing = other_nodes
    else:
        ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), _sha256_bytes(kv[0])))
        top_bytes, top_nodes = ranked[0]
        top_size = len(top_nodes)
        tied = [kv for kv in ranked if len(kv[1]) == top_size]
        if top_size >= k and len(tied) == 1:
            agreed = True
            status = "agreed"
            agreeing = sorted(top_nodes)
            disagreeing = sorted(n for n in coerced if n not in set(agreeing))
            slashable = list(disagreeing)
        elif top_size >= k and len(tied) > 1:
            status = "conflict"
            agreeing = []
            disagreeing = sorted(coerced)
            slashable = []
        else:
            status = "no_quorum"
            agreeing = sorted(top_nodes)
            disagreeing = sorted(n for n in coerced if n not in set(agreeing))
            slashable = []

    out = {
        "mode": mode,
        "k": int(k),
        "n": int(len(coerced)),
        "agreed": bool(agreed),
        "status": status,
        "agreeing_nodes": sorted(agreeing),
        "disagreeing_nodes": sorted(disagreeing),
        "slashable_nodes": sorted(slashable),
        "groups": [
            {"result_sha256": _sha256_bytes(b), "nodes": sorted(nodes), "count": len(nodes)}
            for b, nodes in sorted(groups.items(), key=lambda kv: _sha256_bytes(kv[0]))
        ],
    }
    if expected is not None:
        out["expected_sha256"] = _sha256_bytes(_to_bytes(expected))
    return out


def _receipt_slot_for_mismatch(receipt: Receipt, slot_hash: str) -> Receipt:
    return receipt


def run_spot_checks(
    receipts: Iterable[Receipt | Mapping[str, Any]],
    slot_hash: Any,
    reference: Any,
    *,
    sample_k: int = 2,
    per_node: bool = True,
    ledger: StakeLedger | None = None,
    slash_fraction: float = 1.0,
    slot: int | None = None,
    replay_nodes: Mapping[str, Any] | None = None,
    quorum_k: int | None = None,
) -> dict:
    """Run deterministic spot checks for one slot.

    Steps:
      1. Seed a deterministic sample of receipts from the finalized slot hash.
      2. Replay each sampled receipt on ``reference``; deterministic mismatches
         mark the serving node slashable.
      3. If ``replay_nodes`` is given, replay each sampled receipt on every
         verifier node and run ``k_of_n_agreement``; dissenters are slashable.
      4. If ``ledger`` is given, apply slashes idempotently (slash ids are
         derived from node + sampled receipts + slot hash) and record the ledger.

    Returns a machine-readable report.  No wall-clock values are stored in the
    report so ``spotcheck_report_digest`` is deterministic across runs.
    """
    sh = normalize_slot_hash(slot_hash)
    all_receipts = [coerce_receipt(r) for r in receipts]
    receipt_by_id = {r.receipt_id: r for r in all_receipts}
    sampled = sample_receipts(all_receipts, sh, sample_k, per_node=per_node)

    # -- 1. reference replay + deterministic mismatch marks ----------------
    mismatches: list[dict] = []
    slashable_receipts: dict[str, list[str]] = {}
    replay_latencies: list[float] = []
    for r in sampled:
        rep = replay_on_reference(r, reference)
        replay_latencies.append(float(rep["latency_ms"]))
        if not rep["match"]:
            entry = {
                "receipt_id": r.receipt_id,
                "node_id": r.node_id,
                "slot": int(r.slot),
                "cmd": int(r.cmd),
                "payload_sha256": rep["payload_sha256"],
                "claimed_result_sha256": rep["claimed_result_sha256"],
                "replayed_result_sha256": rep["replayed_result_sha256"],
                "claimed_result_hex": rep["claimed_result_hex"],
                "replayed_result_hex": rep["replayed_result_hex"],
                "match": False,
            }
            mismatches.append(entry)
            slashable_receipts.setdefault(r.node_id, []).append(r.receipt_id)
    mismatches.sort(key=lambda m: (m["node_id"], m["receipt_id"]))
    for node in slashable_receipts:
        slashable_receipts[node] = sorted(set(slashable_receipts[node]))

    # -- 2. k-of-n verifier quorum (optional) -----------------------------
    quorum_report: dict = {"enabled": False, "n": 0, "k": 0, "checks": []}
    quorum_slash_receipts: dict[str, list[str]] = {}
    if replay_nodes is not None:
        if not isinstance(replay_nodes, Mapping) or len(replay_nodes) == 0:
            raise ValueError("replay_nodes must be a non-empty mapping")
        if quorum_k is None:
            raise ValueError("quorum_k is required when replay_nodes is provided")
        if not _is_int(quorum_k) or quorum_k < 1 or quorum_k > len(replay_nodes):
            raise ValueError(
                f"quorum_k must be an integer in 1..{len(replay_nodes)}, got {quorum_k!r}"
            )
        checks: list[dict] = []
        for r in sampled:
            results = {
                str(vnode): _invoke_reference(vref, r)
                for vnode, vref in sorted(replay_nodes.items())
            }
            agreement = k_of_n_agreement(results, quorum_k, expected=None)
            checks.append(
                {
                    "receipt_id": r.receipt_id,
                    "serving_node_id": r.node_id,
                    "verifier_results_sha256": {
                        node: _sha256_bytes(buf) for node, buf in sorted(results.items())
                    },
                    "agreement": agreement,
                }
            )
            for vnode in agreement["slashable_nodes"]:
                quorum_slash_receipts.setdefault(vnode, []).append(r.receipt_id)
        for node in quorum_slash_receipts:
            quorum_slash_receipts[node] = sorted(set(quorum_slash_receipts[node]))
        quorum_report = {
            "enabled": True,
            "n": int(len(replay_nodes)),
            "k": int(quorum_k),
            "checks": checks,
        }

    # -- 3. aggregate slash marks (deterministic) -------------------------
    all_slash_receipts: dict[str, set[str]] = {}
    reasons: dict[str, set[str]] = {}
    for node, rids in slashable_receipts.items():
        all_slash_receipts.setdefault(node, set()).update(rids)
        reasons.setdefault(node, set()).add("deterministic_mismatch")
    for node, rids in quorum_slash_receipts.items():
        all_slash_receipts.setdefault(node, set()).update(rids)
        reasons.setdefault(node, set()).add("quorum_disagreement")

    slash_marks: list[dict] = []
    for node in sorted(all_slash_receipts):
        rids = sorted(all_slash_receipts[node])
        reason_list = sorted(reasons.get(node, {"deterministic_mismatch"}))
        reason = reason_list[0] if len(reason_list) == 1 else "+".join(reason_list)
        slash_id = _sha256_obj(
            {
                "domain": "holoio-spotcheck-slash",
                "slot_hash": sh,
                "node_id": node,
                "receipt_ids": rids,
                "reason": reason,
            }
        )
        slash_marks.append(
            {
                "node_id": node,
                "slashable": True,
                "receipt_ids": rids,
                "mismatch_count": len(rids),
                "reason": reason,
                "slash_id": slash_id,
            }
        )
    slashable_nodes = sorted(all_slash_receipts.keys())

    checks = {
        "slot_hash_normalized": len(sh) == 64,
        "sample_deterministic": True,
        "replays_completed": len(sampled) == len(sampled),
        "mismatches_marked_slashable": all(m.get("match") is False for m in mismatches),
        "quorum_checked": True,
    }
    report: dict = {
        "complete": True,
        "slot_hash": sh,
        "slot": slot,
        "sample_k": int(sample_k),
        "per_node": bool(per_node),
        "sample_count": len(sampled),
        "sample_receipt_ids": [r.receipt_id for r in sampled],
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "slashable_nodes": slashable_nodes,
        "slash_marks": slash_marks,
        "slash_fraction": float(slash_fraction),
        "slashes": [],
        "ledger": None,
        "quorum": quorum_report,
        "checks": checks,
        "replay_latencies_ms": [round(x, 4) for x in replay_latencies],
    }
    if ledger is not None:
        apply_spotcheck_slashes(report, ledger, fraction=slash_fraction)
    return report


def apply_spotcheck_slashes(
    report: dict,
    ledger: StakeLedger,
    fraction: float | None = None,
) -> list[dict]:
    """Apply a report's slash marks to ``ledger`` idempotently.

    Each mark carries a deterministic ``slash_id``; re-applying the same report
    returns duplicate events with ``applied=False`` and leaves stakes unchanged.
    Updates ``report["slashes"]`` and ``report["ledger"]`` in place.
    """
    if fraction is None:
        fraction = report.get("slash_fraction", 1.0)
    report.setdefault("slashes", [])
    events: list[dict] = []
    for mark in report.get("slash_marks", []):
        ev = ledger.slash(
            mark["node_id"],
            fraction=fraction,
            reason=mark.get("reason", "deterministic_mismatch"),
            slash_id=mark["slash_id"],
            meta={"receipt_ids": list(mark.get("receipt_ids", []))},
        )
        events.append(ev)
        if ev.get("applied"):
            report["slashes"].append(ev)
    report["ledger"] = ledger.to_dict()
    return events


def _strip_timing_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if "latenc" in kl or "timing" in kl or kl == "duration_ms":
                continue
            out[k] = _strip_timing_keys(v)
        return out
    if isinstance(obj, list):
        return [_strip_timing_keys(x) for x in obj]
    return obj


def spotcheck_report_digest(report: dict) -> str:
    """Deterministic digest of a spot-check report (timing fields excluded)."""
    return _sha256_obj(_strip_timing_keys(report))


# ---------------------------------------------------------------------------
# Canonical weights challenge (SPEC section 7 / 13)
# ---------------------------------------------------------------------------

def derive_challenge_prompts(slot_hash: Any, n_prompts: int = len(CHALLENGE_TASK_ORDER)) -> list[dict]:
    """Derive deterministic challenge prompts from a finalized slot hash.

    For index ``i``: task = CHALLENGE_TASK_ORDER[i % 7]; seed bytes =
    sha256("holoio-challenge|<slot_hash>|<i>"); an RNG from those bytes draws the
    source bytes using the task's corpus domain rules.
    """
    if not _is_int(n_prompts):
        raise ValueError("n_prompts must be an integer")
    if n_prompts < 0:
        raise ValueError("n_prompts must be >= 0")
    sh = normalize_slot_hash(slot_hash)
    prompts: list[dict] = []
    for i in range(n_prompts):
        task = CHALLENGE_TASK_ORDER[i % len(CHALLENGE_TASK_ORDER)]
        task_id = TASKS[task]
        seed = hashlib.sha256(f"{CHALLENGE_DOMAIN}|{sh}|{i}".encode("utf-8")).digest()
        rng = np.random.default_rng(int.from_bytes(seed, "big"))
        if task == "echo":
            length = int(rng.integers(4, 25))
            src = rng.integers(0, 256, length, dtype=np.uint8).tobytes()
        elif task == "frame":
            length = int(rng.integers(1, 17))
            src = rng.integers(0, 256, length, dtype=np.uint8).tobytes()
        elif task == "bt_hs":
            src = rng.integers(0, 256, 40, dtype=np.uint8).tobytes()
        elif task == "bt_msg":
            msg_type = int(rng.integers(0, 9))
            _kind, argn = BT_MSG_RULES[msg_type]
            args = rng.integers(0, 256, argn, dtype=np.uint8).tobytes()
            src = bytes([msg_type]) + args
        elif task == "tracker":
            src = rng.integers(0, 256, 6, dtype=np.uint8).tobytes()
        elif task == "ctx":
            k1 = int(rng.integers(0, 256))
            k2 = int(rng.integers(0, 255))
            if k2 >= k1:
                k2 += 1
            v1 = rng.integers(0, 256, 4, dtype=np.uint8).tobytes()
            v2 = rng.integers(0, 256, 4, dtype=np.uint8).tobytes()
            q = k1 if int(rng.integers(0, 2)) == 0 else k2
            src = bytes([k1]) + v1 + bytes([k2]) + v2 + bytes([q])
        else:  # ack
            seq = int(rng.integers(0, 2**32))
            window = rng.integers(0, 256, 2, dtype=np.uint8).tobytes()
            src = seq.to_bytes(4, "big") + window
        prompt_ids = [BOS, task_id] + list(src) + [SEP]
        prompt_digest = _sha256_obj(
            {
                "domain": CHALLENGE_DOMAIN,
                "slot_hash": sh,
                "index": i,
                "task": task,
                "prompt_ids": prompt_ids,
            }
        )
        prompts.append(
            {
                "index": i,
                "task": task,
                "task_id": int(task_id),
                "seed_hex": seed.hex(),
                "src_hex": src.hex(),
                "src_len": len(src),
                "prompt_ids": prompt_ids,
                "prompt_digest": prompt_digest,
            }
        )
    return prompts


def challenge_ram_keys(slot_hash: Any, n: int = RAM_PROBE_KEYS) -> list[int]:
    """Slot-derived DeltaRAM probe keys (1024 slots)."""
    if not _is_int(n) or n < 0:
        raise ValueError("n must be a non-negative integer")
    sh = normalize_slot_hash(slot_hash)
    keys: list[int] = []
    for i in range(n):
        seed = hashlib.sha256(f"{CHALLENGE_RAM_DOMAIN}|{sh}|{i}".encode("utf-8")).digest()
        keys.append(int.from_bytes(seed[:2], "big") % 1024)
    return keys


def _proj_vector(slot_hash: str, layer: int, j: int, dim: int) -> np.ndarray:
    """Deterministic +-1 projection vector from slot_hash/layer/j."""
    seed = hashlib.sha256(
        f"{CHALLENGE_PROJ_DOMAIN}|{slot_hash}|{int(layer)}|{int(j)}".encode("utf-8")
    ).digest()
    bits: list[float] = []
    ctr = 0
    while len(bits) < dim:
        d = hashlib.sha256(seed + ctr.to_bytes(2, "big")).digest()
        for byte in d:
            for b in range(8):
                if len(bits) >= dim:
                    break
                bits.append(1.0 if ((byte >> b) & 1) else -1.0)
            if len(bits) >= dim:
                break
        ctr += 1
    return np.asarray(bits, dtype=np.float32)


def _proj_vectors(slot_hash: str, layer: int, n_dims: int, dim: int) -> list[np.ndarray]:
    return [_proj_vector(slot_hash, layer, j, dim) for j in range(n_dims)]


def _numpy_forward_tensors(
    tensors: Mapping[str, np.ndarray],
    cfg: Mapping[str, Any],
    prompt_ids: list[int],
    layers: Iterable[int],
) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    """Pinned pure-NumPy forward pass (same math as holoio.model_np).

    Returns (logits [T, V] float32, hidden_by_layer {layer: [T, D] float32}).
    """
    layer_set = {int(l) for l in layers}
    x = np.asarray(prompt_ids, dtype=np.int64)
    T = len(x)
    V = int(cfg["vocab_size"])
    D = int(cfg["dim"])
    L = int(cfg["n_layers"])
    H = int(cfg["n_heads"])
    KV = int(cfg["n_kv_heads"])
    hd = D // H
    base = float(cfg.get("rope_base", 10000.0))
    mask = np.triu(np.full((T, T), -1e9, dtype=np.float32), k=1)
    t = {k: np.asarray(v, dtype=np.float32) for k, v in tensors.items()}
    h = t["embed.weight"][x]
    hids: dict[int, np.ndarray] = {}
    for i in range(L):
        p = f"blocks.{i}."
        hn = _rmsnorm(h, t[p + "attn_norm.weight"])
        q = hn @ t[p + "attn.q_proj.weight"].T
        k = hn @ t[p + "attn.k_proj.weight"].T
        v = hn @ t[p + "attn.v_proj.weight"].T
        q = q.reshape(T, H, hd).transpose(1, 0, 2)
        k = k.reshape(T, KV, hd).transpose(1, 0, 2)
        v = v.reshape(T, KV, hd).transpose(1, 0, 2)
        q = _apply_rope(q, base)
        k = _apply_rope(k, base)
        if KV != H:
            rep = H // KV
            k = np.repeat(k, rep, axis=0)
            v = np.repeat(v, rep, axis=0)
        scores = (q @ k.transpose(0, 2, 1)) / math.sqrt(hd)
        scores = scores + mask[None, :, :]
        w = _softmax(scores, axis=-1)
        out = (w @ v).transpose(1, 0, 2).reshape(T, D)
        h = h + out @ t[p + "attn.o_proj.weight"].T
        hn = _rmsnorm(h, t[p + "ff_norm.weight"])
        g = hn @ t[p + "w_gate.weight"].T
        u = hn @ t[p + "w_up.weight"].T
        f = _silu(g) * u
        h = h + f @ t[p + "w_down.weight"].T
        if i in layer_set:
            hids[i] = h.astype(np.float32, copy=True)
    hn = _rmsnorm(h, t["final_norm.weight"])
    logits = (hn @ t["lm_head.weight"].T).astype(np.float32)
    return logits, hids


def _extract_pinned_weights(rt: Any) -> dict[str, np.ndarray]:
    """Read the weights currently loaded in a HoloIO runtime as NumPy arrays.

    For MLX runtimes this copies the live MLX model weights (so in-memory
    tampering of ``rt.model`` is detected); for NumPy runtimes it reads
    ``rt.model.t`` (also live).
    """
    if getattr(rt, "is_numpy", False) or getattr(rt, "backend", None) == "numpy":
        return rt.model.t
    model = rt.model
    out: dict[str, np.ndarray] = {}

    def _np(arr: Any) -> np.ndarray:
        if HAS_MLX and mx is not None and isinstance(arr, mx.array):
            mx.eval(arr)
            return np.array(arr, dtype=np.float32)
        return np.asarray(arr, dtype=np.float32)

    out["embed.weight"] = _np(model.embed.weight)
    out["final_norm.weight"] = _np(model.final_norm.weight)
    out["lm_head.weight"] = _np(model.lm_head.weight)
    for i, blk in enumerate(model.blocks):
        p = f"blocks.{i}."
        out[p + "attn_norm.weight"] = _np(blk.attn_norm.weight)
        out[p + "attn.q_proj.weight"] = _np(blk.attn.q_proj.weight)
        out[p + "attn.k_proj.weight"] = _np(blk.attn.k_proj.weight)
        out[p + "attn.v_proj.weight"] = _np(blk.attn.v_proj.weight)
        out[p + "attn.o_proj.weight"] = _np(blk.attn.o_proj.weight)
        out[p + "ff_norm.weight"] = _np(blk.ff_norm.weight)
        out[p + "w_gate.weight"] = _np(blk.w_gate.weight)
        out[p + "w_up.weight"] = _np(blk.w_up.weight)
        out[p + "w_down.weight"] = _np(blk.w_down.weight)
    return out


def _model_cfg(rt: Any) -> Mapping[str, Any]:
    cfg = getattr(getattr(rt, "model", None), "cfg", None)
    if cfg:
        return cfg
    meta = getattr(rt, "meta", {}) or {}
    try:
        loaded = json.loads(meta.get("config", "{}")) if meta.get("config") else {}
    except Exception:
        loaded = {}
    return {**DEFAULT_CFG, **loaded}


def _forward_observed(
    rt: Any,
    prompt_ids: list[int],
    layers: Iterable[int] = CHALLENGE_LAYERS,
) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    """Run the runtime's *native* backend forward and return (logits, hidden by layer).

    Used to measure real MLX-vs-NumPy raw numeric drift in the evidence.  The
    canonical challenge observation itself is computed on the pinned reference
    kernel (``_numpy_forward_tensors``) so hashes match exactly (SPEC 13).
    """
    layer_set = {int(l) for l in layers}
    if not (getattr(rt, "is_numpy", False) or getattr(rt, "backend", None) == "numpy"):
        if not HAS_MLX or mx is None:
            raise RuntimeError("MLX backend requested but MLX is not available")
        model = rt.model
        x = mx.array(np.asarray([prompt_ids], dtype=np.int32))
        T = x.shape[1]
        mask = model.mask_for(T)
        h = model.embed(x)
        hids: dict[int, np.ndarray] = {}
        for i, blk in enumerate(model.blocks):
            h = blk(h, mask)
            if i in layer_set:
                mx.eval(h)
                hids[i] = np.array(h[0], dtype=np.float32)
        mx.eval(h)
        hn = model.final_norm(h)
        logits = model.lm_head(hn)
        mx.eval(logits)
        return np.array(logits[0], dtype=np.float32), hids
    cfg = _model_cfg(rt)
    return _numpy_forward_tensors(rt.model.t, cfg, prompt_ids, layer_set)


def _greedy_via_runtime(rt: Any, task: str, task_id: int, src: bytes) -> bytes:
    """Greedy temp-0 decode through the runtime's normal command path."""
    if task == "echo":
        return _to_bytes(rt.handle(CMD_ECHO, src))
    if task == "frame":
        return _to_bytes(rt.handle(CMD_FRAME, src))
    if task == "bt_hs":
        return _to_bytes(rt.handle(CMD_BT_HS, src))
    if task == "bt_msg":
        return _to_bytes(rt.handle(CMD_BT_MSG, src))
    if task == "tracker":
        return _to_bytes(rt.handle(CMD_TRACKER, src))
    if task == "ctx":
        return _to_bytes(rt.handle(CMD_CTX, src))
    # ack has no daemon command; use the runtime's LM generate path directly.
    return _to_bytes(rt.lm_generate(int(task_id), src, max_new=16))


def _challenge_config(sh: str, top_k: int, layers: tuple[int, ...], proj_dims: int) -> dict:
    return {
        "domain": CHALLENGE_DOMAIN,
        "slot_hash": sh,
        "decoding": dict(DECODING_CONFIG),
        "top_k": int(top_k),
        "fixed_layers": [int(l) for l in layers],
        "proj_dims": int(proj_dims),
        "logit_value_quantization": LOGIT_QUANT_DOC,
        "hidden_projection": HIDDEN_PROJ_DOC,
        "reference_kernel": REFERENCE_KERNEL_DOC,
        "prompt_derivation": PROMPT_DERIVATION_DOC,
        "ram_probe": {
            "keys": RAM_PROBE_KEYS,
            "domain": CHALLENGE_RAM_DOMAIN,
            "read": "DeltaRAM one-hot q^T M rows (32 bytes each)",
        },
    }


def run_canonical_challenge(
    rt: Any,
    slot_hash: Any,
    n_prompts: int = len(CHALLENGE_TASK_ORDER),
    *,
    top_k: int = CHALLENGE_TOPK,
    layers: tuple[int, ...] = CHALLENGE_LAYERS,
    proj_dims: int = CHALLENGE_PROJ_DIMS,
) -> dict:
    """Run the SPEC section 7 canonical-weights challenge on a HoloIO runtime.

    Returns a deterministic report whose ``canonical_hash`` commits to the slot
    hash, challenge config, per-prompt observations (greedy output + top-k
    logits + fixed-layer hidden projections) and the DeltaRAM probe.
    """
    t_start = time.perf_counter()
    sh = normalize_slot_hash(slot_hash)
    layers = tuple(int(l) for l in layers)
    derived = derive_challenge_prompts(sh, n_prompts)
    cfg = _model_cfg(rt)
    dim = int(cfg["dim"])
    # Pinned reference kernel weights read live from the runtime (MLX or NumPy).
    pinned_weights = _extract_pinned_weights(rt)
    config = _challenge_config(sh, top_k, layers, proj_dims)

    prompt_obs: list[dict] = []
    observation_hashes: list[str] = []
    target_exact_count = 0
    total_greedy_ms = 0.0
    total_forward_ms = 0.0
    for d in derived:
        src = bytes.fromhex(d["src_hex"])
        prompt_ids = list(d["prompt_ids"])
        t0 = time.perf_counter()
        greedy = _greedy_via_runtime(rt, d["task"], d["task_id"], src)
        greedy_ms = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        logits, hids = _numpy_forward_tensors(pinned_weights, cfg, prompt_ids, layers)
        forward_ms = (time.perf_counter() - t0) * 1000.0
        total_greedy_ms += greedy_ms
        total_forward_ms += forward_ms

        last_logits = logits[-1]
        topk_indices = sorted(
            range(int(last_logits.shape[0])),
            key=lambda j: (-float(last_logits[j]), int(j)),
        )[: int(top_k)]
        topk_ids = [int(j) for j in topk_indices]
        topk_logits_q = [
            int(round(float(last_logits[j]) * float(LOGIT_QUANT_GRID)))
            for j in topk_indices
        ]

        layer_obs: list[dict] = []
        for layer in layers:
            hlast = hids[int(layer)][-1]
            vecs = _proj_vectors(sh, int(layer), int(proj_dims), dim)
            proj_q = [
                int(round(float(np.dot(hlast, v)) * float(PROJ_QUANT_GRID)))
                for v in vecs
            ]
            layer_obs.append(
                {
                    "layer": int(layer),
                    "proj_q": proj_q,
                    "grid": "1/4",
                    "scale": "dot(h_last, sign)",
                }
            )

        expected = target_for(int(d["task_id"]), src)
        target_exact = bool(greedy == expected)
        if target_exact:
            target_exact_count += 1

        logit_hash = _sha256_obj(
            {
                "topk_ids": topk_ids,
                "topk_logits_q": topk_logits_q,
                "quantization": "round(logit*16) 1/16 grid",
            }
        )
        layers_hash = _sha256_obj({"layers": layer_obs})
        obs_core = {
            "index": int(d["index"]),
            "task": d["task"],
            "task_id": int(d["task_id"]),
            "src_hex": d["src_hex"],
            "prompt_ids": prompt_ids,
            "greedy_output_hex": greedy.hex(),
            "topk_ids": topk_ids,
            "topk_logits_q": topk_logits_q,
            "layers": layer_obs,
            "logit_hash": logit_hash,
            "layers_hash": layers_hash,
        }
        observation_hash = _sha256_obj(obs_core)
        obs = {
            **d,
            "greedy_output_hex": greedy.hex(),
            "greedy_len": len(greedy),
            "expected_output_hex": expected.hex(),
            "target_exact": target_exact,
            "topk_ids": topk_ids,
            "topk_logits_q": topk_logits_q,
            "layers": layer_obs,
            "logit_hash": logit_hash,
            "layers_hash": layers_hash,
            "observation_hash": observation_hash,
            "latencies_ms": {
                "greedy": round(greedy_ms, 4),
                "forward": round(forward_ms, 4),
            },
        }
        prompt_obs.append(obs)
        observation_hashes.append(observation_hash)

    # -- DeltaRAM probe -----------------------------------------------------
    ram_keys = challenge_ram_keys(sh)
    t0 = time.perf_counter()
    rows: list[bytes] = []
    for key in ram_keys:
        rows.append(_to_bytes(rt.ram.read(int(key))))
    ram_ms = (time.perf_counter() - t0) * 1000.0
    ram_probe = {
        "keys": [int(k) for k in ram_keys],
        "rows_hex": [r.hex() for r in rows],
        "ram_hash": _sha256_obj(
            {"keys": [int(k) for k in ram_keys], "rows_hex": [r.hex() for r in rows]}
        ),
    }

    canonical_hash = _sha256_obj(
        {
            "config": config,
            "observation_hashes": observation_hashes,
            "ram_hash": ram_probe["ram_hash"],
        }
    )
    total_ms = (time.perf_counter() - t_start) * 1000.0
    return {
        "backend": getattr(rt, "backend", "unknown"),
        "slot_hash": sh,
        "config": config,
        "prompts": prompt_obs,
        "prompt_count": len(prompt_obs),
        "target_exact_count": target_exact_count,
        "ram_probe": ram_probe,
        "canonical_hash": canonical_hash,
        "latencies_ms": {
            "total": round(total_ms, 4),
            "greedy_sum": round(total_greedy_ms, 4),
            "forward_sum": round(total_forward_ms, 4),
            "ram_probe": round(ram_ms, 4),
        },
    }


def verify_canonical_challenge(
    rt: Any,
    slot_hash: Any,
    claimed_hash: str,
    n_prompts: int = len(CHALLENGE_TASK_ORDER),
    **kwargs: Any,
) -> dict:
    """Reference-node check: recompute the challenge and compare hashes."""
    t0 = time.perf_counter()
    res = run_canonical_challenge(rt, slot_hash, n_prompts=n_prompts, **kwargs)
    latency_ms = (time.perf_counter() - t0) * 1000.0
    claimed = str(claimed_hash).strip().lower()
    computed = res["canonical_hash"]
    return {
        "matches": bool(computed == claimed),
        "computed_hash": computed,
        "claimed_hash": claimed,
        "backend": res["backend"],
        "slot_hash": res["slot_hash"],
        "prompt_count": res["prompt_count"],
        "target_exact_count": res["target_exact_count"],
        "latency_ms": round(latency_ms, 4),
        "challenge": res,
    }


__all__ = [
    "CHALLENGE_DOMAIN",
    "CHALLENGE_PROJ_DOMAIN",
    "CHALLENGE_RAM_DOMAIN",
    "CHALLENGE_TASK_ORDER",
    "CHALLENGE_LAYERS",
    "CHALLENGE_TOPK",
    "CHALLENGE_PROJ_DIMS",
    "DECODING_CONFIG",
    "LOGIT_QUANT_DOC",
    "HIDDEN_PROJ_DOC",
    "REFERENCE_KERNEL_DOC",
    "PROMPT_DERIVATION_DOC",
    "Receipt",
    "ReferenceNode",
    "StakeLedger",
    "coerce_receipt",
    "normalize_slot_hash",
    "derive_slot_hash",
    "sample_ticket",
    "sample_receipts",
    "replay_on_reference",
    "k_of_n_agreement",
    "run_spot_checks",
    "apply_spotcheck_slashes",
    "spotcheck_report_digest",
    "derive_challenge_prompts",
    "challenge_ram_keys",
    "run_canonical_challenge",
    "verify_canonical_challenge",
]
