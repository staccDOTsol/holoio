"""qwg/cairn/1 coordination markers on the aichat graph (SPEC §12).

Cairns are signed graph posts whose text is one canonical JSON object:

    {"schema": "qwg/cairn/1", "kind": ..., "task": ..., "prev": ..., "slot": ...,
     "body": ..., "lease"?: int, "score"?: {"value": float, "eval_set": hex64}}

Kinds: claim | result | verify | handoff | retract.

Flow (SPEC §12):
  task (content-addressed spec) -> claim (lease) -> result -> verify (different
  key, staked) -> trust update.  Only verify cairns move trust and feed training.
  A wrong verify that is disproved gets a retract, rolls the verify back out of
  the trust EMA and slashes the verifier's stake.  A result with no verify counts
  for nothing.

Off-chain hot path: events are recorded off-chain and anchored once per window by
one ``handoff`` cairn holding a merkle root of the batch; disputes open the batch
with merkle proofs.

Rate limit / relay mock (aichat graph settings as read 2026-12-17):
  * 2 posts per key per 30 min (1800 s) window, 2000-byte text cap
  * PoW per post: 20 bits default, 14 bits if staked (MIN_STAKE = 100)
  * relay queue holds posts until a node with coins AND QWG_RELAY_PAY=1 inscribes

This module is the local, deterministic mock of that bus.  No live posts,
inscriptions or wallet spends are ever made here.

Python API: KeyPair / key_from_seed, make_cairn / validate_cairn_schema,
make_post / verify_post, ContentStore, StakeLedger, MockAichatGraph, RelayNode,
CairnAgent, EventBatcher, TrailValidator, validate_trail, merkle_root/proof,
payload helpers (claim_payload, result_payload, verify_payload, dispute_payload).

CLI:
    python -m swarm.cairn selftest
    python -m swarm.cairn validate <trail.json>
    python -m swarm.cairn relay-state
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import struct
import time
from typing import Any, Callable, Iterable, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
CAIRN_SCHEMA = "qwg/cairn/1"
TASK_SCHEMA = "qwg/task/1"
STREAM_SCHEMA = "qwg/stream/1"
EVALSET_SCHEMA = "qwg/evalset/1"
BATCH_SCHEMA = "qwg/cairn-batch/1"
CLAIM_PAYLOAD_SCHEMA = "qwg/claim-payload/1"
RESULT_PAYLOAD_SCHEMA = "qwg/result-payload/1"
VERIFY_PAYLOAD_SCHEMA = "qwg/verify-payload/1"
DISPUTE_PAYLOAD_SCHEMA = "qwg/dispute-payload/1"

KINDS = ("claim", "result", "verify", "handoff", "retract")
DEFAULT_POW_BITS = 20
STAKED_POW_BITS = 14
MIN_STAKE = 100
SLASH_AMOUNT = 100
MAX_POST_BYTES = 2000
POST_WINDOW_SECONDS = 1800
MAX_POSTS_PER_WINDOW = 2
NONCE_LIMIT = 2**64

HEX64 = set("0123456789abcdef")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class CairnError(Exception):
    """Base error for cairn coordination."""


class SchemaError(CairnError):
    """Malformed cairn / envelope / payload / spec."""


class SignatureError(CairnError):
    """Ed25519 signature check failed."""


class PowError(CairnError):
    """Proof-of-work check or mining failed."""


# ---------------------------------------------------------------------------
# Canonical JSON / hashing
# ---------------------------------------------------------------------------
def canonical_json(obj: Any) -> bytes:
    """Canonical JSON: sorted keys, compact separators, raw UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def sha256_hex(data: bytes) -> str:
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("sha256_hex expects bytes")
    return hashlib.sha256(bytes(data)).hexdigest()


def content_hash(obj: Any) -> str:
    """Content address of a JSON object (canonical JSON sha256)."""
    return sha256_hex(canonical_json(obj))


def is_hex64(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in HEX64 for ch in value)
    )


def is_hex128(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 128
        and all(ch in HEX64 for ch in value)
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# Ed25519 keys
# ---------------------------------------------------------------------------
def _private_from_seed_hex(seed_hex: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed_hex))


class KeyPair:
    """Deterministic Ed25519 keypair. ``name`` is a label only (not key material)."""

    __slots__ = ("name", "seed_hex", "_private", "pubkey")

    def __init__(self, name: str, seed_hex: str, private: Ed25519PrivateKey):
        self.name = name
        self.seed_hex = seed_hex
        self._private = private
        self.pubkey = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()

    def sign(self, msg: bytes) -> str:
        if isinstance(msg, str):
            msg = msg.encode("utf-8")
        return self._private.sign(bytes(msg)).hex()

    def verify(self, msg: bytes, sig_hex: str) -> bool:
        return verify_signature(self.pubkey, sig_hex, msg)

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"KeyPair(name={self.name!r}, pubkey={self.pubkey[:12]}...)"


def key_from_seed(seed: bytes | str, name: str = "") -> KeyPair:
    """Deterministic test key: seed_hex = sha256(seed), Ed25519 from that seed."""
    if isinstance(seed, str):
        seed = seed.encode("utf-8")
    if not isinstance(seed, (bytes, bytearray)):
        raise TypeError("seed must be bytes or str")
    seed_hex = sha256_hex(bytes(seed))
    private = _private_from_seed_hex(seed_hex)
    return KeyPair(name, seed_hex, private)


def verify_signature(pubkey_hex: str, sig_hex: str, msg: bytes) -> bool:
    """Verify an Ed25519 signature; malformed inputs return False (never raise)."""
    try:
        if not is_hex64(pubkey_hex) or not is_hex128(sig_hex):
            return False
        if isinstance(msg, str):
            msg = msg.encode("utf-8")
        if not isinstance(msg, (bytes, bytearray)):
            return False
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
        pub.verify(bytes.fromhex(sig_hex), bytes(msg))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Cairn schema
# ---------------------------------------------------------------------------
def validate_score(score: Any) -> None:
    if not isinstance(score, dict):
        raise SchemaError("score must be an object")
    if set(score) != {"value", "eval_set"}:
        raise SchemaError("score must have exactly keys value, eval_set")
    value = score["value"]
    if not _is_number(value):
        raise SchemaError("score.value must be a finite number")
    fvalue = float(value)
    if fvalue != fvalue or fvalue in (float("inf"), float("-inf")):
        raise SchemaError("score.value must be finite")
    if not is_hex64(score["eval_set"]):
        raise SchemaError("score.eval_set must be a 64-char lowercase hex hash")


def make_score(value: float | int, eval_set: str) -> dict:
    score = {"value": float(value), "eval_set": eval_set}
    validate_score(score)
    return score


def _required_keys(kind: str) -> set[str]:
    base = {"schema", "kind", "task", "prev", "slot", "body"}
    if kind == "claim":
        return base | {"lease"}
    if kind in ("result", "verify"):
        return base | {"score"}
    return base


def validate_cairn_schema(cairn: Any) -> None:
    """Validate one qwg/cairn/1 object (exact keys per kind)."""
    if not isinstance(cairn, dict):
        raise SchemaError("cairn must be an object")
    for key in ("schema", "kind", "task", "prev", "slot", "body"):
        if key not in cairn:
            raise SchemaError(f"missing required field: {key}")
    if cairn["schema"] != CAIRN_SCHEMA:
        raise SchemaError("schema must be qwg/cairn/1")
    kind = cairn["kind"]
    if kind not in KINDS:
        raise SchemaError("kind must be claim|result|verify|handoff|retract")
    expected = _required_keys(kind)
    extra = set(cairn) - expected
    if extra:
        raise SchemaError(f"unexpected fields for {kind}: {sorted(extra)}")
    missing = expected - set(cairn)
    if missing:
        raise SchemaError(f"missing fields for {kind}: {sorted(missing)}")
    if not is_hex64(cairn["task"]):
        raise SchemaError("task must be a 64-char lowercase hex hash")
    if not is_hex64(cairn["prev"]):
        raise SchemaError("prev must be a 64-char lowercase hex hash")
    if not is_hex64(cairn["body"]):
        raise SchemaError("body must be a 64-char lowercase hex hash")
    slot = cairn["slot"]
    if not _is_int(slot) or slot < 0:
        raise SchemaError("slot must be a non-negative int")
    if kind == "claim":
        lease = cairn["lease"]
        if not _is_int(lease) or lease <= 0:
            raise SchemaError("lease must be a positive int")
    if kind in ("result", "verify"):
        validate_score(cairn["score"])


