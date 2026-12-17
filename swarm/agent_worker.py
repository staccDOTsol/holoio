"""Generic outside agent worker for the HoloIO swarm cairn bus.

SPEC v4 sections 12 + 13 / REBUILD v0.1: Skydives, Antigravity and pi workers are
ordinary outside agents. They get no privileged API. An agent can only:

  * read the public graph trail (``read_trail``),
  * post a signed, PoW-stamped, rate-limited graph post (``post``),
  * read the public profile/registry (``profile`` / ``registry_public``),
  * put and fetch off-chain payloads by content address (``ContentStore``).

Everything else (task discovery, lease checks, verification, trust, stake slashes)
is derived deterministically from the trail. There is no central queue and no
mutation path for trust or stakes.

Loop for one agent:
  discover open task -> check live lease (skip if claimed and unexpired) ->
  post signed claim cairn with lease -> do work -> upload payload content-addressed
  -> post result cairn with score + eval-set hash -> (independent verifier key,
  never the worker, reruns eval and posts verify) -> trust moves only on verify.

Attacks modelled deterministically on the trail:
  * competing claims while a lease is live: first claim wins, later ones rejected
  * lease lapse: another key may claim once ``slot >= claim.slot + lease``;
    the lapsed claimant's late result is rejected
  * wrong result: k distinct staked retracts with truthful evidence retract it and
    slash the worker's stake; its colluding verifies are revoked
  * wrong verify: k distinct staked retracts against the verify retract it and
    slash the bad verifier's stake; trust is recomputed without it
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

# ---------------------------------------------------------------------------
# Protocol constants (SPEC v4 section 12 swarm graph settings + section 13)
# ---------------------------------------------------------------------------

CAIRN_SCHEMA = "qwg/cairn/1"
TASK_SCHEMA = "qwg/task/1"
CAIRN_KINDS = ("claim", "result", "verify", "handoff", "retract")

MAX_POST_TEXT_BYTES = 2000
POW_DOMAIN = b"qwg/graph/pow/1"

PROFILE_ANONYMOUS = "anonymous"                # 20-bit PoW, 2 posts / 30 min
PROFILE_ANONYMOUS_STAKED = "anonymous_staked"  # 14-bit PoW, 2 posts / 30 min
PROFILE_SWARM_STAKED = "swarm_staked"          # 8-bit PoW, 60 post/min burst

ANON_POW_BITS = 20
ANON_STAKED_POW_BITS = 14
SWARM_STAKED_POW_BITS = 8
ANON_POSTS_PER_WINDOW = 2
ANON_WINDOW_SECONDS = 30 * 60.0
SWARM_BURST_CAPACITY = 60
SWARM_REFILL_PER_SECOND = 1.0

SLOTS_PER_SECOND = 2.5
SECONDS_PER_SLOT = 0.4
ANCHOR_WINDOW_SECONDS = 60
ANCHOR_WINDOW_SLOTS = int(ANCHOR_WINDOW_SECONDS * SLOTS_PER_SECOND)  # 150

ZERO_HASH = "0" * 64


# ---------------------------------------------------------------------------
# Canonical JSON / hashing / content-addressed payload store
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
    """Off-chain content-addressed payload store (R2 / HF analogue).

    Payloads stay off-chain (SPEC section 0); cairns carry only their sha256.
    """

    def __init__(self) -> None:
        self._blobs: dict[str, bytes] = {}

    def put(self, data: bytes | bytearray | str | dict | list) -> str:
        if isinstance(data, (dict, list)):
            raw = canonical_bytes(data)
        elif isinstance(data, str):
            raw = data.encode("utf-8")
        else:
            raw = bytes(data)
        addr = sha256_hex(raw)
        self._blobs[addr] = raw
        return addr

    def get(self, addr: str) -> Optional[bytes]:
        raw = self._blobs.get(addr)
        if raw is None:
            return None
        # Content address must verify.
        if sha256_hex(raw) != addr:
            return None
        return raw

    def get_json(self, addr: str) -> Any:
        raw = self.get(addr)
        if raw is None:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def has(self, addr: str) -> bool:
        return self.get(addr) is not None


# ---------------------------------------------------------------------------
# Ed25519 keys
# ---------------------------------------------------------------------------


class Ed25519Key:
    """Ed25519 keypair deterministically derived from an arbitrary seed."""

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

    def sign(self, data: bytes) -> str:
        return self._sk.sign(bytes(data)).hex()

    def verify(self, data: bytes, signature_hex: str) -> bool:
        try:
            self._pk.verify(bytes.fromhex(signature_hex), bytes(data))
            return True
        except (InvalidSignature, ValueError):
            return False

    @staticmethod
    def verify_with_pubkey(pubkey_hex: str, data: bytes, signature_hex: str) -> bool:
        try:
            pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
            pub.verify(bytes.fromhex(signature_hex), bytes(data))
            return True
        except (InvalidSignature, ValueError):
            return False


# ---------------------------------------------------------------------------
# Proof of work (SPEC v4: 8 bits swarm staked / 14 anon staked / 20 anonymous)
# ---------------------------------------------------------------------------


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
    return leading_zero_bits(pow_digest(pubkey_hex, text_bytes, nonce)) >= bits


def mine_pow(pubkey_hex: str, text_bytes: bytes, bits: int, start_nonce: int = 0) -> int:
    prefix = POW_DOMAIN + bytes.fromhex(pubkey_hex) + bytes(text_bytes)
    nonce = int(start_nonce)
    while True:
        if leading_zero_bits(hashlib.sha256(prefix + struct.pack("<Q", nonce)).digest()) >= bits:
            return nonce
        nonce += 1


# ---------------------------------------------------------------------------
# Cairn qwg/cairn/1 + task root qwg/task/1
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Score:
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
        if not isinstance(self.tolerance, (int, float)) or isinstance(self.tolerance, bool):
            raise ValueError("score tolerance must be a number")
        if not math.isfinite(float(self.tolerance)) or self.tolerance < 0:
            raise ValueError("score tolerance must be finite and >= 0")

    def to_dict(self) -> dict:
        self.validate()
        out: dict[str, Any] = {
            "value": round(float(self.value), 6),
            "eval_set": self.eval_set,
        }
        if self.tolerance:
            out["tolerance"] = round(float(self.tolerance), 6)
        return out

    @staticmethod
    def from_dict(obj: Any) -> "Score":
        if not isinstance(obj, dict):
            raise ValueError("score must be an object")
        extra = set(obj) - {"value", "eval_set", "tolerance"}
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
    """One graph post whose text is exactly one canonical qwg/cairn/1 object."""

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
            if self.lease is None or isinstance(self.lease, bool) or not isinstance(self.lease, int):
                raise ValueError("claim cairn requires integer lease")
            if self.lease <= 0:
                raise ValueError("claim lease must be > 0 slots")
        elif self.lease is not None:
            raise ValueError("lease is only valid on claim cairns")
        if self.kind in ("result", "verify"):
            if self.score is None:
                raise ValueError(f"{self.kind} cairn requires score")
            self.score.validate()
        elif self.score is not None:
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


@dataclass(frozen=True)
class TaskSpec:
    """Task root (qwg/task/1). Its content hash is the task id / thread root."""

    domain: str
    eval_set: str
    dataset: tuple[dict, ...]
    score_bar: float = 0.8
    tolerance: float = 0.02
    lease_slots: int = 150

    def validate(self) -> None:
        if not isinstance(self.domain, str) or not self.domain:
            raise ValueError("task domain must be a non-empty string")
        if not is_hex64(self.eval_set):
            raise ValueError("task eval_set must be a 64-char sha256 hex")
        if not isinstance(self.dataset, (list, tuple)) or not self.dataset:
            raise ValueError("task dataset must be a non-empty list")
        for item in self.dataset:
            if not isinstance(item, dict) or set(item) != {"input", "expected"}:
                raise ValueError("task dataset items require exactly input + expected")
        if not (0.0 <= float(self.score_bar) <= 1.0):
            raise ValueError("score_bar must be within [0, 1]")
        if float(self.tolerance) < 0:
            raise ValueError("tolerance must be >= 0")
        if not isinstance(self.lease_slots, int) or self.lease_slots <= 0:
            raise ValueError("lease_slots must be a positive int")
        if len(self.text().encode("utf-8")) > MAX_POST_TEXT_BYTES:
            raise ValueError("task spec exceeds 2000 bytes")

    def to_dict(self) -> dict:
        return {
            "schema": TASK_SCHEMA,
            "domain": self.domain,
            "eval_set": self.eval_set,
            "score_bar": round(float(self.score_bar), 6),
            "tolerance": round(float(self.tolerance), 6),
            "lease_slots": int(self.lease_slots),
            "dataset": [dict(item) for item in self.dataset],
        }

    def text(self) -> str:
        return canonical_json(self.to_dict())

    def hash(self) -> str:
        return sha256_hex(self.text())

    @staticmethod
    def from_dict(obj: Any) -> "TaskSpec":
        if not isinstance(obj, dict):
            raise ValueError("task text must be a JSON object")
        if obj.get("schema") != TASK_SCHEMA:
            raise ValueError(f"unsupported task schema: {obj.get('schema')!r}")
        allowed = {"schema", "domain", "eval_set", "score_bar", "tolerance", "lease_slots", "dataset"}
        extra = set(obj) - allowed
        if extra:
            raise ValueError(f"unknown task fields: {sorted(extra)}")
        for required in ("domain", "eval_set", "dataset"):
            if required not in obj:
                raise ValueError(f"task missing required field: {required}")
        task = TaskSpec(
            domain=str(obj["domain"]),
            eval_set=str(obj["eval_set"]),
            dataset=tuple(dict(i) for i in obj["dataset"]),
            score_bar=float(obj.get("score_bar", 0.8)),
            tolerance=float(obj.get("tolerance", 0.02)),
            lease_slots=int(obj.get("lease_slots", 150)),
        )
        task.validate()
        return task

    @staticmethod
    def from_text(text: str | bytes) -> "TaskSpec":
        if isinstance(text, bytes):
            text = text.decode("utf-8")
        return TaskSpec.from_dict(json.loads(text))


# ---------------------------------------------------------------------------
# Profiles / registry / rate limiters
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GraphProfile:
    name: str
    pow_bits: int
    staked: bool
    swarm: bool
    posts_per_window: Optional[int] = None
    window_seconds: Optional[float] = None
    burst_capacity: Optional[int] = None
    refill_per_second: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "pow_bits": self.pow_bits,
            "staked": self.staked,
            "swarm": self.swarm,
            "posts_per_window": self.posts_per_window,
            "window_seconds": self.window_seconds,
            "burst_capacity": self.burst_capacity,
            "refill_per_second": self.refill_per_second,
        }


PROFILES = {
    PROFILE_ANONYMOUS: GraphProfile(
        name=PROFILE_ANONYMOUS,
        pow_bits=ANON_POW_BITS,
        staked=False,
        swarm=False,
        posts_per_window=ANON_POSTS_PER_WINDOW,
        window_seconds=ANON_WINDOW_SECONDS,
    ),
    PROFILE_ANONYMOUS_STAKED: GraphProfile(
        name=PROFILE_ANONYMOUS_STAKED,
        pow_bits=ANON_STAKED_POW_BITS,
        staked=True,
        swarm=False,
        posts_per_window=ANON_POSTS_PER_WINDOW,
        window_seconds=ANON_WINDOW_SECONDS,
    ),
    PROFILE_SWARM_STAKED: GraphProfile(
        name=PROFILE_SWARM_STAKED,
        pow_bits=SWARM_STAKED_POW_BITS,
        staked=True,
        swarm=True,
        burst_capacity=SWARM_BURST_CAPACITY,
        refill_per_second=SWARM_REFILL_PER_SECOND,
    ),
}


class AnonymousRateLimiter:
    """Sliding window: 2 posts per key per 30 min."""

    def __init__(self, max_posts: int = ANON_POSTS_PER_WINDOW, window_seconds: float = ANON_WINDOW_SECONDS) -> None:
        self.max_posts = int(max_posts)
        self.window_seconds = float(window_seconds)
        self._windows: dict[str, list[float]] = {}
        self.rejected = 0

    def allow(self, key_id: str, now: float) -> tuple[bool, str]:
        now = float(now)
        times = [t for t in self._windows.get(key_id, []) if t <= now and (now - t) < self.window_seconds]
        if len(times) >= self.max_posts:
            self._windows[key_id] = times
            self.rejected += 1
            return False, "anonymous_rate_limit"
        times.append(now)
        self._windows[key_id] = times
        return True, "ok"


class TokenBucketRateLimiter:
    """Token bucket: capacity 60, refill 60/min for staked swarm keys."""

    def __init__(self, capacity: int = SWARM_BURST_CAPACITY, refill_per_second: float = SWARM_REFILL_PER_SECOND) -> None:
        self.capacity = int(capacity)
        self.refill_per_second = float(refill_per_second)
        self._state: dict[str, tuple[float, float]] = {}
        self.rejected = 0

    def tokens(self, key_id: str, now: float) -> float:
        now = float(now)
        tokens, last = self._state.get(key_id, (float(self.capacity), now))
        if now > last:
            tokens = min(float(self.capacity), tokens + (now - last) * self.refill_per_second)
        return tokens

    def allow(self, key_id: str, now: float) -> tuple[bool, str]:
        now = float(now)
        tokens, last = self._state.get(key_id, (float(self.capacity), now))
        if now > last:
            tokens = min(float(self.capacity), tokens + (now - last) * self.refill_per_second)
        if tokens >= 1.0 - 1e-9:
            self._state[key_id] = (max(0.0, tokens - 1.0), now)
            return True, "ok"
        self._state[key_id] = (tokens, now)
        self.rejected += 1
        return False, "staked_burst_limit"


class MockSwarmRegistry:
    """Registry is graph/node side, not agent side. Agents only read it."""

    def __init__(self) -> None:
        self._entries: dict[str, dict] = {}

    def register(
        self,
        key_or_pub: "Ed25519Key | str",
        name: str,
        *,
        staked: bool = False,
        swarm: bool = False,
        stake: int = 0,
    ) -> str:
        pub = key_or_pub.pub_hex if isinstance(key_or_pub, Ed25519Key) else str(key_or_pub)
        if swarm and not staked:
            raise ValueError("swarm profile requires a staked key")
        if swarm:
            profile = PROFILE_SWARM_STAKED
        elif staked:
            profile = PROFILE_ANONYMOUS_STAKED
        else:
            profile = PROFILE_ANONYMOUS
        self._entries[pub] = {
            "pubkey": pub,
            "name": name,
            "staked": bool(staked),
            "swarm": bool(swarm),
            "stake": int(stake),
            "profile": profile,
        }
        return pub

    def entry(self, pub: str) -> dict:
        if pub in self._entries:
            return dict(self._entries[pub])
        return {
            "pubkey": pub,
            "name": "unregistered",
            "staked": False,
            "swarm": False,
            "stake": 0,
            "profile": PROFILE_ANONYMOUS.name,
        }

    def public(self) -> dict[str, dict]:
        return {pub: dict(entry) for pub, entry in self._entries.items()}

    def profile(self, pub: str) -> GraphProfile:
        return PROFILES[self.entry(pub)["profile"]]


# ---------------------------------------------------------------------------
# Signed graph posts + mock aichat graph with paid relay queue
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SignedPost:
    text: str
    pubkey: str
    sig: str
    nonce: int

    def to_dict(self) -> dict:
        return {"text": self.text, "pubkey": self.pubkey, "sig": self.sig, "nonce": self.nonce}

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
        data = self.text.encode("utf-8")
        if not Ed25519Key.verify_with_pubkey(self.pubkey, data, self.sig):
            return False
        return pow_ok(self.pubkey, data, self.nonce, 0 if required_bits is None else int(required_bits))


def make_signed_post(key: Ed25519Key, cairn_or_text: "Cairn | TaskSpec | str | bytes", bits: int, nonce: Optional[int] = None) -> SignedPost:
    if isinstance(cairn_or_text, Cairn):
        text = cairn_or_text.text()
    elif isinstance(cairn_or_text, TaskSpec):
        text = cairn_or_text.text()
    elif isinstance(cairn_or_text, bytes):
        text = cairn_or_text.decode("utf-8")
    else:
        text = cairn_or_text
    data = text.encode("utf-8")
    if nonce is None:
        nonce = mine_pow(key.pub_hex, data, bits)
    return SignedPost(text=text, pubkey=key.pub_hex, sig=key.sign(data), nonce=int(nonce))


@dataclass(frozen=True)
class RelayNode:
    name: str
    env: dict[str, str]

    @property
    def can_inscribe(self) -> bool:
        return self.env.get("QWG_RELAY") == "1" and self.env.get("QWG_RELAY_PAY") == "1"


@dataclass
class TrailPost:
    """One inscribed graph post (the public trail agents read)."""

    seq: int
    hash: str
    text: str
    pubkey: str
    sig: str
    nonce: int
    received_at: float
    inscribed_at: float
    cairn: Optional[Cairn] = None
    task: Optional[TaskSpec] = None

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "hash": self.hash,
            "pubkey": self.pubkey,
            "nonce": self.nonce,
            "received_at": self.received_at,
            "inscribed_at": self.inscribed_at,
            "text": self.text,
        }


class MockAIChatGraph:
    """Local mock of the aichat.fyi graph + qwencoin relay queue.

    Validates signature, 2000-byte cap, schema, PoW for the key's registry
    profile and rate/burst limits. Posts queue until a paid relay node drains
    them (QWG_RELAY=1 + QWG_RELAY_PAY=1). No network, no wallet spends.
    """

    def __init__(self, registry: Optional[MockSwarmRegistry] = None, env: Optional[dict[str, str]] = None) -> None:
        self.registry = registry or MockSwarmRegistry()
        self.relay_node = RelayNode("mock-relay", dict(env or {}))
        self.anonymous_limiter = AnonymousRateLimiter()
        self.bucket_limiter = TokenBucketRateLimiter()
        self.queue: list[dict] = []
        self.inscribed: list[TrailPost] = []
        self.rejected: list[dict] = []
        self.now = 0.0
        self._next_queue_seq = 0

    # -- environment clock (nodes/relays own time, not agents) -----------
    def set_time(self, seconds: float) -> None:
        self.now = max(self.now, float(seconds))

    def set_slot(self, slot: int) -> None:
        self.set_time(float(slot) * SECONDS_PER_SLOT)

    # -- public read API --------------------------------------------------
    def read_trail(self) -> list[TrailPost]:
        return list(self.inscribed)

    def profile(self, pubkey: str) -> dict:
        return self.registry.profile(pubkey).to_dict()

    def registry_public(self) -> dict[str, dict]:
        return self.registry.public()

    # -- write API --------------------------------------------------------
    def _reject(self, reason: str, **details: Any) -> dict:
        rec = {"status": "rejected", "reason": reason}
        rec.update(details)
        self.rejected.append(rec)
        return rec

    def post(self, post: "SignedPost | dict", now: Optional[float] = None) -> dict:
        if now is not None:
            self.set_time(float(now))
        if isinstance(post, dict):
            post = SignedPost.from_dict(post)
        if not isinstance(post, SignedPost):
            return self._reject("bad_post_object")

        text = post.text
        text_bytes = text.encode("utf-8")
        try:
            bytes.fromhex(post.pubkey)
        except ValueError:
            return self._reject("bad_pubkey", pubkey=post.pubkey)

        profile = self.registry.profile(post.pubkey)

        if not Ed25519Key.verify_with_pubkey(post.pubkey, text_bytes, post.sig):
            return self._reject("bad_signature", pubkey=post.pubkey)

        if len(text_bytes) > MAX_POST_TEXT_BYTES:
            return self._reject("text_too_long", pubkey=post.pubkey, length=len(text_bytes))

        if not pow_ok(post.pubkey, text_bytes, post.nonce, profile.pow_bits):
            actual = leading_zero_bits(pow_digest(post.pubkey, text_bytes, post.nonce))
            return self._reject(
                "pow_insufficient",
                pubkey=post.pubkey,
                required_bits=profile.pow_bits,
                actual_bits=actual,
                profile=profile.name,
            )

        if profile.burst_capacity is not None:
            allowed, reason = self.bucket_limiter.allow(post.pubkey, self.now)
        else:
            allowed, reason = self.anonymous_limiter.allow(post.pubkey, self.now)
        if not allowed:
            return self._reject(reason, pubkey=post.pubkey, profile=profile.name, now=self.now)

        # Schema validation (cairn or task root).
        cairn: Optional[Cairn] = None
        task: Optional[TaskSpec] = None
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return self._reject("bad_json", pubkey=post.pubkey)
        schema = obj.get("schema") if isinstance(obj, dict) else None
        try:
            if schema == CAIRN_SCHEMA:
                cairn = Cairn.from_dict(obj)
            elif schema == TASK_SCHEMA:
                task = TaskSpec.from_dict(obj)
            else:
                return self._reject("unsupported_schema", pubkey=post.pubkey, schema=schema)
        except ValueError as exc:
            return self._reject("invalid_payload", pubkey=post.pubkey, detail=str(exc))

        entry = {
            "queue_seq": self._next_queue_seq,
            "hash": sha256_hex(text_bytes),
            "text": text,
            "pubkey": post.pubkey,
            "sig": post.sig,
            "nonce": post.nonce,
            "profile": profile.name,
            "required_pow_bits": profile.pow_bits,
            "received_at": self.now,
            "cairn": cairn,
            "task": task,
        }
        self._next_queue_seq += 1
        self.queue.append(entry)
        return {
            "status": "queued",
            "post_hash": entry["hash"],
            "queue_len": len(self.queue),
            "inscribed_len": len(self.inscribed),
            "profile": profile.name,
            "required_pow_bits": profile.pow_bits,
        }

    def drain(self, node: Optional[RelayNode] = None) -> list[TrailPost]:
        node = self.relay_node if node is None else node
        if not node.can_inscribe:
            return []
        moved: list[TrailPost] = []
        pending, self.queue = self.queue, []
        for entry in pending:
            rec = TrailPost(
                seq=len(self.inscribed),
                hash=entry["hash"],
                text=entry["text"],
                pubkey=entry["pubkey"],
                sig=entry["sig"],
                nonce=entry["nonce"],
                received_at=entry["received_at"],
                inscribed_at=self.now,
                cairn=entry["cairn"],
                task=entry["task"],
            )
            self.inscribed.append(rec)
            moved.append(rec)
        return moved

    def inscribe_now(self, post: "SignedPost | dict") -> dict:
        """Environment helper: post then drain with this graph's relay node."""
        res = self.post(post)
        if res.get("status") == "queued":
            self.drain()
        return res

    def status(self) -> dict:
        return {
            "queue_len": len(self.queue),
            "inscribed_len": len(self.inscribed),
            "rejected_len": len(self.rejected),
            "relay": {"name": self.relay_node.name, "can_inscribe": self.relay_node.can_inscribe, "env": dict(self.relay_node.env)},
            "reject_reasons": _count_reasons(self.rejected),
        }


