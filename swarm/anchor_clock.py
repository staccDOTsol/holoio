"""HoloIO Swarm anchor clock (REBUILD v2 step 3, holo-agave on chi-1).

The clock writes the merkle root of inscribed cairns (graph posts whose text
is one JSON object with schema ``qwg/cairn/1``) into a Solana memo transaction
signed by the anchor ed25519 key, once per 1-minute (~150 slot) window, and
reads finality from its own node.

Terms (SPEC.md §12/§13, SPEC v4):
- window: 1 minute ~ 150 Solana slots (first-test params, SPEC v4)
- cairn: graph post with exact schema ``qwg/cairn/1``; non-cairn text
  (old vouches, tips, social posts) is never collected or anchored.
- anchor: signed memo tx record carrying slot, window_id, merkle_root,
  f_version, signature (plus anchor pubkey, cairn_count, window_slots).
- cutoff: manifest(S) / replay sees ONLY cairns covered by a *finalized*
  anchor whose slot is at or before S. An unfinalized (processed/confirmed
  only) anchor is not usable. Cairns that miss a window roll to the next one.
- one anchor per window id: creating an anchor again is idempotent, and the
  mock Solana node rejects a second memo tx for the same window id.
- replay: pure deterministic function of anchors + cairn payloads (+ cut
  slot S, f_version, finalized slot). Two nodes recompute the identical
  covered-cairn set and manifest input hash.

This module is self-contained (only stdlib + ``cryptography`` ed25519). It is
intended to be merged into ``swarm/`` beside cairn.py / consensus.py; the
interfaces use the same SPEC terms and the same canonical-JSON / merkle
conventions as w9's cairn.py.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass
from typing import Any, Iterable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

# ---------------------------------------------------------------------------
# constants / schemas
# ---------------------------------------------------------------------------
SCHEMA_CAIRN = "qwg/cairn/1"
SCHEMA_ANCHOR = "qwg/anchor/1"
DEFAULT_F_VERSION = "f1"

# First-test params (SPEC v4 / SPEC_PLAN §6): anchor window 1 min ~ 150 slots.
ANCHOR_WINDOW_SLOTS = 150
ANCHOR_WINDOW_SECONDS = 60.0
SLOTS_PER_SECOND = ANCHOR_WINDOW_SLOTS / ANCHOR_WINDOW_SECONDS  # 2.5

# Other first-test params carried for downstream manifest/consensus consumers.
FIRST_TEST_PARAMS = {
    "anchor_window_slots": ANCHOR_WINDOW_SLOTS,
    "anchor_window_seconds": ANCHOR_WINDOW_SECONDS,
    "slots_per_second": SLOTS_PER_SECOND,
    "f_version": DEFAULT_F_VERSION,
    "k": 2,          # distinct staked verifiers
    "W_slots": 150,  # challenge window in slots
    "m": 2,          # availability attestations
}

CAIRN_KINDS = frozenset({"claim", "result", "verify", "handoff", "retract"})
COMMITMENTS = ("processed", "confirmed", "finalized")
COMMITMENT_RANK = {"processed": 1, "confirmed": 2, "finalized": 3}

# Fields covered by the anchor ed25519 signature.
ANCHOR_SIGNED_FIELDS = (
    "schema",
    "window_id",
    "window_slots",
    "slot",
    "merkle_root",
    "cairn_count",
    "f_version",
    "anchor_pubkey",
)

_HEX64_RE = None  # regex avoided; simple char check
_HEX_CHARS = frozenset("0123456789abcdef")


class AnchorError(Exception):
    """Base class for anchor clock errors."""


class SchemaError(AnchorError):
    """Invalid cairn / anchor schema."""


class SignatureError(AnchorError):
    """Invalid ed25519 signature."""


class SolanaNodeError(AnchorError):
    """Mock Solana node error."""


class DuplicateAnchorError(SolanaNodeError):
    """A second (double) anchor was submitted for the same window id."""


class SlotError(SolanaNodeError):
    """Memo tx submitted with an inconsistent slot."""


# ---------------------------------------------------------------------------
# canonical JSON / hashing / small type checks
# ---------------------------------------------------------------------------
def canonical_json(obj: Any) -> bytes:
    """Deterministic JSON encoding used for hashing and signing."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_hex64(v: Any) -> bool:
    if not isinstance(v, str) or len(v) != 64:
        return False
    return all(c in _HEX_CHARS for c in v)


def is_sig_hex(v: Any) -> bool:
    if not isinstance(v, str) or len(v) != 128:
        return False
    return all(c in _HEX_CHARS for c in v)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v: Any) -> bool:
    return (
        isinstance(v, (int, float))
        and not isinstance(v, bool)
        and math.isfinite(float(v))
    )


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise SchemaError(msg)


# ---------------------------------------------------------------------------
# ed25519 keys
# ---------------------------------------------------------------------------
def _seed_bytes(seed: Any) -> bytes:
    if seed is None:
        return os.urandom(32)
    if isinstance(seed, (bytes, bytearray)):
        raw = bytes(seed)
    elif isinstance(seed, int):
        raw = seed.to_bytes(32, "big") if seed >= 0 else seed.to_bytes(32, "big", signed=True)
    elif isinstance(seed, str):
        raw = seed.encode("utf-8")
    else:
        raise TypeError("seed must be bytes, str, int or None")
    if len(raw) != 32:
        raw = hashlib.sha256(raw).digest()
    return raw


class KeyPair:
    """Ed25519 keypair (deterministic from a seed for tests)."""

    def __init__(self, name: str = "key", seed: Any = None) -> None:
        self.name = name
        self._seed = _seed_bytes(seed)
        self._priv = Ed25519PrivateKey.from_private_bytes(self._seed)
        self.pubkey = self._priv.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        ).hex()

    @property
    def seed_hex(self) -> str:
        return self._seed.hex()

    def sign(self, msg: bytes) -> str:
        return self._priv.sign(msg).hex()

    def verify(self, msg: bytes, sig_hex: str) -> bool:
        return verify_signature(self.pubkey, sig_hex, msg)

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"KeyPair(name={self.name!r}, pubkey={self.pubkey[:16]}...)"


