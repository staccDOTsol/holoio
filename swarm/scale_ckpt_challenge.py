"""Scale, checkpoint, paid-challenge and recomputable-conflict-graph primitives.

SPEC v0.10-v0.12:
  * §16 fix 4: manifest checkpoint every M windows + bootstrap replay O(M*K).
  * §16 fix 5: VRF-sampled weight challenges at rate q = 1/H per replica per
    window, total O(E*m/H) per window, detection 1 - (1-q)^n.
  * §2.9.5: paid open challenger, first upheld challenger gets bounty share
    beta of the slash (default 50%), rest burns; opened mismatching leaf
    required; invalid challenges rejected.
  * §2.9.12: recomputable conflict graph from declared owner in key
    registration cairn, co-signers on the same cairn, and Solana funding
    source of the stake account read at the anchor slot. Behavioural
    repeated-verification edges excluded. Stake-weighted sampling at graph
    distance >= 2 from node and expert owner.
  * §10 item 6: two clients + two nodes on the same slot run the global hop
    and local Arrow hop over 1000 requests with zero mismatches in hops and
    trace roots.

Everything here is a deterministic offline implementation / simulation.  It
never claims to be a live gate.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections import defaultdict, deque
from fractions import Fraction
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

F_VERSION = "f/0.12"
CAIRN_SCHEMA = "holoio/cairn/1"
CHECKPOINT_SCHEMA = "holoio/manifest-checkpoint/1"
CHECKPOINT_MEMO_SCHEMA = "holoio/manifest-checkpoint-memo/1"
GENESIS_PREV = "0" * 64
INT16_SCALE = 32767


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ScaleChallengeError(Exception):
    """Base error for this module."""


class ManifestCheckpointError(ScaleChallengeError):
    """Invalid checkpoint, anchor, or bootstrap state."""


class TraceError(ScaleChallengeError):
    """Trace / router error."""


class ConflictGraphError(ScaleChallengeError):
    """Conflict graph sampling error."""


class ChallengeError(ScaleChallengeError):
    """Open challenge system error."""


# ---------------------------------------------------------------------------
# Canonical hashing, deterministic CBOR and Merkle trees
# ---------------------------------------------------------------------------


def sha256_hex(data: bytes | bytearray | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(bytes(data)).hexdigest()


def canonical_json(obj: Any) -> str:
    """Deterministic JSON used for hashes and signatures."""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _cbor_head(major: int, value: int) -> bytes:
    if value < 0:
        raise ValueError("cbor length/value must be >= 0")
    prefix = major << 5
    if value < 24:
        return bytes([prefix | value])
    if value < 0x100:
        return bytes([prefix | 24, value])
    if value < 0x10000:
        return bytes([prefix | 25]) + value.to_bytes(2, "big")
    if value < 0x100000000:
        return bytes([prefix | 26]) + value.to_bytes(4, "big")
    if value < 0x10000000000000000:
        return bytes([prefix | 27]) + value.to_bytes(8, "big")
    raise ValueError("integer too large for CBOR encoder")


def _cbor_write(out: bytearray, obj: Any) -> None:
    if obj is None:
        out.append(0xF6)
        return
    if obj is True:
        out.append(0xF5)
        return
    if obj is False:
        out.append(0xF4)
        return
    if isinstance(obj, int):
        if obj >= 0:
            out.extend(_cbor_head(0, obj))
        else:
            out.extend(_cbor_head(1, -1 - obj))
        return
    if isinstance(obj, (bytes, bytearray)):
        raw = bytes(obj)
        out.extend(_cbor_head(2, len(raw)))
        out.extend(raw)
        return
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        out.extend(_cbor_head(3, len(raw)))
        out.extend(raw)
        return
    if isinstance(obj, (list, tuple)):
        out.extend(_cbor_head(4, len(obj)))
        for item in obj:
            _cbor_write(out, item)
        return
    if isinstance(obj, dict):
        encoded_items: list[tuple[bytes, bytes]] = []
        for key, value in obj.items():
            kbuf = bytearray()
            _cbor_write(kbuf, key)
            vbuf = bytearray()
            _cbor_write(vbuf, value)
            encoded_items.append((bytes(kbuf), bytes(vbuf)))
        # RFC 8949 §4.2.1 core deterministic encoding: bytewise lexicographic
        # order of the deterministic encodings of the keys.
        encoded_items.sort(key=lambda pair: pair[0])
        out.extend(_cbor_head(5, len(encoded_items)))
        for kbuf, vbuf in encoded_items:
            out.extend(kbuf)
            out.extend(vbuf)
        return
    raise TypeError(f"unsupported CBOR type: {type(obj)!r}")


def cbor_encode(obj: Any) -> bytes:
    """Deterministic CBOR encoding (RFC 8949 core deterministic subset)."""
    out = bytearray()
    _cbor_write(out, obj)
    return bytes(out)


def cbor_decode(data: bytes) -> Any:
    """Minimal decoder for the subset produced by :func:`cbor_encode`."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("cbor_decode expects bytes")
    raw = bytes(data)

    def read_len(idx: int, info: int) -> tuple[int, int]:
        if info < 24:
            return info, idx
        if info == 24:
            return raw[idx], idx + 1
        if info == 25:
            return int.from_bytes(raw[idx : idx + 2], "big"), idx + 2
        if info == 26:
            return int.from_bytes(raw[idx : idx + 4], "big"), idx + 4
        if info == 27:
            return int.from_bytes(raw[idx : idx + 8], "big"), idx + 8
        raise ValueError("unsupported CBOR length info")

    def decode(idx: int) -> tuple[Any, int]:
        ib = raw[idx]
        idx += 1
        major = ib >> 5
        info = ib & 0x1F
        if major == 0:
            return read_len(idx, info)
        if major == 1:
            val, idx = read_len(idx, info)
            return -1 - val, idx
        if major == 2:
            n, idx = read_len(idx, info)
            return bytes(raw[idx : idx + n]), idx + n
        if major == 3:
            n, idx = read_len(idx, info)
            return raw[idx : idx + n].decode("utf-8"), idx + n
        if major == 4:
            n, idx = read_len(idx, info)
            items = []
            for _ in range(n):
                item, idx = decode(idx)
                items.append(item)
            return items, idx
        if major == 5:
            n, idx = read_len(idx, info)
            result: dict[Any, Any] = {}
            for _ in range(n):
                key, idx = decode(idx)
                val, idx = decode(idx)
                result[key] = val
            return result, idx
        if major == 7:
            if info == 20:
                return False, idx
            if info == 21:
                return True, idx
            if info == 22:
                return None, idx
        raise ValueError(f"unsupported CBOR byte 0x{ib:02x}")

    value, end = decode(0)
    if end != len(raw):
        raise ValueError("trailing bytes after CBOR item")
    return value


def _leaf_bytes(leaf: bytes | bytearray | str | dict[str, Any]) -> bytes:
    if isinstance(leaf, dict):
        return cbor_encode(leaf)
    if isinstance(leaf, (bytes, bytearray)):
        return bytes(leaf)
    if isinstance(leaf, str):
        return leaf.encode("utf-8")
    raise TypeError("leaf must be bytes, str or dict")


def _leaf_hash(leaf: bytes | bytearray | str | dict[str, Any]) -> bytes:
    return hashlib.sha256(b"\x00" + _leaf_bytes(leaf)).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def merkle_levels(leaves: Sequence[bytes | str | dict[str, Any]]) -> list[list[bytes]]:
    if not leaves:
        raise ValueError("merkle tree requires at least one leaf")
    level = [_leaf_hash(leaf) for leaf in leaves]
    levels = [level]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level = level + [level[-1]]
        nxt = [_node_hash(level[i], level[i + 1]) for i in range(0, len(level), 2)]
        levels.append(nxt)
        level = nxt
    return levels


def merkle_root(leaves: Sequence[bytes | str | dict[str, Any]]) -> str:
    levels = merkle_levels(leaves)
    return levels[-1][0].hex()


def merkle_proof(
    leaves: Sequence[bytes | str | dict[str, Any]], index: int
) -> list[str]:
    levels = merkle_levels(leaves)
    if not isinstance(index, int) or index < 0 or index >= len(leaves):
        raise IndexError("merkle leaf index out of range")
    proof: list[str] = []
    idx = index
    for level in levels[:-1]:
        if len(level) % 2 == 1:
            level = level + [level[-1]]
        proof.append(level[idx ^ 1].hex())
        idx //= 2
    return proof


def verify_merkle_proof(
    root: str | bytes,
    index: int,
    leaf: bytes | bytearray | str | dict[str, Any],
    proof: Sequence[str | bytes],
    *,
    max_depth: int = 64,
) -> bool:
    if not isinstance(index, int) or index < 0:
        return False
    if len(proof) > max_depth:
        return False
    if isinstance(root, str):
        try:
            root_bytes = bytes.fromhex(root)
        except ValueError:
            return False
    else:
        root_bytes = bytes(root)
    h = _leaf_hash(leaf)
    for depth, sibling in enumerate(proof):
        if isinstance(sibling, str):
            try:
                sib = bytes.fromhex(sibling)
            except ValueError:
                return False
        else:
            sib = bytes(sibling)
        if len(sib) != 32:
            return False
        if (index >> depth) & 1 == 0:
            h = _node_hash(h, sib)
        else:
            h = _node_hash(sib, h)
    return h == root_bytes


# ---------------------------------------------------------------------------
# Cairns and deterministic manifest function f with checkpoints (§16 fix 4)
# ---------------------------------------------------------------------------


