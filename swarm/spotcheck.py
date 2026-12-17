"""Swarm spot checks and canonical-weight challenges.

Implements three related pieces of the HoloIO swarm spec:

* SPEC section 6 -- spot checks: a deterministic sample of receipts seeded by
  the finalized slot hash, replayed on a reference node; a deterministic
  mismatch makes the serving node's stake slashable; optional k-of-n agreement
  across independent replay (verifier) nodes.
* SPEC section 7 -- proof a node runs the canonical weights: challenge prompts
  derived deterministically from a finalized slot hash, temperature-0 greedy
  decoding, and a hash of the top-k final logits plus fixed-layer hidden
  projections (with a DeltaRAM probe for the other in-weight organ).
* SPEC section 13 -- the challenge hash is computed on pinned reference kernels
  (or CPU) so hashes match exactly.  The local HOLOIO-1 evidence demonstrates
  exact MLX <-> NumPy hash parity with documented quantization grids.

Nothing in this module writes to a checkpoint on disk.  Tamper helpers operate
only on in-memory arrays / tensors.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np


# ---------------------------------------------------------------------------
# Small deterministic helpers
# ---------------------------------------------------------------------------

SPOTCHECK_DOMAIN = "holoio-spotcheck-v1"
SLASH_DOMAIN = "holoio-slash-v1"
CHALLENGE_DOMAIN = "holoio-challenge"
CHALLENGE_PROJ_DOMAIN = "holoio-layer-proj"
CHALLENGE_RAM_DOMAIN = "holoio-challenge-ram"
CHALLENGE_TASK_ORDER = ("echo", "frame", "bt_hs", "bt_msg", "tracker", "ctx", "ack")
CHALLENGE_TOPK = 8
CHALLENGE_LAYERS = (0, 2, 5)
CHALLENGE_LOGIT_QUANT = 16  # quantize logit values to a 1/16 grid
CHALLENGE_HIDDEN_QUANT = 4  # quantize hidden projections to a 1/4 grid
CHALLENGE_PROJ_DIMS = 8
CHALLENGE_RAM_NKEYS = 4
CHALLENGE_RAM_SLOTS = 1024


def _canonical_json(obj: Any) -> bytes:
    """Deterministic JSON encoding used for every hash in this module."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(bytes(data)).hexdigest()


def _bytes_from_any(value: Any, field: str = "value") -> bytes:
    """Best-effort bytes coercion.

    * bytes-like -> unchanged
    * ``0x``-prefixed string -> hex decoded
    * other string -> UTF-8 bytes (explicit ``*_hex`` mapping keys decode hex)
    * list/tuple of ints 0..255 -> bytes
    """
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, str):
        s = value
        if s.startswith(("0x", "0X")):
            return bytes.fromhex(s[2:])
        return s.encode("utf-8")
    if isinstance(value, (list, tuple)) and all(
        isinstance(x, int) and 0 <= x <= 255 for x in value
    ):
        return bytes(value)
    raise TypeError(f"{field}: cannot coerce {type(value).__name__} to bytes")


def _hex_from_mapping(mapping: Mapping[str, Any], key: str) -> bytes:
    raw = mapping[key]
    s = str(raw)
    if s.startswith(("0x", "0X")):
        s = s[2:]
    return bytes.fromhex(s)