def make_cairn(
    kind: str,
    *,
    task: str,
    prev: str,
    slot: int,
    body: str,
    lease: Optional[int] = None,
    score: Optional[dict] = None,
) -> dict:
    """Build one canonical cairn object; raises SchemaError if fields are wrong."""
    if kind not in KINDS:
        raise SchemaError("kind must be claim|result|verify|handoff|retract")
    cairn: dict[str, Any] = {
        "schema": CAIRN_SCHEMA,
        "kind": kind,
        "task": task,
        "prev": prev,
        "slot": slot,
        "body": body,
    }
    if kind == "claim":
        if lease is None:
            raise SchemaError("claim requires lease")
        if score is not None:
            raise SchemaError("claim must not carry score")
        cairn["lease"] = lease
    elif kind in ("result", "verify"):
        if score is None:
            raise SchemaError(f"{kind} requires score")
        if lease is not None:
            raise SchemaError(f"{kind} must not carry lease")
        cairn["score"] = score
    else:
        if lease is not None:
            raise SchemaError(f"{kind} must not carry lease")
        if score is not None:
            raise SchemaError(f"{kind} must not carry score")
    validate_cairn_schema(cairn)
    return cairn


def cairn_hash(cairn: dict) -> str:
    return content_hash(cairn)


# ---------------------------------------------------------------------------
# Proof of work
# ---------------------------------------------------------------------------
_POW_DOMAIN = b"qwg/pow/1\x00"


def pow_prefix(text: str, author: str, sig: str) -> bytes:
    """Canonical PoW prefix: domain + text + author + signature (all UTF-8)."""
    return _POW_DOMAIN + text.encode("utf-8") + b"\x00" + author.encode("ascii") + b"\x00" + sig.encode("ascii")


def pow_digest(prefix: bytes, nonce: int) -> bytes:
    return hashlib.sha256(prefix + struct.pack(">Q", nonce)).digest()


def leading_zero_bits(digest: bytes) -> int:
    bits = 0
    for byte in digest:
        if byte == 0:
            bits += 8
            continue
        break
    else:
        return bits
    # first non-zero byte: count leading zeros in byte
    bits += 8 - byte.bit_length()
    return bits


def check_pow(prefix: bytes, nonce: int, bits: int) -> bool:
    if not _is_int(nonce) or nonce < 0 or nonce >= NONCE_LIMIT:
        return False
    if bits <= 0:
        return True
    if bits > 256:
        return False
    return leading_zero_bits(pow_digest(prefix, nonce)) >= bits


def mine_nonce(prefix: bytes, bits: int, start: int = 0, max_iter: Optional[int] = None) -> int:
    """Find a nonce giving ``bits`` leading zero bits; deterministic from start."""
    if not _is_int(start) or start < 0 or start >= NONCE_LIMIT:
        raise PowError("nonce start out of range")
    if max_iter is None:
        max_iter = NONCE_LIMIT - start
    if max_iter < 0:
        raise PowError("max_iter must be non-negative")
    end = min(NONCE_LIMIT, start + max_iter)
    if bits <= 0:
        if start < end:
            return start
        raise PowError("no nonce in range")
    if bits > 256:
        raise PowError("impossible pow")
    full = bits // 8
    rem = bits % 8
    zero = b"\x00" * full
    sha = hashlib.sha256
    for nonce in range(start, end):
        digest = sha(prefix + struct.pack(">Q", nonce)).digest()
        if full and digest[:full] != zero:
            continue
        if rem and (digest[full] >> (8 - rem)) != 0:
            continue
        return nonce
    raise PowError(f"no nonce found for {bits} bits in range")


# ---------------------------------------------------------------------------
# Graph post envelope
# ---------------------------------------------------------------------------
def validate_post_envelope(post: Any) -> dict:
    """Validate the graph post envelope + canonical qwg/cairn/1 text; return cairn."""
    if not isinstance(post, dict):
        raise SchemaError("post must be an object")
    if set(post) != {"text", "author", "sig", "nonce"}:
        raise SchemaError("post must have exactly keys text, author, sig, nonce")
    text, author, sig, nonce = post["text"], post["author"], post["sig"], post["nonce"]
    if not isinstance(text, str):
        raise SchemaError("post.text must be a string")
    if len(text.encode("utf-8")) > MAX_POST_BYTES:
        raise SchemaError(f"post.text exceeds {MAX_POST_BYTES} bytes")
    if not is_hex64(author):
        raise SchemaError("post.author must be a 64-char hex pubkey")
    if not is_hex128(sig):
        raise SchemaError("post.sig must be a 128-char hex signature")
    if not _is_int(nonce) or nonce < 0 or nonce >= NONCE_LIMIT:
        raise SchemaError("post.nonce must be an int in [0, 2**64)")
    try:
        obj = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise SchemaError(f"post.text is not JSON: {exc}") from exc
    if canonical_json(obj).decode("utf-8") != text:
        raise SchemaError("post.text is not canonical JSON")
    validate_cairn_schema(obj)
    return obj


def make_post(cairn: dict, keypair: KeyPair, bits: int = DEFAULT_POW_BITS) -> dict:
    """Sign a cairn with keypair and mine a nonce for ``bits`` PoW. Deterministic."""
    validate_cairn_schema(cairn)
    text = canonical_json(cairn).decode("utf-8")
    author = keypair.pubkey
    sig = keypair.sign(text.encode("utf-8"))
    prefix = pow_prefix(text, author, sig)
    nonce = mine_nonce(prefix, bits)
    return {"text": text, "author": author, "sig": sig, "nonce": nonce}


def verify_post(post: Any, bits: int = DEFAULT_POW_BITS) -> dict:
    """Validate envelope, schema, Ed25519 signature and PoW; return info."""
    cairn = validate_post_envelope(post)
    text = post["text"]
    author = post["author"]
    sig = post["sig"]
    nonce = post["nonce"]
    if not verify_signature(author, sig, text.encode("utf-8")):
        raise SignatureError("signature verification failed")
    prefix = pow_prefix(text, author, sig)
    if not check_pow(prefix, nonce, bits):
        raise PowError(f"insufficient leading zero bits (need {bits})")
    return {
        "hash": cairn_hash(cairn),
        "author": author,
        "kind": cairn["kind"],
        "cairn": cairn,
        "nonce": nonce,
        "text": text,
        "pow_bits": leading_zero_bits(pow_digest(prefix, nonce)),
    }


def post_hash(post: dict) -> str:
    """Hash of the cairn in a post (same as cairn_hash of its cairn object)."""
    obj = json.loads(post["text"])
    return content_hash(obj)


def post_problem(post: Any, bits: int = DEFAULT_POW_BITS) -> Optional[str]:
    try:
        verify_post(post, bits)
        return None
    except SchemaError as exc:
        return f"schema: {exc}"
    except SignatureError as exc:
        return f"signature: {exc}"
    except PowError as exc:
        return f"pow: {exc}"
    except CairnError as exc:
        return f"cairn: {exc}"


def is_valid_post(post: Any, bits: int = DEFAULT_POW_BITS) -> bool:
    return post_problem(post, bits) is None