def key_from_seed(seed: Any, name: str = "key") -> KeyPair:
    return KeyPair(name, seed)


def generate_key(name: str = "key") -> KeyPair:
    return KeyPair(name, None)


def verify_signature(pubkey_hex: str, sig_hex: str, msg: bytes) -> bool:
    try:
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
        pub.verify(bytes.fromhex(sig_hex), msg)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# cairn schema (exact qwg/cairn/1 checker, aligned with w9 cairn.py)
# ---------------------------------------------------------------------------
def validate_score(score: Any) -> dict:
    _require(isinstance(score, dict), "score must be an object")
    _require(
        set(score.keys()) == {"value", "eval_set"},
        "score must have exactly 'value' and 'eval_set'",
    )
    _require(_is_number(score["value"]), "score.value must be a finite number")
    _require(is_hex64(score["eval_set"]), "score.eval_set must be a 64-hex hash")
    return score


def validate_cairn_schema(cairn: Any) -> dict:
    """Exact qwg/cairn/1 field checker for one JSON object."""
    _require(isinstance(cairn, dict), "cairn must be a JSON object")
    _require(cairn.get("schema") == SCHEMA_CAIRN, f"schema must be {SCHEMA_CAIRN!r}")
    kind = cairn.get("kind")
    _require(kind in CAIRN_KINDS, f"kind must be one of {sorted(CAIRN_KINDS)}")

    required = {"schema", "kind", "task", "prev", "slot", "body"}
    if kind == "claim":
        required.add("lease")
    if kind in ("result", "verify"):
        required.add("score")
    keys = set(cairn.keys())
    _require(
        keys == required,
        f"cairn kind={kind} must have exactly {sorted(required)} (got {sorted(keys)})",
    )

    _require(is_hex64(cairn["task"]), "task must be a 64-hex content hash")
    _require(is_hex64(cairn["prev"]), "prev must be a 64-hex hash")
    _require(_is_int(cairn["slot"]) and cairn["slot"] >= 0, "slot must be a non-negative int")
    _require(is_hex64(cairn["body"]), "body must be a 64-hex sha256 of payload")
    if kind == "claim":
        _require(
            _is_int(cairn["lease"]) and cairn["lease"] >= 1,
            "lease must be a positive int (claim only)",
        )
    if kind in ("result", "verify"):
        validate_score(cairn["score"])
    return cairn


def make_cairn(
    kind: str,
    *,
    task: str,
    prev: str,
    slot: int,
    body: str,
    lease: int | None = None,
    score: dict | None = None,
) -> dict:
    if kind not in CAIRN_KINDS:
        raise SchemaError(f"kind must be one of {sorted(CAIRN_KINDS)}")
    if kind == "claim":
        if lease is None:
            raise SchemaError("claim requires lease")
    elif lease is not None:
        raise SchemaError("lease is allowed on claim only")
    if kind in ("result", "verify"):
        if score is None:
            raise SchemaError(f"{kind} requires score")
    elif score is not None:
        raise SchemaError("score is allowed on result/verify only")

    cairn: dict[str, Any] = {
        "schema": SCHEMA_CAIRN,
        "kind": kind,
        "task": task,
        "prev": prev,
        "slot": slot,
        "body": body,
    }
    if kind == "claim":
        cairn["lease"] = lease
    if kind in ("result", "verify"):
        cairn["score"] = score
    validate_cairn_schema(cairn)
    return cairn


def cairn_hash(cairn: dict) -> str:
    return sha256_hex(canonical_json(cairn))


# ---------------------------------------------------------------------------
# merkle tree over inscribed cairn events
# ---------------------------------------------------------------------------
def leaf_event(record: dict) -> dict:
    """The signed/anchorable leaf payload of one inscribed cairn record.

    Only post_hash, author and the cairn object are committed. Proof fields,
    inscription slots and other transport metadata are deliberately excluded
    so tampering with them never changes the covered cairn identity (and
    tampering with the cairn itself always breaks the proof).
    """
    return {
        "post_hash": record["post_hash"],
        "author": record["author"],
        "cairn": record["cairn"],
    }


def merkle_leaf(event: Any) -> str:
    data = event if isinstance(event, (bytes, bytearray)) else canonical_json(event)
    return sha256_hex(b"\x00" + bytes(data))


def merkle_node(left: str, right: str) -> str:
    return sha256_hex(b"\x01" + bytes.fromhex(left) + bytes.fromhex(right))


EMPTY_MERKLE_ROOT = sha256_hex(b"qwg/anchor/v1/empty-window")


def merkle_levels(events: Iterable[Any]) -> list[list[str]]:
    events = list(events)
    if not events:
        raise ValueError("merkle tree needs at least one event")
    levels = [[merkle_leaf(e) for e in events]]
    cur = levels[0]
    while len(cur) > 1:
        nxt = []
        for i in range(0, len(cur), 2):
            left = cur[i]
            right = cur[i + 1] if i + 1 < len(cur) else cur[i]
            nxt.append(merkle_node(left, right))
        levels.append(nxt)
        cur = nxt
    return levels


def merkle_root(events: Iterable[Any]) -> str:
    events = list(events)
    if not events:
        return EMPTY_MERKLE_ROOT
    return merkle_levels(events)[-1][0]


def merkle_proof(events: Iterable[Any], index: int) -> list[dict]:
    events = list(events)
    if not events:
        raise IndexError("no events in empty merkle tree")
    levels = merkle_levels(events)
    if not (0 <= index < len(events)):
        raise IndexError("merkle proof index out of range")
    proof: list[dict] = []
    idx = index
    for level in levels[:-1]:
        sib = idx ^ 1
        if sib < len(level):
            side = "left" if sib < idx else "right"
            proof.append({"side": side, "hash": level[sib]})
        else:
            # odd last node was duplicated as its own sibling
            proof.append({"side": "right", "hash": level[idx]})
        idx //= 2
    return proof


