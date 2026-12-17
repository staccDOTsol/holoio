"""Swarm graph settings, cairn codec, PoW, keys, rate limiters (SPEC v4 sections 12+13).

Self-contained module (only stdlib + cryptography). No network, no wallet spends.

SPEC v4 section 12 deltas implemented here:
- anonymous graph keys: 20-bit PoW, 2 posts / key / 30 min, relays off by default
- swarm-registry staked keys: token-bucket burst limit 60 posts/min, PoW 8 bits floor,
  relays on when a node sets QWG_RELAY=1 + QWG_RELAY_PAY=1, 2000-byte max post text
- cairn schema qwg/cairn/1 (kind claim|result|verify|handoff|retract, task, prev, slot,
  body sha256, lease, score), ed25519 signed
- section 13: anchor window 1 minute (~150 Solana slots), k=2, W=150, m=2 defaults
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives import serialization

# ---------------------------------------------------------------------------
# Constants / SPEC v4 graph settings
# ---------------------------------------------------------------------------

CAIRN_SCHEMA = "qwg/cairn/1"
CAIRN_KINDS = ("claim", "result", "verify", "handoff", "retract")
ANCHOR_MEMO_SCHEMA = "qwg/anchor/1"

ANON_POW_BITS = 20
ANON_STAKED_POW_BITS = 14
SWARM_STAKED_POW_BITS = 8

ANON_POSTS_PER_WINDOW = 2
ANON_WINDOW_SECONDS = 30 * 60  # 30 minutes

SWARM_BURST_CAPACITY = 60  # posts
SWARM_BURST_REFILL_PER_SECOND = 1.0  # 60 posts/min token bucket

MAX_POST_TEXT_BYTES = 2000

# Solana ~400ms slots -> 2.5 slots/s; 1 minute -> ~150 slots.
SLOTS_PER_SECOND = 2.5
SECONDS_PER_SLOT = 0.4
ANCHOR_WINDOW_SECONDS = 60
ANCHOR_WINDOW_SLOTS = int(ANCHOR_WINDOW_SECONDS * SLOTS_PER_SECOND)  # 150

SWARM_NODE_ENV = {"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}


@dataclass(frozen=True)
class GraphSettings:
    """Per-key graph posting limits derived from registry profile."""

    name: str
    staked: bool
    pow_bits: int
    max_text_bytes: int = MAX_POST_TEXT_BYTES
    posts_per_window: Optional[int] = None
    window_seconds: Optional[float] = None
    burst_capacity: Optional[int] = None
    refill_per_second: Optional[float] = None
    relays_default: bool = False

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "staked": self.staked,
            "pow_bits": self.pow_bits,
            "max_text_bytes": self.max_text_bytes,
            "posts_per_window": self.posts_per_window,
            "window_seconds": self.window_seconds,
            "burst_capacity": self.burst_capacity,
            "refill_per_second": self.refill_per_second,
            "relays_default": self.relays_default,
        }


# Anonymous graph key defaults: 20-bit PoW, 2/30min, relays off.
ANONYMOUS_SETTINGS = GraphSettings(
    name="anonymous",
    staked=False,
    pow_bits=ANON_POW_BITS,
    max_text_bytes=MAX_POST_TEXT_BYTES,
    posts_per_window=ANON_POSTS_PER_WINDOW,
    window_seconds=float(ANON_WINDOW_SECONDS),
    relays_default=False,
)

# Staked but not in swarm registry: cheaper 14-bit PoW floor, still 2/30min, relays off.
ANONYMOUS_STAKED_SETTINGS = GraphSettings(
    name="anonymous_staked",
    staked=True,
    pow_bits=ANON_STAKED_POW_BITS,
    max_text_bytes=MAX_POST_TEXT_BYTES,
    posts_per_window=ANON_POSTS_PER_WINDOW,
    window_seconds=float(ANON_WINDOW_SECONDS),
    relays_default=False,
)

# Swarm-registry staked key: 60 posts/min token bucket, 8-bit PoW floor, relays on.
SWARM_STAKED_SETTINGS = GraphSettings(
    name="swarm_staked",
    staked=True,
    pow_bits=SWARM_STAKED_POW_BITS,
    max_text_bytes=MAX_POST_TEXT_BYTES,
    posts_per_window=None,
    window_seconds=None,
    burst_capacity=SWARM_BURST_CAPACITY,
    refill_per_second=SWARM_BURST_REFILL_PER_SECOND,
    relays_default=True,
)

SETTINGS_BY_PROFILE = {
    "anonymous": ANONYMOUS_SETTINGS,
    "anonymous_staked": ANONYMOUS_STAKED_SETTINGS,
    "swarm_staked": SWARM_STAKED_SETTINGS,
}


def settings_for_profile(profile: str) -> GraphSettings:
    try:
        return SETTINGS_BY_PROFILE[profile]
    except KeyError as exc:
        raise ValueError(f"unknown graph profile: {profile!r}") from exc


# ---------------------------------------------------------------------------
# Canonical JSON / hashing / content store
# ---------------------------------------------------------------------------


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_bytes(obj: Any) -> bytes:
    return canonical_json(obj).encode("utf-8")


def sha256_hex(data: bytes | bytearray | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(bytes(data)).hexdigest()


def is_hex64(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        bytes.fromhex(value)
    except ValueError:
        return False
    return True


class ContentStore:
    """In-memory content-addressed off-chain payload store (R2/HF stand-in)."""

    def __init__(self) -> None:
        self._items: dict[str, bytes] = {}

    def put(self, payload: Any) -> str:
        if isinstance(payload, str):
            raw = payload.encode("utf-8")
        elif isinstance(payload, (bytes, bytearray)):
            raw = bytes(payload)
        else:
            raw = canonical_bytes(payload)
        digest = sha256_hex(raw)
        self._items[digest] = raw
        return digest

    def get(self, digest: str) -> bytes:
        return self._items[digest]

    def has(self, digest: str) -> bool:
        return digest in self._items

    def __len__(self) -> int:
        return len(self._items)


# ---------------------------------------------------------------------------
# Ed25519 keys (deterministic from seed for reproducible simulations)
# ---------------------------------------------------------------------------


class Ed25519Key:
    """Ed25519 keypair with deterministic construction from an arbitrary seed."""

    def __init__(self, seed: bytes | str) -> None:
        if isinstance(seed, str):
            seed = seed.encode("utf-8")
        seed32 = hashlib.sha256(seed).digest()
        self._sk = Ed25519PrivateKey.from_private_bytes(seed32)
        self._pk = self._sk.public_key()
        self.pub_raw = self._pk.public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        self.pub_hex = self.pub_raw.hex()
        self.key_id = self.pub_hex

    def sign(self, data: bytes) -> str:
        return self._sk.sign(bytes(data)).hex()

    def verify(self, data: bytes, signature_hex: str) -> bool:
        try:
            sig = bytes.fromhex(signature_hex)
            self._pk.verify(sig, bytes(data))
            return True
        except (InvalidSignature, ValueError):
            return False

    @staticmethod
    def verify_with_pubkey(pubkey_hex: str, data: bytes, signature_hex: str) -> bool:
        try:
            pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
            sig = bytes.fromhex(signature_hex)
            pub.verify(sig, bytes(data))
            return True
        except (InvalidSignature, ValueError):
            return False


# ---------------------------------------------------------------------------
# Proof of work
# ---------------------------------------------------------------------------

POW_DOMAIN = b"qwg/graph/pow/1"


def pow_digest(pubkey_hex: str, text_bytes: bytes, nonce: int) -> bytes:
    if nonce < 0 or nonce >= 1 << 64:
        raise ValueError("nonce must fit uint64")
    prefix = POW_DOMAIN + bytes.fromhex(pubkey_hex) + bytes(text_bytes)
    return hashlib.sha256(prefix + struct.pack("<Q", nonce)).digest()


def leading_zero_bits(digest: bytes) -> int:
    bits = 0
    for byte in digest:
        if byte == 0:
            bits += 8
            continue
        # count leading zeros in this byte
        for shift in range(7, -1, -1):
            if byte & (1 << shift):
                return bits
            bits += 1
        return bits
    return bits


def pow_ok(pubkey_hex: str, text_bytes: bytes, nonce: int, bits: int) -> bool:
    if bits <= 0:
        return True
    if bits > 256:
        return False
    digest = pow_digest(pubkey_hex, text_bytes, nonce)
    return leading_zero_bits(digest) >= bits


def mine_pow(
    pubkey_hex: str,
    text_bytes: bytes,
    bits: int,
    start_nonce: int = 0,
    max_iters: Optional[int] = None,
) -> int:
    prefix = POW_DOMAIN + bytes.fromhex(pubkey_hex) + bytes(text_bytes)
    nonce = int(start_nonce)
    iters = 0
    while True:
        if max_iters is not None and iters >= max_iters:
            raise RuntimeError(f"pow mining exceeded {max_iters} iterations")
        digest = hashlib.sha256(prefix + struct.pack("<Q", nonce)).digest()
        if leading_zero_bits(digest) >= bits:
            return nonce
        nonce += 1
        iters += 1


# ---------------------------------------------------------------------------
# Cairn qwg/cairn/1
# ---------------------------------------------------------------------------


def _round_float(value: float, places: int = 6) -> float:
    return round(float(value), places)


@dataclass(frozen=True)
class Score:
    """Result/verify eval number plus eval-set hash (and optional tolerance band)."""

    value: float
    eval_set: str
    tolerance: float = 0.0

    def validate(self) -> None:
        if not isinstance(self.value, (int, float)) or isinstance(self.value, bool):
            raise ValueError("score value must be a number")
        if not math.isfinite(float(self.value)):
            raise ValueError("score value must be finite")
        if not is_hex64(self.eval_set):
            raise ValueError("score eval_set must be a 64-char sha256 hex")
        if not isinstance(self.tolerance, (int, float)) or isinstance(
            self.tolerance, bool
        ):
            raise ValueError("score tolerance must be a number")
        if not math.isfinite(float(self.tolerance)) or self.tolerance < 0:
            raise ValueError("score tolerance must be finite and >= 0")

    def to_dict(self) -> dict:
        self.validate()
        out: dict[str, Any] = {
            "value": _round_float(self.value),
            "eval_set": self.eval_set,
        }
        if self.tolerance:
            out["tolerance"] = _round_float(self.tolerance)
        return out

    @staticmethod
    def from_dict(obj: Any) -> "Score":
        if not isinstance(obj, dict):
            raise ValueError("score must be an object")
        allowed = {"value", "eval_set", "tolerance"}
        extra = set(obj) - allowed
        if extra:
            raise ValueError(f"unknown score fields: {sorted(extra)}")
        if "value" not in obj or "eval_set" not in obj:
            raise ValueError("score requires value and eval_set")
        score = Score(
            value=float(obj["value"]),
            eval_set=str(obj["eval_set"]),
            tolerance=float(obj.get("tolerance", 0.0)),
        )
        score.validate()
        return score


@dataclass(frozen=True)
class Cairn:
    """One graph post body: exactly one canonical JSON qwg/cairn/1 object."""

    kind: str
    task: str
    prev: str
    slot: int
    body: str
    lease: Optional[int] = None
    score: Optional[Score] = None

    def validate(self) -> None:
        if self.kind not in CAIRN_KINDS:
            raise ValueError(f"invalid cairn kind: {self.kind!r}")
        if not is_hex64(self.task):
            raise ValueError("cairn task must be sha256 hex")
        if not is_hex64(self.prev):
            raise ValueError("cairn prev must be sha256 hex")
        if not isinstance(self.slot, int) or isinstance(self.slot, bool) or self.slot < 0:
            raise ValueError("cairn slot must be a non-negative int")
        if not is_hex64(self.body):
            raise ValueError("cairn body must be sha256 hex")
        if self.kind == "claim":
            if self.lease is None or isinstance(self.lease, bool) or not isinstance(
                self.lease, int
            ):
                raise ValueError("claim cairn requires integer lease")
            if self.lease <= 0:
                raise ValueError("claim lease must be > 0 slots")
        else:
            if self.lease is not None:
                raise ValueError("lease is only valid on claim cairns")
        if self.kind in ("result", "verify"):
            if self.score is None:
                raise ValueError(f"{self.kind} cairn requires score")
            self.score.validate()
        else:
            if self.score is not None:
                raise ValueError("score is only valid on result/verify cairns")
        if len(self.text_bytes()) > MAX_POST_TEXT_BYTES:
            raise ValueError("cairn text exceeds 2000 bytes")

    def to_dict(self) -> dict:
        out: dict[str, Any] = {
            "schema": CAIRN_SCHEMA,
            "kind": self.kind,
            "task": self.task,
            "prev": self.prev,
            "slot": self.slot,
            "body": self.body,
        }
        if self.lease is not None:
            out["lease"] = self.lease
        if self.score is not None:
            out["score"] = self.score.to_dict()
        return out

    def text(self) -> str:
        return canonical_json(self.to_dict())

    def text_bytes(self) -> bytes:
        return self.text().encode("utf-8")

    def hash(self) -> str:
        return sha256_hex(self.text_bytes())

    @staticmethod
    def from_dict(obj: Any) -> "Cairn":
        if not isinstance(obj, dict):
            raise ValueError("cairn text must be a JSON object")
        if obj.get("schema") != CAIRN_SCHEMA:
            raise ValueError(f"unsupported cairn schema: {obj.get('schema')!r}")
        allowed = {"schema", "kind", "task", "prev", "slot", "body", "lease", "score"}
        extra = set(obj) - allowed
        if extra:
            raise ValueError(f"unknown cairn fields: {sorted(extra)}")
        for required in ("kind", "task", "prev", "slot", "body"):
            if required not in obj:
                raise ValueError(f"cairn missing required field: {required}")
        score = Score.from_dict(obj["score"]) if obj.get("score") is not None else None
        cairn = Cairn(
            kind=obj["kind"],
            task=obj["task"],
            prev=obj["prev"],
            slot=obj["slot"],
            body=obj["body"],
            lease=obj.get("lease"),
            score=score,
        )
        cairn.validate()
        return cairn

    @staticmethod
    def from_text(text: str | bytes) -> "Cairn":
        if isinstance(text, bytes):
            text = text.decode("utf-8")
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"cairn text is not valid JSON: {exc}") from exc
        return Cairn.from_dict(obj)


def validate_post_text_size(text: str | bytes) -> bool:
    raw = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    return len(raw) <= MAX_POST_TEXT_BYTES


# ---------------------------------------------------------------------------
# Signed graph post envelope (text is the cairn JSON; metadata is envelope)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SignedPost:
    text: str
    pubkey: str
    sig: str
    nonce: int

    def text_bytes(self) -> bytes:
        return self.text.encode("utf-8")

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "pubkey": self.pubkey,
            "sig": self.sig,
            "nonce": self.nonce,
        }

    @staticmethod
    def from_dict(obj: Any) -> "SignedPost":
        if not isinstance(obj, dict):
            raise ValueError("signed post must be an object")
        return SignedPost(
            text=str(obj["text"]),
            pubkey=str(obj["pubkey"]),
            sig=str(obj["sig"]),
            nonce=int(obj["nonce"]),
        )

    def verify(self, required_bits: Optional[int] = None) -> bool:
        data = self.text_bytes()
        if not Ed25519Key.verify_with_pubkey(self.pubkey, data, self.sig):
            return False
        bits = 0 if required_bits is None else int(required_bits)
        return pow_ok(self.pubkey, data, self.nonce, bits)


def make_signed_post(
    key: Ed25519Key,
    cairn_or_text: Cairn | str | bytes,
    bits: int,
    nonce: Optional[int] = None,
) -> SignedPost:
    if isinstance(cairn_or_text, Cairn):
        text = cairn_or_text.text()
    elif isinstance(cairn_or_text, bytes):
        text = cairn_or_text.decode("utf-8")
    else:
        text = cairn_or_text
    data = text.encode("utf-8")
    if nonce is None:
        nonce = mine_pow(key.pub_hex, data, bits)
    return SignedPost(
        text=text,
        pubkey=key.pub_hex,
        sig=key.sign(data),
        nonce=int(nonce),
    )


# ---------------------------------------------------------------------------
# Merkle root (ordered graph cairn anchors)
# ---------------------------------------------------------------------------


def _leaf_bytes(leaf: str | bytes) -> bytes:
    if isinstance(leaf, str):
        # sha256 hex digests are decoded to their raw 32 bytes; other strings are UTF-8.
        if is_hex64(leaf):
            return bytes.fromhex(leaf)
        return leaf.encode("utf-8")
    return bytes(leaf)


def merkle_root(leaves: Iterable[str | bytes]) -> str:
    layer = [hashlib.sha256(b"\x00" + _leaf_bytes(leaf)).digest() for leaf in leaves]
    if not layer:
        return hashlib.sha256(b"qwg/merkle/empty").hexdigest()
    while len(layer) > 1:
        if len(layer) % 2 == 1:
            layer.append(layer[-1])
        nxt = []
        for i in range(0, len(layer), 2):
            nxt.append(hashlib.sha256(b"\x01" + layer[i] + layer[i + 1]).digest())
        layer = nxt
    return layer[0].hex()


def slot_to_anchor_window(slot: int, window_slots: int = ANCHOR_WINDOW_SLOTS) -> int:
    return int(slot) // int(window_slots)


# ---------------------------------------------------------------------------
# Registry + rate limiters
# ---------------------------------------------------------------------------


@dataclass
class RegistryEntry:
    key: Ed25519Key
    profile: str = "swarm_staked"
    stake: int = 0
    slashed_total: int = 0


class SwarmRegistry:
    """Swarm key registry: staked swarm keys vs anonymous keys."""

    def __init__(self) -> None:
        self._entries: dict[str, RegistryEntry] = {}

    def register_staked(self, key: Ed25519Key, stake: int = 100) -> RegistryEntry:
        entry = RegistryEntry(key=key, profile="swarm_staked", stake=int(stake))
        self._entries[key.pub_hex] = entry
        return entry

    def register_anonymous(self, key: Ed25519Key, staked: bool = False) -> RegistryEntry:
        profile = "anonymous_staked" if staked else "anonymous"
        entry = RegistryEntry(key=key, profile=profile, stake=10 if staked else 0)
        self._entries[key.pub_hex] = entry
        return entry

    def entry(self, pubkey_hex: str) -> Optional[RegistryEntry]:
        return self._entries.get(pubkey_hex)

    def settings(self, pubkey_hex: str) -> GraphSettings:
        entry = self._entries.get(pubkey_hex)
        if entry is None:
            return ANONYMOUS_SETTINGS
        if entry.profile == "swarm_staked":
            # Slashed-to-zero swarm keys fall back to anonymous graph limits.
            if entry.stake <= 0:
                return ANONYMOUS_SETTINGS
            return SWARM_STAKED_SETTINGS
        return settings_for_profile(entry.profile)

    def is_staked(self, pubkey_hex: str) -> bool:
        entry = self._entries.get(pubkey_hex)
        return bool(entry and entry.profile == "swarm_staked" and entry.stake > 0)

    def slash(self, pubkey_hex: str, amount: int) -> int:
        entry = self._entries.get(pubkey_hex)
        if entry is None:
            raise KeyError(f"unknown registry key: {pubkey_hex}")
        amount = max(0, int(amount))
        applied = min(entry.stake, amount)
        entry.stake -= applied
        entry.slashed_total += applied
        return applied

    def stakes(self) -> dict[str, int]:
        return {
            k: e.stake
            for k, e in sorted(self._entries.items())
            if e.profile == "swarm_staked"
        }


class AnonymousRateLimiter:
    """Per-key sliding window: 2 posts per key per 30 min by default."""

    def __init__(
        self,
        max_posts: int = ANON_POSTS_PER_WINDOW,
        window_seconds: float = float(ANON_WINDOW_SECONDS),
    ) -> None:
        self.max_posts = int(max_posts)
        self.window_seconds = float(window_seconds)
        self._windows: dict[str, list[float]] = {}
        self.rejected = 0

    def allow(self, key_id: str, now: float) -> tuple[bool, str]:
        now = float(now)
        times = [
            t
            for t in self._windows.get(key_id, [])
            if t <= now and (now - t) < self.window_seconds
        ]
        if len(times) >= self.max_posts:
            self._windows[key_id] = times
            self.rejected += 1
            return False, "anonymous_rate_limit"
        times.append(now)
        self._windows[key_id] = times
        return True, "ok"

    def count(self, key_id: str, now: float) -> int:
        now = float(now)
        return sum(
            1
            for t in self._windows.get(key_id, [])
            if t <= now and (now - t) < self.window_seconds
        )


class TokenBucketRateLimiter:
    """Per-key token bucket: capacity 60, refill 60/min for swarm staked keys."""

    def __init__(
        self,
        capacity: int = SWARM_BURST_CAPACITY,
        refill_per_second: float = SWARM_BURST_REFILL_PER_SECOND,
    ) -> None:
        self.capacity = int(capacity)
        self.refill_per_second = float(refill_per_second)
        self._state: dict[str, tuple[float, float]] = {}
        self.rejected = 0

    def tokens(self, key_id: str, now: float) -> float:
        now = float(now)
        tokens, last = self._state.get(key_id, (float(self.capacity), now))
        if now > last:
            tokens = min(
                float(self.capacity), tokens + (now - last) * self.refill_per_second
            )
        return tokens

    def allow(self, key_id: str, now: float) -> tuple[bool, str]:
        now = float(now)
        tokens, last = self._state.get(key_id, (float(self.capacity), now))
        if now > last:
            tokens = min(
                float(self.capacity), tokens + (now - last) * self.refill_per_second
            )
        if tokens >= 1.0 - 1e-9:
            tokens = max(0.0, tokens - 1.0)
            self._state[key_id] = (tokens, now)
            return True, "ok"
        self._state[key_id] = (tokens, now)
        self.rejected += 1
        return False, "staked_burst_limit"


# ---------------------------------------------------------------------------
# Section 13 consensus parameters (v4: anchor window 1 min ~150 slots)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConsensusParams:
    k: int = 2
    W: int = 150
    m: int = 2
    retract_quorum: int = 2
    score_bar: float = 0.8
    trust_alpha: float = 0.5
    slash_amount: int = 100
    anchor_window_slots: int = ANCHOR_WINDOW_SLOTS
    anchor_window_seconds: float = float(ANCHOR_WINDOW_SECONDS)
    f_version: str = "qwg/manifest-f/1"

    def to_dict(self) -> dict:
        return {
            "k": self.k,
            "W": self.W,
            "m": self.m,
            "retract_quorum": self.retract_quorum,
            "score_bar": self.score_bar,
            "trust_alpha": self.trust_alpha,
            "slash_amount": self.slash_amount,
            "anchor_window_slots": self.anchor_window_slots,
            "anchor_window_seconds": self.anchor_window_seconds,
            "f_version": self.f_version,
        }


# SPEC v4 defaults: k=2, W=150 slots, m=2, 1-minute (~150 slot) anchor window.
SPEC_V4_PARAMS = ConsensusParams()

# First-test add-on uses exactly two staked keys (worker, verifier), so the
# verification/retract quorum for that trail is 1 distinct other staked key.
FIRST_TEST_PARAMS = ConsensusParams(
    k=1,
    W=150,
    m=2,
    retract_quorum=1,
    score_bar=0.8,
    trust_alpha=0.5,
    slash_amount=100,
    anchor_window_slots=ANCHOR_WINDOW_SLOTS,
    anchor_window_seconds=float(ANCHOR_WINDOW_SECONDS),
    f_version="qwg/manifest-f/1",
)