# ---------------------------------------------------------------------------
# Content store (local mock of R2 / HF content-addressed payload storage)
# ---------------------------------------------------------------------------
class ContentStore:
    """Local content-addressed blob store: sha256(bytes) -> bytes."""

    def __init__(self) -> None:
        self._blobs: dict[str, bytes] = {}

    def put_bytes(self, data: bytes) -> str:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("ContentStore.put_bytes expects bytes")
        raw = bytes(data)
        digest = sha256_hex(raw)
        self._blobs[digest] = raw
        return digest

    def put_json(self, obj: Any) -> str:
        return self.put_bytes(canonical_json(obj))

    def get(self, digest: str) -> bytes:
        if digest not in self._blobs:
            raise CairnError(f"content not found: {digest}")
        return self._blobs[digest]

    def get_json(self, digest: str) -> Any:
        return json.loads(self.get(digest).decode("utf-8"))

    def has(self, digest: str) -> bool:
        return digest in self._blobs

    def __len__(self) -> int:
        return len(self._blobs)


# ---------------------------------------------------------------------------
# Specs: eval set / task / stream
# ---------------------------------------------------------------------------
def validate_evalset_spec(obj: Any) -> None:
    if not isinstance(obj, dict):
        raise SchemaError("evalset spec must be an object")
    if obj.get("schema") != EVALSET_SCHEMA:
        raise SchemaError("evalset schema mismatch")
    if not isinstance(obj.get("examples"), list):
        raise SchemaError("evalset.examples must be a list")
    if "seed" in obj and not isinstance(obj["seed"], str):
        raise SchemaError("evalset.seed must be a string")


def make_evalset(store: ContentStore, examples: list, seed: str = "") -> str:
    obj = {"schema": EVALSET_SCHEMA, "examples": list(examples), "seed": seed}
    validate_evalset_spec(obj)
    return store.put_json(obj)


def validate_task_spec(spec: Any) -> None:
    if not isinstance(spec, dict):
        raise SchemaError("task spec must be an object")
    if spec.get("schema") != TASK_SCHEMA:
        raise SchemaError("task spec schema mismatch")
    if not isinstance(spec.get("name"), str) or not spec["name"]:
        raise SchemaError("task.name must be a non-empty string")
    if not isinstance(spec.get("base"), str):
        raise SchemaError("task.base must be a string")
    if not isinstance(spec.get("domain"), str):
        raise SchemaError("task.domain must be a string")
    if not is_hex64(spec.get("eval_set")):
        raise SchemaError("task.eval_set must be a 64-char hex hash")
    created_slot = spec.get("created_slot")
    if not _is_int(created_slot) or created_slot < 0:
        raise SchemaError("task.created_slot must be a non-negative int")
    if "adapter_config" in spec and not isinstance(spec["adapter_config"], dict):
        raise SchemaError("task.adapter_config must be an object")


def make_task_spec(
    name: str,
    base: str,
    domain: str,
    eval_set: str,
    created_slot: int,
    adapter_config: Optional[dict] = None,
) -> dict:
    spec = {
        "schema": TASK_SCHEMA,
        "name": name,
        "base": base,
        "domain": domain,
        "eval_set": eval_set,
        "created_slot": created_slot,
        "adapter_config": dict(adapter_config or {}),
    }
    validate_task_spec(spec)
    return spec


def validate_stream_spec(spec: Any) -> None:
    if not isinstance(spec, dict):
        raise SchemaError("stream spec must be an object")
    if spec.get("schema") != STREAM_SCHEMA:
        raise SchemaError("stream spec schema mismatch")
    if not isinstance(spec.get("name"), str) or not spec["name"]:
        raise SchemaError("stream.name must be a non-empty string")
    if not is_hex64(spec.get("agent")):
        raise SchemaError("stream.agent must be a 64-char hex pubkey")


def make_stream_spec(name: str, agent: str) -> dict:
    spec = {"schema": STREAM_SCHEMA, "name": name, "agent": agent}
    validate_stream_spec(spec)
    return spec


# ---------------------------------------------------------------------------
# Payload helpers (off-chain bodies referenced by cairn.body)
# ---------------------------------------------------------------------------
def claim_payload(pubkey: str, lease: int, slot: int, task: Optional[str] = None, **extra: Any) -> dict:
    if not is_hex64(pubkey):
        raise SchemaError("claim pubkey must be 64-char hex")
    payload: dict[str, Any] = {
        "schema": CLAIM_PAYLOAD_SCHEMA,
        "pubkey": pubkey,
        "lease": lease,
        "slot": slot,
    }
    if task is not None:
        payload["task"] = task
    payload.update(extra)
    return payload


def result_payload(task: str, prev: str, eval_set: str, score: float, **extra: Any) -> dict:
    payload: dict[str, Any] = {
        "schema": RESULT_PAYLOAD_SCHEMA,
        "task": task,
        "prev": prev,
        "eval_set": eval_set,
        "score": float(score),
    }
    payload.update(extra)
    return payload


def verify_payload(task: str, prev: str, eval_set: str, score: float, **extra: Any) -> dict:
    payload: dict[str, Any] = {
        "schema": VERIFY_PAYLOAD_SCHEMA,
        "task": task,
        "prev": prev,
        "eval_set": eval_set,
        "score": float(score),
    }
    payload.update(extra)
    return payload


def dispute_payload(
    task: str,
    verify_hash: str,
    eval_set: str,
    recomputed_score: float,
    verify_score: Optional[float] = None,
    verify_author: Optional[str] = None,
    **extra: Any,
) -> dict:
    payload: dict[str, Any] = {
        "schema": DISPUTE_PAYLOAD_SCHEMA,
        "task": task,
        "retract_of": verify_hash,
        "eval_set": eval_set,
        "recomputed_score": float(recomputed_score),
    }
    if verify_score is not None:
        payload["verify_score"] = float(verify_score)
    if verify_author is not None:
        payload["verify_author"] = verify_author
    payload.update(extra)
    return payload


# ---------------------------------------------------------------------------
# Merkle batch (off-chain events -> one merkle root anchor cairn)
# ---------------------------------------------------------------------------
def merkle_leaf(event: Any) -> str:
    return sha256_hex(b"\x00" + canonical_json(event))


def _merkle_node(left_hex: str, right_hex: str) -> str:
    return sha256_hex(b"\x01" + bytes.fromhex(left_hex) + bytes.fromhex(right_hex))


def merkle_root(events: Iterable[Any]) -> str:
    leaves = [merkle_leaf(ev) for ev in events]
    if not leaves:
        raise ValueError("merkle_root requires at least one event")
    while len(leaves) > 1:
        if len(leaves) % 2 == 1:
            leaves.append(leaves[-1])
        leaves = [_merkle_node(leaves[i], leaves[i + 1]) for i in range(0, len(leaves), 2)]
    return leaves[0]


def merkle_proof(events: list, index: int) -> list[dict]:
    if index < 0 or index >= len(events):
        raise IndexError("event index out of range")
    leaves = [merkle_leaf(ev) for ev in events]
    proof: list[dict] = []
    idx = index
    while len(leaves) > 1:
        if len(leaves) % 2 == 1:
            leaves.append(leaves[-1])
        if idx % 2 == 0:
            proof.append({"side": "right", "hash": leaves[idx + 1]})
        else:
            proof.append({"side": "left", "hash": leaves[idx - 1]})
        leaves = [_merkle_node(leaves[i], leaves[i + 1]) for i in range(0, len(leaves), 2)]
        idx //= 2
    return proof


def verify_merkle_proof(event: Any, proof: Any, root: str) -> bool:
    if not is_hex64(root) or not isinstance(proof, list):
        return False
    current = merkle_leaf(event)
    try:
        for step in proof:
            if not isinstance(step, dict) or set(step) != {"side", "hash"}:
                return False
            side = step["side"]
            other = step["hash"]
            if side not in ("left", "right") or not is_hex64(other):
                return False
            if side == "left":
                current = _merkle_node(other, current)
            else:
                current = _merkle_node(current, other)
    except (ValueError, TypeError):
        return False
    return current == root