def verify_merkle_proof(event: Any, proof: Any, root: str) -> bool:
    try:
        if not is_hex64(root):
            return False
        node = merkle_leaf(event)
        for step in proof:
            if not isinstance(step, dict):
                return False
            sib, side = step.get("hash"), step.get("side")
            if not is_hex64(sib):
                return False
            if side == "left":
                node = merkle_node(sib, node)
            elif side == "right":
                node = merkle_node(node, sib)
            else:
                return False
        return node == root
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# window clock helpers (1 minute ~ 150 slots)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AnchorParams:
    """Anchor clock parameters. Defaults are the SPEC v4 first-test params."""

    window_slots: int = ANCHOR_WINDOW_SLOTS
    window_seconds: float = ANCHOR_WINDOW_SECONDS
    f_version: str = DEFAULT_F_VERSION
    max_recovery_windows: int = 64

    def __post_init__(self) -> None:
        if not _is_int(self.window_slots) or self.window_slots <= 0:
            raise ValueError("window_slots must be a positive int")
        if not _is_number(self.window_seconds) or float(self.window_seconds) <= 0:
            raise ValueError("window_seconds must be a positive number")
        if not isinstance(self.f_version, str) or not self.f_version:
            raise ValueError("f_version must be a non-empty string")
        if not _is_int(self.max_recovery_windows) or self.max_recovery_windows <= 0:
            raise ValueError("max_recovery_windows must be a positive int")

    @property
    def slots_per_second(self) -> float:
        return self.window_slots / float(self.window_seconds)


def window_of(slot: int, window_slots: int = ANCHOR_WINDOW_SLOTS) -> int:
    if not _is_int(slot) or slot < 0:
        raise ValueError("slot must be a non-negative int")
    if not _is_int(window_slots) or window_slots <= 0:
        raise ValueError("window_slots must be a positive int")
    return slot // window_slots


def window_bounds(window_id: int, window_slots: int = ANCHOR_WINDOW_SLOTS) -> tuple[int, int]:
    if not _is_int(window_id) or window_id < 0:
        raise ValueError("window_id must be a non-negative int")
    if not _is_int(window_slots) or window_slots <= 0:
        raise ValueError("window_slots must be a positive int")
    return window_id * window_slots, (window_id + 1) * window_slots - 1


# ---------------------------------------------------------------------------
# mock graph: inscribed posts (qwg/cairn/1 only are collected)
# ---------------------------------------------------------------------------
class MockGraphBus:
    """Mock aichat/qwencoin graph relay read side.

    Posts carry text. Only text that parses as one JSON object with exact
    schema ``qwg/cairn/1`` is collected as a cairn; every other post (old
    vouch/tip, social text, malformed JSON, wrong schema) is ignored and
    counted in ``ignored_posts``. Posts are visible here once inscribed
    (relay paid); ``inscribed_slot`` is the Solana slot the inscription lands
    in, which decides the window a cairn is eligible for.
    """

    def __init__(self) -> None:
        self.posts: list[dict] = []
        self.records: list[dict] = []
        self.ignored_posts: list[dict] = []
        self._record_by_hash: dict[str, dict] = {}

    def post_raw(
        self,
        text: str,
        *,
        author: str = "anon",
        inscribed_slot: int = 0,
        sig: str = "",
        seq: int | None = None,
    ) -> dict:
        """Add an inscribed graph post (any text)."""
        if not isinstance(text, str):
            raise TypeError("text must be a string")
        if not _is_int(inscribed_slot) or inscribed_slot < 0:
            raise ValueError("inscribed_slot must be a non-negative int")
        n = len(self.posts) if seq is None else int(seq)
        envelope = {"author": author, "seq": n, "text": text}
        post_hash = sha256_hex(canonical_json(envelope))
        post = {
            "post_hash": post_hash,
            "author": author,
            "text": text,
            "sig": sig,
            "inscribed_slot": inscribed_slot,
            "seq": n,
            "is_cairn": False,
        }
        self.posts.append(post)
        self._classify(post)
        return post

    def post_cairn(
        self,
        cairn: dict,
        *,
        author: str,
        inscribed_slot: int,
        keypair: KeyPair | None = None,
        sig: str = "",
    ) -> dict:
        """Post one valid cairn JSON object (validated before posting)."""
        validate_cairn_schema(cairn)
        text = canonical_json(cairn).decode("utf-8")
        if keypair is not None:
            author = keypair.pubkey
            sig = keypair.sign(text.encode("utf-8"))
        return self.post_raw(text, author=author, inscribed_slot=inscribed_slot, sig=sig)

    def post_vouch_or_tip(self, payload: dict, *, author: str, inscribed_slot: int) -> dict:
        """Post an old-style vouch/tip/social object; never read as a cairn."""
        return self.post_raw(
            canonical_json(payload).decode("utf-8"),
            author=author,
            inscribed_slot=inscribed_slot,
        )

    def _classify(self, post: dict) -> None:
        try:
            obj = json.loads(post["text"])
        except Exception:  # noqa: BLE001 - non-JSON social text ignored
            post["ignore_reason"] = "non_json_text"
            self.ignored_posts.append(post)
            return
        if not isinstance(obj, dict) or obj.get("schema") != SCHEMA_CAIRN:
            post["ignore_reason"] = "schema_not_qwg_cairn_1"
            self.ignored_posts.append(post)
            return
        try:
            validate_cairn_schema(obj)
        except SchemaError as exc:
            post["ignore_reason"] = f"invalid_cairn: {exc}"
            self.ignored_posts.append(post)
            return
        post["is_cairn"] = True
        record = {
            "post_hash": post["post_hash"],
            "author": post["author"],
            "cairn": obj,
            "inscribed_slot": post["inscribed_slot"],
        }
        self.records.append(record)
        self._record_by_hash[record["post_hash"]] = record

    def inscribed_cairns(self) -> list[dict]:
        """All valid inscribed cairn records, in inscription order."""
        return list(self.records)

    def published_records(self) -> list[dict]:
        """Cairn records with their inclusion proof stamped once anchored."""
        out = []
        for rec in self.records:
            item = {
                "post_hash": rec["post_hash"],
                "author": rec["author"],
                "cairn": rec["cairn"],
                "inscribed_slot": rec["inscribed_slot"],
            }
            if "proof" in rec:
                item["anchor_window_id"] = rec["anchor_window_id"]
                item["proof"] = [dict(step) for step in rec["proof"]]
            out.append(item)
        return out