def _deterministic_stream(seed: bytes, n: int) -> bytes:
    """SHA-256 counter-mode byte stream: block_j = sha256(seed || j_be32)."""
    out = bytearray()
    counter = 0
    while len(out) < n:
        out.extend(hashlib.sha256(seed + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(out[:n])


def _qround(value: float, scale: int) -> int:
    """Deterministic round-to-grid: floor(x * scale + 0.5)."""
    return int(math.floor(float(value) * float(scale) + 0.5))


# ---------------------------------------------------------------------------
# Slot hash helpers
# ---------------------------------------------------------------------------

def normalize_slot_hash(slot_hash: Any) -> str:
    """Return a 64-char lowercase hex slot-hash seed.

    Accepts a 32-byte digest, any bytes (SHA-256 hashed), an int slot number
    (hashed as ``slot:<n>``), a 64-char hex string (optionally ``0x``-prefixed),
    or any other string (SHA-256 hashed).
    """
    if isinstance(slot_hash, (bytes, bytearray, memoryview)):
        raw = bytes(slot_hash)
        if len(raw) == 32:
            return raw.hex()
        return hashlib.sha256(raw).hexdigest()
    if isinstance(slot_hash, int) and not isinstance(slot_hash, bool):
        return hashlib.sha256(f"slot:{slot_hash}".encode("utf-8")).hexdigest()
    s = str(slot_hash)
    if s.startswith(("0x", "0X")):
        s = s[2:]
    if len(s) == 64:
        try:
            int(s, 16)
            return s.lower()
        except ValueError:
            pass
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def derive_slot_hash(slot: int, anchor: bytes | str = b"mock-finalized") -> str:
    """Deterministic stand-in for a finalized Solana slot hash / memo anchor.

    In production the slot hash comes from the finalized Solana slot's blockhash
    (or the memo carrying the graph merkle root).  Offline tests derive it
    deterministically from the slot number and an anchor string.
    """
    a = anchor if isinstance(anchor, (bytes, bytearray)) else str(anchor).encode("utf-8")
    return hashlib.sha256(
        b"holoio-slot|" + str(int(slot)).encode("ascii") + b"|" + bytes(a)
    ).hexdigest()


# ---------------------------------------------------------------------------
# Receipts
# ---------------------------------------------------------------------------

_DEFAULT_CMD_BY_NAME = {
    "echo": 0x01,
    "frame": 0x02,
    "tcp_synack": 0x03,
    "udp_echo": 0x04,
    "bt_hs": 0x05,
    "bt_msg": 0x06,
    "tracker": 0x07,
    "ctx": 0x08,
    "onion": 0x09,
    "onion_pub": 0x0A,
    "mem_w": 0x0B,
    "mem_r": 0x0C,
    "mem_wp": 0x0D,
    "mem_rp": 0x0E,
    "holo_rt": 0x0F,
    "info": 0x10,
    "xmem_add": 0x11,
    "xmem_query": 0x12,
    "xmem_stats": 0x13,
}


def _cmd_to_int(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("cmd must be int or command name, not bool")
    if isinstance(value, int):
        return int(value)
    if isinstance(value, str):
        if value.startswith(("0x", "0X")):
            return int(value, 16)
        if value.isdigit():
            return int(value)
        try:
            from holoio.protocol import CMD_NAMES

            by_name = {name: code for code, name in CMD_NAMES.items()}
        except Exception:  # pragma: no cover - pure spotcheck with no holoio import
            by_name = dict(_DEFAULT_CMD_BY_NAME)
        if value in by_name:
            return int(by_name[value])
    raise ValueError(f"cannot interpret cmd {value!r}")


@dataclasses.dataclass(frozen=True)
class Receipt:
    """Minimal replayable receipt for spot checks.

    SPEC section 0 keeps three separate fields: ``payment`` (demand signal),
    ``verification`` (independent check), and ``slot`` (manifest eligibility).
    Spot checks replay ``cmd`` + ``payload`` and compare the deterministic
    ``result`` bytes.  Bytes are stored as bytes in memory and as explicit
    ``payload_hex`` / ``result_hex`` keys in JSON.
    """

    receipt_id: str
    node_id: str
    cmd: int
    payload: bytes
    result: bytes
    slot: int = 0
    payment: Any = None
    verification: Any = None

    def to_dict(self) -> dict:
        return {
            "receipt_id": self.receipt_id,
            "node_id": self.node_id,
            "cmd": int(self.cmd),
            "payload_hex": bytes(self.payload).hex(),
            "result_hex": bytes(self.result).hex(),
            "slot": int(self.slot),
            "payment": self.payment,
            "verification": self.verification,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Receipt":
        if "payload_hex" in data:
            payload = _hex_from_mapping(data, "payload_hex")
        elif "payload_bytes" in data:
            payload = _bytes_from_any(data["payload_bytes"], "payload_bytes")
        elif "payload" in data:
            payload = _bytes_from_any(data["payload"], "payload")
        elif "input" in data:
            payload = _bytes_from_any(data["input"], "input")
        else:
            raise KeyError("receipt mapping has no payload/payload_hex/input")

        if "result_hex" in data:
            result = _hex_from_mapping(data, "result_hex")
        elif "result_bytes" in data:
            result = _bytes_from_any(data["result_bytes"], "result_bytes")
        elif "result" in data:
            result = _bytes_from_any(data["result"], "result")
        elif "output" in data:
            result = _bytes_from_any(data["output"], "output")
        elif "response" in data:
            result = _bytes_from_any(data["response"], "response")
        else:
            raise KeyError("receipt mapping has no result/result_hex/output")

        cmd_raw = data.get("cmd", data.get("command", data.get("op")))
        if cmd_raw is None:
            raise KeyError("receipt mapping has no cmd/command/op")
        cmd = _cmd_to_int(cmd_raw)
        node_id = str(data.get("node_id", data.get("node", data.get("worker", data.get("server", "unknown")))))
        slot = int(data.get("slot", 0) or 0)
        receipt_id = data.get("receipt_id", data.get("id", data.get("rid")))
        if receipt_id is None:
            base = {
                "node_id": node_id,
                "cmd": cmd,
                "payload_hex": payload.hex(),
                "result_hex": result.hex(),
                "slot": slot,
                "payment": data.get("payment"),
                "verification": data.get("verification"),
            }
            receipt_id = "auto-" + _sha256_hex(_canonical_json(base))[:16]
        return cls(
            receipt_id=str(receipt_id),
            node_id=node_id,
            cmd=cmd,
            payload=payload,
            result=result,
            slot=slot,
            payment=data.get("payment"),
            verification=data.get("verification"),
        )

    def digest(self) -> str:
        return _sha256_hex(_canonical_json(self.to_dict()))


def coerce_receipt(obj: Any) -> Receipt:
    """Accept a Receipt, mapping, or attribute object and return a Receipt."""
    if isinstance(obj, Receipt):
        return obj
    if isinstance(obj, Mapping):
        return Receipt.from_dict(obj)
    # attribute-style object
    data: dict[str, Any] = {}
    for attr in (
        "receipt_id", "id", "rid", "node_id", "node", "worker", "cmd", "command", "op",
        "payload", "payload_hex", "input", "result", "result_hex", "output", "response",
        "slot", "payment", "verification",
    ):
        if hasattr(obj, attr):
            data[attr] = getattr(obj, attr)
    if not data:
        raise TypeError(f"cannot coerce {type(obj).__name__} to Receipt")
    return Receipt.from_dict(data)


# ---------------------------------------------------------------------------
# Section 6: deterministic spot-check sampling
# ---------------------------------------------------------------------------

def sample_ticket(receipt: Any, slot_hash: Any, *, salt: str = SPOTCHECK_DOMAIN) -> str:
    """Deterministic sampling ticket: sha256(salt|slot_hash|receipt_digest)."""
    r = coerce_receipt(receipt)
    sh = normalize_slot_hash(slot_hash)
    return _sha256_hex(f"{salt}|{sh}|{r.digest()}".encode("utf-8"))


def sample_receipts(
    receipts: Iterable[Any],
    slot_hash: Any,
    k: int,
    *,
    salt: str = SPOTCHECK_DOMAIN,
    per_node: bool = True,
) -> list[Receipt]:
    """Slot-hash-seeded deterministic sample of receipts.

    Ranking is by ``(ticket, receipt_digest)`` where the ticket is a SHA-256 of
    ``salt | slot_hash_hex | receipt_digest``.  This is independent of input
    ordering.  With ``per_node=True`` up to ``k`` receipts are sampled for each
    node (node ids processed in sorted order) so every node gets spot-checked.
    With ``per_node=False`` the global top ``k`` tickets are returned.
    """
    if k <= 0:
        return []
    sh = normalize_slot_hash(slot_hash)
    unique: dict[str, Receipt] = {}
    for raw in receipts:
        r = coerce_receipt(raw)
        unique.setdefault(r.digest(), r)
    recs = list(unique.values())

    def rank_key(r: Receipt):
        return (bytes.fromhex(sample_ticket(r, sh, salt=salt)), r.digest())

    if not per_node:
        return sorted(recs, key=rank_key)[: int(k)]

    groups: dict[str, list[Receipt]] = {}
    for r in recs:
        groups.setdefault(r.node_id, []).append(r)
    selected: list[Receipt] = []
    for node_id in sorted(groups):
        ranked = sorted(groups[node_id], key=rank_key)
        selected.extend(ranked[: int(k)])
    return selected


# ---------------------------------------------------------------------------
# Section 6: reference replay
# ---------------------------------------------------------------------------

def _invoke_reference(reference: Any, receipt: Receipt) -> bytes:
    if hasattr(reference, "replay") and callable(getattr(reference, "replay")):
        return _bytes_from_any(reference.replay(receipt), "replayed result")
    if hasattr(reference, "handle") and callable(getattr(reference, "handle")):
        return _bytes_from_any(reference.handle(receipt.cmd, receipt.payload), "replayed result")
    if callable(reference):
        try:
            out = reference(receipt.cmd, receipt.payload)
        except TypeError:
            out = reference(receipt)
        return _bytes_from_any(out, "replayed result")
    raise TypeError(
        "reference must expose .handle(cmd, payload), .replay(receipt), or be callable"
    )


class ReferenceNode:
    """Reference node wrapper for a HoloIO runtime or custom replay callable."""

    def __init__(
        self,
        runtime: Any = None,
        replayer: Callable[[Receipt], bytes] | None = None,
        name: str = "reference",
    ):
        self.runtime = runtime
        self.replayer = replayer
        self.name = name

    def replay(self, receipt: Any) -> bytes:
        r = coerce_receipt(receipt)
        if self.replayer is not None:
            return _bytes_from_any(self.replayer(r), "replayed result")
        if self.runtime is None:
            raise ValueError("ReferenceNode needs runtime or replayer")
        return _bytes_from_any(self.runtime.handle(r.cmd, r.payload), "replayed result")

    def handle(self, cmd: int, payload: bytes) -> bytes:
        if self.runtime is None:
            raise ValueError("ReferenceNode needs runtime for handle()")
        return _bytes_from_any(self.runtime.handle(cmd, payload), "replayed result")


def replay_on_reference(receipt: Any, reference: Any) -> dict:
    """Replay one receipt on a reference node; compare deterministic bytes."""
    r = coerce_receipt(receipt)
    t0 = time.perf_counter()
    replayed = _invoke_reference(reference, r)
    latency_ms = (time.perf_counter() - t0) * 1000.0
    match = replayed == r.result
    return {
        "receipt_id": r.receipt_id,
        "node_id": r.node_id,
        "cmd": int(r.cmd),
        "payload_sha256": _sha256_hex(r.payload),
        "claimed_result_sha256": _sha256_hex(r.result),
        "replayed_result_sha256": _sha256_hex(replayed),
        "replayed_result_hex": replayed.hex(),
        "match": bool(match),
        "latency_ms": round(latency_ms, 4),
    }


# ---------------------------------------------------------------------------
# Section 6: k-of-n agreement and stake slashing
# ---------------------------------------------------------------------------

def k_of_n_agreement(
    replays: Mapping[str, Any],
    k: int,
    *,
    expected: Any | None = None,
) -> dict:
    """Evaluate k-of-n agreement over independent replay results.

    ``replays`` maps node id -> result bytes.  If ``expected`` is supplied it is
    the reference result and agreement means at least ``k`` nodes match it.
    Otherwise the largest exact-result group is used; if two different results
    each reach ``k`` votes the outcome is a ``conflict`` (no slash) rather than
    arbitrarily choosing a winner.  Disagreeing nodes are marked slashable only
    when agreement is established.
    """
    if not isinstance(replays, Mapping) or not replays:
        raise ValueError("replays must be a non-empty mapping of node_id -> result")
    n = len(replays)
    if isinstance(k, bool) or not isinstance(k, int) or k <= 0 or k > n:
        raise ValueError(f"k must be an integer in 1..{n}, got {k!r}")

    norm: dict[str, bytes] = {}
    for node, val in replays.items():
        norm[str(node)] = _bytes_from_any(val, f"replay[{node}]")

    votes: dict[str, list[str]] = {}
    for node, res in norm.items():
        votes.setdefault(_sha256_hex(res), []).append(node)
    votes = {h: sorted(nodes) for h, nodes in sorted(votes.items())}
    replays_digest = _sha256_hex(
        _canonical_json({node: _sha256_hex(res) for node, res in sorted(norm.items())})
    )

    if expected is not None:
        exp = _bytes_from_any(expected, "expected result")
        exp_hash = _sha256_hex(exp)
        matching = sorted(node for node, res in norm.items() if res == exp)
        other = sorted(node for node, res in norm.items() if res != exp)
        agreed = len(matching) >= k
        return {
            "mode": "expected",
            "n": n,
            "k": k,
            "agreed": bool(agreed),
            "status": "agreed" if agreed else "no_quorum",
            "expected_result_sha256": exp_hash,
            "agreed_result_sha256": exp_hash,
            "agreeing_nodes": matching,
            "disagreeing_nodes": other,
            "slashable_nodes": other if agreed else [],
            "votes": votes,
            "replays_digest": replays_digest,
        }

    groups: dict[bytes, list[str]] = {}
    for node, res in norm.items():
        groups.setdefault(res, []).append(node)
    ranked = sorted(
        groups.items(),
        key=lambda kv: (-len(kv[1]), _sha256_hex(kv[0])),
    )
    top_result, top_nodes = ranked[0]
    top_nodes = sorted(top_nodes)
    quorum_groups = [nodes for _, nodes in ranked if len(nodes) >= k]
    if len(quorum_groups) > 1:
        status = "conflict"
        agreed = False
        slashable: list[str] = []
    elif len(quorum_groups) == 1:
        status = "agreed"
        agreed = True
        slashable = sorted(node for node, res in norm.items() if res != top_result)
    else:
        status = "no_quorum"
        agreed = False
        slashable = []
    return {
        "mode": "top_group",
        "n": n,
        "k": k,
        "agreed": bool(agreed),
        "status": status,
        "agreed_result_sha256": _sha256_hex(top_result) if agreed else None,
        "top_group_sha256": _sha256_hex(top_result),
        "agreeing_nodes": top_nodes if agreed else [],
        "disagreeing_nodes": sorted(node for node, res in norm.items() if res != top_result),
        "slashable_nodes": slashable,
        "votes": votes,
        "replays_digest": replays_digest,
    }


class StakeLedger:
    """Stake ledger with deterministic, idempotent slash events."""

    def __init__(self, stakes: Mapping[str, float] | None = None, *, default_stake: float = 0.0):
        self._stakes: dict[str, float] = {
            str(node): round(float(amount), 9) for node, amount in (stakes or {}).items()
        }
        self.default_stake = float(default_stake)
        self.events: list[dict] = []
        self._applied: set[str] = set()

    def stake(self, node_id: str) -> float:
        return round(self._stakes.get(str(node_id), self.default_stake), 9)

    def set_stake(self, node_id: str, amount: float) -> float:
        self._stakes[str(node_id)] = round(float(amount), 9)
        return self._stakes[str(node_id)]

    def slash(
        self,
        node_id: str,
        *,
        fraction: float = 1.0,
        amount: float | None = None,
        reason: str = "",
        receipt_ids: Sequence[str] = (),
        slash_id: str | None = None,
    ) -> dict:
        node_id = str(node_id)
        receipt_ids_sorted = sorted(str(x) for x in receipt_ids)
        if slash_id is None:
            slash_id = _sha256_hex(
                _canonical_json(
                    {
                        "domain": SLASH_DOMAIN,
                        "node_id": node_id,
                        "reason": reason,
                        "receipt_ids": receipt_ids_sorted,
                    }
                )
            )
        if slash_id in self._applied:
            return {
                "applied": False,
                "duplicate": True,
                "slash_id": slash_id,
                "node_id": node_id,
                "amount": 0.0,
                "stake_before": self.stake(node_id),
                "stake_after": self.stake(node_id),
                "reason": reason,
                "receipt_ids": receipt_ids_sorted,
            }
        before = self.stake(node_id)
        if amount is None:
            raw_amount = before * float(fraction)
        else:
            raw_amount = float(amount)
        amt = round(max(0.0, min(before, raw_amount)), 9)
        after = round(before - amt, 9)
        self._stakes[node_id] = after
        event = {
            "applied": True,
            "duplicate": False,
            "slash_id": slash_id,
            "node_id": node_id,
            "reason": reason,
            "receipt_ids": receipt_ids_sorted,
            "fraction": float(fraction),
            "amount": amt,
            "stake_before": before,
            "stake_after": after,
        }
        self.events.append(event)
        self._applied.add(slash_id)
        return event

    def snapshot(self) -> dict:
        nodes = sorted(set(self._stakes) | {e["node_id"] for e in self.events})
        stakes = {n: self.stake(n) for n in nodes}
        return {
            "stakes": stakes,
            "default_stake": self.default_stake,
            "total_staked": round(sum(stakes.values()), 9),
            "slashes": [dict(e) for e in self.events],
        }


def apply_spotcheck_slashes(
    report: dict,
    ledger: StakeLedger,
    *,
    fraction: float = 1.0,
) -> list[dict]:
    """Apply the deterministic slash marks in a spot-check report to a ledger."""
    events: list[dict] = []
    for mark in report.get("slash_marks", []):
        ev = ledger.slash(
            mark["node_id"],
            fraction=fraction,
            reason=mark.get("reason", "spot check mismatch"),
            receipt_ids=mark.get("receipt_ids", []),
            slash_id=mark.get("slash_id"),
        )
        events.append(ev)
    report["slashes"] = events
    report["ledger"] = ledger.snapshot()
    return events


def spotcheck_report_digest(report: Mapping[str, Any]) -> str:
    """SHA-256 of a spot-check report excluding wall-clock latencies."""
    clean = {k: v for k, v in report.items() if k != "latencies_ms"}
    return _sha256_hex(_canonical_json(clean))


# ---------------------------------------------------------------------------
# Section 6: combined spot-check runner
# ---------------------------------------------------------------------------

def run_spot_checks(
    receipts: Iterable[Any],
    slot_hash: Any,
    reference: Any,
    *,
    sample_k: int = 2,
    per_node: bool = True,
    salt: str = SPOTCHECK_DOMAIN,
    replay_nodes: Mapping[str, Any] | None = None,
    quorum_k: int | None = None,
    ledger: StakeLedger | None = None,
    slash_fraction: float = 1.0,
    slot: int | None = None,
) -> dict:
    """Run deterministic slot-seeded spot checks for a batch of receipts.

    Steps:
      1. Sample up to ``sample_k`` receipts per node (or globally) using
         ``sample_receipts``.
      2. Replay every sampled receipt on ``reference``; deterministic byte
         mismatch marks the receipt's serving node as slashable.
      3. If ``replay_nodes`` is given, each named node also replays the sampled
         receipts and ``k_of_n_agreement`` (default majority) is evaluated
         against the reference result; once agreement holds, disagreeing replay
         nodes are slashable.
      4. If ``ledger`` is given, one deterministic idempotent slash event per
         slashable node is applied.
    """
    sh = normalize_slot_hash(slot_hash)
    recs = [coerce_receipt(r) for r in receipts]
    sampled = sample_receipts(recs, sh, sample_k, salt=salt, per_node=per_node)

    if replay_nodes is not None:
        replay_nodes = {str(node): ref for node, ref in sorted(replay_nodes.items())}
        n_rep = len(replay_nodes)
        if n_rep == 0:
            replay_nodes = None
        else:
            kq = quorum_k if quorum_k is not None else (n_rep // 2 + 1)
            if kq <= 0 or kq > n_rep:
                raise ValueError(f"quorum_k must be in 1..{n_rep}, got {kq}")
    else:
        n_rep = 0
        kq = None

    sampled_entries: list[dict] = []
    reference_checks: list[dict] = []
    mismatches: list[dict] = []
    quorum_checks: list[dict] = []
    latencies: list[dict] = []
    node_mismatches: dict[str, list[dict]] = {}

    for r in sampled:
        ticket = sample_ticket(r, sh, salt=salt)
        ref_entry = replay_on_reference(r, reference)
        latencies.append(
            {"receipt_id": r.receipt_id, "node_id": r.node_id, "kind": "reference", "latency_ms": ref_entry["latency_ms"]}
        )
        ref_pub = {k: v for k, v in ref_entry.items() if k != "latency_ms"}
        reference_checks.append(ref_pub)
        sampled_entries.append(
            {
                "receipt_id": r.receipt_id,
                "node_id": r.node_id,
                "slot": int(r.slot),
                "ticket": ticket,
                "receipt_digest": r.digest(),
                "claimed_result_sha256": ref_entry["claimed_result_sha256"],
                "replayed_result_sha256": ref_entry["replayed_result_sha256"],
                "match": bool(ref_entry["match"]),
            }
        )

        if not ref_entry["match"]:
            mismatch_digest = _sha256_hex(
                _canonical_json(
                    {
                        "receipt_id": r.receipt_id,
                        "node_id": r.node_id,
                        "ticket": ticket,
                        "claimed_result_sha256": ref_entry["claimed_result_sha256"],
                        "replayed_result_sha256": ref_entry["replayed_result_sha256"],
                        "kind": "reference_replay_mismatch",
                    }
                )
            )
            mismatch = {
                "receipt_id": r.receipt_id,
                "node_id": r.node_id,
                "ticket": ticket,
                "claimed_result_sha256": ref_entry["claimed_result_sha256"],
                "replayed_result_sha256": ref_entry["replayed_result_sha256"],
                "mismatch_digest": mismatch_digest,
                "reason": "reference replay result differs from claimed result",
            }
            mismatches.append(mismatch)
            node_mismatches.setdefault(r.node_id, []).append(
                {"receipt_id": r.receipt_id, "digest": mismatch_digest, "reason": mismatch["reason"]}
            )

        if replay_nodes:
            replays: dict[str, bytes] = {}
            for node_id, node_ref in replay_nodes.items():
                t0 = time.perf_counter()
                out = _invoke_reference(node_ref, r)
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 4)
                latencies.append(
                    {"receipt_id": r.receipt_id, "node_id": node_id, "kind": "replay_node", "latency_ms": latency_ms}
                )
                replays[node_id] = out
            expected_ref = bytes.fromhex(ref_entry["replayed_result_hex"])
            agreement = k_of_n_agreement(replays, int(kq), expected=expected_ref)
            quorum_checks.append(
                {
                    "receipt_id": r.receipt_id,
                    "serving_node": r.node_id,
                    "quorum_k": int(kq),
                    "quorum_n": n_rep,
                    "agreement": agreement,
                }
            )
            if agreement["agreed"]:
                for bad_node in agreement["slashable_nodes"]:
                    d = _sha256_hex(
                        _canonical_json(
                            {
                                "receipt_id": r.receipt_id,
                                "replay_node": bad_node,
                                "agreement_replays_digest": agreement["replays_digest"],
                                "kind": "quorum_disagreement_with_reference",
                            }
                        )
                    )
                    node_mismatches.setdefault(bad_node, []).append(
                        {
                            "receipt_id": r.receipt_id,
                            "digest": d,
                            "reason": "k-of-n replay disagrees with reference result",
                        }
                    )

    slashable_nodes = sorted(node_mismatches)
    slash_marks: list[dict] = []
    for node_id in slashable_nodes:
        items = node_mismatches[node_id]
        receipt_ids = sorted({x["receipt_id"] for x in items})
        digests = sorted({x["digest"] for x in items})
        reasons = sorted({x["reason"] for x in items})
        slash_id = _sha256_hex(
            _canonical_json(
                {
                    "domain": SLASH_DOMAIN,
                    "slot_hash": sh,
                    "node_id": node_id,
                    "receipt_ids": receipt_ids,
                    "mismatch_digests": digests,
                }
            )
        )
        slash_marks.append(
            {
                "slash_id": slash_id,
                "node_id": node_id,
                "receipt_ids": receipt_ids,
                "mismatch_digests": digests,
                "reasons": reasons,
                "reason": "; ".join(reasons),
                "slashable": True,
            }
        )

    report: dict[str, Any] = {
        "spec_section": "6",
        "slot": slot,
        "slot_hash": sh,
        "salt": salt,
        "sample_k": int(sample_k),
        "per_node": bool(per_node),
        "receipt_count": len(recs),
        "sample_count": len(sampled),
        "sampled": sampled_entries,
        "reference_checks": reference_checks,
        "mismatches": mismatches,
        "mismatch_count": len(mismatches),
        "quorum": {
            "enabled": bool(replay_nodes),
            "n": n_rep,
            "k": kq,
            "checks": quorum_checks,
        },
        "slashable_nodes": slashable_nodes,
        "slash_marks": slash_marks,
        "slashes": [],
        "ledger": None,
        "latencies_ms": latencies,
        "checks": {
            "all_sampled_replayed": len(reference_checks) == len(sampled_entries),
            "sample_count_matches": len(sampled_entries) == len(sampled),
            "mismatches_marked_slashable": all(
                m["node_id"] in slashable_nodes for m in mismatches
            ),
            "quorum_computed": (not replay_nodes) or len(quorum_checks) == len(sampled_entries),
        },
    }
    report["complete"] = all(report["checks"].values())
    if ledger is not None:
        apply_spotcheck_slashes(report, ledger, fraction=slash_fraction)
    report["report_digest"] = spotcheck_report_digest(report)
    return report


# ---------------------------------------------------------------------------
# Section 7 / 13: canonical weights challenge
# ---------------------------------------------------------------------------

_TASK_IDS_CACHE: dict[str, int] | None = None


def _task_ids() -> dict[str, int]:
    global _TASK_IDS_CACHE
    if _TASK_IDS_CACHE is None:
        try:
            from holoio.vocab import TASKS

            _TASK_IDS_CACHE = {str(k): int(v) for k, v in TASKS.items()}
        except Exception:  # pragma: no cover
            _TASK_IDS_CACHE = {
                "echo": 259,
                "frame": 260,
                "bt_hs": 261,
                "bt_msg": 262,
                "tracker": 263,
                "ctx": 264,
                "ack": 265,
            }
    return _TASK_IDS_CACHE


def _bt_msg_arg_len() -> dict[int, int]:
    try:
        from holoio.corpus import BT_MSG_RULES

        return {int(k): int(v[1]) for k, v in BT_MSG_RULES.items()}
    except Exception:  # pragma: no cover
        return {0: 0, 1: 0, 2: 0, 3: 0, 4: 4, 5: 8, 6: 12, 7: 16, 8: 12}


def derive_challenge_prompts(
    slot_hash: Any,
    n: int = len(CHALLENGE_TASK_ORDER),
    *,
    domain: str = CHALLENGE_DOMAIN,
) -> list[dict]:
    """Derive deterministic challenge prompts from a finalized slot hash.

    Derivation (documented and reproducible):

    * ``sh`` = normalized 64-char hex slot hash.
    * Task order: sort the 7 HOLOIO-1 tasks by
      ``sha256(f"{domain}|{sh}|order|{task}")``; prompt ``i`` uses
      ``order[i % 7]`` (so 7 prompts cover every task once and task assignment
      still depends on the slot hash).
    * Per-prompt seed: ``seed_i = sha256(f"{domain}|{sh}|{i}").digest()``.
    * Source bytes: SHA-256 counter stream seeded with ``seed_i || b"|src"``
      (``block_j = sha256(seed || j_be32)``).  Lengths/fields are derived per
      task with the same constraints as the HOLOIO-1 runtime commands:
        echo    len 4..24 random bytes
        frame   len 1..16 random bytes
        bt_hs   40 random bytes
        bt_msg  type = seed[1] % 9, args length per BT_MSG_RULES
        tracker 6 random bytes
        ctx     k1, v1[4], k2 (!= k1), v2[4], q in {k1,k2} (11 bytes)
        ack     seq[4] + window[2] (6 bytes)
    * Prompt tokens: ``[BOS, task_id] + list(src) + [SEP]``.
    """
    sh = normalize_slot_hash(slot_hash)
    if n <= 0:
        return []
    task_ids = _task_ids()
    arg_lens = _bt_msg_arg_len()
    order = sorted(
        CHALLENGE_TASK_ORDER,
        key=lambda t: hashlib.sha256(f"{domain}|{sh}|order|{t}".encode("utf-8")).digest(),
    )
    try:
        from holoio.vocab import BOS, SEP
    except Exception:  # pragma: no cover
        BOS, SEP = 256, 258

    prompts: list[dict] = []
    for i in range(int(n)):
        seed = hashlib.sha256(f"{domain}|{sh}|{i}".encode("utf-8")).digest()
        task = order[i % len(order)]
        r = _deterministic_stream(seed + b"|src", 96)
        if task == "echo":
            length = 4 + (seed[1] % 21)
            src = r[:length]
        elif task == "frame":
            length = 1 + (seed[1] % 16)
            src = r[:length]
        elif task == "bt_hs":
            src = r[:40]
        elif task == "bt_msg":
            typ = int(seed[1]) % 9
            argn = arg_lens.get(typ, 0)
            src = bytes([typ]) + r[:argn]
        elif task == "tracker":
            src = r[:6]
        elif task == "ctx":
            k1 = int(r[0])
            k2 = int(r[5])
            if k2 == k1:
                k2 = (k2 + 1) % 256
            v1 = r[1:5]
            v2 = r[6:10]
            q = k1 if (seed[2] & 1) == 0 else k2
            src = bytes([k1]) + v1 + bytes([k2]) + v2 + bytes([q])
        elif task == "ack":
            src = r[:6]
        else:  # pragma: no cover
            raise ValueError(task)
        task_id = int(task_ids[task])
        prompt_ids = [int(BOS), task_id] + list(src) + [int(SEP)]
        prompts.append(
            {
                "index": i,
                "seed_hex": seed.hex(),
                "task": task,
                "task_id": task_id,
                "src_hex": src.hex(),
                "src_len": len(src),
                "prompt_ids": prompt_ids,
                "prompt_digest": _sha256_hex(_canonical_json({"prompt_ids": prompt_ids})),
            }
        )
    return prompts


def challenge_ram_keys(
    slot_hash: Any,
    n: int = CHALLENGE_RAM_NKEYS,
    *,
    domain: str = CHALLENGE_RAM_DOMAIN,
    slots: int = CHALLENGE_RAM_SLOTS,
) -> list[int]:
    """DeltaRAM probe keys derived from the slot hash.

    ``key_j = int.from_bytes(sha256(f"{domain}|{slot_hash}|{j}").digest()[:2], "big") % slots``
    """
    sh = normalize_slot_hash(slot_hash)
    keys: list[int] = []
    for j in range(int(n)):
        seed = hashlib.sha256(f"{domain}|{sh}|{j}".encode("utf-8")).digest()
        keys.append(int.from_bytes(seed[:2], "big") % int(slots))
    return keys


_PROJ_CACHE: dict[tuple[int, int, int], np.ndarray] = {}


def _projection_matrix(layer: int, dim: int, k: int = CHALLENGE_PROJ_DIMS) -> np.ndarray:
    """Fixed +-1 projection matrix per layer, derived from SHA-256 stream."""
    key = (int(layer), int(dim), int(k))
    if key not in _PROJ_CACHE:
        seed = hashlib.sha256(f"{CHALLENGE_PROJ_DOMAIN}|{int(layer)}".encode("utf-8")).digest()
        raw = _deterministic_stream(seed, int(dim) * int(k))
        bits = np.frombuffer(raw, dtype=np.uint8)
        signs = np.where((bits & 1) == 0, 1.0, -1.0).astype(np.float32).reshape(int(k), int(dim))
        _PROJ_CACHE[key] = signs
    return _PROJ_CACHE[key]


def _numpy_forward_observed(model: Any, prompt_ids: Sequence[int], fixed_layers: Sequence[int]):
    """Mirror NumpyByteLlama.forward and capture last-token hidden per layer."""
    from holoio.model_np import _rmsnorm, _silu, _softmax, _apply_rope

    fixed = {int(x) for x in fixed_layers}
    x = np.asarray(prompt_ids, dtype=np.int64)
    T = len(x)
    t = model.t
    h = t["embed.weight"][x]
    mask = np.triu(np.full((T, T), -1e9, dtype=np.float32), k=1)
    hidden: dict[int, np.ndarray] = {}
    for i in range(model.L):
        p = f"blocks.{i}."
        hn = _rmsnorm(h, t[p + "attn_norm.weight"])
        q = (hn @ t[p + "attn.q_proj.weight"].T).reshape(T, model.H, model.hd).transpose(1, 0, 2)
        k = (hn @ t[p + "attn.k_proj.weight"].T).reshape(T, model.KV, model.hd).transpose(1, 0, 2)
        v = (hn @ t[p + "attn.v_proj.weight"].T).reshape(T, model.KV, model.hd).transpose(1, 0, 2)
        q = _apply_rope(q, model.base)
        k = _apply_rope(k, model.base)
        if model.KV != model.H:
            rep = model.H // model.KV
            k = np.repeat(k, rep, axis=0)
            v = np.repeat(v, rep, axis=0)
        scores = (q @ k.transpose(0, 2, 1)) / np.sqrt(model.hd)
        scores = scores + mask[None, :, :]
        w = _softmax(scores, axis=-1)
        out = (w @ v).transpose(1, 0, 2).reshape(T, model.D)
        h = h + out @ t[p + "attn.o_proj.weight"].T
        hn = _rmsnorm(h, t[p + "ff_norm.weight"])
        g = hn @ t[p + "w_gate.weight"].T
        u = hn @ t[p + "w_up.weight"].T
        h = h + (_silu(g) * u) @ t[p + "w_down.weight"].T
        if i in fixed:
            hidden[i] = h[-1].astype(np.float32)
    hn = _rmsnorm(h, t["final_norm.weight"])
    logits = (hn @ t["lm_head.weight"].T)[-1].astype(np.float32)
    return logits, hidden


def _mlx_forward_observed(model: Any, prompt_ids: Sequence[int], fixed_layers: Sequence[int]):
    """Mirror ByteLlama.__call__ and capture last-token hidden per layer."""
    import mlx.core as mx

    fixed = {int(x) for x in fixed_layers}
    arr = mx.array(np.array([list(prompt_ids)], dtype=np.int32))
    T = arr.shape[1]
    mask = model.mask_for(T)
    h = model.embed(arr)
    hidden: dict[int, np.ndarray] = {}
    for i, blk in enumerate(model.blocks):
        h = blk(h, mask)
        if i in fixed:
            mx.eval(h)
            hidden[i] = np.array(h[0, -1, :]).astype(np.float32)
    hn = model.final_norm(h)
    logits_m = model.lm_head(hn)
    mx.eval(logits_m)
    logits = np.array(logits_m[0, -1, :]).astype(np.float32)
    return logits, hidden


def _forward_observed(rt: Any, prompt_ids: Sequence[int], fixed_layers: Sequence[int]):
    n_layers = int(getattr(rt.model, "L", getattr(rt.model, "cfg", {}).get("n_layers", 0)))
    if n_layers:
        for layer in fixed_layers:
            if int(layer) < 0 or int(layer) >= n_layers:
                raise ValueError(f"fixed layer {layer} out of range for {n_layers} layers")
    if getattr(rt, "is_numpy", False) or getattr(rt, "backend", None) == "numpy":
        return _numpy_forward_observed(rt.model, prompt_ids, fixed_layers)
    return _mlx_forward_observed(rt.model, prompt_ids, fixed_layers)


def _greedy_challenge_output(rt: Any, challenge: Mapping[str, Any]) -> bytes:
    """Temperature-0 greedy output through the runtime's normal command path."""
    task = challenge["task"]
    src = bytes.fromhex(challenge["src_hex"])
    from holoio.protocol import (
        CMD_ECHO,
        CMD_FRAME,
        CMD_BT_HS,
        CMD_BT_MSG,
        CMD_TRACKER,
        CMD_CTX,
    )
    from holoio.vocab import T_ACK

    cmd_map = {
        "echo": CMD_ECHO,
        "frame": CMD_FRAME,
        "bt_hs": CMD_BT_HS,
        "bt_msg": CMD_BT_MSG,
        "tracker": CMD_TRACKER,
        "ctx": CMD_CTX,
    }
    if task in cmd_map:
        return _bytes_from_any(rt.handle(cmd_map[task], src), "greedy output")
    if task == "ack":
        # No CMD_ACK exists in the daemon API; use the runtime's own greedy loop.
        return _bytes_from_any(rt.lm_generate(T_ACK, src, max_new=12), "greedy output")
    raise ValueError(f"unknown challenge task {task!r}")


def _expected_target(task: str, src: bytes) -> bytes | None:
    try:
        from holoio.corpus import target_for

        return _bytes_from_any(target_for(_task_ids()[task], src), "expected target")
    except Exception:
        return None


def observe_challenge_prompt(
    rt: Any,
    challenge: Mapping[str, Any],
    *,
    top_k: int = CHALLENGE_TOPK,
    fixed_layers: Sequence[int] = CHALLENGE_LAYERS,
) -> dict:
    """Run one challenge prompt through a HoloIO runtime and hash its outputs."""
    fixed_layers = [int(x) for x in fixed_layers]
    prompt_ids = [int(x) for x in challenge["prompt_ids"]]
    src = bytes.fromhex(challenge["src_hex"])

    t0 = time.perf_counter()
    greedy = _greedy_challenge_output(rt, challenge)
    greedy_ms = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    logits, hidden = _forward_observed(rt, prompt_ids, fixed_layers)
    forward_ms = (time.perf_counter() - t0) * 1000.0

    voc = int(len(logits))
    k = int(min(top_k, voc))
    top = sorted(range(voc), key=lambda j: (-float(logits[j]), j))[:k]
    topk_ids = [int(j) for j in top]
    topk_q = [_qround(logits[j], CHALLENGE_LOGIT_QUANT) for j in top]

    layers_out: list[dict] = []
    for layer in fixed_layers:
        if layer not in hidden:
            raise KeyError(f"hidden state for layer {layer} missing")
        h = hidden[layer]
        signs = _projection_matrix(layer, len(h), CHALLENGE_PROJ_DIMS)
        proj = signs @ h
        layers_out.append(
            {
                "layer": layer,
                "proj_q": [_qround(v, CHALLENGE_HIDDEN_QUANT) for v in proj],
            }
        )

    expected = _expected_target(challenge["task"], src)
    logits_payload = {"topk_ids": topk_ids, "topk_logits_q": topk_q}
    logit_hash = _sha256_hex(_canonical_json(logits_payload))
    layers_hash = _sha256_hex(_canonical_json(layers_out))
    observation_payload = {
        "index": int(challenge["index"]),
        "task": challenge["task"],
        "src_hex": challenge["src_hex"],
        "prompt_ids": prompt_ids,
        "greedy_output_hex": greedy.hex(),
        "topk_ids": topk_ids,
        "topk_logits_q": topk_q,
        "layers": layers_out,
    }
    observation_hash = _sha256_hex(_canonical_json(observation_payload))

    return {
        "index": int(challenge["index"]),
        "task": challenge["task"],
        "seed_hex": challenge["seed_hex"],
        "src_hex": challenge["src_hex"],
        "src_len": len(src),
        "prompt_ids": prompt_ids,
        "prompt_digest": challenge["prompt_digest"],
        "greedy_output_hex": greedy.hex(),
        "greedy_output_len": len(greedy),
        "greedy_output_sha256": _sha256_hex(greedy),
        "greedy_matches_expected_target": (greedy == expected) if expected is not None else None,
        "topk_ids": topk_ids,
        "topk_logits_q": topk_q,
        "layers": layers_out,
        "logit_hash": logit_hash,
        "layers_hash": layers_hash,
        "observation_hash": observation_hash,
        "latencies_ms": {
            "greedy": round(greedy_ms, 4),
            "forward": round(forward_ms, 4),
        },
    }


def _ram_probe(rt: Any, slot_hash: Any, *, probe_keys: Sequence[int] | None = None) -> dict:
    sh = normalize_slot_hash(slot_hash)
    keys = list(probe_keys) if probe_keys is not None else challenge_ram_keys(sh)
    rows: list[str] = []
    for key in keys:
        if not hasattr(rt, "ram"):
            raise AttributeError("runtime has no .ram DeltaRAM organ")
        row = rt.ram.read(int(key))
        rows.append(_bytes_from_any(row, "ram row").hex())
    payload = {"domain": CHALLENGE_RAM_DOMAIN, "keys": [int(k) for k in keys], "rows_hex": rows}
    return {
        "keys": [int(k) for k in keys],
        "rows_hex": rows,
        "ram_hash": _sha256_hex(_canonical_json(payload)),
    }


def _challenge_config(
    slot_hash: str,
    n_prompts: int,
    top_k: int,
    fixed_layers: Sequence[int],
    domain: str,
) -> dict:
    return {
        "spec_sections": ["7", "13"],
        "challenge_domain": domain,
        "slot_hash": slot_hash,
        "n_prompts": int(n_prompts),
        "decoding": {"temperature": 0.0, "strategy": "greedy_argmax"},
        "top_k": int(top_k),
        "fixed_layers": [int(x) for x in fixed_layers],
        "logit_value_quantization": {
            "scale": CHALLENGE_LOGIT_QUANT,
            "grid": f"1/{CHALLENGE_LOGIT_QUANT}",
            "rule": "floor(x*scale + 0.5)",
        },
        "hidden_projection": {
            "domain": CHALLENGE_PROJ_DOMAIN,
            "dims": CHALLENGE_PROJ_DIMS,
            "signs": "sha256(domain|layer) counter-stream: even byte -> +1, odd -> -1",
            "quantization": {
                "scale": CHALLENGE_HIDDEN_QUANT,
                "grid": f"1/{CHALLENGE_HIDDEN_QUANT}",
                "rule": "floor(x*scale + 0.5)",
            },
        },
        "ram_probe": {
            "domain": CHALLENGE_RAM_DOMAIN,
            "n_keys": CHALLENGE_RAM_NKEYS,
            "slots": CHALLENGE_RAM_SLOTS,
            "key_derivation": "int.from_bytes(sha256(domain|slot_hash|j)[:2],'big') % 1024",
        },
        "prompt_derivation": {
            "seed": "sha256(f'{domain}|{slot_hash}|{i}')",
            "task_order": "tasks sorted by sha256(f'{domain}|{slot_hash}|order|{task}'); prompt i uses order[i % 7]",
            "src_bytes": "SHA-256 counter stream seeded with seed_i || b'|src'",
        },
    }


def run_canonical_challenge(
    rt: Any,
    slot_hash: Any,
    *,
    n_prompts: int = len(CHALLENGE_TASK_ORDER),
    domain: str = CHALLENGE_DOMAIN,
    top_k: int = CHALLENGE_TOPK,
    fixed_layers: Sequence[int] = CHALLENGE_LAYERS,
) -> dict:
    """Compute the SPEC section 7 canonical-weights challenge for a runtime."""
    t_total = time.perf_counter()
    sh = normalize_slot_hash(slot_hash)
    prompts = derive_challenge_prompts(sh, n_prompts, domain=domain)
    records = [
        observe_challenge_prompt(rt, ch, top_k=top_k, fixed_layers=fixed_layers)
        for ch in prompts
    ]
    t_ram = time.perf_counter()
    ram_probe = _ram_probe(rt, sh)
    ram_ms = (time.perf_counter() - t_ram) * 1000.0
    config = _challenge_config(sh, n_prompts, top_k, fixed_layers, domain)

    aggregate = {
        "domain": domain,
        "slot_hash": sh,
        "config": {
            k: config[k]
            for k in (
                "challenge_domain",
                "n_prompts",
                "decoding",
                "top_k",
                "fixed_layers",
                "logit_value_quantization",
                "hidden_projection",
                "ram_probe",
                "prompt_derivation",
            )
        },
        "prompts": [
            {
                "index": rec["index"],
                "task": rec["task"],
                "src_hex": rec["src_hex"],
                "prompt_ids": rec["prompt_ids"],
                "observation_hash": rec["observation_hash"],
                "logit_hash": rec["logit_hash"],
                "layers_hash": rec["layers_hash"],
            }
            for rec in records
        ],
        "ram_probe": {"keys": ram_probe["keys"], "ram_hash": ram_probe["ram_hash"]},
    }
    canonical_hash = _sha256_hex(_canonical_json(aggregate))
    total_ms = (time.perf_counter() - t_total) * 1000.0

    return {
        "slot_hash": sh,
        "backend": getattr(rt, "backend", "unknown"),
        "config": config,
        "prompts": records,
        "ram_probe": ram_probe,
        "canonical_hash": canonical_hash,
        "target_exact_count": sum(1 for r in records if r["greedy_matches_expected_target"]),
        "prompt_count": len(records),
        "latencies_ms": {
            "total": round(total_ms, 4),
            "ram_probe": round(ram_ms, 4),
            "per_prompt": [
                {"index": r["index"], "task": r["task"], **r["latencies_ms"]} for r in records
            ],
        },
    }


def verify_canonical_challenge(
    rt: Any,
    slot_hash: Any,
    claimed_hash: str,
    *,
    n_prompts: int = len(CHALLENGE_TASK_ORDER),
    domain: str = CHALLENGE_DOMAIN,
    top_k: int = CHALLENGE_TOPK,
    fixed_layers: Sequence[int] = CHALLENGE_LAYERS,
) -> dict:
    """Recompute the challenge on a (reference) node and compare to a claim."""
    t0 = time.perf_counter()
    result = run_canonical_challenge(
        rt,
        slot_hash,
        n_prompts=n_prompts,
        domain=domain,
        top_k=top_k,
        fixed_layers=fixed_layers,
    )
    latency_ms = (time.perf_counter() - t0) * 1000.0
    claimed = str(claimed_hash).lower()
    computed = result["canonical_hash"]
    return {
        "matches": computed == claimed,
        "claimed_hash": claimed,
        "computed_hash": computed,
        "backend": result["backend"],
        "latency_ms": round(latency_ms, 4),
        "result": result,
    }