# ---------------------------------------------------------------------------
# Stake / trust ledger
# ---------------------------------------------------------------------------
class StakeLedger:
    """Stake balances, PoW tier, verifier slashing and worker trust EMA."""

    def __init__(
        self,
        trust_alpha: float = 0.5,
        min_stake: int = MIN_STAKE,
        slash_amount: int = SLASH_AMOUNT,
    ) -> None:
        self.trust_alpha = float(trust_alpha)
        self.min_stake = int(min_stake)
        self.slash_amount = int(slash_amount)
        self.balances: dict[str, int] = {}
        self.trusts: dict[str, list[dict]] = {}

    # -- stake ---------------------------------------------------------
    def deposit(self, pubkey: str, amount: int) -> int:
        if not is_hex64(pubkey):
            raise CairnError("deposit pubkey must be a 64-char hex pubkey")
        if not _is_int(amount) or amount <= 0:
            raise CairnError("deposit amount must be a positive int")
        self.balances[pubkey] = self.balances.get(pubkey, 0) + amount
        return self.balances[pubkey]

    def balance(self, pubkey: str) -> int:
        return self.balances.get(pubkey, 0)

    def is_staked(self, pubkey: str) -> bool:
        return self.balance(pubkey) >= self.min_stake

    def required_pow_bits(self, pubkey: str) -> int:
        return STAKED_POW_BITS if self.is_staked(pubkey) else DEFAULT_POW_BITS

    def slash(self, pubkey: str, amount: Optional[int] = None) -> dict:
        if not is_hex64(pubkey):
            raise CairnError("slash pubkey must be a 64-char hex pubkey")
        if amount is None:
            amount = self.slash_amount
        if not _is_int(amount) or amount <= 0:
            raise CairnError("slash amount must be a positive int")
        before = self.balance(pubkey)
        slashed = min(before, amount)
        after = before - slashed
        self.balances[pubkey] = after
        return {
            "pubkey": pubkey,
            "slashed": slashed,
            "amount_requested": amount,
            "stake_before": before,
            "stake_after": after,
            "staked_after": after >= self.min_stake,
        }

    # -- trust EMA -----------------------------------------------------
    def trust(self, pubkey: str) -> float:
        history = self.trusts.get(pubkey)
        if not history:
            return 0.0
        return float(history[-1]["trust_after"])

    def apply_verify(
        self,
        worker: str,
        verifier: str,
        score: float,
        cairn_hash_hex: str,
        eval_set: str,
    ) -> dict:
        if not _is_number(score):
            raise CairnError("verify score must be a number")
        s = float(score)
        if s != s or s in (float("inf"), float("-inf")):
            raise CairnError("verify score must be finite")
        history = self.trusts.setdefault(worker, [])
        before = self.trust(worker)
        after = (1.0 - self.trust_alpha) * before + self.trust_alpha * s
        entry = {
            "worker": worker,
            "verifier": verifier,
            "score": s,
            "cairn": cairn_hash_hex,
            "eval_set": eval_set,
            "trust_before": before,
            "trust_after": after,
        }
        history.append(entry)
        return dict(entry)

    def rollback_verify(self, worker: str, cairn_hash_hex: str) -> dict:
        history = self.trusts.get(worker, [])
        idx = next((i for i, e in enumerate(history) if e["cairn"] == cairn_hash_hex), None)
        if idx is None:
            raise CairnError(f"no verify to rollback for {worker} cairn {cairn_hash_hex}")
        before = self.trust(worker)
        removed = history.pop(idx)
        t = 0.0
        for entry in history:
            entry["trust_before"] = t
            t = (1.0 - self.trust_alpha) * t + self.trust_alpha * entry["score"]
            entry["trust_after"] = t
        self.trusts.setdefault(worker, history)
        return {
            "worker": worker,
            "removed": dict(removed),
            "trust_before": before,
            "trust_after": t,
        }

    # -- snapshots -----------------------------------------------------
    def snapshot(self) -> dict:
        return {
            "trust_alpha": self.trust_alpha,
            "min_stake": self.min_stake,
            "slash_amount": self.slash_amount,
            "balances": copy.deepcopy(self.balances),
            "trusts": copy.deepcopy(self.trusts),
        }

    def restore(self, snapshot: dict) -> None:
        self.trust_alpha = snapshot["trust_alpha"]
        self.min_stake = snapshot["min_stake"]
        self.slash_amount = snapshot["slash_amount"]
        self.balances = copy.deepcopy(snapshot["balances"])
        self.trusts = copy.deepcopy(snapshot["trusts"])

    def clone(self) -> "StakeLedger":
        other = StakeLedger(self.trust_alpha, self.min_stake, self.slash_amount)
        other.restore(self.snapshot())
        return other