# ---------------------------------------------------------------------------
# mock Solana node: memo txs + processed/confirmed/finalized commitments
# ---------------------------------------------------------------------------
def anchor_signing_payload(anchor: dict) -> dict:
    """Extract exactly the signed anchor fields from an anchor/memo dict."""
    missing = [f for f in ANCHOR_SIGNED_FIELDS if f not in anchor]
    if missing:
        raise SchemaError(f"anchor missing signed fields: {missing}")
    return {f: anchor[f] for f in ANCHOR_SIGNED_FIELDS}


def anchor_tx_sig(payload: dict, signature: str) -> str:
    return sha256_hex(canonical_json({"memo": payload, "signature": signature}))


class MockSolanaNode:
    """Minimal mock Solana node for the anchor clock.

    Holds processed / confirmed / finalized slot heads and an in-memory memo
    tx store. Memo txs are included at the current processed head slot, so
    their finality depends on how far the node's heads have advanced:
    ``get_signature_status(tx_sig, "finalized")`` is None until the finalized
    head reaches the tx slot.
    """

    def __init__(
        self,
        processed_slot: int = 0,
        confirmed_slot: int | None = None,
        finalized_slot: int | None = None,
    ) -> None:
        processed_slot = int(processed_slot)
        cs = processed_slot if confirmed_slot is None else int(confirmed_slot)
        fs = cs if finalized_slot is None else int(finalized_slot)
        if not (0 <= fs <= cs <= processed_slot):
            raise ValueError("require 0 <= finalized_slot <= confirmed_slot <= processed_slot")
        self.processed_slot = processed_slot
        self.confirmed_slot = cs
        self.finalized_slot = fs
        self.txs: dict[str, dict] = {}
        self.tx_order: list[str] = []
        self.memo_by_window: dict[int, str] = {}
        self.slot_reads = {"processed": 0, "confirmed": 0, "finalized": 0}
        self.rejected_double_anchors: list[dict] = []

    # -- slot reads -------------------------------------------------------
    def get_slot(self, commitment: str = "finalized") -> int:
        if commitment not in COMMITMENT_RANK:
            raise ValueError(f"commitment must be one of {COMMITMENTS}")
        self.slot_reads[commitment] += 1
        if commitment == "processed":
            return self.processed_slot
        if commitment == "confirmed":
            return self.confirmed_slot
        return self.finalized_slot

    def read_commitments(self) -> dict:
        return {
            "processed": self.get_slot("processed"),
            "confirmed": self.get_slot("confirmed"),
            "finalized": self.get_slot("finalized"),
        }

    def snapshot(self) -> dict:
        return {
            "processed_slot": self.processed_slot,
            "confirmed_slot": self.confirmed_slot,
            "finalized_slot": self.finalized_slot,
            "tx_count": len(self.txs),
            "memo_windows": sorted(self.memo_by_window),
        }

    # -- slot advancement -------------------------------------------------
    def advance(
        self,
        processed: int | None = None,
        confirmed: int | None = None,
        finalized: int | None = None,
    ) -> dict:
        if processed is not None:
            self.processed_slot = max(self.processed_slot, int(processed))
        if confirmed is not None:
            self.confirmed_slot = max(self.confirmed_slot, int(confirmed))
        if finalized is not None:
            self.finalized_slot = max(self.finalized_slot, int(finalized))
        self.confirmed_slot = min(self.confirmed_slot, self.processed_slot)
        self.finalized_slot = min(self.finalized_slot, self.confirmed_slot)
        return self.snapshot()

    def confirm_through(self, slot: int) -> dict:
        slot = int(slot)
        return self.advance(processed=max(self.processed_slot, slot), confirmed=max(self.confirmed_slot, slot))

    def finalize_through(self, slot: int) -> dict:
        slot = int(slot)
        return self.advance(
            processed=max(self.processed_slot, slot),
            confirmed=max(self.confirmed_slot, slot),
            finalized=max(self.finalized_slot, slot),
        )

    # -- memo txs ---------------------------------------------------------
    def submit_memo_tx(self, memo: dict, signature: str) -> dict:
        """Accept a signed anchor memo tx at the current processed head."""
        if not isinstance(memo, dict):
            raise SchemaError("memo must be a dict")
        if set(memo.keys()) != set(ANCHOR_SIGNED_FIELDS):
            raise SchemaError(
                f"memo must have exactly {sorted(ANCHOR_SIGNED_FIELDS)}; got {sorted(memo.keys())}"
            )
        if memo.get("schema") != SCHEMA_ANCHOR:
            raise SchemaError(f"memo schema must be {SCHEMA_ANCHOR!r}")
        window_id = memo["window_id"]
        if not _is_int(window_id) or window_id < 0:
            raise SchemaError("memo.window_id must be a non-negative int")
        if not _is_int(memo["window_slots"]) or memo["window_slots"] <= 0:
            raise SchemaError("memo.window_slots must be a positive int")
        if not _is_int(memo["slot"]) or memo["slot"] < 0:
            raise SchemaError("memo.slot must be a non-negative int")
        if not is_hex64(memo["merkle_root"]):
            raise SchemaError("memo.merkle_root must be 64-hex")
        if not _is_int(memo["cairn_count"]) or memo["cairn_count"] < 0:
            raise SchemaError("memo.cairn_count must be a non-negative int")
        if not isinstance(memo["f_version"], str) or not memo["f_version"]:
            raise SchemaError("memo.f_version must be a non-empty string")
        if not is_hex64(memo["anchor_pubkey"]):
            raise SchemaError("memo.anchor_pubkey must be a 64-hex ed25519 pubkey")
        if not is_sig_hex(signature):
            raise SignatureError("signature must be 128-hex ed25519 signature")
        if not verify_signature(memo["anchor_pubkey"], signature, canonical_json(memo)):
            raise SignatureError("memo signature does not verify under anchor_pubkey")
        if memo["slot"] != self.processed_slot:
            raise SlotError(
                f"memo slot {memo['slot']} must equal current processed slot {self.processed_slot}"
            )
        if window_id in self.memo_by_window:
            self.rejected_double_anchors.append(
                {
                    "window_id": window_id,
                    "existing_tx_sig": self.memo_by_window[window_id],
                    "attempted_merkle_root": memo["merkle_root"],
                    "attempted_anchor_pubkey": memo["anchor_pubkey"],
                    "reason": "duplicate_anchor_for_window",
                }
            )
            raise DuplicateAnchorError(
                f"window {window_id} already anchored by {self.memo_by_window[window_id]}"
            )
        tx_sig = anchor_tx_sig(memo, signature)
        tx = {
            "tx_sig": tx_sig,
            "slot": memo["slot"],
            "window_id": window_id,
            "memo": dict(memo),
            "signature": signature,
            "anchor_pubkey": memo["anchor_pubkey"],
        }
        self.txs[tx_sig] = tx
        self.tx_order.append(tx_sig)
        self.memo_by_window[window_id] = tx_sig
        return tx

    # -- status reads -----------------------------------------------------
    def commitment_of(self, slot: int) -> str | None:
        if slot <= self.finalized_slot:
            return "finalized"
        if slot <= self.confirmed_slot:
            return "confirmed"
        if slot <= self.processed_slot:
            return "processed"
        return None

    def get_signature_status(self, tx_sig: str, commitment: str = "finalized") -> str | None:
        if commitment not in COMMITMENT_RANK:
            raise ValueError(f"commitment must be one of {COMMITMENTS}")
        tx = self.txs.get(tx_sig)
        if tx is None:
            return None
        level = self.commitment_of(tx["slot"])
        if level is None:
            return None
        if COMMITMENT_RANK[level] < COMMITMENT_RANK[commitment]:
            return None
        return level

    def get_signature_statuses(self, sigs: Iterable[str], commitment: str = "finalized") -> dict:
        out = {}
        for sig in sigs:
            tx = self.txs.get(sig)
            if tx is None:
                out[sig] = None
                continue
            level = self.commitment_of(tx["slot"])
            out[sig] = {
                "slot": tx["slot"],
                "window_id": tx["window_id"],
                "status": level,
                "meets_commitment": (
                    level is not None
                    and COMMITMENT_RANK[level] >= COMMITMENT_RANK[commitment]
                ),
            }
        return out

    def is_finalized(self, tx_sig: str) -> bool:
        return self.get_signature_status(tx_sig, "finalized") == "finalized"