def make_cairn(
    kind: str,
    window: int,
    slot: int,
    key: str,
    body: Mapping[str, Any] | None = None,
    signers: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Create a content-addressed cairn record (schema holoio/cairn/1)."""
    if signers is None:
        signers = [key]
    signer_list = sorted({str(s) for s in signers})
    if key not in signer_list:
        signer_list = sorted(set(signer_list) | {str(key)})
    core = {
        "schema": CAIRN_SCHEMA,
        "kind": str(kind),
        "window": int(window),
        "slot": int(slot),
        "key": str(key),
        "signers": signer_list,
        "body": dict(body or {}),
    }
    record = dict(core)
    record["hash"] = sha256_hex(canonical_json(core))
    return record


def initial_state(
    f_version: str = F_VERSION,
    *,
    k: int = 2,
    W: int = 150,
    bar: float = 0.5,
) -> dict[str, Any]:
    """Genesis state for the pure manifest function f."""
    return {
        "f_version": str(f_version),
        "params": {"k": int(k), "W": int(W), "bar": bar},
        "window": -1,
        "slot": -1,
        "registry": {},
        "results": {},
        "verifies": {},
        "retracts": [],
        "canonical": [],
        "counters": {},
        "cairn_count": 0,
        "last_cairn_hash": None,
    }


def _apply_cairn_inplace(state: dict[str, Any], cairn: Mapping[str, Any]) -> None:
    kind = str(cairn.get("kind"))
    key = str(cairn.get("key"))
    body = cairn.get("body") or {}
    slot = int(cairn.get("slot", state["slot"]))
    state["cairn_count"] += 1
    state["last_cairn_hash"] = cairn["hash"]
    state["counters"][kind] = state["counters"].get(kind, 0) + 1

    if kind in ("key_register", "key_registration"):
        owner = body.get("declared_owner", body.get("owner"))
        state["registry"][key] = {
            "declared_owner": owner,
            "stake_account": body.get("stake_account"),
            "stake_amount": int(body.get("stake_amount", 0)),
            "registered_slot": slot,
            "cairn_hash": cairn["hash"],
        }
        return

    if kind == "result":
        expert_hash = body.get("expert_hash") or body.get("adapter_hash")
        if not expert_hash:
            return
        rh = cairn["hash"]
        reg = state["registry"].get(key, {})
        state["results"][rh] = {
            "expert_hash": str(expert_hash),
            "adapter_hash": body.get("adapter_hash", expert_hash),
            "base_hash": body.get("base_hash"),
            "parent": body.get("parent"),
            "domain": body.get("domain"),
            "worker": key,
            "owner": reg.get("declared_owner"),
            "score": body.get("score", 0),
            "eval_set_hash": body.get("eval_set_hash"),
            "cairn_hash": rh,
            "window": state["window"],
            "slot": slot,
            "retracted": False,
        }
        return

    if kind == "verify":
        target = body.get("result_hash")
        if not target:
            return
        state["verifies"].setdefault(str(target), []).append(
            {
                "key": key,
                "score": body.get("score", 0),
                "eval_set_hash": body.get("eval_set_hash"),
                "cairn_hash": cairn["hash"],
                "window": state["window"],
                "slot": slot,
            }
        )
        return

    if kind == "retract":
        target = body.get("target_hash")
        sides = {str(s) for s in (body.get("sides") or [])}
        registered_sides = sorted(s for s in sides if s in state["registry"])
        if "upheld" in body:
            upheld = bool(body["upheld"])
        else:
            upheld = len(registered_sides) >= int(state["params"]["k"])
        record = {
            "target_hash": target,
            "sides": sorted(sides),
            "registered_sides": registered_sides,
            "upheld": upheld,
            "cairn_hash": cairn["hash"],
            "window": state["window"],
            "slot": slot,
        }
        state["retracts"].append(record)
        if upheld and target in state["results"]:
            state["results"][target]["retracted"] = True
        return

    # claim / handoff / unknown kinds affect counters + last_cairn_hash only.


def _recompute_canonical(state: dict[str, Any]) -> None:
    k = int(state["params"]["k"])
    bar = state["params"]["bar"]
    registry = state["registry"]
    best: dict[str, tuple[tuple[int, str], dict[str, Any]]] = {}
    for rhash, result in state["results"].items():
        if result.get("retracted"):
            continue
        worker = result["worker"]
        valid: dict[str, dict[str, Any]] = {}
        for verify in state["verifies"].get(rhash, []):
            vkey = verify["key"]
            if vkey == worker:
                continue
            reg = registry.get(vkey)
            if not reg or int(reg.get("stake_amount", 0)) <= 0:
                continue
            # Count one verify per distinct verifier key deterministically.
            prev = valid.get(vkey)
            if prev is None or (verify["cairn_hash"] < prev["cairn_hash"]):
                valid[vkey] = verify
        if len(valid) < k:
            continue
        scores = sorted(v["score"] for v in valid.values())
        n_scores = len(scores)
        if n_scores % 2 == 1:
            median = scores[n_scores // 2]
        else:
            median = (scores[n_scores // 2 - 1] + scores[n_scores // 2]) / 2
        if median < bar:
            continue
        expert_hash = result["expert_hash"]
        entry = {
            "expert_hash": expert_hash,
            "adapter_hash": result.get("adapter_hash", expert_hash),
            "base_hash": result.get("base_hash"),
            "parent": result.get("parent"),
            "domain": result.get("domain"),
            "owner": result.get("owner"),
            "result_hash": rhash,
            "worker": worker,
            "verifiers": sorted(valid),
            "median_score": median,
            "eval_set_hash": result.get("eval_set_hash"),
        }
        sort_key = (-len(valid), rhash)
        prev_best = best.get(expert_hash)
        if prev_best is None or sort_key < prev_best[0]:
            best[expert_hash] = (sort_key, entry)
    state["canonical"] = [best[eh][1] for eh in sorted(best)]


def _normalize_state(state: dict[str, Any]) -> None:
    for rhash in list(state["verifies"].keys()):
        state["verifies"][rhash] = sorted(
            state["verifies"][rhash], key=lambda v: (v["key"], v["cairn_hash"])
        )
    state["retracts"] = sorted(
        state["retracts"], key=lambda r: (r["cairn_hash"], r.get("target_hash") or "")
    )
    _recompute_canonical(state)


def apply_window(
    state: Mapping[str, Any],
    window: int,
    slot: int,
    cairns: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Apply all cairns in one finalized window; f is a pure function."""
    new_state = copy.deepcopy(dict(state))
    new_state["window"] = int(window)
    new_state["slot"] = int(slot)
    ordered = sorted(cairns, key=lambda c: (int(c.get("slot", 0)), str(c["hash"])))
    for cairn in ordered:
        _apply_cairn_inplace(new_state, cairn)
    _normalize_state(new_state)
    return new_state


def state_hash(state: Mapping[str, Any]) -> str:
    return sha256_hex(canonical_json(state))


def manifest_view(state: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "f_version": state["f_version"],
        "slot": state["slot"],
        "window": state["window"],
        "experts": state["canonical"],
    }


def manifest_hash(state: Mapping[str, Any]) -> str:
    return sha256_hex(canonical_json(manifest_view(state)))


def _get_window(windows: Any, window: int) -> dict[str, Any]:
    if isinstance(windows, Mapping):
        if window not in windows:
            raise ManifestCheckpointError(f"missing window {window}")
        win = windows[window]
    else:
        if window < 0 or window >= len(windows):
            raise ManifestCheckpointError(f"missing window {window}")
        win = windows[window]
    if not isinstance(win, Mapping):
        raise ManifestCheckpointError(f"bad window record {window}")
    return dict(win)


def _window_indices(windows: Any) -> list[int]:
    if isinstance(windows, Mapping):
        return sorted(int(k) for k in windows.keys())
    return list(range(len(windows)))


def replay_from_genesis(
    windows: Any,
    target_window: int | None = None,
    *,
    f_version: str = F_VERSION,
    params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Full O(all cairns) replay from genesis up to target window."""
    indices = _window_indices(windows)
    if not indices:
        state = initial_state(f_version, **dict(params or {}))
        return {
            "state": state,
            "state_hash": state_hash(state),
            "manifest_hash": manifest_hash(state),
            "replayed_cairns": 0,
            "replayed_windows": 0,
            "target_window": -1,
        }
    target = max(indices) if target_window is None else int(target_window)
    state = initial_state(f_version, **dict(params or {}))
    replayed_cairns = 0
    replayed_windows = 0
    for window in range(0, target + 1):
        win = _get_window(windows, window)
        cairns = win.get("cairns", [])
        state = apply_window(state, window, win["slot"], cairns)
        replayed_cairns += len(cairns)
        replayed_windows += 1
    return {
        "state": state,
        "state_hash": state_hash(state),
        "manifest_hash": manifest_hash(state),
        "replayed_cairns": replayed_cairns,
        "replayed_windows": replayed_windows,
        "target_window": target,
    }


def full_replay(
    windows: Any,
    target_window: int | None = None,
    *,
    f_version: str = F_VERSION,
    params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return replay_from_genesis(
        windows, target_window, f_version=f_version, params=params
    )


def build_checkpoint(
    state: Mapping[str, Any],
    window: int,
    *,
    prev_checkpoint_hash: str | None = None,
    slot: int | None = None,
) -> dict[str, Any]:
    record = {
        "schema": CHECKPOINT_SCHEMA,
        "f_version": state["f_version"],
        "window": int(window),
        "slot": int(state["slot"] if slot is None else slot),
        "state_hash": state_hash(state),
        "manifest_hash": manifest_hash(state),
        "cairn_count": int(state["cairn_count"]),
        "prev_checkpoint_hash": prev_checkpoint_hash or GENESIS_PREV,
    }
    record["checkpoint_hash"] = sha256_hex(canonical_json(record))
    return record


def verify_checkpoint_record(record: Mapping[str, Any]) -> bool:
    if not isinstance(record, Mapping):
        raise ManifestCheckpointError("checkpoint must be a mapping")
    for field in (
        "schema",
        "f_version",
        "window",
        "slot",
        "state_hash",
        "manifest_hash",
        "cairn_count",
        "prev_checkpoint_hash",
        "checkpoint_hash",
    ):
        if field not in record:
            raise ManifestCheckpointError(f"checkpoint missing field {field}")
    if record["schema"] != CHECKPOINT_SCHEMA:
        raise ManifestCheckpointError("bad checkpoint schema")
    body = {k: v for k, v in record.items() if k != "checkpoint_hash"}
    expected = sha256_hex(canonical_json(body))
    if expected != record["checkpoint_hash"]:
        raise ManifestCheckpointError("checkpoint hash mismatch")
    return True


def checkpoint_memo(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": CHECKPOINT_MEMO_SCHEMA,
        "f_version": record["f_version"],
        "window": record["window"],
        "slot": record["slot"],
        "state_hash": record["state_hash"],
        "manifest_hash": record["manifest_hash"],
        "cairn_count": record["cairn_count"],
        "prev_checkpoint_hash": record["prev_checkpoint_hash"],
        "checkpoint_hash": record["checkpoint_hash"],
    }


class CheckpointStore:
    """Content-addressed store for checkpoint state snapshots.

    The chain anchors only the checkpoint hash; snapshots may live off-chain
    (R2/HF) and are validated against the anchored hash before replay.
    """

    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self._states: dict[str, dict[str, Any]] = {}

    def publish(self, record: Mapping[str, Any], state: Mapping[str, Any]) -> str:
        verify_checkpoint_record(record)
        if state_hash(state) != record["state_hash"]:
            raise ManifestCheckpointError("state does not match checkpoint state_hash")
        if manifest_hash(state) != record["manifest_hash"]:
            raise ManifestCheckpointError(
                "state does not match checkpoint manifest_hash"
            )
        self.records[record["checkpoint_hash"]] = copy.deepcopy(dict(record))
        self._states[record["state_hash"]] = copy.deepcopy(dict(state))
        return str(record["checkpoint_hash"])

    def has_state(self, record: Mapping[str, Any]) -> bool:
        return record.get("state_hash") in self._states

    def load(self, record: Mapping[str, Any]) -> dict[str, Any]:
        verify_checkpoint_record(record)
        snapshot = self._states.get(record["state_hash"])
        if snapshot is None:
            raise ManifestCheckpointError("missing state snapshot for checkpoint")
        if state_hash(snapshot) != record["state_hash"]:
            raise ManifestCheckpointError("checkpoint state hash mismatch (tampered)")
        if manifest_hash(snapshot) != record["manifest_hash"]:
            raise ManifestCheckpointError(
                "checkpoint manifest hash mismatch (tampered)"
            )
        return copy.deepcopy(snapshot)


class MockCheckpointAnchorChain:
    """In-memory stand-in for Solana memo anchors of manifest checkpoints."""

    def __init__(self, f_version: str = F_VERSION) -> None:
        self.f_version = str(f_version)
        self._anchors: list[dict[str, Any]] = []
        self.finalized_slot: int = -1

    def set_finalized_slot(self, slot: int) -> None:
        self.finalized_slot = int(slot)

    def anchor(self, record: Mapping[str, Any], anchor_slot: int) -> dict[str, Any]:
        verify_checkpoint_record(record)
        memo = checkpoint_memo(record)
        entry = {
            "anchor_slot": int(anchor_slot),
            "window": int(record["window"]),
            "checkpoint_hash": str(record["checkpoint_hash"]),
            "checkpoint": copy.deepcopy(dict(record)),
            "memo": memo,
            "memo_hash": sha256_hex(canonical_json(memo)),
        }
        self._anchors.append(entry)
        return copy.deepcopy(entry)

    def verify_anchor(self, anchor: Mapping[str, Any]) -> bool:
        record = anchor.get("checkpoint")
        verify_checkpoint_record(record)
        if anchor.get("checkpoint_hash") != record.get("checkpoint_hash"):
            raise ManifestCheckpointError("anchor checkpoint hash mismatch")
        if anchor.get("window") != record.get("window"):
            raise ManifestCheckpointError("anchor window mismatch")
        expected_memo = checkpoint_memo(record)
        if canonical_json(anchor.get("memo")) != canonical_json(expected_memo):
            raise ManifestCheckpointError("anchor memo mismatch")
        if sha256_hex(canonical_json(anchor.get("memo"))) != anchor.get("memo_hash"):
            raise ManifestCheckpointError("anchor memo hash mismatch")
        return True

    def latest_finalized_checkpoint(
        self,
        finalized_slot: int | None = None,
        f_version: str | None = None,
    ) -> dict[str, Any] | None:
        fs = self.finalized_slot if finalized_slot is None else int(finalized_slot)
        version = self.f_version if f_version is None else str(f_version)
        eligible = [
            a
            for a in self._anchors
            if int(a["anchor_slot"]) <= fs
            and a.get("checkpoint", {}).get("f_version") == version
        ]
        if not eligible:
            return None
        chosen = max(
            eligible,
            key=lambda a: (
                int(a["window"]),
                int(a["anchor_slot"]),
                str(a["checkpoint_hash"]),
            ),
        )
        self.verify_anchor(chosen)
        return copy.deepcopy(chosen)

    def anchors(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._anchors)


def generate_checkpoints(
    windows: Any,
    M: int,
    *,
    f_version: str = F_VERSION,
    params: Mapping[str, Any] | None = None,
    anchor_lag_slots: int = 1,
    store: CheckpointStore | None = None,
    chain: MockCheckpointAnchorChain | None = None,
) -> dict[str, Any]:
    """Replay from genesis once, publishing a checkpoint every M windows."""
    if int(M) <= 0:
        raise ManifestCheckpointError("M must be positive")
    M = int(M)
    indices = _window_indices(windows)
    if not indices:
        raise ManifestCheckpointError("no windows supplied")
    store = store or CheckpointStore()
    chain = chain or MockCheckpointAnchorChain(f_version)
    state = initial_state(f_version, **dict(params or {}))
    prev_checkpoint_hash: str | None = None
    checkpoints: list[dict[str, Any]] = []
    total_cairns = 0
    for window in range(0, max(indices) + 1):
        win = _get_window(windows, window)
        cairns = win.get("cairns", [])
        state = apply_window(state, window, win["slot"], cairns)
        total_cairns += len(cairns)
        if (window + 1) % M == 0:
            record = build_checkpoint(
                state,
                window,
                prev_checkpoint_hash=prev_checkpoint_hash,
                slot=win["slot"],
            )
            store.publish(record, state)
            anchor_slot = int(win["slot"]) + int(anchor_lag_slots)
            anchor = chain.anchor(record, anchor_slot)
            checkpoints.append(
                {
                    "checkpoint": copy.deepcopy(record),
                    "anchor_slot": anchor_slot,
                    "anchor": anchor,
                    "window": window,
                }
            )
            prev_checkpoint_hash = record["checkpoint_hash"]
    return {
        "store": store,
        "chain": chain,
        "checkpoints": checkpoints,
        "final_state": state,
        "final_state_hash": state_hash(state),
        "final_manifest_hash": manifest_hash(state),
        "total_cairns": total_cairns,
        "windows": max(indices) + 1,
        "M": M,
    }


def bootstrap_from_checkpoint(
    windows: Any,
    chain: MockCheckpointAnchorChain,
    store: CheckpointStore,
    *,
    target_window: int,
    finalized_slot: int,
    M: int,
    K_bound: int,
    f_version: str = F_VERSION,
    params: Mapping[str, Any] | None = None,
    verify_equivalence: bool = True,
) -> dict[str, Any]:
    """Start a new node at the latest finalized checkpoint and replay O(M*K)."""
    if int(M) <= 0 or int(K_bound) <= 0:
        raise ManifestCheckpointError("M and K_bound must be positive")
    anchor = chain.latest_finalized_checkpoint(finalized_slot, f_version)
    if anchor is not None and int(anchor["window"]) <= int(target_window):
        record = anchor["checkpoint"]
        state = store.load(record)
        start_window = int(record["window"]) + 1
        checkpoint_used = True
        checkpoint_window = int(record["window"])
        checkpoint_hash = str(record["checkpoint_hash"])
        checkpoint_anchor_slot = int(anchor["anchor_slot"])
        checkpoint_manifest_hash = str(record["manifest_hash"])
    else:
        state = initial_state(f_version, **dict(params or {}))
        start_window = 0
        checkpoint_used = False
        checkpoint_window = None
        checkpoint_hash = None
        checkpoint_anchor_slot = None
        checkpoint_manifest_hash = None

    replayed_cairns = 0
    replayed_windows = 0
    for window in range(start_window, int(target_window) + 1):
        win = _get_window(windows, window)
        cairns = win.get("cairns", [])
        state = apply_window(state, window, win["slot"], cairns)
        replayed_cairns += len(cairns)
        replayed_windows += 1

    bound = int(M) * int(K_bound)
    result: dict[str, Any] = {
        "state": state,
        "state_hash": state_hash(state),
        "manifest_hash": manifest_hash(state),
        "checkpoint_used": checkpoint_used,
        "checkpoint_window": checkpoint_window,
        "checkpoint_hash": checkpoint_hash,
        "checkpoint_anchor_slot": checkpoint_anchor_slot,
        "checkpoint_manifest_hash": checkpoint_manifest_hash,
        "start_window": start_window,
        "replayed_cairns": replayed_cairns,
        "replayed_windows": replayed_windows,
        "replay_bound_MK": bound,
        "within_bound": replayed_cairns <= bound and replayed_windows <= int(M),
        "finalized_slot": int(finalized_slot),
        "target_window": int(target_window),
    }
    if verify_equivalence:
        full = replay_from_genesis(
            windows, target_window, f_version=f_version, params=params
        )
        result.update(
            {
                "full_state_hash": full["state_hash"],
                "full_manifest_hash": full["manifest_hash"],
                "genesis_cairns": full["replayed_cairns"],
                "genesis_windows": full["replayed_windows"],
                "equivalent_state_hash": result["state_hash"] == full["state_hash"],
                "equivalent_manifest_hash": (
                    result["manifest_hash"] == full["manifest_hash"]
                ),
                "equivalent_state": state == full["state"],
                "reduction_factor": (
                    (full["replayed_cairns"] / replayed_cairns)
                    if replayed_cairns > 0
                    else None
                ),
            }
        )
    return result


def make_scale_workload(
    num_windows: int,
    K: int,
    *,
    seed: int = 0,
    start_slot: int = 0,
    slot_stride: int = 10,
) -> dict[int, dict[str, Any]]:
    """Deterministic K-cairn-per-window workload for checkpoint tests."""
    if int(num_windows) <= 0 or int(K) < 4:
        raise ValueError("num_windows > 0 and K >= 4 required")
    K = int(K)
    keys = [f"key-{i:02d}" for i in range(min(K, 10))]
    workers = [keys[0], keys[1]]
    verifiers = [keys[2], keys[3]]
    windows: dict[int, dict[str, Any]] = {}
    result_hashes: list[str] = []
    proposal_index = 0
    for w in range(int(num_windows)):
        base_slot = int(start_slot) + w * int(slot_stride)
        events: list[dict[str, Any]] = []
        if w == 0:
            for i in range(K):
                slot = base_slot + i
                if i < len(keys):
                    events.append(
                        make_cairn(
                            "key_register",
                            w,
                            slot,
                            keys[i],
                            {
                                "declared_owner": f"owner-{i:02d}",
                                "stake_account": f"stake-acct-{i:02d}",
                                "stake_amount": 1000,
                            },
                        )
                    )
                else:
                    events.append(
                        make_cairn(
                            "claim",
                            w,
                            slot,
                            keys[0],
                            {"task": sha256_hex(f"task|{seed}|{w}|{i}")},
                        )
                    )
        else:
            groups = K // 3
            for g in range(groups):
                p = proposal_index
                proposal_index += 1
                expert_hash = sha256_hex(
                    f"holoio/expert/v1|workload|{seed}|{p}"
                )
                worker = workers[p % 2]
                result = make_cairn(
                    "result",
                    w,
                    base_slot + len(events),
                    worker,
                    {
                        "expert_hash": expert_hash,
                        "adapter_hash": expert_hash,
                        "base_hash": "base-0",
                        "parent": None,
                        "domain": "domain-a",
                        "score": 80 + (p % 15),
                        "eval_set_hash": "eval-set-1",
                    },
                )
                events.append(result)
                result_hashes.append(result["hash"])
                for v_idx, vkey in enumerate(verifiers):
                    events.append(
                        make_cairn(
                            "verify",
                            w,
                            base_slot + len(events),
                            vkey,
                            {
                                "result_hash": result["hash"],
                                "expert_hash": expert_hash,
                                "score": 79 + (p % 15) + v_idx,
                                "eval_set_hash": "eval-set-1",
                            },
                        )
                    )
            while len(events) < K:
                slot = base_slot + len(events)
                if (
                    w % 7 == 0
                    and len(events) == groups * 3
                    and result_hashes
                ):
                    target = result_hashes[-1]
                    events.append(
                        make_cairn(
                            "retract",
                            w,
                            slot,
                            keys[0],
                            {
                                "target_hash": target,
                                "score": 10,
                                "sides": list(verifiers),
                            },
                        )
                    )
                elif w % 5 == 0:
                    events.append(
                        make_cairn(
                            "handoff",
                            w,
                            slot,
                            keys[0],
                            {"task": sha256_hex(f"handoff|{seed}|{w}")},
                        )
                    )
                else:
                    events.append(
                        make_cairn(
                            "claim",
                            w,
                            slot,
                            keys[0],
                            {
                                "task": sha256_hex(
                                    f"task|{seed}|{w}|{len(events)}"
                                )
                            },
                        )
                    )
        if len(events) != K:
            raise AssertionError("workload window must contain exactly K cairns")
        windows[w] = {
            "slot": base_slot + K - 1,
            "cairns": events,
        }
    return windows


# ---------------------------------------------------------------------------
# VRF-sampled weight challenges (§16 fix 5)
# ---------------------------------------------------------------------------

DEFAULT_H = 100


def beacon_seed(
    finalized_slot_hash: str,
    window: int,
    domain: str = "weight-challenge",
) -> str:
    """VRF beacon seed from a finalized slot hash, window and domain."""
    if not finalized_slot_hash:
        raise ValueError("finalized_slot_hash is required")
    return sha256_hex(
        f"holoio/beacon/v1|{finalized_slot_hash}|{int(window)}|{domain}"
    )


class WeightChallengeSampler:
    """VRF-sampled weight challenges at rate q per replica per window.

    q defaults to 1/H so each replica is expected to be challenged once every
    H windows and total load is O(E*m/H) inferences per window.
    """

    def __init__(self, H: int = DEFAULT_H, q: Any | None = None) -> None:
        if q is None:
            if int(H) <= 0:
                raise ValueError("H must be positive")
            self.H = int(H)
            self.q = Fraction(1, int(H))
        else:
            if isinstance(q, Fraction):
                self.q = q
            elif isinstance(q, float):
                self.q = Fraction(str(q))
            else:
                self.q = Fraction(q)
            self.H = int(H) if H is not None else None
        if self.q < 0 or self.q > 1:
            raise ValueError("q must be in [0, 1]")

    @property
    def q_float(self) -> float:
        return float(self.q)

    def ticket(self, window_seed: str, replica_id: str) -> int:
        digest = hashlib.sha256(
            f"holoio/weight-challenge/v1|{window_seed}|{replica_id}".encode("utf-8")
        ).digest()
        return int.from_bytes(digest, "big")

    def is_challenged(self, window_seed: str, replica_id: str) -> bool:
        if self.q == 0:
            return False
        if self.q == 1:
            return True
        return (
            self.ticket(window_seed, replica_id) * self.q.denominator
            < self.q.numerator * (1 << 256)
        )

    def sample(
        self,
        window_seed: str,
        replica_ids: Iterable[str],
    ) -> dict[str, Any]:
        ordered = sorted({str(r) for r in replica_ids})
        challenged = [r for r in ordered if self.is_challenged(window_seed, r)]
        expected = len(ordered) * self.q_float
        return {
            "window_seed": window_seed,
            "q": self.q_float,
            "q_rational": f"{self.q.numerator}/{self.q.denominator}",
            "H": self.H,
            "replica_count": len(ordered),
            "challenged": challenged,
            "count": len(challenged),
            "expected": expected,
        }


def replica_ids(E: int, m: int, prefix: str = "e") -> list[str]:
    """All (expert, replica) ids in deterministic sorted order."""
    if int(E) <= 0 or int(m) <= 0:
        raise ValueError("E and m must be positive")
    return [
        f"{prefix}{e:04d}#r{r}" for e in range(int(E)) for r in range(int(m))
    ]


def expected_challenges_per_window(E: int, m: int, H: int) -> float:
    if int(H) <= 0:
        raise ValueError("H must be positive")
    return (int(E) * int(m)) / float(int(H))


def detection_probability(q: Any, n: int) -> float:
    """Probability a fake replica is challenged at least once in n windows."""
    if isinstance(q, Fraction):
        qf = float(q)
    else:
        qf = float(q)
    if qf < 0 or qf > 1:
        raise ValueError("q must be in [0, 1]")
    if int(n) < 0:
        raise ValueError("n must be >= 0")
    if qf == 1:
        return 1.0 if int(n) > 0 else 0.0
    return 1.0 - (1.0 - qf) ** int(n)


def required_windows_for_detection(q: Any, target: float = 0.99) -> int:
    qf = float(q)
    if qf <= 0 or qf >= 1:
        raise ValueError("q must be in (0, 1)")
    if not (0 < target < 1):
        raise ValueError("target must be in (0, 1)")
    return int(math.ceil(math.log(1.0 - target) / math.log(1.0 - qf)))


def sample_weight_challenges(
    finalized_slot_hash: str,
    window: int,
    replica_id_list: Iterable[str],
    *,
    H: int = DEFAULT_H,
    q: Any | None = None,
) -> dict[str, Any]:
    sampler = WeightChallengeSampler(H=H, q=q)
    seed = beacon_seed(finalized_slot_hash, window)
    result = sampler.sample(seed, replica_id_list)
    result["finalized_slot_hash"] = finalized_slot_hash
    result["window"] = int(window)
    return result


# ---------------------------------------------------------------------------
# Router prototypes, global hop, local Arrow hop and trace roots (§10 item 6)
# ---------------------------------------------------------------------------


def _int_stream(label: str, count: int, low: int, high: int) -> list[int]:
    if high < low:
        raise ValueError("high must be >= low")
    span = high - low + 1
    values: list[int] = []
    ctr = 0
    while len(values) < count:
        digest = hashlib.sha256(f"{label}|{ctr}".encode("utf-8")).digest()
        for byte in digest:
            values.append(low + (byte % span))
            if len(values) >= count:
                break
        ctr += 1
    return values[:count]


def derive_prompt_tokens(
    prompt: str, *, tokens: int, d: int
) -> list[list[int]]:
    if int(tokens) <= 0 or int(d) <= 0:
        raise ValueError("tokens and d must be positive")
    vals = _int_stream(f"holoio/prompt/v1|{prompt}", int(tokens) * int(d), -8, 8)
    return [vals[i * d : (i + 1) * d] for i in range(tokens)]


def pool_prompt_embedding(prompt_tokens: Sequence[Sequence[int]], d: int) -> list[int]:
    n = len(prompt_tokens)
    if n == 0:
        raise ValueError("prompt_tokens empty")
    return [sum(row[j] for row in prompt_tokens) // n for j in range(int(d))]


def derive_hidden_states(
    request: Mapping[str, Any],
    *,
    slot: int,
    layers: int,
    tokens: int,
    d: int,
) -> list[list[list[int]]]:
    label = (
        f"holoio/hidden/v1|{int(slot)}|{request['prompt']}|"
        f"{int(request.get('seed', 0))}"
    )
    count = int(layers) * int(tokens) * int(d)
    vals = _int_stream(label, count, -16, 16)
    out: list[list[list[int]]] = []
    for layer in range(int(layers)):
        layer_rows: list[list[int]] = []
        for tok in range(int(tokens)):
            start = (layer * int(tokens) + tok) * int(d)
            layer_rows.append(vals[start : start + int(d)])
        out.append(layer_rows)
    return out


def make_synthetic_manifest(
    slot: int,
    *,
    num_pools: int = 2,
    experts_per_pool: int = 8,
    families_per_pool: int = 1,
    d: int = 16,
    layers: int = 4,
    tokens: int = 4,
    k: int = 2,
    global_top_k: int = 4,
    seed: int = 1701,
    node_ids: Sequence[str] = ("node-a", "node-b"),
    residents: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Deterministic synthetic manifest used by trace and §10 item 6 tests."""
    if int(num_pools) <= 0 or int(experts_per_pool) <= 0:
        raise ValueError("pools and experts must be positive")
    if int(experts_per_pool) % int(families_per_pool) != 0:
        raise ValueError("families_per_pool must divide experts_per_pool")
    if int(k) > int(global_top_k):
        raise ValueError("k must be <= global_top_k")
    if int(global_top_k) > int(experts_per_pool) // int(families_per_pool):
        raise ValueError("global_top_k exceeds family size")

    experts: dict[str, dict[str, Any]] = {}
    family_members: dict[str, list[str]] = {}
    family_pool: dict[str, str] = {}
    fam_size = int(experts_per_pool) // int(families_per_pool)
    for p in range(int(num_pools)):
        pool = f"pool-{p}"
        for f in range(int(families_per_pool)):
            family = f"{pool}/fam-{f}"
            family_pool[family] = pool
            family_members[family] = []
            for i in range(fam_size):
                eh = sha256_hex(
                    f"holoio/expert/v1|{int(slot)}|{int(seed)}|{pool}|{family}|{i}"
                )
                vals = _int_stream(
                    f"holoio/proto/v1|{int(slot)}|{int(seed)}|{pool}|{family}|{i}",
                    (int(layers) + 1) * int(d),
                    -12,
                    12,
                )
                pooled = vals[: int(d)]
                layer_protos = [
                    vals[(l + 1) * int(d) : (l + 2) * int(d)]
                    for l in range(int(layers))
                ]
                owners_pool = [f"owner-{pool}-{j}" for j in range(4)]
                experts[eh] = {
                    "expert_hash": eh,
                    "adapter_hash": eh,
                    "base_hash": sha256_hex(f"holoio/base/v1|{pool}"),
                    "pool": pool,
                    "family": family,
                    "owner": owners_pool[i % len(owners_pool)],
                    "pooled_prototype": pooled,
                    "layer_prototypes": layer_protos,
                }
                family_members[family].append(eh)

    families: dict[str, dict[str, Any]] = {}
    for family in sorted(family_members):
        members = sorted(family_members[family])
        protos = [experts[h]["pooled_prototype"] for h in members]
        centroid = [
            sum(proto[j] for proto in protos) // len(protos)
            for j in range(int(d))
        ]
        families[family] = {
            "family": family,
            "pool": family_pool[family],
            "members": members,
            "centroid": centroid,
        }
    sorted_experts = {h: experts[h] for h in sorted(experts)}
    all_hashes = sorted(sorted_experts)
    node_list = sorted(str(n) for n in node_ids)
    node_residents: dict[str, list[str]] = {}
    for node in node_list:
        if residents is not None and node in residents:
            node_residents[node] = sorted(
                {str(h) for h in residents[node]} & set(all_hashes)
            )
        else:
            node_residents[node] = list(all_hashes)

    base = {
        "schema": "holoio/manifest/1",
        "f_version": F_VERSION,
        "slot": int(slot),
        "d": int(d),
        "layers": int(layers),
        "tokens": int(tokens),
        "k": int(k),
        "global_top_k": int(global_top_k),
        "pools": sorted({str(f["pool"]) for f in families.values()}),
        "families": families,
        "experts": sorted_experts,
        "node_ids": node_list,
        "node_set": node_list,
        "node_residents": {n: node_residents[n] for n in node_list},
    }
    base["manifest_hash"] = sha256_hex(canonical_json(base))
    return base


class GlobalClientA:
    """NumPy coarse-to-fine global hop: family centroids then members."""

    def route(self, manifest: Mapping[str, Any], prompt: str) -> dict[str, Any]:
        d = int(manifest["d"])
        tokens = derive_prompt_tokens(
            prompt, tokens=int(manifest["tokens"]), d=d
        )
        arr = np.asarray(tokens, dtype=np.int64)
        pooled = (arr.sum(axis=0) // arr.shape[0]).tolist()
        pooled_arr = np.asarray(pooled, dtype=np.int64)
        families = manifest["families"]
        fam_scores: dict[str, int] = {}
        for family in sorted(families):
            centroid = np.asarray(families[family]["centroid"], dtype=np.int64)
            fam_scores[family] = abs(int(np.dot(pooled_arr, centroid)))
        best_family = sorted(
            families, key=lambda fam: (-fam_scores[fam], fam)
        )[0]
        members = sorted(families[best_family]["members"])
        expert_scores: dict[str, int] = {}
        for eh in members:
            proto = np.asarray(
                manifest["experts"][eh]["pooled_prototype"], dtype=np.int64
            )
            expert_scores[eh] = abs(int(np.dot(pooled_arr, proto)))
        ranked = sorted(members, key=lambda h: (-expert_scores[h], h))
        top_n = int(manifest.get("global_top_k", manifest["k"]))
        selected = ranked[:top_n]
        return {
            "pool": families[best_family]["pool"],
            "family": best_family,
            "experts": selected,
            "ranked_experts": ranked,
            "family_scores": fam_scores,
            "expert_scores": expert_scores,
            "pooled_embedding": pooled,
            "implementation": "client-a/numpy-coarse-to-fine",
        }


class GlobalClientB:
    """Pure-Python reference global hop, independent implementation."""

    def route(self, manifest: Mapping[str, Any], prompt: str) -> dict[str, Any]:
        d = int(manifest["d"])
        tokens = derive_prompt_tokens(
            prompt, tokens=int(manifest["tokens"]), d=d
        )
        pooled = pool_prompt_embedding(tokens, d)
        families = manifest["families"]
        fam_scores: dict[str, int] = {}
        centroids: dict[str, list[int]] = {}
        for family in sorted(families):
            members = sorted(families[family]["members"])
            protos = [
                manifest["experts"][h]["pooled_prototype"] for h in members
            ]
            centroid = [
                sum(p[j] for p in protos) // len(protos) for j in range(d)
            ]
            centroids[family] = centroid
            score = 0
            for j in range(d):
                score += pooled[j] * centroid[j]
            fam_scores[family] = abs(score)
        best_family = sorted(
            families, key=lambda fam: (-fam_scores[fam], fam)
        )[0]
        members = sorted(families[best_family]["members"])
        expert_scores: dict[str, int] = {}
        for eh in members:
            proto = manifest["experts"][eh]["pooled_prototype"]
            score = 0
            for j in range(d):
                score += pooled[j] * proto[j]
            expert_scores[eh] = abs(score)
        ranked = sorted(members, key=lambda h: (-expert_scores[h], h))
        top_n = int(manifest.get("global_top_k", manifest["k"]))
        selected = ranked[:top_n]
        stored_centroids_match = all(
            families[f]["centroid"] == centroids[f] for f in families
        )
        return {
            "pool": families[best_family]["pool"],
            "family": best_family,
            "experts": selected,
            "ranked_experts": ranked,
            "family_scores": fam_scores,
            "expert_scores": expert_scores,
            "pooled_embedding": pooled,
            "stored_centroids_match": stored_centroids_match,
            "implementation": "client-b/pure-python",
        }


def _quantize_int16_softmax(logits: Sequence[int]) -> list[int]:
    """Pinned reference-kernel int16 weights with exact sum 32767."""
    if not logits:
        raise ValueError("logits empty")
    m = max(int(x) for x in logits)
    exps = [math.exp(int(x) - m) for x in logits]
    total = sum(exps)
    if total <= 0:
        raise TraceError("softmax underflow")
    raw = [e / total * INT16_SCALE for e in exps]
    base = [int(math.floor(x)) for x in raw]
    residual = INT16_SCALE - sum(base)
    order = sorted(
        range(len(raw)), key=lambda i: (-(raw[i] - base[i]), i)
    )
    for i in order[:residual]:
        base[i] += 1
    return base


def _trace_leaf_body(
    manifest: Mapping[str, Any],
    request: Mapping[str, Any],
    pool: str,
    layer: int,
    experts_flat: Sequence[str],
    weights_flat: Sequence[int],
    chunk_idx: int = 0,
) -> dict[str, Any]:
    return {
        "f_version": manifest["f_version"],
        "slot": int(manifest["slot"]),
        "request_id": str(request["request_id"]),
        "pool": str(pool),
        "node_set": list(manifest["node_set"]),
        "chunk_idx": int(chunk_idx),
        "layer": int(layer),
        "experts": [str(h) for h in experts_flat],
        "weights": [int(w) for w in weights_flat],
    }


class LocalNodeA:
    """NumPy local Arrow hop over client-eligible resident experts."""

    def trace(
        self,
        manifest: Mapping[str, Any],
        request: Mapping[str, Any],
        client_route: Mapping[str, Any],
        node_id: str,
    ) -> dict[str, Any]:
        if node_id not in manifest["node_residents"]:
            raise TraceError(f"node {node_id} not in manifest")
        residents = set(manifest["node_residents"][node_id])
        candidates = sorted(set(client_route["experts"]) & residents)
        if not candidates:
            raise TraceError("no resident experts in client-eligible set")
        d = int(manifest["d"])
        layers = int(manifest["layers"])
        tokens = int(manifest["tokens"])
        k = int(manifest["k"])
        hidden = derive_hidden_states(
            request,
            slot=int(manifest["slot"]),
            layers=layers,
            tokens=tokens,
            d=d,
        )
        leaves: list[bytes] = []
        bodies: list[dict[str, Any]] = []
        picks: list[list[list[dict[str, Any]]]] = []
        for layer in range(layers):
            proto_mat = np.asarray(
                [
                    manifest["experts"][eh]["layer_prototypes"][layer]
                    for eh in candidates
                ],
                dtype=np.int64,
            )  # (A, d)
            h_layer = np.asarray(hidden[layer], dtype=np.int64)  # (T, d)
            score_mat = np.abs(h_layer @ proto_mat.T)  # (T, A)
            experts_flat: list[str] = []
            weights_flat: list[int] = []
            layer_picks: list[list[dict[str, Any]]] = []
            for tok in range(tokens):
                pairs = [
                    (candidates[a], int(score_mat[tok, a]))
                    for a in range(len(candidates))
                ]
                ranked = sorted(pairs, key=lambda pair: (-pair[1], pair[0]))
                top = ranked[: min(k, len(ranked))]
                logits = [score for _, score in top]
                weights = _quantize_int16_softmax(logits)
                token_picks = []
                for (eh, score), w in zip(top, weights):
                    experts_flat.append(eh)
                    weights_flat.append(w)
                    token_picks.append(
                        {"expert_hash": eh, "score": score, "weight": w}
                    )
                layer_picks.append(token_picks)
            body = _trace_leaf_body(
                manifest, request, client_route["pool"], layer,
                experts_flat, weights_flat,
            )
            leaf = cbor_encode(body)
            leaves.append(leaf)
            bodies.append(body)
            picks.append(layer_picks)
        root = merkle_root(leaves)
        return {
            "f_version": manifest["f_version"],
            "slot": int(manifest["slot"]),
            "request_id": str(request["request_id"]),
            "pool": client_route["pool"],
            "family": client_route["family"],
            "node_set": list(manifest["node_set"]),
            "node_id": node_id,
            "candidates": candidates,
            "route": dict(client_route),
            "leaves": leaves,
            "leaf_bodies": bodies,
            "picks": picks,
            "root": root,
            "implementation": "node-a/numpy-local-arrow",
        }


class LocalNodeB:
    """Pure-Python reference local Arrow hop, independent implementation."""

    def trace(
        self,
        manifest: Mapping[str, Any],
        request: Mapping[str, Any],
        client_route: Mapping[str, Any],
        node_id: str,
    ) -> dict[str, Any]:
        if node_id not in manifest["node_residents"]:
            raise TraceError(f"node {node_id} not in manifest")
        residents = set(manifest["node_residents"][node_id])
        candidates = sorted(set(client_route["experts"]) & residents)
        if not candidates:
            raise TraceError("no resident experts in client-eligible set")
        d = int(manifest["d"])
        layers = int(manifest["layers"])
        tokens = int(manifest["tokens"])
        k = int(manifest["k"])
        hidden = derive_hidden_states(
            request,
            slot=int(manifest["slot"]),
            layers=layers,
            tokens=tokens,
            d=d,
        )
        leaves: list[bytes] = []
        bodies: list[dict[str, Any]] = []
        picks: list[list[list[dict[str, Any]]]] = []
        for layer in range(layers):
            experts_flat: list[str] = []
            weights_flat: list[int] = []
            layer_picks: list[list[dict[str, Any]]] = []
            for tok in range(tokens):
                hidden_vec = hidden[layer][tok]
                pairs: list[tuple[str, int]] = []
                for eh in candidates:
                    proto = manifest["experts"][eh]["layer_prototypes"][layer]
                    score = 0
                    for j in range(d):
                        score += hidden_vec[j] * proto[j]
                    pairs.append((eh, abs(score)))
                ranked = sorted(pairs, key=lambda pair: (-pair[1], pair[0]))
                top = ranked[: min(k, len(ranked))]
                logits = [score for _, score in top]
                m = max(logits)
                exps = [math.exp(int(x) - m) for x in logits]
                total = sum(exps)
                raw = [e / total * INT16_SCALE for e in exps]
                base = [int(math.floor(x)) for x in raw]
                residual = INT16_SCALE - sum(base)
                order = sorted(
                    range(len(raw)), key=lambda i: (-(raw[i] - base[i]), i)
                )
                for idx in order[:residual]:
                    base[idx] += 1
                token_picks = []
                for (eh, score), w in zip(top, base):
                    experts_flat.append(eh)
                    weights_flat.append(w)
                    token_picks.append(
                        {"expert_hash": eh, "score": score, "weight": w}
                    )
                layer_picks.append(token_picks)
            body = _trace_leaf_body(
                manifest, request, client_route["pool"], layer,
                experts_flat, weights_flat,
            )
            leaf = cbor_encode(body)
            leaves.append(leaf)
            bodies.append(body)
            picks.append(layer_picks)
        root = merkle_root(leaves)
        return {
            "f_version": manifest["f_version"],
            "slot": int(manifest["slot"]),
            "request_id": str(request["request_id"]),
            "pool": client_route["pool"],
            "family": client_route["family"],
            "node_set": list(manifest["node_set"]),
            "node_id": node_id,
            "candidates": candidates,
            "route": dict(client_route),
            "leaves": leaves,
            "leaf_bodies": bodies,
            "picks": picks,
            "root": root,
            "implementation": "node-b/pure-python",
        }


def compute_reference_trace(
    manifest: Mapping[str, Any],
    request: Mapping[str, Any],
    node_id: str,
) -> dict[str, Any]:
    """Canonical replay: pure-Python global hop + pure-Python local Arrow."""
    route = GlobalClientB().route(manifest, request["prompt"])
    return LocalNodeB().trace(manifest, request, route, node_id)


def open_trace_leaf(trace: Mapping[str, Any], leaf_index: int) -> dict[str, Any]:
    leaves = trace["leaves"]
    if not isinstance(leaf_index, int) or leaf_index < 0 or leaf_index >= len(leaves):
        raise IndexError("trace leaf index out of range")
    return {
        "leaf_index": leaf_index,
        "leaf_hex": bytes(leaves[leaf_index]).hex(),
        "proof": merkle_proof(leaves, leaf_index),
        "leaf_count": len(leaves),
        "root": trace["root"],
    }


def make_anchored_receipt(
    trace: Mapping[str, Any],
    request: Mapping[str, Any],
    *,
    node: str,
    owner: str,
    anchor_slot: int,
    slash_amount: int | None = None,
) -> dict[str, Any]:
    return {
        "request_id": str(trace["request_id"]),
        "node": str(node),
        "owner": str(owner),
        "manifest_slot": int(trace["slot"]),
        "slot": int(trace["slot"]),
        "f_version": str(trace["f_version"]),
        "anchor_slot": int(anchor_slot),
        "trace_root": str(trace["root"]),
        "leaf_count": len(trace["leaves"]),
        "pool": trace["pool"],
        "node_set": list(trace["node_set"]),
        "request": {
            "request_id": str(request["request_id"]),
            "prompt": request["prompt"],
            "seed": int(request.get("seed", 0)),
        },
        "slash_amount": slash_amount,
    }


def run_two_client_two_node_check(
    *,
    num_requests: int = 1000,
    slot: int = 314159265,
    seed: int = 1701,
    manifest: Mapping[str, Any] | None = None,
    node_a: str = "node-a",
    node_b: str = "node-b",
) -> dict[str, Any]:
    """§10 item 6: 2 clients + 2 nodes on 1000 requests, count mismatches."""
    manifest = manifest or make_synthetic_manifest(slot=slot, seed=seed)
    client_a = GlobalClientA()
    client_b = GlobalClientB()
    local_a = LocalNodeA()
    local_b = LocalNodeB()
    global_mismatches = 0
    pool_mismatches = 0
    local_mismatches = 0
    trace_root_mismatches = 0
    reference_mismatches = 0
    centroid_mismatches = 0
    global_details: list[dict[str, Any]] = []
    for i in range(int(num_requests)):
        prompt = f"req:{i}:slot:{slot}:prompt"
        request = {"request_id": f"req-{i:04d}", "prompt": prompt, "seed": i}
        route_a = client_a.route(manifest, prompt)
        route_b = client_b.route(manifest, prompt)
        if route_a["experts"] != route_b["experts"] or route_a["family"] != route_b["family"]:
            global_mismatches += 1
        if route_a["pool"] != route_b["pool"]:
            pool_mismatches += 1
        if not route_b.get("stored_centroids_match", False):
            centroid_mismatches += 1
        trace_a = local_a.trace(manifest, request, route_a, node_a)
        trace_b = local_b.trace(manifest, request, route_b, node_b)
        if trace_a["picks"] != trace_b["picks"]:
            local_mismatches += 1
        if trace_a["root"] != trace_b["root"]:
            trace_root_mismatches += 1
        reference = compute_reference_trace(manifest, request, node_a)
        if (
            reference["root"] != trace_a["root"]
            or reference["root"] != trace_b["root"]
            or reference["leaves"] != trace_a["leaves"]
            or reference["leaves"] != trace_b["leaves"]
        ):
            reference_mismatches += 1
        if i < 3:
            global_details.append(
                {
                    "request_id": request["request_id"],
                    "family_a": route_a["family"],
                    "family_b": route_b["family"],
                    "experts_a": route_a["experts"],
                    "experts_b": route_b["experts"],
                    "root_a": trace_a["root"],
                    "root_b": trace_b["root"],
                }
            )
    deterministic_repeat = True
    if int(num_requests) > 0:
        probe_prompt = "req:0:slot:%d:prompt" % int(slot)
        probe_request = {"request_id": "req-0000", "prompt": probe_prompt, "seed": 0}
        r1 = client_a.route(manifest, probe_prompt)
        r2 = client_a.route(manifest, probe_prompt)
        rb1 = client_b.route(manifest, probe_prompt)
        rb2 = client_b.route(manifest, probe_prompt)
        t1 = local_a.trace(manifest, probe_request, r1, node_a)
        t2 = local_a.trace(manifest, probe_request, r1, node_a)
        tb1 = local_b.trace(manifest, probe_request, rb1, node_b)
        tb2 = local_b.trace(manifest, probe_request, rb1, node_b)
        deterministic_repeat = (
            r1 == r2
            and rb1 == rb2
            and t1["leaves"] == t2["leaves"]
            and tb1["leaves"] == tb2["leaves"]
            and t1["root"] == t2["root"]
            and tb1["root"] == tb2["root"]
        )
    return {
        "requests": int(num_requests),
        "slot": int(slot),
        "manifest_hash": manifest["manifest_hash"],
        "manifest_experts": len(manifest["experts"]),
        "layers": int(manifest["layers"]),
        "leaves_per_request": int(manifest["layers"]),
        "clients": 2,
        "nodes": 2,
        "global_hop_mismatches": global_mismatches,
        "pool_mismatches": pool_mismatches,
        "local_arrow_mismatches": local_mismatches,
        "trace_root_mismatches": trace_root_mismatches,
        "reference_mismatches": reference_mismatches,
        "centroid_mismatches": centroid_mismatches,
        "deterministic_repeat_ok": deterministic_repeat,
        "sample": global_details,
        "implementations": [
            "client-a: numpy coarse-to-fine family centroid then members",
            "client-b: pure-python reference recomputing centroids",
            f"node-a: numpy local Arrow over eligible residents",
            f"node-b: pure-python local Arrow over eligible residents",
        ],
    }


# ---------------------------------------------------------------------------
# Recomputable conflict graph (§2.9.12)
# ---------------------------------------------------------------------------

ALLOWED_CONFLICT_SOURCES = ("declared_owner", "co_signer", "funding_source")


class ConflictGraph:
    """Undirected key-conflict graph with explicit edge provenance."""

    def __init__(
        self,
        provenance: Mapping[tuple[str, str], Iterable[str]],
        *,
        anchor_slot: int,
        vertices: Iterable[str] | None = None,
        ignored_behavioural_edges: int = 0,
        funding_reads: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        self.anchor_slot = int(anchor_slot)
        self.allowed_sources = tuple(ALLOWED_CONFLICT_SOURCES)
        normalized: dict[tuple[str, str], tuple[str, ...]] = {}
        for edge, sources in provenance.items():
            a, b = sorted((str(edge[0]), str(edge[1])))
            if a == b:
                continue
            clean = tuple(sorted(set(s for s in sources if s in self.allowed_sources)))
            if not clean:
                continue
            normalized[(a, b)] = clean
        self._provenance = dict(sorted(normalized.items()))
        self.edges = tuple(sorted(self._provenance.keys()))
        verts = set(vertices or [])
        for a, b in self.edges:
            verts.add(a)
            verts.add(b)
        self.vertices = tuple(sorted(verts))
        self.ignored_behavioural_edges = int(ignored_behavioural_edges)
        self.funding_reads = [dict(r) for r in funding_reads]
        self._neighbors: dict[str, list[str]] = {v: [] for v in self.vertices}
        for a, b in self.edges:
            self._neighbors[a].append(b)
            self._neighbors[b].append(a)
        for v in self._neighbors:
            self._neighbors[v] = sorted(self._neighbors[v])

    def neighbors(self, key: str) -> list[str]:
        return list(self._neighbors.get(str(key), []))

    def has_edge(self, a: str, b: str) -> bool:
        if a == b:
            return False
        return tuple(sorted((str(a), str(b)))) in self._provenance

    def edge_sources(self, a: str, b: str) -> tuple[str, ...]:
        if a == b:
            return ()
        return self._provenance.get(tuple(sorted((str(a), str(b)))), ())

    def provenance_dict(self) -> dict[str, list[str]]:
        return {
            f"{a}|{b}": list(srcs) for (a, b), srcs in self._provenance.items()
        }

    def edge_hash(self) -> str:
        return sha256_hex(
            canonical_json(
                {
                    "vertices": list(self.vertices),
                    "edges": [[a, b] for a, b in self.edges],
                    "provenance": self.provenance_dict(),
                    "anchor_slot": self.anchor_slot,
                    "allowed_sources": list(self.allowed_sources),
                }
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "holoio/conflict-graph/1",
            "anchor_slot": self.anchor_slot,
            "vertices": list(self.vertices),
            "edges": [[a, b] for a, b in self.edges],
            "provenance": self.provenance_dict(),
            "allowed_sources": list(self.allowed_sources),
            "behavioural_edges_included": False,
            "ignored_behavioural_edges": self.ignored_behavioural_edges,
            "funding_reads": list(self.funding_reads),
            "edge_hash": self.edge_hash(),
        }


class MockStakeFundingChain:
    """In-memory Solana stake-account funding history read at an anchor slot."""

    def __init__(self, transfers: Sequence[Mapping[str, Any]] = ()) -> None:
        self._transfers: list[dict[str, Any]] = []
        for tr in transfers:
            self._transfers.append(
                {
                    "stake_account": str(tr["stake_account"]),
                    "source": str(tr["source"]),
                    "slot": int(tr["slot"]),
                    "tx_sig": str(tr.get("tx_sig", "")),
                }
            )
        self._transfers.sort(
            key=lambda t: (t["slot"], t["stake_account"], t["source"], t["tx_sig"])
        )

    def funding_source_at(self, stake_account: str, anchor_slot: int) -> str | None:
        """The account that transferred the stake, read at the anchor slot."""
        eligible = [
            t
            for t in self._transfers
            if t["stake_account"] == str(stake_account)
            and int(t["slot"]) <= int(anchor_slot)
        ]
        if not eligible:
            return None
        latest_slot = max(int(t["slot"]) for t in eligible)
        latest = [t for t in eligible if int(t["slot"]) == latest_slot]
        return sorted(t["source"] for t in latest)[-1]

    def funding_record_at(
        self, stake_account: str, anchor_slot: int
    ) -> dict[str, Any] | None:
        eligible = [
            t
            for t in self._transfers
            if t["stake_account"] == str(stake_account)
            and int(t["slot"]) <= int(anchor_slot)
        ]
        if not eligible:
            return None
        latest_slot = max(int(t["slot"]) for t in eligible)
        latest = [t for t in eligible if int(t["slot"]) == latest_slot]
        return dict(sorted(latest, key=lambda t: t["source"])[-1])


def _normalize_registrations(
    registrations: Any,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    regs: dict[str, dict[str, Any]] = {}
    extra_cairns: list[dict[str, Any]] = []
    if isinstance(registrations, Mapping):
        for key, val in registrations.items():
            val = dict(val or {})
            regs[str(key)] = {
                "declared_owner": val.get("declared_owner", val.get("owner")),
                "stake_account": val.get("stake_account"),
                "stake_amount": int(val.get("stake_amount", 0)),
            }
        return regs, extra_cairns
    for cairn in registrations or []:
        if not isinstance(cairn, Mapping):
            continue
        kind = str(cairn.get("kind", ""))
        if kind not in ("key_register", "key_registration", "register"):
            continue
        key = str(cairn.get("key"))
        body = cairn.get("body") or {}
        regs[key] = {
            "declared_owner": body.get("declared_owner", body.get("owner")),
            "stake_account": body.get("stake_account"),
            "stake_amount": int(body.get("stake_amount", 0)),
        }
        extra_cairns.append(dict(cairn))
    return regs, extra_cairns


def _signers_of_cairn(cairn: Mapping[str, Any]) -> list[str]:
    raw = cairn.get("signers")
    if raw is None:
        key = cairn.get("key")
        return [str(key)] if key is not None else []
    return sorted({str(s) for s in raw if s is not None})


def build_conflict_graph(
    registrations: Any,
    cairns: Sequence[Mapping[str, Any]],
    stake_chain: MockStakeFundingChain | Any | None,
    anchor_slot: int,
    *,
    behavioural_edges: Sequence[Any] | None = None,
    verification_history: Sequence[Any] | None = None,
) -> ConflictGraph:
    """Recompute conflict edges only from f-recomputable inputs.

    Inputs:
      registrations: mapping key -> {declared_owner, stake_account} OR list of
        key registration cairns.
      cairns: any cairns with ``signers``; all signers of one cairn are linked.
      stake_chain: object exposing ``funding_source_at(stake_account, slot)``.
      anchor_slot: slot at which the Solana funding source is read.

    ``behavioural_edges`` and ``verification_history`` are accepted only so
    callers can prove they are ignored: repeated-verification behaviour never
    creates an edge (assignment is random and honest verifiers would be linked
    by chance).
    """
    regs, extra_cairns = _normalize_registrations(registrations)
    all_cairns = list(extra_cairns) + [dict(c) for c in (cairns or [])]
    vertices: set[str] = set(regs.keys())
    provenance: dict[tuple[str, str], set[str]] = defaultdict(set)
    funding_reads: list[dict[str, Any]] = []

    def add_edge(a: str, b: str, source: str) -> None:
        if a == b:
            return
        pair = tuple(sorted((str(a), str(b))))
        provenance[pair].add(source)

    # 1) Declared owner in the key's registration cairn.
    by_owner: dict[str, list[str]] = defaultdict(list)
    for key, reg in regs.items():
        owner = reg.get("declared_owner")
        if owner is not None and str(owner) != "":
            by_owner[str(owner)].append(key)
    for owner, keys in by_owner.items():
        ordered = sorted(keys)
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                add_edge(ordered[i], ordered[j], "declared_owner")
        # If the declared owner is itself a registered vertex key, the key is
        # adjacent to its owner as well.
        if owner in vertices:
            for key in ordered:
                add_edge(key, owner, "declared_owner")

    # 2) Co-signers on the same cairn.
    for cairn in all_cairns:
        signers = _signers_of_cairn(cairn)
        vertices.update(signers)
        for i in range(len(signers)):
            for j in range(i + 1, len(signers)):
                add_edge(signers[i], signers[j], "co_signer")

    # 3) Solana funding source of each stake account at the anchor slot.
    by_funder: dict[str, list[str]] = defaultdict(list)
    if stake_chain is not None:
        for key in sorted(regs):
            acct = regs[key].get("stake_account")
            if not acct:
                continue
            record = None
            if hasattr(stake_chain, "funding_record_at"):
                record = stake_chain.funding_record_at(acct, int(anchor_slot))
            source = (
                record["source"]
                if isinstance(record, Mapping) and "source" in record
                else stake_chain.funding_source_at(acct, int(anchor_slot))
            )
            funding_reads.append(
                {
                    "key": key,
                    "stake_account": str(acct),
                    "anchor_slot": int(anchor_slot),
                    "funding_source": source,
                    "tx_slot": record.get("slot") if isinstance(record, Mapping) else None,
                }
            )
            if source is not None and str(source) != "":
                by_funder[str(source)].append(key)
    for funder, keys in by_funder.items():
        ordered = sorted(keys)
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                add_edge(ordered[i], ordered[j], "funding_source")
        if funder in vertices:
            for key in ordered:
                add_edge(key, funder, "funding_source")

    ignored_count = 0
    if behavioural_edges is not None:
        ignored_count += len(list(behavioural_edges))
    if verification_history is not None:
        ignored_count += len(list(verification_history))

    return ConflictGraph(
        provenance,
        anchor_slot=int(anchor_slot),
        vertices=vertices,
        ignored_behavioural_edges=ignored_count,
        funding_reads=funding_reads,
    )


def graph_distances(graph: ConflictGraph, start: str) -> dict[str, int]:
    if start not in graph.vertices:
        return {}
    dist: dict[str, int] = {start: 0}
    queue: deque[str] = deque([start])
    while queue:
        node = queue.popleft()
        d = dist[node]
        for nb in graph.neighbors(node):
            if nb not in dist:
                dist[nb] = d + 1
                queue.append(nb)
    return dist


def eligible_verifiers(
    graph: ConflictGraph,
    stakes: Mapping[str, int],
    node: str,
    expert_owner: str,
    *,
    min_distance: int = 2,
) -> list[str]:
    """Staked keys at graph distance >= min_distance from node and owner."""
    if int(min_distance) < 1:
        raise ValueError("min_distance must be >= 1")
    d_node = graph_distances(graph, str(node))
    d_owner = graph_distances(graph, str(expert_owner))
    inf = 10**9
    eligible: list[str] = []
    for key in sorted(set(graph.vertices) | set(stakes.keys())):
        stake = int(stakes.get(key, 0))
        if stake <= 0:
            continue
        if key == str(node) or key == str(expert_owner):
            continue
        dn = d_node.get(key, inf)
        do = d_owner.get(key, inf)
        if dn >= int(min_distance) and do >= int(min_distance):
            eligible.append(key)
    return sorted(eligible)


def sample_verifier(
    graph: ConflictGraph,
    stakes: Mapping[str, int],
    node: str,
    expert_owner: str,
    seed: str,
    *,
    draw_index: int = 0,
    min_distance: int = 2,
) -> str:
    """Stake-weighted deterministic verifier draw over eligible keys."""
    eligible = eligible_verifiers(
        graph, stakes, node, expert_owner, min_distance=min_distance
    )
    if not eligible:
        raise ConflictGraphError("no eligible verifier at required graph distance")
    weights = {k: int(stakes[k]) for k in eligible}
    total = sum(weights.values())
    if total <= 0:
        raise ConflictGraphError("eligible verifier stake total must be positive")
    digest = hashlib.sha256(
        (
            f"holoio/verifier-sample/v1|{seed}|{node}|{expert_owner}|"
            f"{int(draw_index)}|{int(min_distance)}"
        ).encode("utf-8")
    ).digest()
    ticket = int.from_bytes(digest, "big")
    point = ticket % total
    cumulative = 0
    for key in eligible:
        cumulative += weights[key]
        if point < cumulative:
            return key
    return eligible[-1]  # pragma: no cover


class ConflictGraphCache:
    """Cache the conflict graph for a window (recompute on new key)."""

    def __init__(self) -> None:
        self._key: Any = None
        self._graph: ConflictGraph | None = None
        self.builds = 0

    def get(self, cache_key: Any, builder: Any) -> ConflictGraph:
        if self._graph is None or self._key != cache_key:
            self._graph = builder()
            self._key = cache_key
            self.builds += 1
        return self._graph


# ---------------------------------------------------------------------------
# Paid open challenger (§2.9.5)
# ---------------------------------------------------------------------------


def split_slash(slash: int, beta: Any = 0.5) -> dict[str, Any]:
    """Split a slash into challenger bounty (beta) and burn (1 - beta)."""
    s = int(slash)
    if s < 0:
        raise ValueError("slash must be >= 0")
    if isinstance(beta, Fraction):
        b = beta
    elif isinstance(beta, float):
        b = Fraction(str(beta))
    else:
        b = Fraction(beta)
    if b < 0 or b > 1:
        raise ValueError("beta must be in [0, 1]")
    bounty = (s * b.numerator) // b.denominator
    return {
        "slash": s,
        "beta": float(b),
        "beta_fraction": f"{b.numerator}/{b.denominator}",
        "challenger_bounty": bounty,
        "burn": s - bounty,
    }


class OpenChallengeSystem:
    """Optimistic open challenger with replay mismatch leaf and paid bounty."""

    def __init__(
        self,
        manifests: Mapping[int, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
        *,
        W: int = 150,
        beta: Any = 0.5,
        bond_required: int = 0,
    ) -> None:
        if isinstance(manifests, Mapping):
            self.manifests = {int(k): v for k, v in manifests.items()}
        else:
            self.manifests = {int(m["slot"]): m for m in manifests}
        self.W = int(W)
        self.beta = (
            beta if isinstance(beta, Fraction)
            else Fraction(str(beta)) if isinstance(beta, float)
            else Fraction(beta)
        )
        if self.beta < 0 or self.beta > 1:
            raise ValueError("beta must be in [0, 1]")
        self.bond_required = int(bond_required)
        self.receipts: dict[str, dict[str, Any]] = {}
        self.stakes: dict[str, int] = {}
        self.node_owners: dict[str, str] = {}
        self.resolved: dict[str, dict[str, Any]] = {}
        self.challenge_log: list[dict[str, Any]] = []
        self.payouts: list[dict[str, Any]] = []
        self.balances: dict[str, int] = {
            "burned": 0,
            "bounties_paid": 0,
            "bonds_burned": 0,
        }
        self.challenger_balances: dict[str, int] = defaultdict(int)

    def register_node(
        self, node: str, stake: int, *, owner: str | None = None
    ) -> None:
        if int(stake) < 0:
            raise ChallengeError("stake must be >= 0")
        self.stakes[str(node)] = int(stake)
        if owner is not None:
            self.node_owners[str(node)] = str(owner)

    def register_receipt(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        required = (
            "request_id",
            "node",
            "owner",
            "manifest_slot",
            "anchor_slot",
            "trace_root",
            "leaf_count",
            "request",
        )
        for field in required:
            if field not in receipt:
                raise ChallengeError(f"receipt missing field {field}")
        if not receipt["trace_root"] or int(receipt["leaf_count"]) < 1:
            raise ChallengeError("receipt needs a trace root and at least one leaf")
        rid = str(receipt["request_id"])
        if rid in self.receipts:
            raise ChallengeError("receipt already registered")
        stored = copy.deepcopy(dict(receipt))
        self.receipts[rid] = stored
        return stored

    def replay_receipt(self, receipt_id: str) -> dict[str, Any]:
        if receipt_id not in self.receipts:
            raise ChallengeError("unknown receipt")
        receipt = self.receipts[receipt_id]
        manifest = self.manifests.get(int(receipt["manifest_slot"]))
        if manifest is None:
            raise ChallengeError("unknown manifest slot")
        return compute_reference_trace(manifest, receipt["request"], receipt["node"])

    def _finish_rejected(
        self,
        *,
        receipt_id: str,
        challenger: str,
        leaf_index: Any,
        reason: str,
        bond: int,
        requested_slash: Any = None,
    ) -> dict[str, Any]:
        bond_burned = max(0, int(bond))
        if bond_burned:
            self.balances["burned"] += bond_burned
            self.balances["bonds_burned"] += bond_burned
        result = {
            "upheld": False,
            "status": "rejected",
            "reason": reason,
            "receipt_id": receipt_id,
            "challenger": challenger,
            "leaf_index": leaf_index,
            "bond_burned": bond_burned,
            "bond_returned": 0,
            "slash": 0,
            "challenger_bounty": 0,
            "bounty": 0,
            "burn": 0,
            "requested_slash": requested_slash,
        }
        self.challenge_log.append(dict(result))
        return result

    def post_challenge(
        self,
        challenger: str,
        receipt_id: str,
        leaf_index: Any,
        opened_leaf: Any,
        leaf_proof: Sequence[str] | None,
        *,
        current_slot: int,
        bond: int = 0,
        slash_amount: int | None = None,
    ) -> dict[str, Any]:
        """Post an open challenge. Returns dict with upheld/status/reason/payout."""
        challenger = str(challenger)
        bond = int(bond)
        if bond < 0:
            return self._finish_rejected(
                receipt_id=str(receipt_id),
                challenger=challenger,
                leaf_index=leaf_index,
                reason="invalid_bond",
                bond=0,
            )
        if bond < self.bond_required:
            return self._finish_rejected(
                receipt_id=str(receipt_id),
                challenger=challenger,
                leaf_index=leaf_index,
                reason="insufficient_bond",
                bond=bond,
            )
        if receipt_id not in self.receipts:
            return self._finish_rejected(
                receipt_id=str(receipt_id),
                challenger=challenger,
                leaf_index=leaf_index,
                reason="unknown_receipt",
                bond=bond,
            )
        receipt = self.receipts[receipt_id]
        if receipt_id in self.resolved:
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="already_resolved",
                bond=bond,
            )
        age = int(current_slot) - int(receipt["anchor_slot"])
        if age < 0:
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="receipt_not_yet_anchored",
                bond=bond,
            )
        if age > self.W:
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="outside_challenge_window",
                bond=bond,
            )
        if challenger == str(receipt["node"]) or challenger == str(receipt.get("owner")):
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="self_challenge",
                bond=bond,
            )
        if opened_leaf is None:
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="missing_opened_leaf",
                bond=bond,
            )
        if (
            not isinstance(leaf_index, int)
            or leaf_index < 0
            or leaf_index >= int(receipt["leaf_count"])
        ):
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="leaf_index_out_of_range",
                bond=bond,
            )
        try:
            leaf_bytes = _leaf_bytes(opened_leaf)
        except (TypeError, ValueError):
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="invalid_opened_leaf",
                bond=bond,
            )
        proof = list(leaf_proof or [])
        if not verify_merkle_proof(
            receipt["trace_root"], leaf_index, leaf_bytes, proof
        ):
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="invalid_leaf_proof",
                bond=bond,
            )
        manifest = self.manifests.get(int(receipt["manifest_slot"]))
        if manifest is None:
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="unknown_manifest",
                bond=bond,
            )
        try:
            replay = compute_reference_trace(
                manifest, receipt["request"], receipt["node"]
            )
        except (TraceError, KeyError, ValueError):
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="replay_error",
                bond=bond,
            )
        if leaf_index >= len(replay["leaves"]):
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="replay_leaf_index_out_of_range",
                bond=bond,
            )
        if leaf_bytes == bytes(replay["leaves"][leaf_index]):
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="no_mismatch",
                bond=bond,
            )
        # Upheld: replay mismatching leaf differs from the committed leaf.
        node = str(receipt["node"])
        if node not in self.stakes:
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="unknown_node",
                bond=bond,
            )
        stake = int(self.stakes[node])
        if slash_amount is not None:
            requested = int(slash_amount)
        elif receipt.get("slash_amount") is not None:
            requested = int(receipt["slash_amount"])
        else:
            requested = stake
        if requested < 0:
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="invalid_slash",
                bond=bond,
                requested_slash=requested,
            )
        if requested > stake:
            return self._finish_rejected(
                receipt_id=receipt_id,
                challenger=challenger,
                leaf_index=leaf_index,
                reason="slash_exceeds_stake",
                bond=bond,
                requested_slash=requested,
            )
        split = split_slash(requested, self.beta)
        slash = split["slash"]
        bounty = split["challenger_bounty"]
        burn = split["burn"]
        self.stakes[node] = stake - slash
        self.balances["burned"] += burn
        self.balances["bounties_paid"] += bounty
        self.challenger_balances[challenger] += bounty
        resolution = {
            "upheld": True,
            "status": "upheld",
            "reason": None,
            "receipt_id": receipt_id,
            "challenger": challenger,
            "leaf_index": leaf_index,
            "node": node,
            "slash": slash,
            "beta": split["beta"],
            "beta_fraction": split["beta_fraction"],
            "challenger_bounty": bounty,
            "bounty": bounty,
            "burn": burn,
            "bond_posted": bond,
            "bond_returned": bond,
            "bond_burned": 0,
            "bond_burned_amount": 0,
            "node_stake_before": stake,
            "node_stake_after": self.stakes[node],
            "replay_expected_leaf_hex": bytes(
                replay["leaves"][leaf_index]
            ).hex(),
            "opened_leaf_hex": leaf_bytes.hex(),
        }
        self.resolved[receipt_id] = dict(resolution)
        self.payouts.append(
            {
                "receipt_id": receipt_id,
                "challenger": challenger,
                "node": node,
                "slash": slash,
                "bounty": bounty,
                "burn": burn,
                "beta": split["beta"],
            }
        )
        self.challenge_log.append(dict(resolution))
        return resolution