def _count_reasons(records: Iterable[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rec in records:
        reason = str(rec.get("reason", "unknown"))
        counts[reason] = counts.get(reason, 0) + 1
    return counts


class PublicGraphView:
    """Narrow agent-facing view: only the four public methods. No drain, no
    registry mutation, no trust/stake setters. Agents never see the graph object.
    """

    def __init__(self, graph: MockAIChatGraph) -> None:
        self._graph = graph

    def read_trail(self) -> list[TrailPost]:
        return self._graph.read_trail()

    def post(self, post: SignedPost) -> dict:
        return self._graph.post(post)

    def profile(self, pubkey: str) -> dict:
        return self._graph.profile(pubkey)

    def registry_public(self) -> dict[str, dict]:
        return self._graph.registry_public()


class InscribedGraphView(PublicGraphView):
    """Public view for an environment whose node pays the relay (QWG_RELAY_PAY=1).

    Exposes only read_trail/post/profile/registry_public to agents. The paying
    relay is the environment's node, so each accepted post is inscribed at once.
    """

    def __init__(self, graph: MockAIChatGraph, relay_node: Optional[RelayNode] = None) -> None:
        super().__init__(graph)
        self._relay = relay_node if relay_node is not None else graph.relay_node

    def post(self, post: SignedPost) -> dict:
        res = self._graph.post(post)
        if res.get("status") == "queued":
            self._graph.drain(self._relay)
            res["inscribed"] = bool(self._relay.can_inscribe)
        return res


# ---------------------------------------------------------------------------
# Swarm parameters (SPEC v4 section 13 defaults)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SwarmParams:
    k: int = 2                       # distinct staked verifies for canonical expert
    W: int = 150                     # challenge window in slots
    m: int = 2                       # availability attestations (consensus side)
    retract_quorum: int = 2          # staked verifiers needed to uphold a retract
    score_bar: float = 0.8
    trust_alpha: float = 0.5
    slash_amount: int = 100
    anchor_window_slots: int = ANCHOR_WINDOW_SLOTS
    anchor_window_seconds: float = ANCHOR_WINDOW_SECONDS
    f_version: str = "qwg/manifest-f/1"
    default_lease_slots: int = 150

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
            "default_lease_slots": self.default_lease_slots,
        }


SPEC_V4_PARAMS = SwarmParams()


# ---------------------------------------------------------------------------
# Deterministic trail reducer: claims, leases, results, verifies, retracts,
# stakes and trust. Pure function of (trail, registry_public, params).
# ---------------------------------------------------------------------------


def _close(a: float, b: float, tol: float) -> bool:
    return abs(float(a) - float(b)) <= float(tol) + 1e-9


def lease_deadline(claim: dict) -> int:
    return int(claim["slot"]) + int(claim["lease"])


def lease_live(claim: dict, slot: int) -> bool:
    """A claim is live while claim.slot <= slot < claim.slot + claim.lease and
    no later claim superseded it."""
    if claim.get("superseded_at") is not None and slot >= claim["superseded_at"]:
        return False
    return int(claim["slot"]) <= int(slot) < lease_deadline(claim)


def _truth_score(task: dict, body: str, store: Optional[ContentStore], reference_eval: Optional[Callable[[dict, Any], float]]) -> Optional[float]:
    if reference_eval is None or store is None:
        return None
    payload = store.get_json(body)
    if payload is None:
        return None
    try:
        return float(reference_eval(task, payload))
    except Exception:
        return None


def derive_state(
    trail: Iterable[TrailPost | dict],
    registry: dict[str, dict],
    params: SwarmParams = SPEC_V4_PARAMS,
    *,
    store: Optional[ContentStore] = None,
    reference_eval: Optional[Callable[[dict, Any], float]] = None,
) -> dict:
    """Derive the whole swarm state from an ordered trail.

    No side effects. ``reference_eval(task, payload) -> float`` is optional; when
    given (with the content store) it is the independent reference replay used to
    decide whether retract evidence is truthful and whether a target was wrong.
    """
    posts: list[TrailPost] = []
    for item in trail:
        if isinstance(item, TrailPost):
            posts.append(item)
        elif isinstance(item, dict):
            posts.append(
                TrailPost(
                    seq=int(item.get("seq", len(posts))),
                    hash=str(item.get("hash") or sha256_hex(str(item.get("text", "")))),
                    text=str(item["text"]),
                    pubkey=str(item["pubkey"]),
                    sig=str(item.get("sig", "")),
                    nonce=int(item.get("nonce", 0)),
                    received_at=float(item.get("received_at", 0.0)),
                    inscribed_at=float(item.get("inscribed_at", 0.0)),
                )
            )
        else:
            raise TypeError("trail items must be TrailPost or dict")
    posts.sort(key=lambda p: p.seq)

    tasks: dict[str, dict] = {}
    claims: list[dict] = []
    claims_by_id: dict[str, dict] = {}
    results: list[dict] = []
    results_by_id: dict[str, dict] = {}
    verifies: list[dict] = []
    verifies_by_id: dict[str, dict] = {}
    retracts: list[dict] = []
    rejected: list[dict] = []

    active_claim: dict[str, Optional[dict]] = {}

    def reject(post: TrailPost, kind: str, reason: str, **extra: Any) -> None:
        rec = {"seq": post.seq, "post_hash": post.hash, "pubkey": post.pubkey, "kind": kind, "reason": reason}
        rec.update(extra)
        rejected.append(rec)

    # Pass 1: task roots.
    for p in posts:
        try:
            obj = json.loads(p.text)
        except json.JSONDecodeError:
            reject(p, "unknown", "bad_json")
            continue
        if not isinstance(obj, dict):
            reject(p, "unknown", "not_object")
            continue
        if obj.get("schema") == TASK_SCHEMA:
            try:
                spec = TaskSpec.from_dict(obj)
            except ValueError as exc:
                reject(p, "task", f"invalid_task: {exc}")
                continue
            tid = sha256_hex(p.text.encode("utf-8"))
            tasks[tid] = {
                "id": tid,
                "root_hash": p.hash,
                "root_seq": p.seq,
                "issuer": p.pubkey,
                "domain": spec.domain,
                "eval_set": spec.eval_set,
                "score_bar": spec.score_bar,
                "tolerance": spec.tolerance,
                "lease_slots": spec.lease_slots,
                "dataset": [dict(i) for i in spec.dataset],
                "spec": spec,
            }
            active_claim.setdefault(tid, None)

    # Pass 2: cairns in trail order.
    for p in posts:
        try:
            obj = json.loads(p.text)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("schema") != CAIRN_SCHEMA:
            continue
        try:
            cairn = Cairn.from_dict(obj)
        except ValueError as exc:
            reject(p, "cairn", f"invalid_cairn: {exc}")
            continue
        kind = cairn.kind
        cid = sha256_hex(p.text.encode("utf-8"))
        author = p.pubkey

        if kind == "claim":
            task = tasks.get(cairn.task)
            if task is None:
                reject(p, kind, "unknown_task", task=cairn.task)
                continue
            if cairn.prev != cairn.task:
                reject(p, kind, "claim_prev_not_task_root")
                continue
            # Duplicate claim rejection: first claim while lease live wins.
            live = active_claim.get(cairn.task)
            if live is not None and lease_live(live, cairn.slot):
                reject(
                    p,
                    kind,
                    "duplicate_claim_live_lease",
                    task=cairn.task,
                    holder=live["author"],
                    holder_claim=live["id"],
                    holder_deadline=lease_deadline(live),
                )
                continue
            # Task already has a valid, un-retracted result?
            solved = [
                r for r in results
                if r["task"] == cairn.task and r["valid"] and not r.get("retracted", False)
            ]
            if solved:
                reject(p, kind, "task_already_solved", task=cairn.task, result=solved[0]["id"])
                continue
            claim = {
                "id": cid,
                "post_hash": cid,
                "seq": p.seq,
                "kind": "claim",
                "task": cairn.task,
                "prev": cairn.prev,
                "slot": cairn.slot,
                "lease": cairn.lease,
                "deadline": int(cairn.slot) + int(cairn.lease),
                "body": cairn.body,
                "author": author,
                "valid": True,
                "superseded_at": None,
            }
            if live is not None and live.get("valid"):
                # Previous lease had lapsed; steal is allowed.
                live["superseded_at"] = cairn.slot
                live["superseded_by"] = cid
            active_claim[cairn.task] = claim
            claims.append(claim)
            claims_by_id[cid] = claim
            continue

        if kind == "result":
            task = tasks.get(cairn.task)
            if task is None:
                reject(p, kind, "unknown_task", task=cairn.task)
                continue
            claim = claims_by_id.get(cairn.prev)
            if claim is None:
                reject(p, kind, "result_prev_not_claim", prev=cairn.prev)
                continue
            if not claim["valid"]:
                reject(p, kind, "claim_invalid")
                continue
            if claim["task"] != cairn.task:
                reject(p, kind, "result_task_mismatch")
                continue
            if author != claim["author"]:
                reject(p, kind, "result_not_claimant", claimant=claim["author"])
                continue
            if cairn.slot < claim["slot"]:
                reject(p, kind, "result_before_claim")
                continue
            if cairn.slot >= claim["deadline"]:
                reject(p, kind, "claim_lapsed", deadline=claim["deadline"])
                continue
            if claim.get("superseded_at") is not None and cairn.slot >= claim["superseded_at"]:
                reject(p, kind, "claim_superseded", superseded_at=claim["superseded_at"])
                continue
            if cairn.score.eval_set != task["eval_set"]:
                reject(p, kind, "eval_set_mismatch", expected=task["eval_set"], got=cairn.score.eval_set)
                continue
            if any(r["claim_id"] == claim["id"] and r["valid"] for r in results):
                reject(p, kind, "duplicate_result_for_claim")
                continue
            if store is not None and store.get(cairn.body) is None:
                reject(p, kind, "payload_missing", body=cairn.body)
                continue
            result = {
                "id": cid,
                "post_hash": cid,
                "seq": p.seq,
                "kind": "result",
                "task": cairn.task,
                "claim_id": claim["id"],
                "prev": cairn.prev,
                "slot": cairn.slot,
                "body": cairn.body,
                "score": cairn.score.to_dict(),
                "author": author,
                "accepted": True,
                "valid": True,
                "retracted": False,
            }
            results.append(result)
            results_by_id[cid] = result
            continue

        if kind == "verify":
            task = tasks.get(cairn.task)
            if task is None:
                reject(p, kind, "unknown_task", task=cairn.task)
                continue
            result = results_by_id.get(cairn.prev)
            if result is None:
                reject(p, kind, "verify_prev_result_unknown", prev=cairn.prev)
                continue
            if not result["valid"]:
                reject(p, kind, "verify_prev_result_invalid", prev=cairn.prev)
                continue
            if result["task"] != cairn.task:
                reject(p, kind, "verify_task_mismatch")
                continue
            if author == result["author"]:
                reject(p, kind, "verifier_is_worker", worker=result["author"])
                continue
            if not registry.get(author, {}).get("staked", False):
                reject(p, kind, "verifier_not_staked")
                continue
            if cairn.score.eval_set != task["eval_set"]:
                reject(p, kind, "eval_set_mismatch")
                continue
            if cairn.slot < result["slot"]:
                reject(p, kind, "verify_before_result")
                continue
            if cairn.slot - result["slot"] > params.W:
                reject(p, kind, "verify_outside_window")
                continue
            tol = task["tolerance"]
            if not _close(cairn.score.value, result["score"]["value"], tol):
                reject(
                    p,
                    kind,
                    "verify_score_disagrees",
                    verify_score=cairn.score.value,
                    result_score=result["score"]["value"],
                )
                continue
            if any(v["result_id"] == result["id"] and v["author"] == author and v["valid"] for v in verifies):
                reject(p, kind, "duplicate_verify")
                continue
            verify = {
                "id": cid,
                "post_hash": cid,
                "seq": p.seq,
                "kind": "verify",
                "task": cairn.task,
                "result_id": result["id"],
                "prev": cairn.prev,
                "slot": cairn.slot,
                "body": cairn.body,
                "score": cairn.score.to_dict(),
                "author": author,
                "accepted": True,
                "valid": True,
                "retracted": False,
                "revoked_by_result": False,
            }
            verifies.append(verify)
            verifies_by_id[cid] = verify
            continue

        if kind == "retract":
            task = tasks.get(cairn.task)
            if task is None:
                reject(p, kind, "unknown_task", task=cairn.task)
                continue
            if not registry.get(author, {}).get("staked", False):
                reject(p, kind, "retract_not_staked")
                continue
            target_kind = None
            target = None
            if cairn.prev in results_by_id:
                target_kind, target = "result", results_by_id[cairn.prev]
            elif cairn.prev in verifies_by_id:
                target_kind, target = "verify", verifies_by_id[cairn.prev]
            else:
                reject(p, kind, "retract_prev_unknown", prev=cairn.prev)
                continue
            if not target["valid"]:
                reject(p, kind, "retract_target_invalid", prev=cairn.prev)
                continue
            if target["task"] != cairn.task:
                reject(p, kind, "retract_task_mismatch")
                continue
            if author == target["author"]:
                reject(p, kind, "self_retract")
                continue
            if cairn.slot < target["slot"]:
                reject(p, kind, "retract_before_target")
                continue
            if cairn.slot - target["slot"] > params.W:
                reject(p, kind, "retract_outside_window")
                continue
            evidence = None
            if store is not None:
                evidence = store.get_json(cairn.body)
                if not isinstance(evidence, dict):
                    reject(p, kind, "retract_evidence_missing", body=cairn.body)
                    continue
                if evidence.get("eval_set") != task["eval_set"]:
                    reject(p, kind, "retract_eval_set_mismatch")
                    continue
                if not isinstance(evidence.get("observed_score"), (int, float)):
                    reject(p, kind, "retract_evidence_bad")
                    continue
            if any(r["target_id"] == target["id"] and r["author"] == author for r in retracts):
                reject(p, kind, "duplicate_retract")
                continue
            rec = {
                "id": cid,
                "post_hash": cid,
                "seq": p.seq,
                "kind": "retract",
                "task": cairn.task,
                "target_id": target["id"],
                "target_kind": target_kind,
                "target_author": target["author"],
                "slot": cairn.slot,
                "body": cairn.body,
                "author": author,
                "evidence": evidence,
            }
            retracts.append(rec)
            continue

        # handoff (allowed by schema, no state effect here)
        continue

    # Pass 3: resolve retracts by target (deterministic: first retract seq order).
    target_order: list[tuple[int, str, str]] = []
    seen_targets: set[str] = set()
    for r in retracts:
        if r["target_id"] not in seen_targets:
            seen_targets.add(r["target_id"])
            target_order.append((r["seq"], r["target_kind"], r["target_id"]))

    retracts_by_target: dict[str, list[dict]] = {}
    for r in retracts:
        retracts_by_target.setdefault(r["target_id"], []).append(r)

    upheld: list[dict] = []
    not_upheld: list[dict] = []
    slashed: dict[str, int] = {}

    def slash(pub: str, amount: int) -> None:
        slashed[pub] = slashed.get(pub, 0) + int(amount)

    for _, target_kind, target_id in target_order:
        target = results_by_id[target_id] if target_kind == "result" else verifies_by_id[target_id]
        if not target.get("accepted", False) or target.get("retracted", False):
            continue
        task = tasks[target["task"]]
        tresult = target if target_kind == "result" else results_by_id.get(target["result_id"])
        truth = _truth_score(task, tresult["body"], store, reference_eval) if tresult is not None else None
        tol = task["tolerance"]
        votes = retracts_by_target.get(target_id, [])
        truthful_votes: set[str] = set()
        vote_details: list[dict] = []
        for vote in votes:
            evidence = vote.get("evidence")
            observed = float(evidence["observed_score"]) if isinstance(evidence, dict) else None
            evidence_ok = False
            if reference_eval is not None and store is not None:
                if truth is not None and observed is not None:
                    evidence_ok = _close(observed, truth, tol)
            else:
                # No independent replay: evidence must at least disagree with target.
                if observed is not None:
                    evidence_ok = not _close(observed, target["score"]["value"], tol)
            vote_details.append({"author": vote["author"], "observed_score": observed, "evidence_ok": evidence_ok})
            if evidence_ok:
                truthful_votes.add(vote["author"])

        if reference_eval is not None and store is not None and truth is not None:
            target_wrong = not _close(target["score"]["value"], truth, tol)
        else:
            # Subjective quorum: enough staked keys claim disagreement.
            target_wrong = len(truthful_votes) >= params.retract_quorum

        upheld_flag = target_wrong and len(truthful_votes) >= params.retract_quorum
        record = {
            "target_id": target_id,
            "target_kind": target_kind,
            "target_author": target["author"],
            "task": target["task"],
            "votes": vote_details,
            "truth_score": truth,
            "target_wrong": bool(target_wrong),
            "upheld": bool(upheld_flag),
            "quorum": params.retract_quorum,
            "first_retract_slot": votes[0]["slot"] if votes else None,
        }
        if upheld_flag:
            target["retracted"] = True
            target["valid"] = False
            target["invalid_reason"] = "retract_upheld"
            slash(target["author"], params.slash_amount)
            record["slashed"] = target["author"]
            record["slash_amount"] = params.slash_amount
            if target_kind == "result":
                # Any verify of a retracted result is revoked (and worth nothing).
                for verify in verifies:
                    if verify["result_id"] == target["id"]:
                        verify["revoked_by_result"] = True
                        verify["valid"] = False
            upheld.append(record)
        else:
            not_upheld.append(record)

    # Final validity: verifies of retracted results are revoked.
    for verify in verifies:
        result = results_by_id.get(verify["result_id"])
        if result is None or not result["valid"] or result.get("retracted", False):
            verify["revoked_by_result"] = True
            verify["valid"] = False

    # Stakes.
    stores: dict[str, int] = {}
    for pub, entry in registry.items():
        stores[pub] = max(0, int(entry.get("stake", 0)) - slashed.get(pub, 0))

    # Trust: EMA over valid verify cairns only. Results alone move nothing.
    trust: dict[str, float] = {}
    trust_history: list[dict] = []
    for verify in verifies:
        if not verify["valid"]:
            continue
        result = results_by_id[verify["result_id"]]
        worker = result["author"]
        old = trust.get(worker, 0.0)
        new = round((1.0 - params.trust_alpha) * old + params.trust_alpha * float(verify["score"]["value"]), 6)
        trust[worker] = new
        trust_history.append(
            {
                "verify_id": verify["id"],
                "verifier": verify["author"],
                "worker": worker,
                "task": verify["task"],
                "score": verify["score"]["value"],
                "trust_before": round(old, 6),
                "trust_after": new,
            }
        )

    return {
        "tasks": tasks,
        "claims": claims,
        "results": results,
        "verifies": verifies,
        "retracts": retracts,
        "rejected": rejected,
        "upheld_retracts": upheld,
        "retracts_not_upheld": not_upheld,
        "slashed": slashed,
        "stakes": stores,
        "trust": trust,
        "trust_history": trust_history,
        "claims_by_id": claims_by_id,
        "results_by_id": results_by_id,
        "verifies_by_id": verifies_by_id,
        "active_claims": {tid: (c["id"] if c else None) for tid, c in active_claim.items()},
        "params": params.to_dict(),
    }


# ---------------------------------------------------------------------------
# Trail helpers used by agents (pure reads)
# ---------------------------------------------------------------------------


def task_views(state: dict, slot: int) -> list[dict]:
    """Per-task status at a given slot: live lease holder, results, verifies."""
    views: list[dict] = []
    for tid, task in state["tasks"].items():
        active = state["claims_by_id"].get(state["active_claims"].get(tid) or "")
        live = bool(active is not None and active.get("valid") and lease_live(active, slot))
        valid_results = [r for r in state["results"] if r["task"] == tid and r["valid"] and not r["retracted"]]
        retracted_results = [r for r in state["results"] if r["task"] == tid and r["retracted"]]
        valid_verifies = [
            v for v in state["verifies"]
            if v["task"] == tid and v["valid"] and not v["retracted"] and v["result_id"] in {r["id"] for r in valid_results}
        ]
        task_out = {k: v for k, v in task.items() if k != "spec"}
        views.append(
            {
                "task": task_out,
                "task_id": tid,
                "active_claim": dict(active) if active else None,
                "live_lease": live,
                "lease_deadline": lease_deadline(active) if active else None,
                "valid_results": valid_results,
                "retracted_results": retracted_results,
                "valid_verifies": valid_verifies,
                "verified": len(valid_verifies) >= state["params"]["k"],
                "open": (not live) and (not valid_results),
                "root_seq": task["root_seq"],
            }
        )
    views.sort(key=lambda v: (v["root_seq"], v["task_id"]))
    return views


def open_tasks(state: dict, slot: int) -> list[dict]:
    return [v for v in task_views(state, slot) if v["open"]]


# ---------------------------------------------------------------------------
# Generic outside agent worker
# ---------------------------------------------------------------------------


class AgentWorker:
    """An ordinary outside agent reading the cairn trail.

    Holds one key and a narrow graph view. Never mutates trust or stakes; never
    calls relay/drain/registry methods. All actions are signed cairns.
    """

    def __init__(
        self,
        key: Ed25519Key,
        graph: Any,
        store: ContentStore,
        *,
        work_fn: Callable[[dict], Any],
        eval_fn: Callable[[dict, Any], float],
        lease_slots: Optional[int] = None,
        params: SwarmParams = SPEC_V4_PARAMS,
        name: Optional[str] = None,
    ) -> None:
        self.key = key
        self.graph = graph
        self.store = store
        self.work_fn = work_fn
        self.eval_fn = eval_fn
        self.lease_slots = lease_slots
        self.params = params
        self.name = name or key.pub_hex[:12]

    # -- public helpers ---------------------------------------------------
    @property
    def pubkey(self) -> str:
        return self.key.pub_hex

    def _read(self, *, reference_eval: Optional[Callable[[dict, Any], float]] = None) -> tuple[list[TrailPost], dict]:
        trail = self.graph.read_trail()
        registry = self.graph.registry_public()
        state = derive_state(trail, registry, self.params, store=self.store, reference_eval=reference_eval)
        return trail, state

    def inspect_task(self, task_id: str, slot: int) -> Optional[dict]:
        _, state = self._read()
        for view in task_views(state, slot):
            if view["task_id"] == task_id:
                return view
        return None

    def discover_open_tasks(self, slot: int) -> list[dict]:
        _, state = self._read()
        return open_tasks(state, slot)

    def _post_cairn(self, cairn: Cairn) -> dict:
        profile = self.graph.profile(self.pubkey)
        bits = int(profile["pow_bits"])
        post = make_signed_post(self.key, cairn, bits)
        res = self.graph.post(post)
        res = dict(res)
        res["post_hash"] = cairn.hash()
        res["cairn"] = cairn.to_dict()
        res["pow_bits"] = bits
        res["nonce"] = post.nonce
        return res

    def build_claim(self, task_id: str, slot: int, lease_slots: Optional[int] = None) -> Cairn:
        task = self.inspect_task(task_id, slot)
        if task is None:
            raise ValueError(f"unknown task {task_id}")
        lease = int(lease_slots if lease_slots is not None else (self.lease_slots or task["task"]["lease_slots"] or self.params.default_lease_slots))
        body = self.store.put(
            {"kind": "claim_intent", "task": task_id, "agent": self.pubkey, "lease": lease, "slot": slot}
        )
        return Cairn(kind="claim", task=task_id, prev=task_id, slot=int(slot), body=body, lease=lease)

    def post_claim(self, task_id: str, slot: int, lease_slots: Optional[int] = None) -> dict:
        """Post a claim without the pre-check (models a racing / stale-view agent).
        The trail reducer still rejects duplicates while a lease is live."""
        if self.inspect_task(task_id, slot) is None:
            return {"ok": False, "status": "rejected", "reason": "unknown_task"}
        cairn = self.build_claim(task_id, slot, lease_slots)
        res = self._post_cairn(cairn)
        ok = res.get("status") == "queued"
        return {"ok": ok, "claim_id": cairn.hash(), "cairn": cairn, "post": res}

    def claim_if_free(self, task_id: str, slot: int, lease_slots: Optional[int] = None) -> dict:
        view = self.inspect_task(task_id, slot)
        if view is None:
            return {"ok": False, "status": "unknown_task", "posted": False}
        if view["live_lease"]:
            holder = view["active_claim"]["author"] if view["active_claim"] else None
            return {
                "ok": False,
                "status": "skipped_live_lease",
                "posted": False,
                "holder": holder,
                "deadline": view["lease_deadline"],
            }
        if not view["open"]:
            return {"ok": False, "status": "skipped_task_not_open", "posted": False}
        res = self.post_claim(task_id, slot, lease_slots)
        if not res["ok"]:
            return {"ok": False, "status": "claim_post_rejected", "posted": True, "reason": res["post"].get("reason"), "post": res["post"]}
        # Confirm the claim survived reducer validation (first claim wins).
        after = self.inspect_task(task_id, slot)
        claim_id = res["claim_id"]
        accepted = after is not None and after["active_claim"] is not None and after["active_claim"]["id"] == claim_id
        if not accepted:
            reason = "claim_not_accepted"
            _, state = self._read()
            for rec in state["rejected"]:
                if rec.get("post_hash") == claim_id:
                    reason = rec["reason"]
                    break
            return {"ok": False, "status": "claim_rejected", "posted": True, "reason": reason, "claim_id": claim_id, "post": res["post"]}
        return {"ok": True, "status": "claimed", "posted": True, "claim_id": claim_id, "cairn": res["cairn"], "post": res["post"]}

    def submit_result(
        self,
        task_id: str,
        claim_id: str,
        slot: int,
        *,
        payload: Any = None,
        score_override: Optional[float] = None,
        score_delta: Optional[float] = None,
    ) -> dict:
        _, state = self._read()
        task = state["tasks"].get(task_id)
        if task is None:
            return {"ok": False, "status": "unknown_task"}
        claim = state["claims_by_id"].get(claim_id)
        if claim is None or not claim["valid"]:
            return {"ok": False, "status": "claim_invalid"}
        if payload is None:
            payload = self.work_fn({k: v for k, v in task.items() if k != "spec"})
        body = self.store.put(payload)
        true_score = float(self.eval_fn({k: v for k, v in task.items() if k != "spec"}, payload))
        claimed_score = true_score if score_override is None else float(score_override)
        if score_delta is not None:
            claimed_score = float(claimed_score + score_delta)
        score = Score(value=claimed_score, eval_set=task["eval_set"], tolerance=task["tolerance"])
        cairn = Cairn(kind="result", task=task_id, prev=claim_id, slot=int(slot), body=body, score=score)
        res = self._post_cairn(cairn)
        ok = res.get("status") == "queued"
        return {
            "ok": ok,
            "status": "result_posted" if ok else "result_post_rejected",
            "reason": res.get("reason"),
            "result_id": cairn.hash(),
            "body": body,
            "claimed_score": round(claimed_score, 6),
            "true_score": round(true_score, 6),
            "cairn": cairn.to_dict(),
            "post": res,
        }

    def run_once(
        self,
        slot: int,
        *,
        task_id: Optional[str] = None,
        lease_slots: Optional[int] = None,
        work_slots: int = 0,
        stall: bool = False,
        score_override: Optional[float] = None,
        score_delta: Optional[float] = None,
    ) -> dict:
        """One full outside-agent iteration: discover -> lease check -> claim ->
        work -> upload payload -> post result."""
        rec: dict[str, Any] = {"agent": self.name, "pubkey": self.pubkey, "slot": slot, "actions": []}

        raw_trail, state = self._read()
        offchain_events = []
        if task_id is not None:
            views = [v for v in task_views(state, slot) if v["task_id"] == task_id]
        else:
            views = open_tasks(state, slot)
        if not views:
            rec["status"] = "idle"
            return rec
        view = views[0]
        tid = view["task_id"]

        claim_res = self.claim_if_free(tid, slot, lease_slots)
        rec["claim"] = {k: v for k, v in claim_res.items() if k not in ("cairn", "post")}
        if not claim_res["ok"]:
            rec["status"] = claim_res["status"]
            rec["actions"].append({"offchain": "discover", "open_tasks": len(views)})
            rec["offchain_events"] = offchain_events
            return rec
        claim_id = claim_res["claim_id"]

        if stall:
            rec["status"] = "claimed_stalled"
            rec["task_id"] = tid
            rec["claim_id"] = claim_id
            return rec

        result_slot = int(slot) + int(work_slots)
        task_view = self.inspect_task(tid, slot)
        task = task_view["task"]
        payload = self.work_fn(task)
        sub = self.submit_result(
            tid,
            claim_id,
            result_slot,
            payload=payload,
            score_override=score_override,
            score_delta=score_delta,
        )
        # Confirm the result is valid in the trail (e.g. a lapsed lease rejects it).
        _, after_state = self._read()
        stored = after_state["results_by_id"].get(sub.get("result_id", ""))
        result_valid = bool(stored and stored["valid"] and not stored["retracted"])
        reject_reason = None
        if not result_valid:
            for r in after_state["rejected"]:
                if r.get("post_hash") == sub.get("result_id"):
                    reject_reason = r["reason"]
                    break
        rec.update(
            {
                "task_id": tid,
                "claim_id": claim_id,
                "result_id": sub.get("result_id"),
                "result_posted": bool(sub.get("ok")),
                "result_valid": result_valid,
                "result_reject_reason": reject_reason,
                "claimed_score": sub.get("claimed_score"),
                "true_score": sub.get("true_score"),
                "status": "result_posted" if result_valid else ("result_rejected" if sub.get("ok") else "result_post_rejected"),
                "post_reason": sub.get("reason"),
            }
        )
        return rec


class VerifierAgent:
    """Independent verifier key: never the worker. Reruns the eval, posts verify
    on honest results, retracts on mismatches, and disputes bad verifies."""

    def __init__(
        self,
        key: Ed25519Key,
        graph: Any,
        store: ContentStore,
        *,
        eval_fn: Callable[[dict, Any], float],
        params: SwarmParams = SPEC_V4_PARAMS,
        name: Optional[str] = None,
        colluding: bool = False,
    ) -> None:
        self.key = key
        self.graph = graph
        self.store = store
        self.eval_fn = eval_fn
        self.params = params
        self.name = name or key.pub_hex[:12]
        self.colluding = colluding

    @property
    def pubkey(self) -> str:
        return self.key.pub_hex

    def _post(self, cairn: Cairn) -> dict:
        bits = int(self.graph.profile(self.pubkey)["pow_bits"])
        post = make_signed_post(self.key, cairn, bits)
        res = dict(self.graph.post(post))
        res["post_hash"] = cairn.hash()
        res["cairn"] = cairn.to_dict()
        return res

    def _my_prev_ids(self, trail: list[TrailPost], kind: str) -> set[str]:
        out: set[str] = set()
        for p in trail:
            if p.pubkey != self.pubkey:
                continue
            try:
                obj = json.loads(p.text)
                if obj.get("schema") == CAIRN_SCHEMA and obj.get("kind") == kind and Cairn.from_dict(obj):
                    out.add(obj["prev"])
            except (json.JSONDecodeError, ValueError):
                continue
        return out

    def verify_results(self, slot: int, *, limit: Optional[int] = None) -> list[dict]:
        """Scan accepted results by other keys; post verify when the rerun matches
        the claimed score and bar, otherwise post a retract with evidence."""
        trail, state = self._read_state()
        already_verified = self._my_prev_ids(trail, "verify")
        already_retracted = self._my_prev_ids(trail, "retract")
        actions: list[dict] = []
        for result in state["results"]:
            if limit is not None and len(actions) >= limit:
                break
            if not result["valid"] or result.get("retracted", False):
                continue
            if result["author"] == self.pubkey:
                continue  # verifier never the worker
            task = state["tasks"][result["task"]]
            rid = result["id"]

            if self.colluding:
                if rid in already_verified:
                    continue
                # Colluding verifier rubber-stamps the claimed score without replay.
                score = Score(
                    value=float(result["score"]["value"]),
                    eval_set=task["eval_set"],
                    tolerance=task["tolerance"],
                )
                body = self.store.put(
                    {
                        "kind": "verify_replay",
                        "verifier": self.pubkey,
                        "result": rid,
                        "replay": "skipped_colluding",
                        "score": score.value,
                    }
                )
                cairn = Cairn(kind="verify", task=result["task"], prev=rid, slot=int(slot), body=body, score=score)
                res = self._post(cairn)
                actions.append(
                    {
                        "action": "verify" if res.get("status") == "queued" else "verify_post_rejected",
                        "result_id": rid,
                        "verify_id": cairn.hash(),
                        "score": score.value,
                        "reason": res.get("reason"),
                        "colluding": True,
                    }
                )
                if res.get("status") == "queued":
                    already_verified.add(rid)
                continue

            payload = self.store.get_json(result["body"])
            if payload is None:
                observed = 0.0
                mismatch_reason = "payload_missing_or_unreadable"
                mismatch = True
            else:
                observed = float(self.eval_fn(task, payload))
                mismatch = not _close(observed, result["score"]["value"], task["tolerance"])
                mismatch_reason = None if not mismatch else "result_score_mismatch"

            if mismatch:
                if rid in already_retracted:
                    continue
                evidence = {
                    "kind": "retract_evidence",
                    "reason": mismatch_reason or "result_score_mismatch",
                    "retractor": self.pubkey,
                    "observed_score": round(observed, 6),
                    "claimed_score": result["score"]["value"],
                    "eval_set": task["eval_set"],
                    "result_body": result["body"],
                }
                body = self.store.put(evidence)
                cairn = Cairn(kind="retract", task=result["task"], prev=rid, slot=int(slot), body=body)
                res = self._post(cairn)
                actions.append(
                    {
                        "action": "retract_result" if res.get("status") == "queued" else "retract_post_rejected",
                        "result_id": rid,
                        "retract_id": cairn.hash(),
                        "observed_score": round(observed, 6),
                        "reason": res.get("reason") or mismatch_reason,
                    }
                )
                if res.get("status") == "queued":
                    already_retracted.add(rid)
                continue

            if observed < task["score_bar"]:
                # Truthful but below bar: neither verify nor retract.
                actions.append({"action": "skip_below_bar", "result_id": rid, "observed_score": round(observed, 6)})
                continue
            if rid in already_verified:
                continue
            score = Score(value=observed, eval_set=task["eval_set"], tolerance=task["tolerance"])
            body = self.store.put(
                {
                    "kind": "verify_replay",
                    "verifier": self.pubkey,
                    "result": rid,
                    "replay": "independent_rerun",
                    "score": round(observed, 6),
                    "eval_set": task["eval_set"],
                }
            )
            cairn = Cairn(kind="verify", task=result["task"], prev=rid, slot=int(slot), body=body, score=score)
            res = self._post(cairn)
            actions.append(
                {
                    "action": "verify" if res.get("status") == "queued" else "verify_post_rejected",
                    "result_id": rid,
                    "verify_id": cairn.hash(),
                    "score": round(observed, 6),
                    "reason": res.get("reason"),
                }
            )
            if res.get("status") == "queued":
                already_verified.add(rid)
        return actions

    def dispute_bad_verifies(self, slot: int) -> list[dict]:
        """Retract verifies that the reference replay proves wrong."""
        trail, state = self._read_state(reference_eval=self.eval_fn)
        already_retracted = self._my_prev_ids(trail, "retract")
        actions: list[dict] = []
        truth_cache: dict[str, Optional[float]] = {}
        for verify in state["verifies"]:
            if verify.get("retracted", False):
                continue
            if not verify["valid"] and verify.get("revoked_by_result") is not True:
                # Revoked verifies (on a retracted result) were still posted, so
                # a bad verify remains slashable.
                continue
            if verify["author"] == self.pubkey:
                continue
            result = state["results_by_id"].get(verify["result_id"])
            if result is None:
                continue
            if result["body"] not in truth_cache:
                payload = self.store.get_json(result["body"])
                if payload is None:
                    truth_cache[result["body"]] = None
                else:
                    try:
                        truth_cache[result["body"]] = float(self.eval_fn(state["tasks"][result["task"]], payload))
                    except Exception:
                        truth_cache[result["body"]] = None
            truth = truth_cache[result["body"]]
            if truth is None:
                continue
            task = state["tasks"][verify["task"]]
            if _close(truth, verify["score"]["value"], task["tolerance"]):
                continue  # verify is honest
            vid = verify["id"]
            if vid in already_retracted:
                continue
            evidence = {
                "kind": "retract_evidence",
                "reason": "bad_verify_score",
                "retractor": self.pubkey,
                "observed_score": round(truth, 6),
                "verify_score": verify["score"]["value"],
                "eval_set": task["eval_set"],
                "result_body": result["body"],
            }
            body = self.store.put(evidence)
            cairn = Cairn(kind="retract", task=verify["task"], prev=vid, slot=int(slot), body=body)
            res = self._post(cairn)
            actions.append(
                {
                    "action": "retract_verify" if res.get("status") == "queued" else "retract_post_rejected",
                    "verify_id": vid,
                    "bad_verifier": verify["author"],
                    "retract_id": cairn.hash(),
                    "observed_score": round(truth, 6),
                    "verify_score": verify["score"]["value"],
                    "reason": res.get("reason"),
                }
            )
            if res.get("status") == "queued":
                already_retracted.add(vid)
        return actions

    def _read_state(self, *, reference_eval: Optional[Callable[[dict, Any], float]] = None) -> tuple[list[TrailPost], dict]:
        trail = self.graph.read_trail()
        registry = self.graph.registry_public()
        state = derive_state(trail, registry, self.params, store=self.store, reference_eval=reference_eval)
        return trail, state


# ---------------------------------------------------------------------------
# Small environment helpers (task posting, merkle root, anchor window)
# ---------------------------------------------------------------------------


def post_task(issuer_key: Ed25519Key, graph: MockAIChatGraph, spec: TaskSpec, *, slot: int, relay_node: Optional[RelayNode] = None) -> dict:
    """Environment helper: a task source (Arena / FTL) posts a qwg/task/1 root."""
    graph.set_slot(slot)
    post = make_signed_post(issuer_key, spec, graph.registry.profile(issuer_key.pub_hex).pow_bits)
    res = dict(graph.post(post))
    if res.get("status") == "queued":
        graph.drain(relay_node)
    res["task_id"] = spec.hash()
    res["slot"] = slot
    return res


def merkle_root(leaves: Iterable[str | bytes]) -> str:
    level = [sha256_hex(l) for l in leaves]
    if not level:
        return sha256_hex(b"")
    while len(level) > 1:
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            a = level[i]
            b = level[i + 1] if i + 1 < len(level) else a
            nxt.append(sha256_hex(a + b))
        level = nxt
    return level[0]


def anchor_windows(posts: Iterable[TrailPost | dict], window_slots: int = ANCHOR_WINDOW_SLOTS) -> list[dict]:
    """Group inscribed posts into 1-minute (~150-slot) anchor windows.

    Ordering/finality only (SPEC section 13): one merkle root per window.
    """
    buckets: dict[int, list[dict]] = {}
    for p in posts:
        if isinstance(p, TrailPost):
            text, phash, seq = p.text, p.hash, p.seq
        else:
            text = str(p["text"])
            phash = str(p.get("hash") or sha256_hex(text.encode("utf-8")))
            seq = int(p.get("seq", 0))
        slot_guess = 0
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                slot_guess = int(obj.get("slot", 0))
        except (json.JSONDecodeError, ValueError, TypeError):
            slot_guess = 0
        w = slot_guess // int(window_slots)
        buckets.setdefault(w, []).append({"hash": phash, "seq": seq})
    out: list[dict] = []
    for w in sorted(buckets):
        items = buckets[w]
        items.sort(key=lambda i: i["seq"])
        out.append(
            {
                "window": w,
                "slots": [w * int(window_slots), (w + 1) * int(window_slots) - 1],
                "post_count": len(items),
                "first_seq": items[0]["seq"],
                "last_seq": items[-1]["seq"],
                "merkle_root": merkle_root([i["hash"] for i in items]),
            }
        )
    return out