# ---------------------------------------------------------------------------
# anchor record verification (used by tick sanity and pure replay)
# ---------------------------------------------------------------------------
def verify_anchor_record(
    anchor: Any,
    *,
    trusted_pubkeys: Iterable[str] | str | None = None,
    anchor_pubkey: str | None = None,
    f_version: str | None = None,
    window_slots: int | None = None,
) -> dict:
    """Verify an anchor record: schema, bounds, signature, binding, policy."""
    if not isinstance(anchor, dict):
        return {"ok": False, "reason": "anchor_not_object"}
    try:
        payload = anchor_signing_payload(anchor)
    except SchemaError as exc:
        return {"ok": False, "reason": f"missing_fields: {exc}"}
    if payload["schema"] != SCHEMA_ANCHOR:
        return {"ok": False, "reason": "schema_mismatch"}
    wid = payload["window_id"]
    wslots = payload["window_slots"]
    if not _is_int(wid) or wid < 0:
        return {"ok": False, "reason": "bad_window_id"}
    if not _is_int(wslots) or wslots <= 0:
        return {"ok": False, "reason": "bad_window_slots"}
    if not _is_int(payload["slot"]) or payload["slot"] < 0:
        return {"ok": False, "reason": "bad_slot"}
    if not is_hex64(payload["merkle_root"]):
        return {"ok": False, "reason": "bad_merkle_root"}
    if not _is_int(payload["cairn_count"]) or payload["cairn_count"] < 0:
        return {"ok": False, "reason": "bad_cairn_count"}
    if not isinstance(payload["f_version"], str) or not payload["f_version"]:
        return {"ok": False, "reason": "bad_f_version"}
    if not is_hex64(payload["anchor_pubkey"]):
        return {"ok": False, "reason": "bad_anchor_pubkey"}
    if not is_sig_hex(anchor.get("signature")):
        return {"ok": False, "reason": "bad_signature_encoding"}
    if not verify_signature(payload["anchor_pubkey"], anchor["signature"], canonical_json(payload)):
        return {"ok": False, "reason": "bad_signature"}

    # window bounds derived from window_id + window_slots must agree if stored
    start, end = window_bounds(wid, wslots)
    if "window_start_slot" in anchor and anchor["window_start_slot"] != start:
        return {"ok": False, "reason": "window_start_mismatch"}
    if "window_end_slot" in anchor and anchor["window_end_slot"] != end:
        return {"ok": False, "reason": "window_end_mismatch"}
    # merkle root must be consistent with empty/non-empty cairn count
    if payload["cairn_count"] == 0 and payload["merkle_root"] != EMPTY_MERKLE_ROOT:
        return {"ok": False, "reason": "empty_root_mismatch"}
    if payload["cairn_count"] > 0 and payload["merkle_root"] == EMPTY_MERKLE_ROOT:
        return {"ok": False, "reason": "nonempty_root_is_empty"}
    # tx_sig binding if present
    if "tx_sig" in anchor:
        if not is_hex64(anchor["tx_sig"]):
            return {"ok": False, "reason": "bad_tx_sig"}
        expected = anchor_tx_sig(payload, anchor["signature"])
        if anchor["tx_sig"] != expected:
            return {"ok": False, "reason": "tx_sig_mismatch"}
    # policy filters
    if f_version is not None and payload["f_version"] != f_version:
        return {"ok": False, "reason": "f_version_mismatch"}
    if window_slots is not None and payload["window_slots"] != window_slots:
        return {"ok": False, "reason": "window_slots_mismatch"}
    if anchor_pubkey is not None and payload["anchor_pubkey"] != anchor_pubkey:
        return {"ok": False, "reason": "anchor_pubkey_mismatch"}
    if trusted_pubkeys is not None:
        if isinstance(trusted_pubkeys, str):
            trusted = {trusted_pubkeys}
        else:
            trusted = set(trusted_pubkeys)
        if payload["anchor_pubkey"] not in trusted:
            return {"ok": False, "reason": "anchor_pubkey_untrusted"}
    return {"ok": True, "reason": "ok"}