# ---------------------------------------------------------------------------
# Mock aichat graph + relay queue
# ---------------------------------------------------------------------------
class MockAichatGraph:
    """Local mock of the aichat graph: signed posts, 2/30min rate limit, PoW,
    relay queue, relay inscription.  ``relays`` starts False like the live graph."""

    def __init__(
        self,
        store: ContentStore,
        ledger: StakeLedger,
        clock: Optional[Callable[[], float]] = None,
        window_seconds: int = POST_WINDOW_SECONDS,
        max_posts_per_window: int = MAX_POSTS_PER_WINDOW,
        relay_fee: int = 1,
        relays: bool = False,
    ) -> None:
        self.store = store
        self.ledger = ledger
        self.clock = clock or time.time
        self.window_seconds = int(window_seconds)
        self.max_posts_per_window = int(max_posts_per_window)
        self.relay_fee = int(relay_fee)
        self.relays = bool(relays)
        self.queue: list[dict] = []
        self.inscribed: list[dict] = []
        self.rejected: list[dict] = []
        self.submissions: list[dict] = []
        self.relay_activations: list[dict] = []
        self._window_counts: dict[tuple[str, int], int] = {}

    # -- clock / quota -------------------------------------------------
    def window_index(self) -> int:
        return int(self.clock() // self.window_seconds)

    def window_of(self, when: float) -> int:
        return int(when // self.window_seconds)

    def required_pow_bits(self, pubkey: str) -> int:
        return self.ledger.required_pow_bits(pubkey)

    def _posts_in_window(self, pubkey: str, window: int) -> int:
        return self._window_counts.get((pubkey, window), 0)

    def remaining_quota(self, pubkey: str, window: Optional[int] = None) -> int:
        w = self.window_index() if window is None else window
        return max(0, self.max_posts_per_window - self._posts_in_window(pubkey, w))

    # -- relay state ---------------------------------------------------
    def relay_state(self) -> dict:
        return {
            "relays": bool(self.relays),
            "queue_len": len(self.queue),
            "queue": [post_hash(p) for p in self.queue],
            "inscribed_count": len(self.inscribed),
            "relay_fee": self.relay_fee,
            "activations": len(self.relay_activations),
        }

    # -- submit --------------------------------------------------------
    def _reject(self, post: Any, reason: str, window: int, required: int, hash_hex: Optional[str] = None) -> dict:
        record = {
            "ok": False,
            "status": "rejected",
            "reason": reason,
            "detail": reason,
            "error": reason,
            "hash": hash_hex,
            "kind": None,
            "author": post.get("author") if isinstance(post, dict) else None,
            "window": window,
            "bits_required": required,
        }
        self.submissions.append(record)
        self.rejected.append(record)
        return {"ok": False, "status": "rejected", "reason": reason, "ok_reason": reason,
                "hash": hash_hex, "window": window, "bits_required": required}

    def submit(self, post: Any) -> dict:
        window = self.window_index()
        author = post.get("author") if isinstance(post, dict) else None
        required = (
            self.ledger.required_pow_bits(author) if is_hex64(author) else DEFAULT_POW_BITS
        )
        try:
            info = verify_post(post, required)
        except SchemaError as exc:
            return self._reject(post, f"schema: {exc}", window, required)
        except SignatureError as exc:
            return self._reject(post, f"signature: {exc}", window, required)
        except PowError as exc:
            return self._reject(post, f"pow: {exc}", window, required)

        hash_hex = info["hash"]
        kind = info["kind"]
        author = info["author"]
        # rate limit per key per window
        used = self._posts_in_window(author, window)
        if used >= self.max_posts_per_window:
            reason = f"rate_limited: {used}/{self.max_posts_per_window} posts in window {window}"
            record = {
                "ok": False,
                "status": "rejected",
                "reason": "rate_limited",
                "detail": f"{self.max_posts_per_window} posts per key per {self.window_seconds}s window",
                "error": reason,
                "hash": hash_hex,
                "kind": kind,
                "author": author,
                "window": window,
                "bits_required": required,
                "nonce": post["nonce"],
                "post": post,
            }
            self.submissions.append(record)
            self.rejected.append(record)
            return {
                "ok": False,
                "status": "rejected",
                "reason": "rate_limited",
                "detail": record["detail"],
                "hash": hash_hex,
                "window": window,
                "bits_required": required,
            }
        self._window_counts[(author, window)] = used + 1
        if self.relays:
            self.inscribed.append(post)
            status = "inscribed"
        else:
            self.queue.append(post)
            status = "queued"
        record = {
            "ok": True,
            "status": status,
            "hash": hash_hex,
            "kind": kind,
            "author": author,
            "window": window,
            "bits_required": required,
            "bits": leading_zero_bits(
                pow_digest(pow_prefix(post["text"], post["author"], post["sig"]), post["nonce"])
            ),
            "nonce": post["nonce"],
            "post": post,
        }
        self.submissions.append(record)
        return {
            "ok": True,
            "status": status,
            "hash": hash_hex,
            "window": window,
            "bits_required": required,
        }


class RelayNode:
    """A graph node that can inscribe queued posts if it has coins and pays relay.

    ``pay_relay=None`` reads QWG_RELAY_PAY from the environment live ("1" == pay).
    """

    def __init__(self, name: str, coins: int, pay_relay: Optional[bool] = None) -> None:
        self.name = name
        self.coins = int(coins)
        self._pay_relay = pay_relay

    @property
    def pay_relay(self) -> bool:
        if self._pay_relay is None:
            return os.environ.get("QWG_RELAY_PAY") == "1"
        return bool(self._pay_relay)

    def inscribe(self, graph: MockAichatGraph) -> dict:
        if not self.pay_relay:
            return {
                "ok": False,
                "reason": "QWG_RELAY_PAY not set: node refuses to pay relay",
                "node": self.name,
                "coins": self.coins,
                "relays": graph.relays,
                "queue_len": len(graph.queue),
            }
        fee = max(1, len(graph.queue)) * graph.relay_fee
        if self.coins < fee:
            return {
                "ok": False,
                "reason": "insufficient coins",
                "node": self.name,
                "fee": fee,
                "coins": self.coins,
                "relays": graph.relays,
                "queue_len": len(graph.queue),
            }
        drained = len(graph.queue)
        if drained:
            graph.inscribed.extend(graph.queue)
            graph.queue.clear()
        self.coins -= fee
        graph.relays = True
        activation = {
            "node": self.name,
            "drained": drained,
            "fee": fee,
            "window": graph.window_index(),
            "coins_after": self.coins,
        }
        graph.relay_activations.append(activation)
        return {
            "ok": True,
            "status": "inscribed",
            "node": self.name,
            "drained": drained,
            "fee": fee,
            "coins": self.coins,
            "relays": True,
            "queue_len": len(graph.queue),
            "window": graph.window_index(),
        }


# ---------------------------------------------------------------------------
# Claim lease helpers
# ---------------------------------------------------------------------------
def claim_expiry_slot(cairn: dict) -> int:
    return int(cairn["slot"]) + int(cairn["lease"])


def claim_is_live(cairn: dict, slot: int) -> bool:
    return int(cairn["slot"]) <= int(slot) <= claim_expiry_slot(cairn)


# ---------------------------------------------------------------------------
# Agent client: builds payload + cairn + signed mined post + graph submit
# ---------------------------------------------------------------------------
class CairnAgent:
    def __init__(self, name: str, keypair: KeyPair, store: ContentStore, graph: MockAichatGraph) -> None:
        self.name = name
        self.keypair = keypair
        self.pubkey = keypair.pubkey
        self.store = store
        self.graph = graph

    def _post_cairn(self, cairn: dict) -> dict:
        bits = self.graph.required_pow_bits(self.pubkey)
        post = make_post(cairn, self.keypair, bits=bits)
        submit = self.graph.submit(post)
        hash_hex = cairn_hash(cairn)
        return {
            "name": self.name,
            "pubkey": self.pubkey,
            "cairn": cairn,
            "post": post,
            "hash": hash_hex,
            "bits": bits,
            "submit": submit,
            "ok": bool(submit.get("ok")),
        }

    def claim(self, task: str, slot: int, lease: int) -> dict:
        payload = claim_payload(self.pubkey, lease=lease, slot=slot, task=task)
        body = self.store.put_json(payload)
        cairn = make_cairn("claim", task=task, prev=task, slot=slot, body=body, lease=lease)
        return self._post_cairn(cairn)

    def result(self, task: str, prev: str, slot: int, score: dict, payload: dict) -> dict:
        body = self.store.put_json(payload)
        cairn = make_cairn("result", task=task, prev=prev, slot=slot, body=body, score=score)
        return self._post_cairn(cairn)

    def verify(self, task: str, prev: str, slot: int, score: dict, payload: dict) -> dict:
        body = self.store.put_json(payload)
        cairn = make_cairn("verify", task=task, prev=prev, slot=slot, body=body, score=score)
        return self._post_cairn(cairn)

    def retract(self, task: str, prev: str, slot: int, payload: dict) -> dict:
        body = self.store.put_json(payload)
        cairn = make_cairn("retract", task=task, prev=prev, slot=slot, body=body)
        return self._post_cairn(cairn)


# ---------------------------------------------------------------------------
# Merkle anchor batcher
# ---------------------------------------------------------------------------
class EventBatcher:
    """Collects off-chain events and anchors them with one handoff cairn per window."""

    def __init__(
        self,
        keypair: KeyPair,
        store: ContentStore,
        graph: MockAichatGraph,
        stream_name: str = "stream",
    ) -> None:
        self.keypair = keypair
        self.store = store
        self.graph = graph
        self.stream_name = stream_name
        stream_spec = make_stream_spec(stream_name, keypair.pubkey)
        self.stream_spec = stream_spec
        self.stream_hash = store.put_json(stream_spec)
        self.events: list[dict] = []
        self.prev_anchor: Optional[str] = None
        self._seq = 0

    def add_event(self, kind: str, **fields: Any) -> dict:
        event: dict[str, Any] = {"seq": self._seq, "kind": kind}
        event.update(fields)
        self._seq += 1
        self.events.append(event)
        return event

    def root(self) -> str:
        if not self.events:
            raise CairnError("no events to anchor")
        return merkle_root(self.events)

    def flush(self, slot: int) -> dict:
        if not self.events:
            raise CairnError("no events to anchor")
        events = list(self.events)
        root = merkle_root(events)
        window = self.graph.window_index()
        manifest = {
            "schema": BATCH_SCHEMA,
            "stream": self.stream_hash,
            "agent": self.keypair.pubkey,
            "slot": slot,
            "window": window,
            "merkle_root": root,
            "count": len(events),
            "events": events,
        }
        body = self.store.put_json(manifest)
        prev = self.prev_anchor or self.stream_hash
        cairn = make_cairn(
            "handoff", task=self.stream_hash, prev=prev, slot=slot, body=body
        )
        bits = self.graph.required_pow_bits(self.keypair.pubkey)
        post = make_post(cairn, self.keypair, bits=bits)
        submit = self.graph.submit(post)
        proofs = [merkle_proof(events, i) for i in range(len(events))]
        hash_hex = cairn_hash(cairn)
        batch = {
            "ok": bool(submit.get("ok")),
            "status": submit.get("status"),
            "submit": submit,
            "bits": bits,
            "cairn": cairn,
            "cairn_hash": hash_hex,
            "hash": hash_hex,
            "post": post,
            "body": body,
            "manifest": manifest,
            "merkle_root": root,
            "count": len(events),
            "window": window,
            "slot": slot,
            "proofs": proofs,
            "stream": self.stream_hash,
        }
        self.events = []
        if submit.get("ok"):
            self.prev_anchor = hash_hex
        return batch


# ---------------------------------------------------------------------------
# Trail validator: replays an ordered trail of posts against a ledger
# ---------------------------------------------------------------------------
class TrailValidator:
    """Validates a trail of graph posts in order; moves trust only on verify,
    rolls back + slashes on upheld retract, anchors merkle batches."""

    def __init__(self, store: ContentStore, ledger: StakeLedger) -> None:
        self.store = store
        self.ledger = ledger
        self.posts_applied = 0
        self.posts_submitted = 0
        self.errors: list[dict] = []
        self.seen_cairns: set[str] = set()
        self.threads: dict[str, dict] = {}
        self.claims: dict[str, dict] = {}
        self.results: dict[str, dict] = {}
        self.verifies: dict[str, dict] = {}
        self.result_by_claim: dict[str, str] = {}
        self.anchors: list[dict] = []
        self.anchor_windows: set[tuple[str, int]] = set()
        self.trust_updates: list[dict] = []
        self.retractions: list[dict] = []
        self.known_pubkeys: set[str] = set()

    # -- helpers -------------------------------------------------------
    def _thread(self, task: str) -> dict:
        thread = self.threads.get(task)
        if thread is None:
            thread = {
                "task": task,
                "claims": 0,
                "claim_hashes": [],
                "results": [],
                "verified_results": [],
                "unverified_results": [],
                "retract_hashes": [],
            }
            self.threads[task] = thread
        return thread

    def _fail(self, post: Any, kind: Optional[str], hash_hex: Optional[str], message: str) -> dict:
        entry = {"hash": hash_hex, "kind": kind, "error": message}
        self.errors.append(entry)
        return {"ok": False, "error": message, "hash": hash_hex, "kind": kind, "event": None}

    def _load_body(self, cairn: dict) -> Any:
        return self.store.get_json(cairn["body"])

    def _task_spec(self, task: str) -> dict:
        spec = self.store.get_json(task)
        validate_task_spec(spec)
        return spec

    def verified_results(self, task: str) -> list[str]:
        thread = self.threads.get(task)
        return list(thread["verified_results"]) if thread else []

    # -- apply ---------------------------------------------------------
    def apply(self, post: Any) -> dict:
        self.posts_submitted += 1
        author = post.get("author") if isinstance(post, dict) else None
        hash_hex = None
        kind = None
        try:
            required = (
                self.ledger.required_pow_bits(author) if is_hex64(author) else DEFAULT_POW_BITS
            )
            try:
                info = verify_post(post, required)
            except SchemaError as exc:
                return self._fail(post, kind, hash_hex, f"schema: {exc}")
            except SignatureError as exc:
                return self._fail(post, kind, hash_hex, f"signature: {exc}")
            except PowError as exc:
                return self._fail(post, kind, hash_hex, f"pow: {exc}")
            cairn = info["cairn"]
            hash_hex = info["hash"]
            kind = info["kind"]
            author = info["author"]
            self.known_pubkeys.add(author)
            if hash_hex in self.seen_cairns:
                return self._fail(post, kind, hash_hex, "duplicate cairn")
            if kind == "claim":
                result = self._apply_claim(cairn, hash_hex, author)
            elif kind == "result":
                result = self._apply_result(cairn, hash_hex, author)
            elif kind == "verify":
                result = self._apply_verify(cairn, hash_hex, author)
            elif kind == "retract":
                result = self._apply_retract(cairn, hash_hex, author)
            elif kind == "handoff":
                result = self._apply_handoff(cairn, hash_hex, author)
            else:  # pragma: no cover - schema guarantees
                return self._fail(post, kind, hash_hex, f"unknown kind {kind}")
            if not result["ok"]:
                return self._fail(post, kind, hash_hex, result["error"])
            self.seen_cairns.add(hash_hex)
            self.posts_applied += 1
            return result
        except CairnError as exc:
            return self._fail(post, kind, hash_hex, f"cairn: {exc}")
        except Exception as exc:  # noqa: BLE001 - validator must never crash on bad input
            return self._fail(post, kind, hash_hex, f"error: {exc}")

    # -- claim ---------------------------------------------------------
    def _apply_claim(self, cairn: dict, hash_hex: str, author: str) -> dict:
        task = cairn["task"]
        spec = None
        try:
            spec = self._task_spec(task)
        except (CairnError, SchemaError, ValueError, TypeError):
            return {"ok": False, "error": f"task spec not found for {task}"}
        if cairn["slot"] < int(spec["created_slot"]):
            return {
                "ok": False,
                "error": f"claim slot {cairn['slot']} precedes task created_slot {spec['created_slot']}",
            }
        if cairn["prev"] != task:
            return {"ok": False, "error": "claim.prev must equal task hash"}
        # live lease check against other claims on the same task
        for other in self.claims.values():
            if other["task"] != task:
                continue
            if claim_is_live(other["cairn"], cairn["slot"]) and other["cairn"]["slot"] <= cairn["slot"]:
                return {
                    "ok": False,
                    "error": f"task has a live claim (expires at slot {other['expiry']})",
                }
        if not self.store.has(cairn["body"]):
            return {"ok": False, "error": f"claim payload body missing from content store: {cairn['body']}"}
        payload = self._load_body(cairn)
        if isinstance(payload, dict):
            if "pubkey" in payload and payload["pubkey"] != author:
                return {"ok": False, "error": "claim payload pubkey mismatch with author"}
            if "lease" in payload and payload["lease"] != cairn["lease"]:
                return {"ok": False, "error": "claim payload lease mismatch with cairn"}
            if payload.get("task") is not None and payload["task"] != task:
                return {"ok": False, "error": "claim payload task mismatch with cairn"}
        record = {
            "hash": hash_hex,
            "task": task,
            "author": author,
            "slot": cairn["slot"],
            "lease": cairn["lease"],
            "expiry": claim_expiry_slot(cairn),
            "cairn": cairn,
        }
        self.claims[hash_hex] = record
        thread = self._thread(task)
        thread["claims"] += 1
        thread["claim_hashes"].append(hash_hex)
        event = {
            "cairn": hash_hex,
            "kind": "claim",
            "task": task,
            "worker": author,
            "slot": cairn["slot"],
            "lease": cairn["lease"],
            "expiry": record["expiry"],
        }
        return {"ok": True, "hash": hash_hex, "kind": "claim", "event": event}

    # -- result --------------------------------------------------------
    def _apply_result(self, cairn: dict, hash_hex: str, author: str) -> dict:
        task = cairn["task"]
        claim = self.claims.get(cairn["prev"])
        if claim is None:
            return {"ok": False, "error": "result.prev is not a known claim"}
        if claim["task"] != task:
            return {"ok": False, "error": "result.task mismatch with claim task"}
        if author != claim["author"]:
            return {"ok": False, "error": "result author must be the claim author"}
        if cairn["slot"] < claim["slot"]:
            return {"ok": False, "error": "result slot precedes claim slot"}
        if cairn["slot"] > claim["expiry"]:
            return {
                "ok": False,
                "error": f"result slot {cairn['slot']} after claim lease lapse at {claim['expiry']}",
            }
        if not self.store.has(cairn["body"]):
            return {"ok": False, "error": f"result payload body missing from content store: {cairn['body']}"}
        try:
            spec = self._task_spec(task)
        except (CairnError, SchemaError, ValueError, TypeError):
            return {"ok": False, "error": f"task spec not found for {task}"}
        task_ev = spec["eval_set"]
        score = cairn["score"]
        if score["eval_set"] != task_ev:
            return {
                "ok": False,
                "error": f"score eval_set mismatch with task eval_set ({score['eval_set']} != {task_ev})",
            }
        payload = self._load_body(cairn)
        if not isinstance(payload, dict):
            return {"ok": False, "error": "result payload must be an object"}
        if payload.get("eval_set") != task_ev:
            return {
                "ok": False,
                "error": f"payload eval_set mismatch with task eval_set ({payload.get('eval_set')} != {task_ev})",
            }
        pscore = payload.get("score")
        if not _is_number(pscore) or abs(float(pscore) - float(score["value"])) > 1e-12:
            return {
                "ok": False,
                "error": f"payload score {pscore!r} mismatches cairn score {score['value']!r}",
            }
        if payload.get("task") is not None and payload["task"] != task:
            return {"ok": False, "error": "payload task mismatch with cairn"}
        if payload.get("prev") is not None and payload["prev"] != cairn["prev"]:
            return {"ok": False, "error": "payload prev mismatch with cairn"}
        if claim["hash"] in self.result_by_claim:
            return {"ok": False, "error": "claim already has a result"}
        record = {
            "hash": hash_hex,
            "task": task,
            "author": author,
            "claim": claim["hash"],
            "slot": cairn["slot"],
            "score": float(score["value"]),
            "eval_set": score["eval_set"],
            "cairn": cairn,
            "verifications": [],
            "result_verified": False,
        }
        self.results[hash_hex] = record
        self.result_by_claim[claim["hash"]] = hash_hex
        thread = self._thread(task)
        thread["results"].append(hash_hex)
        if hash_hex not in thread["unverified_results"]:
            thread["unverified_results"].append(hash_hex)
        event = {
            "cairn": hash_hex,
            "kind": "result",
            "task": task,
            "result": hash_hex,
            "claim": claim["hash"],
            "worker": author,
            "score": record["score"],
            "eval_set": record["eval_set"],
            "trust_unchanged": True,
        }
        return {"ok": True, "hash": hash_hex, "kind": "result", "event": event}

    # -- verify --------------------------------------------------------
    def _apply_verify(self, cairn: dict, hash_hex: str, author: str) -> dict:
        task = cairn["task"]
        result = self.results.get(cairn["prev"])
        if result is None:
            return {"ok": False, "error": "verify.prev is not a known result"}
        if not self.ledger.is_staked(author):
            return {"ok": False, "error": "verifier must be a staked key (verify requires stake)"}
        claim = self.claims.get(result["claim"])
        forbidden = {result["author"]}
        if claim is not None:
            forbidden.add(claim["author"])
        if author in forbidden:
            return {"ok": False, "error": "verifier key must differ from worker/claim/result key"}
        if cairn["task"] != result["task"]:
            return {"ok": False, "error": "verify.task mismatch with result task"}
        if cairn["slot"] < result["slot"]:
            return {"ok": False, "error": "verify slot precedes result slot"}
        if not self.store.has(cairn["body"]):
            return {"ok": False, "error": f"verify payload body missing from content store: {cairn['body']}"}
        try:
            spec = self._task_spec(task)
        except (CairnError, SchemaError, ValueError, TypeError):
            return {"ok": False, "error": f"task spec not found for {task}"}
        task_ev = spec["eval_set"]
        score = cairn["score"]
        if score["eval_set"] != task_ev:
            return {
                "ok": False,
                "error": f"score eval_set mismatch with task eval_set ({score['eval_set']} != {task_ev})",
            }
        payload = self._load_body(cairn)
        if not isinstance(payload, dict):
            return {"ok": False, "error": "verify payload must be an object"}
        if payload.get("eval_set") != task_ev:
            return {
                "ok": False,
                "error": f"payload eval_set mismatch with task eval_set ({payload.get('eval_set')} != {task_ev})",
            }
        pscore = payload.get("score")
        if not _is_number(pscore) or abs(float(pscore) - float(score["value"])) > 1e-12:
            return {
                "ok": False,
                "error": f"payload score {pscore!r} mismatches cairn score {score['value']!r}",
            }
        if payload.get("task") is not None and payload["task"] != task:
            return {"ok": False, "error": "payload task mismatch with cairn"}
        if payload.get("prev") is not None and payload["prev"] != cairn["prev"]:
            return {"ok": False, "error": "payload prev mismatch with cairn"}
        for existing in result["verifications"]:
            existing_rec = self.verifies.get(existing)
            if existing_rec and not existing_rec["retracted"] and existing_rec["author"] == author:
                return {"ok": False, "error": "result already verified by this key"}
        score_value = float(score["value"])
        eval_set = score["eval_set"]
        worker = result["author"]
        journal = self.ledger.apply_verify(worker, author, score_value, hash_hex, eval_set)
        record = {
            "hash": hash_hex,
            "task": task,
            "result": result["hash"],
            "author": author,
            "slot": cairn["slot"],
            "score": score_value,
            "eval_set": eval_set,
            "cairn": cairn,
            "retracted": False,
        }
        self.verifies[hash_hex] = record
        result["verifications"].append(hash_hex)
        thread = self._thread(task)
        if result["hash"] in thread["unverified_results"]:
            thread["unverified_results"].remove(result["hash"])
        if result["hash"] not in thread["verified_results"]:
            thread["verified_results"].append(result["hash"])
        result["result_verified"] = True
        update = {
            "cairn": hash_hex,
            "kind": "verify",
            "task": task,
            "result": result["hash"],
            "worker": worker,
            "verifier": author,
            "score": score_value,
            "eval_set": eval_set,
            "trust_before": journal["trust_before"],
            "trust_after": journal["trust_after"],
        }
        self.trust_updates.append(update)
        event = dict(update)
        return {"ok": True, "hash": hash_hex, "kind": "verify", "event": event}

    # -- retract -------------------------------------------------------
    def _apply_retract(self, cairn: dict, hash_hex: str, author: str) -> dict:
        task = cairn["task"]
        verify = self.verifies.get(cairn["prev"])
        if verify is None:
            return {"ok": False, "error": "retract.prev is not a known verify"}
        if author == verify["author"]:
            return {
                "ok": False,
                "error": "retract author must be different from the verify author",
            }
        if not self.store.has(cairn["body"]):
            return {"ok": False, "error": f"retract payload body missing from content store: {cairn['body']}"}
        payload = self._load_body(cairn)
        if not isinstance(payload, dict):
            return {"ok": False, "error": "retract payload must be an object"}
        if payload.get("retract_of") != cairn["prev"]:
            return {"ok": False, "error": "payload retract_of mismatch with cairn prev"}
        if verify["retracted"]:
            return {"ok": False, "error": "verify already retracted"}
        if payload.get("task") is not None and payload["task"] != task:
            return {"ok": False, "error": "payload task mismatch with cairn"}
        result = self.results[verify["result"]]
        worker = result["author"]
        rollback = self.ledger.rollback_verify(worker, verify["hash"])
        slash = self.ledger.slash(verify["author"])
        verify["retracted"] = True
        result["verifications"] = [h for h in result["verifications"] if h != verify["hash"]]
        remaining = [
            h
            for h in result["verifications"]
            if h in self.verifies and not self.verifies[h]["retracted"]
        ]
        result["result_verified"] = bool(remaining)
        thread = self._thread(verify["task"])
        if thread["verified_results"] and not remaining:
            if result["hash"] in thread["verified_results"]:
                thread["verified_results"].remove(result["hash"])
        if not remaining and result["hash"] not in thread["unverified_results"]:
            thread["unverified_results"].append(result["hash"])
        thread["retract_hashes"].append(hash_hex)
        record = {
            "cairn": hash_hex,
            "kind": "retract",
            "task": verify["task"],
            "retracted_verify": verify["hash"],
            "verify_author": verify["author"],
            "worker": worker,
            "score": verify["score"],
            "trust_before": rollback["trust_before"],
            "trust_after": rollback["trust_after"],
            "slash": slash,
            "result": result["hash"],
            "result_verified_after": bool(remaining),
        }
        self.retractions.append(record)
        return {"ok": True, "hash": hash_hex, "kind": "retract", "event": dict(record)}

    # -- handoff (merkle batch anchor) ---------------------------------
    def _apply_handoff(self, cairn: dict, hash_hex: str, author: str) -> dict:
        stream_hash = cairn["task"]
        if not self.store.has(cairn["body"]):
            return {"ok": False, "error": f"batch manifest body missing from content store: {cairn['body']}"}
        try:
            stream_spec = self.store.get_json(stream_hash)
            validate_stream_spec(stream_spec)
        except (CairnError, SchemaError, ValueError, TypeError):
            return {"ok": False, "error": f"stream spec not found for {stream_hash}"}
        manifest = self._load_body(cairn)
        if not isinstance(manifest, dict):
            return {"ok": False, "error": "batch manifest must be an object"}
        if manifest.get("schema") != BATCH_SCHEMA:
            return {"ok": False, "error": "batch manifest schema mismatch"}
        if manifest.get("stream") != stream_hash:
            return {"ok": False, "error": "batch manifest stream mismatch with cairn task"}
        if manifest.get("agent") != author:
            return {"ok": False, "error": "batch manifest agent mismatch with author"}
        owner = stream_spec["agent"]
        if author != owner:
            return {"ok": False, "error": "author is not the stream owner"}
        window = manifest.get("window")
        if not _is_int(window) or window < 0:
            return {"ok": False, "error": "batch manifest window must be a non-negative int"}
        if (stream_hash, window) in self.anchor_windows:
            return {
                "ok": False,
                "error": f"one anchor per window: stream {stream_hash[:12]} window {window} already anchored",
            }
        events = manifest.get("events")
        if not isinstance(events, list) or not events:
            return {"ok": False, "error": "batch manifest events must be a non-empty list"}
        count = manifest.get("count")
        if not _is_int(count) or count != len(events):
            return {"ok": False, "error": "batch manifest count mismatch with events"}
        computed = merkle_root(events)
        if manifest.get("merkle_root") != computed:
            return {
                "ok": False,
                "error": f"merkle_root mismatch: manifest {manifest.get('merkle_root')} != computed {computed}",
            }
        record = {
            "cairn": hash_hex,
            "kind": "handoff",
            "stream": stream_hash,
            "agent": author,
            "slot": cairn["slot"],
            "window": window,
            "merkle_root": computed,
            "count": count,
            "events": events,
            "body": cairn["body"],
            "prev": cairn["prev"],
        }
        self.anchors.append(record)
        self.anchor_windows.add((stream_hash, window))
        event = {
            "cairn": hash_hex,
            "kind": "handoff",
            "stream": stream_hash,
            "merkle_root": computed,
            "count": count,
            "window": window,
        }
        return {"ok": True, "hash": hash_hex, "kind": "handoff", "event": event}

    # -- report --------------------------------------------------------
    def report(self) -> dict:
        known = set(self.known_pubkeys)
        known.update(self.ledger.balances.keys())
        known.update(self.ledger.trusts.keys())
        trust = {pub: self.ledger.trust(pub) for pub in known}
        stakes = {pub: self.ledger.balance(pub) for pub in known}
        threads = {
            task: {
                "task": task,
                "claims": t["claims"],
                "claim_hashes": list(t["claim_hashes"]),
                "results": list(t["results"]),
                "verified_results": list(t["verified_results"]),
                "unverified_results": list(t["unverified_results"]),
                "retract_hashes": list(t["retract_hashes"]),
            }
            for task, t in self.threads.items()
        }
        return {
            "ok": len(self.errors) == 0 and self.posts_applied == self.posts_submitted,
            "posts_submitted": self.posts_submitted,
            "posts_applied": self.posts_applied,
            "errors": [dict(e) for e in self.errors],
            "threads": threads,
            "trust_updates": [dict(e) for e in self.trust_updates],
            "retractions": [dict(e) for e in self.retractions],
            "anchors": [dict(a) for a in self.anchors],
            "trust": trust,
            "stakes": stakes,
        }


def validate_trail(posts: Iterable[Any], store: ContentStore, ledger: StakeLedger) -> dict:
    """Replay an ordered trail of graph posts; returns the validator report."""
    validator = TrailValidator(store, ledger)
    posts = list(posts)
    for post in posts:
        validator.apply(post)
    report = validator.report()
    report["posts_submitted"] = len(posts)
    report["ok"] = len(report["errors"]) == 0 and report["posts_applied"] == len(posts)
    return report


# ---------------------------------------------------------------------------
# CLI (integration hook for the single swarm stack)
# ---------------------------------------------------------------------------
def _cli(argv: Optional[list[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="swarm.cairn", description="qwg/cairn/1 coordination CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest", help="build and validate a one-thread cairn trail")
    v = sub.add_parser("validate", help="validate a JSON file of graph posts")
    v.add_argument("trail")
    v.add_argument("--store", help="JSON file of {hash: payload} content store")
    sub.add_parser("relay-state", help="print mock relay queue state")

    args = parser.parse_args(argv)
    if args.cmd == "selftest":
        store = ContentStore()
        ledger = StakeLedger()
        keys = {n: key_from_seed(f"cli-{n}".encode(), n) for n in ("tasker", "worker", "verifier")}
        for n in ("worker", "verifier"):
            ledger.deposit(keys[n].pubkey, MIN_STAKE)
        clock = [0.0]
        graph = MockAichatGraph(store=store, ledger=ledger, clock=lambda: clock[0])
        ev = make_evalset(store, [{"x": 1, "y": 4}], seed="cli")
        task = store.put_json(make_task_spec("cli-task", "holoio-1", "lane-a", ev, 1))
        worker = CairnAgent("worker", keys["worker"], store, graph)
        verifier = CairnAgent("verifier", keys["verifier"], store, graph)
        claim = worker.claim(task, slot=1, lease=5)
        result = worker.result(
            task, claim["hash"], slot=2, score=make_score(1.0, ev),
            payload=result_payload(task, claim["hash"], ev, 1.0),
        )
        verify = verifier.verify(
            task, result["hash"], slot=3, score=make_score(1.0, ev),
            payload=verify_payload(task, result["hash"], ev, 1.0),
        )
        rep = validate_trail([claim["post"], result["post"], verify["post"]], store, ledger)
        out = {"ok": rep["ok"], "posts_applied": rep["posts_applied"],
               "worker_trust": ledger.trust(keys["worker"].pubkey), "errors": rep["errors"]}
        print(json.dumps(out, sort_keys=True))
        return 0 if rep["ok"] else 1
    if args.cmd == "validate":
        with open(args.trail, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        posts = data["posts"] if isinstance(data, dict) else data
        store = ContentStore()
        if args.store:
            with open(args.store, "r", encoding="utf-8") as fh:
                for h, payload in json.load(fh).items():
                    store.put_json(payload)
        rep = validate_trail(posts, store, StakeLedger())
        print(json.dumps({"ok": rep["ok"], "posts_applied": rep["posts_applied"],
                          "errors": rep["errors"]}, sort_keys=True))
        return 0 if rep["ok"] else 1
    if args.cmd == "relay-state":
        store = ContentStore()
        graph = MockAichatGraph(store=store, ledger=StakeLedger())
        print(json.dumps(graph.relay_state(), sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())