# ---------------------------------------------------------------------------
# Public exports
# ---------------------------------------------------------------------------

__all__ = [
    "ALLOWED_CONFLICT_SOURCES",
    "CAIRN_SCHEMA",
    "CHECKPOINT_MEMO_SCHEMA",
    "CHECKPOINT_SCHEMA",
    "DEFAULT_H",
    "F_VERSION",
    "GENESIS_PREV",
    "INT16_SCALE",
    "ChallengeError",
    "CheckpointStore",
    "ConflictGraph",
    "ConflictGraphCache",
    "ConflictGraphError",
    "GlobalClientA",
    "GlobalClientB",
    "LocalNodeA",
    "LocalNodeB",
    "ManifestCheckpointError",
    "MockCheckpointAnchorChain",
    "MockStakeFundingChain",
    "OpenChallengeSystem",
    "ScaleChallengeError",
    "TraceError",
    "WeightChallengeSampler",
    "apply_window",
    "beacon_seed",
    "bootstrap_from_checkpoint",
    "build_checkpoint",
    "build_conflict_graph",
    "canonical_json",
    "cbor_decode",
    "cbor_encode",
    "checkpoint_memo",
    "compute_reference_trace",
    "derive_hidden_states",
    "derive_prompt_tokens",
    "detection_probability",
    "eligible_verifiers",
    "expected_challenges_per_window",
    "full_replay",
    "generate_checkpoints",
    "graph_distances",
    "initial_state",
    "make_anchored_receipt",
    "make_cairn",
    "make_scale_workload",
    "make_synthetic_manifest",
    "manifest_hash",
    "manifest_view",
    "merkle_levels",
    "merkle_proof",
    "merkle_root",
    "open_trace_leaf",
    "pool_prompt_embedding",
    "replica_ids",
    "replay_from_genesis",
    "required_windows_for_detection",
    "run_two_client_two_node_check",
    "sample_verifier",
    "sample_weight_challenges",
    "sha256_hex",
    "split_slash",
    "state_hash",
    "verify_checkpoint_record",
    "verify_merkle_proof",
]