# ---------------------------------------------------------------------------
# anchor clock: timer + idempotent per-window anchoring + recovery
# ---------------------------------------------------------------------------
class AnchorClock:
    """holo-agave anchor clock: one signed merkle-root memo per 1-min window."""

    def __init__(
        self,
        anchor_key: KeyPair,
        node: MockSolanaNode,
        graph: MockGraphBus | None = None,
        params: AnchorParams | None = None,
        start_window: int | None = None,
    ) -> None:
        self.anchor_key = anchor_key
        self.node = node
        self.graph = graph if graph is not None else MockGraphBus()
        self.params = params or AnchorParams()
        self.anchors: dict[int, dict] = {}
        self.anchor_order: list[int] = []
        self.next_window = start_window
        self._anchored_post_hashes: set[str] = set()
        self.idempotent_replays = 0
        self.memo_submissions = 0
        self.recovered_windows: list[int] = []
        self.skipped_windows: list[int] = []
        self.ticks: list[dict] = []

    # -- reads from own node ---------------------------------------------
    def read_finalized_slot(self) -> int:
        return self.node.get_slot("finalized")

    def read_commitments(self) -> dict:
        return self.node.read_commitments()

    def anchor_status(self, anchor_or_window: dict | int, commitment: str = "finalized") -> str | None:
        anchor = (
            self.anchors[anchor_or_window]
            if isinstance(anchor_or_window, int)
            else anchor_or_window
        )
        return self.node.get_signature_status(anchor["tx_sig"], commitment)

    # -- anchor one window (idempotent) ----------------------------------
    def anchor_window(self, window_id: int, *, now_slot: int | None = None) -> dict:
        """Create (or return existing) anchor for window_id. No double-anchor."""
        if not _is_int(window_id) or window_id < 0:
            raise ValueError("window_id must be a non-negative int")
        if window_id in self.anchors:
            self.idempotent_replays += 1
            return self.anchors[window_id]
        return self._create_anchor(window_id, now_slot=now_slot)

    def _create_anchor(self, window_id: int, *, now_slot: int | None = None) -> dict:
        W = self.params.window_slots
        start, end = window_bounds(window_id, W)
        if now_slot is not None and window_of(int(now_slot), W) < window_id:
            raise AnchorError(
                f"cannot anchor future window {window_id} at slot {now_slot}"
            )

        # collect ONLY valid inscribed cairn records not yet anchored, with
        # inscription slot at or before this window's end; late/uncollected
        # records roll forward to the next anchor.
        eligible = [
            rec
            for rec in self.graph.inscribed_cairns()
            if rec["inscribed_slot"] <= end
            and rec["post_hash"] not in self._anchored_post_hashes
        ]
        # deterministic leaf order independent of graph insertion order
        eligible.sort(key=lambda r: r["post_hash"])
        events = [leaf_event(r) for r in eligible]
        root = merkle_root(events)
        proofs = [merkle_proof(events, i) for i in range(len(events))]

        commitments = self.node.read_commitments()
        finalized_at_write = commitments["finalized"]
        processed_at_write = commitments["processed"]
        slot = processed_at_write  # memo tx included at current processed head

        payload = {
            "schema": SCHEMA_ANCHOR,
            "window_id": window_id,
            "window_slots": W,
            "slot": slot,
            "merkle_root": root,
            "cairn_count": len(eligible),
            "f_version": self.params.f_version,
            "anchor_pubkey": self.anchor_key.pubkey,
        }
        signature = self.anchor_key.sign(canonical_json(payload))
        tx = self.node.submit_memo_tx(payload, signature)

        anchor = dict(payload)
        anchor.update(
            {
                "signature": signature,
                "tx_sig": tx["tx_sig"],
                "window_start_slot": start,
                "window_end_slot": end,
                "finalized_slot_at_write": finalized_at_write,
                "processed_slot_at_write": processed_at_write,
            }
        )
        check = verify_anchor_record(anchor)
        if not check["ok"]:  # pragma: no cover - internal invariant
            raise AnchorError(f"self-verification failed: {check['reason']}")

        self.anchors[window_id] = anchor
        self.anchor_order.append(window_id)
        for rec, proof in zip(eligible, proofs):
            rec["anchor_window_id"] = window_id
            rec["anchor_merkle_root"] = root
            rec["proof"] = proof
            self._anchored_post_hashes.add(rec["post_hash"])
        self.memo_submissions += 1
        return anchor

    # -- timer tick -------------------------------------------------------
    def tick(self, now_slot: int) -> dict:
        """Timer tick at now_slot.

        Anchors the current window and recovers any missed windows since the
        last tick (bounded by max_recovery_windows). Cairns inscribed after a
        window's anchor was written stay unanchored and roll into the next
        anchor.
        """
        now_slot = int(now_slot)
        W = self.params.window_slots
        w_now = window_of(now_slot, W)
        if self.next_window is None:
            self.next_window = w_now
        commitments = self.node.read_commitments()
        finalized_slot = commitments["finalized"]
        processed_slot = commitments["processed"]

        recovered: list[int] = []
        skipped: list[int] = []
        if w_now - self.next_window + 1 > self.params.max_recovery_windows:
            cutoff = w_now - self.params.max_recovery_windows + 1
            skipped = list(range(self.next_window, cutoff))
            self.skipped_windows.extend(skipped)
            self.next_window = cutoff

        new_anchors: list[dict] = []
        reused_anchors: list[dict] = []
        for w in range(self.next_window, w_now + 1):
            if w in self.anchors:
                self.idempotent_replays += 1
                reused_anchors.append(self.anchors[w])
                continue
            anchor = self._create_anchor(w, now_slot=now_slot)
            new_anchors.append(anchor)
            if w < w_now:
                recovered.append(w)
        self.next_window = max(self.next_window, w_now + 1)
        self.recovered_windows.extend(recovered)

        record = {
            "now_slot": now_slot,
            "window_of_now": w_now,
            "finalized_slot": finalized_slot,
            "confirmed_slot": commitments["confirmed"],
            "processed_slot": processed_slot,
            "finalized_slot_at_read": finalized_slot,
            "new_anchors": new_anchors,
            "reused_anchors": reused_anchors,
            "recovered_windows": recovered,
            "skipped_windows": skipped,
            "next_window": self.next_window,
        }
        self.ticks.append(record)
        return record

    # -- exports ----------------------------------------------------------
    def all_anchors(self) -> list[dict]:
        return [self.anchors[w] for w in self.anchor_order]

    def cairn_records_with_proofs(self) -> list[dict]:
        return self.graph.published_records()

    def anchor_tx_sigs(self) -> list[str]:
        return [self.anchors[w]["tx_sig"] for w in self.anchor_order]


# ---------------------------------------------------------------------------
# pure deterministic replay: anchors + cairn payloads -> manifest input
# ---------------------------------------------------------------------------
def _anchor_sort_key(anchor: dict) -> tuple:
    if isinstance(anchor, dict):
        return (
            anchor.get("window_id", -1) if _is_int(anchor.get("window_id", -1)) else -1,
            anchor.get("slot", -1) if _is_int(anchor.get("slot", -1)) else -1,
            str(anchor.get("tx_sig", "")),
            sha256_hex(canonical_json(anchor)),
        )
    return (-1, -1, "", sha256_hex(canonical_json(anchor)))


def replay(
    anchors: Iterable[dict],
    cairns: Iterable[dict],
    at_slot: int,
    *,
    f_version: str = DEFAULT_F_VERSION,
    finalized_slot: int | None = None,
    anchor_pubkey: str | None = None,
    trusted_pubkeys: Iterable[str] | str | None = None,
    window_slots: int | None = None,
) -> dict:
    """Pure deterministic manifest(S) input from finalized anchors + cairns.

    Manifest/replay sees ONLY cairns covered by a finalized anchor whose slot
    is at or before ``at_slot``. ``finalized_slot`` is the finalized slot head
    observed at/before S (default: S itself, i.e. all anchors with slot <= S
    are treated as finalized); it is capped at ``at_slot`` so an anchor cannot
    be at or before S and later than S at once.

    Returns covered cairns sorted by post_hash plus a manifest input hash.
    Output is independent of input list ordering (pure / deterministic), so
    two nodes recompute the identical covered set and manifest input.
    """
    at_slot = int(at_slot)
    if finalized_slot is None:
        finalized_slot = at_slot
    finalized_slot = min(int(finalized_slot), at_slot)

    anchors_in = list(anchors)
    cairns_in = list(cairns)

    invalid_anchors: list[dict] = []
    unfinalized_anchors: list[dict] = []
    after_slot_anchors: list[dict] = []
    usable_by_window: dict[int, list[dict]] = {}

    for anchor in sorted(anchors_in, key=_anchor_sort_key):
        check = verify_anchor_record(
            anchor,
            trusted_pubkeys=trusted_pubkeys,
            anchor_pubkey=anchor_pubkey,
            f_version=f_version,
            window_slots=window_slots,
        )
        if not check["ok"]:
            invalid_anchors.append(
                {
                    "reason": check["reason"],
                    "window_id": anchor.get("window_id") if isinstance(anchor, dict) else None,
                    "tx_sig": anchor.get("tx_sig") if isinstance(anchor, dict) else None,
                    "anchor": anchor if isinstance(anchor, dict) else None,
                }
            )
            continue
        slot = anchor["slot"]
        if slot > at_slot:
            after_slot_anchors.append(anchor)
            continue
        if slot > finalized_slot:
            unfinalized_anchors.append(anchor)
            continue
        usable_by_window.setdefault(anchor["window_id"], []).append(anchor)

    # one anchor per window: conflicting roots => conflict, both excluded.
    conflicts: list[dict] = []
    usable_windows: dict[int, dict] = {}
    duplicate_window_anchors: list[dict] = []
    for wid in sorted(usable_by_window):
        group = usable_by_window[wid]
        roots = sorted({a["merkle_root"] for a in group})
        if len(roots) > 1:
            conflicts.append(
                {
                    "window_id": wid,
                    "merkle_roots": roots,
                    "tx_sigs": sorted({a["tx_sig"] for a in group if "tx_sig" in a}),
                    "reason": "conflicting_anchors_for_window",
                }
            )
            continue
        # same root: idempotent duplicate input -> pick deterministic first
        chosen = group[0]
        usable_windows[wid] = chosen
        if len(group) > 1:
            duplicate_window_anchors.append(
                {
                    "window_id": wid,
                    "kept_tx_sig": chosen.get("tx_sig"),
                    "dropped_tx_sigs": sorted(
                        a.get("tx_sig", "") for a in group[1:] if a is not chosen
                    ),
                    "merkle_root": chosen["merkle_root"],
                }
            )

    invalid_proofs: list[dict] = []
    ignored_non_cairn: list[dict] = []
    unsupported_records: list[dict] = []
    covered: dict[str, dict] = {}

    def _record_sort_key(rec: Any) -> str:
        if isinstance(rec, dict):
            ph = rec.get("post_hash")
            if isinstance(ph, str):
                return ph
        return sha256_hex(canonical_json(rec if isinstance(rec, dict) else {"v": rec}))

    for rec in sorted(cairns_in, key=_record_sort_key):
        if not isinstance(rec, dict):
            ignored_non_cairn.append({"reason": "record_not_object", "record": rec})
            continue
        cairn = rec.get("cairn")
        try:
            validate_cairn_schema(cairn)
        except SchemaError as exc:
            ignored_non_cairn.append(
                {
                    "reason": f"not_qwg_cairn_1: {exc}",
                    "post_hash": rec.get("post_hash"),
                }
            )
            continue
        post_hash = rec.get("post_hash")
        author = rec.get("author")
        if not is_hex64(post_hash) or not isinstance(author, str) or not author:
            ignored_non_cairn.append(
                {"reason": "record_missing_post_hash_or_author", "post_hash": post_hash}
            )
            continue

        wid = rec.get("anchor_window_id")
        proof = rec.get("proof")
        if not _is_int(wid) or not isinstance(proof, list):
            unsupported_records.append(
                {
                    "post_hash": post_hash,
                    "anchor_window_id": wid,
                    "reason": "no_inclusion_proof",
                }
            )
            continue
        anchor = usable_windows.get(wid)
        if anchor is None:
            reason = "window_anchor_not_usable"
            if any(c["window_id"] == wid for c in conflicts):
                reason = "window_anchor_conflict"
            else:
                if any(a["window_id"] == wid for a in unfinalized_anchors):
                    reason = "window_anchor_unfinalized"
                elif any(a["window_id"] == wid for a in after_slot_anchors):
                    reason = "window_anchor_after_cutoff_slot"
            unsupported_records.append(
                {
                    "post_hash": post_hash,
                    "anchor_window_id": wid,
                    "reason": reason,
                }
            )
            continue
        event = leaf_event(
            {"post_hash": post_hash, "author": author, "cairn": cairn}
        )
        if not verify_merkle_proof(event, proof, anchor["merkle_root"]):
            invalid_proofs.append(
                {
                    "post_hash": post_hash,
                    "anchor_window_id": wid,
                    "merkle_root": anchor["merkle_root"],
                    "reason": "merkle_proof_failed",
                }
            )
            continue
        # dedupe by post_hash; identical duplicates collapse
        if post_hash in covered:
            existing = covered[post_hash]
            if canonical_json(existing) != canonical_json(
                {
                    "post_hash": post_hash,
                    "author": author,
                    "cairn": cairn,
                    "anchor_window_id": wid,
                }
            ):
                invalid_proofs.append(
                    {
                        "post_hash": post_hash,
                        "anchor_window_id": wid,
                        "reason": "conflicting_duplicate_post_hash",
                    }
                )
            continue
        covered[post_hash] = {
            "post_hash": post_hash,
            "author": author,
            "cairn": cairn,
            "anchor_window_id": wid,
        }

    covered_list = [covered[ph] for ph in sorted(covered)]
    manifest_cairns = [
        {
            "post_hash": item["post_hash"],
            "author": item["author"],
            "cairn": item["cairn"],
        }
        for item in covered_list
    ]
    manifest_input = {
        "f_version": f_version,
        "slot": at_slot,
        "cairns": manifest_cairns,
    }
    manifest_input_hash = sha256_hex(canonical_json(manifest_input))

    anchor_roots = [
        {
            "window_id": wid,
            "merkle_root": usable_windows[wid]["merkle_root"],
            "slot": usable_windows[wid]["slot"],
            "cairn_count": usable_windows[wid]["cairn_count"],
            "f_version": usable_windows[wid]["f_version"],
            "tx_sig": usable_windows[wid].get("tx_sig"),
        }
        for wid in sorted(usable_windows)
    ]

    return {
        "at_slot": at_slot,
        "f_version": f_version,
        "finalized_slot": finalized_slot,
        "anchor_pubkeys": sorted({a["anchor_pubkey"] for a in usable_windows.values()}),
        "anchors_usable": [usable_windows[w] for w in sorted(usable_windows)],
        "anchor_roots": anchor_roots,
        "covered_cairns": covered_list,
        "covered_post_hashes": [item["post_hash"] for item in covered_list],
        "covered_cairn_count": len(covered_list),
        "manifest_input": manifest_input,
        "manifest_input_hash": manifest_input_hash,
        "invalid_anchors": invalid_anchors,
        "unfinalized_anchors": unfinalized_anchors,
        "after_slot_anchors": after_slot_anchors,
        "conflicts": conflicts,
        "duplicate_window_anchors": duplicate_window_anchors,
        "invalid_proofs": invalid_proofs,
        "ignored_non_cairn": ignored_non_cairn,
        "unsupported_records": unsupported_records,
    }


def replay_with_node(
    anchors: Iterable[dict],
    cairns: Iterable[dict],
    node: MockSolanaNode,
    at_slot: int,
    **kwargs: Any,
) -> dict:
    """Replay using the finalized slot head read from a mock Solana node."""
    finalized = min(int(at_slot), node.get_slot("finalized"))
    return replay(anchors, cairns, at_slot, finalized_slot=finalized, **kwargs)


__all__ = [
    "SCHEMA_CAIRN",
    "SCHEMA_ANCHOR",
    "DEFAULT_F_VERSION",
    "ANCHOR_WINDOW_SLOTS",
    "ANCHOR_WINDOW_SECONDS",
    "SLOTS_PER_SECOND",
    "FIRST_TEST_PARAMS",
    "CAIRN_KINDS",
    "COMMITMENTS",
    "ANCHOR_SIGNED_FIELDS",
    "EMPTY_MERKLE_ROOT",
    "AnchorError",
    "SchemaError",
    "SignatureError",
    "SolanaNodeError",
    "DuplicateAnchorError",
    "SlotError",
    "canonical_json",
    "sha256_hex",
    "is_hex64",
    "is_sig_hex",
    "KeyPair",
    "key_from_seed",
    "generate_key",
    "verify_signature",
    "validate_score",
    "validate_cairn_schema",
    "make_cairn",
    "cairn_hash",
    "leaf_event",
    "merkle_leaf",
    "merkle_node",
    "merkle_levels",
    "merkle_root",
    "merkle_proof",
    "verify_merkle_proof",
    "AnchorParams",
    "window_of",
    "window_bounds",
    "MockGraphBus",
    "MockSolanaNode",
    "anchor_signing_payload",
    "anchor_tx_sig",
    "verify_anchor_record",
    "AnchorClock",
    "replay",
    "replay_with_node",
]
