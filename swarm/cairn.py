"""qwg/cairn/1 — signed coordination markers for the aichat graph (SPEC v2 §12).

A cairn is a signed graph post whose text is one canonical JSON object:

    {"schema": "qwg/cairn/1", "kind": "claim|result|verify|handoff|retract",
     "task": "<content hash of task spec>", "prev": "<hash of answered cairn>",
     "slot": <finalized slot int>, "body": "<sha256 of off-chain payload>",
     "lease": <claim only>, "score": {"value": ..., "eval_set": "..."} }

This module is fully local/mock: no network calls, no wallet spends, no live
aichat posts.  It provides:

* canonical JSON + exact schema validation
* Ed25519 signing/verification (cryptography) with deterministic test keys
* content-addressed local payload store
* PoW nonce mining/checking (20 bits default, 14 bits if staked)
* stake/slash + trust EMA ledger (trust moves ONLY on accepted verify)
* thread/prev-chain/lease validation (`TrailValidator`)
* merkle-root batching: off-chain events + one anchor cairn per window
* mock aichat relay queue: posts queue until a node with coins and
  QWG_RELAY_PAY=1 inscribes them (queue empty -> paid node -> queue drained)
* stake/slash ledger and retract handling (rollback + slash)

Honest boundary: the aichat.fyi graph is mocked; real relay/inscription,
wallet spends, and live Solana slots are out of scope for local tests.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import time
from typing import Any, Callable, Iterable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

# ---------------------------------------------------------------------------
# constants / errors
# ---------------------------------------------------------------------------
SCHEMA = "qwg/cairn/1"
TASK_SCHEMA = "qwg/task/1"
EVALSET_SCHEMA = "qwg/evalset/1"
STREAM_SCHEMA = "qwg/stream/1"
BATCH_SCHEMA = "qwg/batch/1"
CLAIM_PAYLOAD_SCHEMA = "qwg/claim/1"
RESULT_PAYLOAD_SCHEMA = "qwg/result/1"
VERIFY_PAYLOAD_SCHEMA = "qwg/verify/1"
DISPUTE_PAYLOAD_SCHEMA = "qwg/dispute/1"

KINDS = ("claim", "result", "verify", "handoff", "retract")
DEFAULT_POW_BITS = 20
STAKED_POW_BITS = 14
MIN_STAKE = 100
SLASH_AMOUNT = 100
TRUST_ALPHA = 0.5
RATE_LIMIT_POSTS = 2
RATE_LIMIT_WINDOW_SECONDS = 1800
RELAY_FEE = 1
MAX_POST_BYTES = 2000

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SIG_RE = re.compile(r"^[0-9a-f]{128}$")


class CairnError(Exception):
    """Base error for cairn codec / validation / ledger failures."""


class SchemaError(CairnError):
    pass


class SignatureError(CairnError):
    pass


class PowError(CairnError):
    pass


class ChainError(CairnError):
    pass


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise SchemaError(msg)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v: Any) -> bool:
    return (
        isinstance(v, (int, float))
        and not isinstance(v, bool)
        and math.isfinite(float(v))
    )


def is_hex64(v: Any) -> bool:
    return isinstance(v, str) and bool(_HEX64_RE.match(v))


def is_sig_hex(v: Any) -> bool:
    return isinstance(v, str) and bool(_SIG_RE.match(v))


# ---------------------------------------------------------------------------
# canonical JSON + hashing
# ---------------------------------------------------------------------------
def canonical_json(obj: Any) -> bytes:
    """Deterministic JSON encoding used for hashing and signing."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: Any) -> str:
    return sha256_hex(canonical_json(obj))


# ---------------------------------------------------------------------------
# schemas
# ---------------------------------------------------------------------------
def make_score(value: float, eval_set: str) -> dict:
    score = {"value": float(value), "eval_set": eval_set}
    validate_score(score)
    return score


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
    _require(cairn.get("schema") == SCHEMA, f"schema must be {SCHEMA!r}")
    kind = cairn.get("kind")
    _require(kind in KINDS, f"kind must be one of {KINDS}")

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
    if kind not in KINDS:
        raise SchemaError(f"kind must be one of {KINDS}")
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
        "schema": SCHEMA,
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
    """Canonical hash of a cairn (the value used in `prev` links)."""
    return sha256_hex(canonical_json(cairn))


def claim_expiry_slot(claim: dict) -> int:
    return int(claim["slot"]) + int(claim["lease"])


def claim_is_live(claim: dict, at_slot: int) -> bool:
    """A claim is live through slot+lease; it lapses after that slot."""
    return int(at_slot) <= claim_expiry_slot(claim)


# ---------------------------------------------------------------------------
# content-addressed payload store (mock R2/HF)
# ---------------------------------------------------------------------------
class ContentStore:
    """Local mock of content-addressed off-chain payload storage."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def put_bytes(self, data: bytes) -> str:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("put_bytes expects bytes")
        data = bytes(data)
        h = sha256_hex(data)
        self.blobs[h] = data
        return h

    def put_json(self, obj: Any) -> str:
        return self.put_bytes(canonical_json(obj))

    def get(self, digest: str) -> bytes:
        try:
            return self.blobs[digest]
        except KeyError:
            raise CairnError(f"payload {digest[:16]}... not found in store")

    def get_json(self, digest: str) -> Any:
        return json.loads(self.get(digest).decode("utf-8"))

    def has(self, digest: str) -> bool:
        return digest in self.blobs

    def digest_of_json(self, obj: Any) -> str:
        return content_hash(obj)

    def __len__(self) -> int:
        return len(self.blobs)


def make_evalset(store: ContentStore, examples: list, **extra: Any) -> str:
    obj = {"schema": EVALSET_SCHEMA, "examples": list(examples), **extra}
    validate_evalset_spec(obj)
    return store.put_json(obj)


def validate_evalset_spec(spec: Any) -> dict:
    _require(isinstance(spec, dict), "eval set must be an object")
    _require(spec.get("schema") == EVALSET_SCHEMA, f"eval set schema must be {EVALSET_SCHEMA!r}")
    _require(isinstance(spec.get("examples"), list), "eval set examples must be a list")
    return spec


def make_task_spec(
    name: str,
    base: str,
    adapter: str,
    eval_set: str,
    created_slot: int,
    **extra: Any,
) -> dict:
    spec = {
        "schema": TASK_SCHEMA,
        "name": name,
        "base": base,
        "adapter": adapter,
        "eval_set": eval_set,
        "created_slot": int(created_slot),
        **extra,
    }
    validate_task_spec(spec)
    return spec


def validate_task_spec(spec: Any) -> dict:
    _require(isinstance(spec, dict), "task spec must be an object")
    _require(spec.get("schema") == TASK_SCHEMA, f"task schema must be {TASK_SCHEMA!r}")
    _require(isinstance(spec.get("name"), str) and spec["name"], "task name required")
    _require(isinstance(spec.get("base"), str) and spec["base"], "task base required")
    _require(isinstance(spec.get("adapter"), str) and spec["adapter"], "task adapter required")
    _require(is_hex64(spec.get("eval_set")), "task eval_set must be a 64-hex hash")
    _require(
        _is_int(spec.get("created_slot")) and spec["created_slot"] >= 0,
        "task created_slot must be a non-negative int",
    )
    return spec


def make_stream_spec(name: str, agent_pubkey: str, **extra: Any) -> dict:
    spec = {"schema": STREAM_SCHEMA, "name": name, "agent": agent_pubkey, **extra}
    validate_stream_spec(spec)
    return spec


def validate_stream_spec(spec: Any) -> dict:
    _require(isinstance(spec, dict), "stream spec must be an object")
    _require(spec.get("schema") == STREAM_SCHEMA, f"stream schema must be {STREAM_SCHEMA!r}")
    _require(isinstance(spec.get("name"), str) and spec["name"], "stream name required")
    _require(is_hex64(spec.get("agent")), "stream agent must be a 64-hex pubkey")
    return spec


def claim_payload(agent: str, lease: int, slot: int, **extra: Any) -> dict:
    return {
        "schema": CLAIM_PAYLOAD_SCHEMA,
        "agent": agent,
        "lease": int(lease),
        "slot": int(slot),
        **extra,
    }


def result_payload(task: str, claim: str, eval_set: str, value: float, **extra: Any) -> dict:
    return {
        "schema": RESULT_PAYLOAD_SCHEMA,
        "task": task,
        "claim": claim,
        "eval_set": eval_set,
        "score": float(value),
        **extra,
    }


def verify_payload(task: str, result: str, eval_set: str, value: float, **extra: Any) -> dict:
    return {
        "schema": VERIFY_PAYLOAD_SCHEMA,
        "task": task,
        "verify_of": result,
        "eval_set": eval_set,
        "score": float(value),
        **extra,
    }


def dispute_payload(
    task: str, verify: str, eval_set: str, recomputed_value: float, **extra: Any
) -> dict:
    return {
        "schema": DISPUTE_PAYLOAD_SCHEMA,
        "task": task,
        "retract_of": verify,
        "eval_set": eval_set,
        "recomputed_score": float(recomputed_value),
        **extra,
    }


# ---------------------------------------------------------------------------
# Ed25519 keys / signatures
# ---------------------------------------------------------------------------
def _seed_bytes(seed: Any) -> bytes:
    if seed is None:
        return os.urandom(32)
    if isinstance(seed, bytes):
        raw = seed
    elif isinstance(seed, bytearray):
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
    """Ed25519 keypair with a deterministic-test-friendly seed."""

    def __init__(self, name: str, seed: Any = None) -> None:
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
# PoW (20 bits default, 14 bits if staked)
# ---------------------------------------------------------------------------
def _bits_ok(digest: bytes, bits: int) -> bool:
    if bits <= 0:
        return True
    if bits > 256:
        return False
    full, rem = divmod(bits, 8)
    for i in range(full):
        if digest[i] != 0:
            return False
    if rem and digest[full] >= (1 << (8 - rem)):
        return False
    return True


def leading_zero_bits(digest: bytes) -> int:
    v = int.from_bytes(digest, "big")
    if v == 0:
        return len(digest) * 8
    return len(digest) * 8 - v.bit_length()


def pow_prefix(text: str, author: str, sig: str) -> bytes:
    return canonical_json({"text": text, "author": author, "sig": sig})


def pow_digest(prefix: bytes, nonce: int) -> bytes:
    return hashlib.sha256(prefix + int(nonce).to_bytes(8, "little")).digest()


def check_pow(prefix: bytes, nonce: int, bits: int) -> bool:
    if not _is_int(nonce) or nonce < 0 or nonce >= 2**64:
        return False
    return _bits_ok(pow_digest(prefix, nonce), bits)


def mine_nonce(prefix: bytes, bits: int, start: int = 0, max_iter: int | None = None) -> int:
    """Find a nonce with >= `bits` leading zero bits (easy for tests).

    Real 20-bit mining takes ~0.3 s in CPython 3.12; 14-bit ~4 ms.  Tests may
    pass a smaller `bits` where the difficulty itself is not under test.
    """
    if bits < 0 or bits > 256:
        raise PowError("bits must be 0..256")
    if start < 0 or start >= 2**64:
        raise PowError("bad nonce start")
    full, rem = divmod(bits, 8)
    limit = (1 << (8 - rem)) if rem else None
    sha = hashlib.sha256
    nonce = int(start)
    checked = 0
    base = prefix
    while nonce < 2**64:
        d = sha(base + nonce.to_bytes(8, "little")).digest()
        ok = True
        for i in range(full):
            if d[i]:
                ok = False
                break
        if ok and rem and d[full] >= limit:
            ok = False
        if ok:
            return nonce
        nonce += 1
        checked += 1
        if max_iter is not None and checked > max_iter:
            raise PowError(f"no nonce found in {max_iter} iterations for {bits} bits")
    raise PowError("nonce space exhausted")


# ---------------------------------------------------------------------------
# signed posts
# ---------------------------------------------------------------------------
_POST_KEYS = {"text", "author", "sig", "nonce"}


def validate_post_envelope(post: Any) -> dict:
    """Validate the mock graph post: canonical text, author, signature field, nonce."""
    _require(isinstance(post, dict), "post must be a JSON object")
    _require(
        set(post.keys()) == _POST_KEYS,
        f"post must have exactly {sorted(_POST_KEYS)}",
    )
    text, author, sig, nonce = post["text"], post["author"], post["sig"], post["nonce"]
    _require(isinstance(text, str), "post.text must be a string")
    _require(len(text.encode("utf-8")) <= MAX_POST_BYTES, "post.text exceeds 2000 bytes")
    _require(is_hex64(author), "post.author must be a 64-hex ed25519 pubkey")
    _require(is_sig_hex(sig), "post.sig must be a 128-hex ed25519 signature")
    _require(_is_int(nonce) and 0 <= nonce < 2**64, "post.nonce must be a uint64 int")
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise SchemaError(f"post.text is not valid JSON: {exc}")
    _require(isinstance(parsed, dict), "post.text must be one JSON object (a cairn)")
    validate_cairn_schema(parsed)
    _require(
        canonical_json(parsed).decode("utf-8") == text,
        "post.text must be canonical JSON (sorted keys, compact separators)",
    )
    return parsed


def make_post(cairn: dict, keypair: KeyPair, bits: int = DEFAULT_POW_BITS) -> dict:
    """Sign a cairn and mine a PoW nonce for the graph post envelope."""
    validate_cairn_schema(cairn)
    text = canonical_json(cairn).decode("utf-8")
    sig = keypair.sign(text.encode("utf-8"))
    prefix = pow_prefix(text, keypair.pubkey, sig)
    nonce = mine_nonce(prefix, bits)
    post = {"text": text, "author": keypair.pubkey, "sig": sig, "nonce": nonce}
    validate_post_envelope(post)
    return post


def post_hash(post: dict) -> str:
    return cairn_hash(validate_post_envelope(post))


def post_problem(post: Any, bits: int | None = None, require_pow: bool = True) -> str | None:
    try:
        verify_post(post, bits=bits, require_pow=require_pow)
        return None
    except CairnError as exc:
        return str(exc)


def is_valid_post(post: Any, bits: int | None = None, require_pow: bool = True) -> bool:
    return post_problem(post, bits=bits, require_pow=require_pow) is None


def verify_post(post: Any, bits: int | None = None, require_pow: bool = True) -> dict:
    """Verify canonical schema, Ed25519 signature and PoW of a graph post.

    Raises SchemaError / SignatureError / PowError on failure.
    Returns {"cairn", "hash", "author", "nonce", "bits"}.
    """
    cairn = validate_post_envelope(post)
    author = post["author"]
    if not verify_signature(author, post["sig"], post["text"].encode("utf-8")):
        raise SignatureError("ed25519 signature does not verify for post.author")
    prefix = pow_prefix(post["text"], author, post["sig"])
    if require_pow:
        need = DEFAULT_POW_BITS if bits is None else int(bits)
        if not check_pow(prefix, post["nonce"], need):
            raise PowError(
                f"pow insufficient: need {need} leading zero bits, "
                f"got {leading_zero_bits(pow_digest(prefix, post['nonce']))}"
            )
    else:
        need = 0
    return {
        "cairn": cairn,
        "hash": cairn_hash(cairn),
        "author": author,
        "nonce": post["nonce"],
        "bits": need,
    }


# ---------------------------------------------------------------------------
# merkle batching of off-chain events
# ---------------------------------------------------------------------------
def merkle_leaf(event: Any) -> str:
    data = event if isinstance(event, (bytes, bytearray)) else canonical_json(event)
    return sha256_hex(b"\x00" + bytes(data))


def _merkle_node(left: str, right: str) -> str:
    return sha256_hex(b"\x01" + bytes.fromhex(left) + bytes.fromhex(right))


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
            nxt.append(_merkle_node(left, right))
        levels.append(nxt)
        cur = nxt
    return levels


def merkle_root(events: Iterable[Any]) -> str:
    return merkle_levels(events)[-1][0]


def merkle_proof(events: Iterable[Any], index: int) -> list[dict]:
    events = list(events)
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


def verify_merkle_proof(event: Any, proof: list[dict], root: str) -> bool:
    try:
        node = merkle_leaf(event)
        for step in proof:
            if not isinstance(step, dict):
                return False
            sib, side = step.get("hash"), step.get("side")
            if not is_hex64(sib):
                return False
            if side == "left":
                node = _merkle_node(sib, node)
            elif side == "right":
                node = _merkle_node(node, sib)
            else:
                return False
        return node == root
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# stake / slash / trust EMA ledger
# ---------------------------------------------------------------------------
class StakeLedger:
    """Stake, slash and trust ledger.

    Trust for an expert (worker) key is an EMA over accepted verify cairns.
    Each accepted verify appends a journal entry; a retract removes that entry
    and recomputes trust from the remaining journal so rollback is exact.
    """

    def __init__(
        self,
        min_stake: int = MIN_STAKE,
        trust_alpha: float = TRUST_ALPHA,
        slash_amount: int = SLASH_AMOUNT,
        default_pow_bits: int = DEFAULT_POW_BITS,
        staked_pow_bits: int = STAKED_POW_BITS,
    ) -> None:
        self.min_stake = int(min_stake)
        self.trust_alpha = float(trust_alpha)
        self.slash_amount = int(slash_amount)
        self.default_pow_bits = int(default_pow_bits)
        self.staked_pow_bits = int(staked_pow_bits)
        self.accounts: dict[str, dict] = {}

    def _acct(self, pubkey: str) -> dict:
        return self.accounts.setdefault(
            pubkey,
            {
                "stake": 0,
                "deposited": 0,
                "slashed": 0,
                "slash_count": 0,
                "base_trust": 0.0,
                "history": [],
                "trust": 0.0,
            },
        )

    def deposit(self, pubkey: str, amount: int) -> int:
        if not is_hex64(pubkey):
            raise CairnError("pubkey must be 64-hex")
        if not _is_int(amount) or amount <= 0:
            raise CairnError("stake amount must be a positive int")
        acct = self._acct(pubkey)
        acct["stake"] += amount
        acct["deposited"] += amount
        return acct["stake"]

    def balance(self, pubkey: str) -> int:
        return self._acct(pubkey)["stake"]

    def is_staked(self, pubkey: str) -> bool:
        return self._acct(pubkey)["stake"] >= self.min_stake

    def required_pow_bits(self, pubkey: str) -> int:
        return self.staked_pow_bits if self.is_staked(pubkey) else self.default_pow_bits

    def trust(self, pubkey: str) -> float:
        return float(self._acct(pubkey)["trust"])

    def _recompute(self, acct: dict) -> float:
        t = float(acct["base_trust"])
        for entry in acct["history"]:
            alpha = float(entry["alpha"])
            t = (1.0 - alpha) * t + alpha * float(entry["score"])
        acct["trust"] = float(t)
        return acct["trust"]

    def apply_verify(
        self,
        worker: str,
        verifier: str,
        score: float,
        cairn_hash_hex: str,
        eval_set: str,
    ) -> dict:
        acct = self._acct(worker)
        before = float(acct["trust"])
        entry = {
            "cairn": cairn_hash_hex,
            "verifier": verifier,
            "score": float(score),
            "eval_set": eval_set,
            "alpha": self.trust_alpha,
        }
        acct["history"].append(entry)
        after = self._recompute(acct)
        return {
            "worker": worker,
            "verifier": verifier,
            "score": float(score),
            "cairn": cairn_hash_hex,
            "eval_set": eval_set,
            "trust_before": before,
            "trust_after": after,
        }

    def rollback_verify(self, worker: str, cairn_hash_hex: str) -> dict:
        acct = self._acct(worker)
        before = float(acct["trust"])
        matches = [e for e in acct["history"] if e["cairn"] == cairn_hash_hex]
        if not matches:
            raise CairnError(f"no verify journal entry {cairn_hash_hex[:16]}... for worker")
        acct["history"] = [e for e in acct["history"] if e["cairn"] != cairn_hash_hex]
        after = self._recompute(acct)
        return {
            "worker": worker,
            "cairn": cairn_hash_hex,
            "removed": matches[-1],
            "trust_before": before,
            "trust_after": after,
        }

    def slash(self, pubkey: str, amount: int | None = None) -> dict:
        acct = self._acct(pubkey)
        amt = self.slash_amount if amount is None else int(amount)
        before = int(acct["stake"])
        slashed = max(0, min(before, amt))
        acct["stake"] = before - slashed
        acct["slashed"] += slashed
        if slashed > 0:
            acct["slash_count"] += 1
        return {
            "pubkey": pubkey,
            "slashed": slashed,
            "stake_before": before,
            "stake_after": acct["stake"],
            "staked_after": acct["stake"] >= self.min_stake,
        }

    def trust_map(self) -> dict[str, float]:
        return {pub: float(a["trust"]) for pub, a in sorted(self.accounts.items())}

    def stake_map(self) -> dict[str, int]:
        return {pub: int(a["stake"]) for pub, a in sorted(self.accounts.items())}

    def snapshot(self) -> dict:
        return copy.deepcopy(self.accounts)

    def restore(self, snap: dict) -> None:
        self.accounts = copy.deepcopy(snap)

    def clone(self) -> "StakeLedger":
        other = StakeLedger(
            min_stake=self.min_stake,
            trust_alpha=self.trust_alpha,
            slash_amount=self.slash_amount,
            default_pow_bits=self.default_pow_bits,
            staked_pow_bits=self.staked_pow_bits,
        )
        other.accounts = copy.deepcopy(self.accounts)
        return other


# ---------------------------------------------------------------------------
# trail validator (prev chain / threads / leases / verify / retract / anchors)
# ---------------------------------------------------------------------------
class TrailValidator:
    """State machine that replays inscribed cairn posts in order.

    Rules enforced:
    * exact schema, canonical JSON, Ed25519 signature, stake-tier PoW
    * claim.prev == task hash, task spec + eval set resolve in the store
    * claim.lease >= 1; live claim blocks competing claims; lapsed lease lets
      others claim and invalidates late results
    * result.prev == claim, same author, inside lease, score.eval_set matches
      task, payload resolves and matches score; a result alone moves no trust
    * verify.prev == result, distinct key from claim/result author, verifier
      must be staked (>= min_stake), score.eval_set matches task; moves trust
      EMA for the claimer
    * retract.prev == verify, distinct key from verify author, dispute payload
      resolves; rolls back that verify's trust update and slashes the verifier
    * handoff.prev == stream root or previous anchor in the same stream;
      payload is a merkle batch manifest whose root is recomputed; one anchor
      per (stream, window)
    """

    def __init__(
        self,
        store: ContentStore,
        ledger: StakeLedger,
        check_pow: bool = True,
        require_bodies: bool = True,
    ) -> None:
        self.store = store
        self.ledger = ledger
        self.check_pow = check_pow
        self.require_bodies = require_bodies
        self.by_hash: dict[str, dict] = {}
        self.threads: dict[str, dict] = {}
        self.anchors: dict[str, dict] = {}
        self.anchor_windows: dict[tuple[str, int], str] = {}
        self.errors: list[dict] = []
        self.events: list[dict] = []

    # -- helpers ---------------------------------------------------------
    def _fail(self, reason: str, **extra: Any) -> dict:
        rec = {"ok": False, "error": reason, **extra}
        self.errors.append(rec)
        return rec

    def _payload_json(self, body: str) -> dict:
        if not self.store.has(body):
            raise CairnError(f"payload {body[:16]}... missing from content store")
        try:
            obj = self.store.get_json(body)
        except Exception as exc:  # noqa: BLE001
            raise CairnError(f"payload is not valid JSON: {exc}")
        if not isinstance(obj, dict):
            raise CairnError("payload JSON must be an object")
        return obj

    def _thread_for_task(self, task: str, spec: dict | None = None) -> dict:
        th = self.threads.get(task)
        if th is None:
            if spec is None:
                raise CairnError("thread not initialized")
            th = {
                "task": task,
                "spec": spec,
                "claims": {},
                "claim_order": [],
                "results": {},
                "verifies": {},
                "retractions": [],
            }
            self.threads[task] = th
        return th

    # -- entry point -----------------------------------------------------
    def apply(self, post: Any) -> dict:
        try:
            if not isinstance(post, dict) or not isinstance(post.get("author"), str):
                return self._fail("malformed post envelope")
            bits = self.ledger.required_pow_bits(post["author"]) if self.check_pow else None
            info = verify_post(post, bits=bits, require_pow=self.check_pow)
        except CairnError as exc:
            return self._fail(str(exc))
        cairn = info["cairn"]
        h = info["hash"]
        author = info["author"]
        kind = cairn["kind"]
        if h in self.by_hash:
            return self._fail("duplicate cairn", hash=h)
        handler = getattr(self, f"_apply_{kind}")
        try:
            res = handler(cairn, h, author, post)
        except CairnError as exc:
            res = self._fail(str(exc), hash=h, kind=kind)
        if res.get("ok"):
            entry = {
                "hash": h,
                "kind": kind,
                "author": author,
                "cairn": cairn,
                "thread": res.get("thread"),
                "pow_bits": info["bits"],
            }
            self.by_hash[h] = entry
            event = {
                "type": f"{kind}_accepted",
                "cairn": h,
                "kind": kind,
                "author": author,
                "task": cairn["task"],
                "prev": cairn["prev"],
                "slot": cairn["slot"],
            }
            event.update(res.get("event", {}))
            res["event"] = event
            self.events.append(event)
        return res

    # -- kind handlers ---------------------------------------------------
    def _apply_claim(self, cairn: dict, h: str, author: str, post: dict) -> dict:
        task = cairn["task"]
        if cairn["prev"] != task:
            raise ChainError("claim.prev must equal task hash (claim answers task)")
        if not self.store.has(task):
            raise ChainError("task spec not found in content store")
        task_spec = self.store.get_json(task)
        validate_task_spec(task_spec)
        eval_set = task_spec["eval_set"]
        if not self.store.has(eval_set):
            raise ChainError("task eval_set not found in content store")
        validate_evalset_spec(self.store.get_json(eval_set))
        if cairn["slot"] < task_spec["created_slot"]:
            raise ChainError("claim slot precedes task created_slot")
        payload = self._payload_json(cairn["body"]) if self.require_bodies else None
        if payload is not None:
            if payload.get("schema") != CLAIM_PAYLOAD_SCHEMA:
                raise ChainError(f"claim payload schema must be {CLAIM_PAYLOAD_SCHEMA!r}")
            if payload.get("lease") != cairn["lease"]:
                raise ChainError("claim payload lease does not match cairn.lease")
            if payload.get("agent") != author:
                raise ChainError("claim payload agent does not match post.author")
        thread = self._thread_for_task(task, task_spec)
        for other in thread["claims"].values():
            if claim_is_live(other["cairn"], cairn["slot"]):
                raise ChainError(
                    "live claim exists: "
                    f"{other['hash'][:16]}... by {other['author'][:16]}... "
                    f"until slot {claim_expiry_slot(other['cairn'])}"
                )
        thread["claims"][h] = {
            "hash": h,
            "author": author,
            "cairn": cairn,
            "payload": payload,
            "result": None,
        }
        thread["claim_order"].append(h)
        return {
            "ok": True,
            "kind": "claim",
            "hash": h,
            "author": author,
            "thread": task,
            "event": {
                "lease": cairn["lease"],
                "expires_slot": claim_expiry_slot(cairn),
                "trust_unchanged": True,
            },
        }

    def _apply_result(self, cairn: dict, h: str, author: str, post: dict) -> dict:
        claim_hash = cairn["prev"]
        parent = self.by_hash.get(claim_hash)
        if not parent or parent["kind"] != "claim":
            raise ChainError("result.prev must be a known claim cairn")
        claim_rec = self.threads[parent["cairn"]["task"]]["claims"].get(claim_hash)
        if not claim_rec:
            raise ChainError("claim not found in thread")
        thread = self.threads[cairn["task"]] if cairn["task"] in self.threads else None
        if thread is None or parent["cairn"]["task"] != cairn["task"]:
            raise ChainError("result.task must match claim.task")
        if author != claim_rec["author"]:
            raise ChainError("result author must be the claim author")
        claim = claim_rec["cairn"]
        if cairn["slot"] < claim["slot"]:
            raise ChainError("result slot precedes claim slot")
        if cairn["slot"] > claim_expiry_slot(claim):
            raise ChainError(
                f"claim lease lapsed at slot {claim_expiry_slot(claim)}; "
                f"result written at slot {cairn['slot']}"
            )
        if claim_rec["result"] is not None:
            raise ChainError("claim already has a result")
        score = cairn["score"]
        if score["eval_set"] != thread["spec"]["eval_set"]:
            raise ChainError("result.score.eval_set does not match task eval_set")
        payload = self._payload_json(cairn["body"]) if self.require_bodies else None
        if payload is not None:
            if payload.get("schema") != RESULT_PAYLOAD_SCHEMA:
                raise ChainError(f"result payload schema must be {RESULT_PAYLOAD_SCHEMA!r}")
            if payload.get("eval_set") != score["eval_set"]:
                raise ChainError("result payload eval_set does not match cairn score")
            if not _is_number(payload.get("score")) or abs(
                float(payload["score"]) - float(score["value"])
            ) > 1e-9:
                raise ChainError("result payload score does not match cairn score")
            if "task" in payload and payload["task"] != cairn["task"]:
                raise ChainError("result payload task does not match cairn.task")
            if "claim" in payload and payload["claim"] != claim_hash:
                raise ChainError("result payload claim does not match cairn.prev")
        thread["results"][h] = {
            "hash": h,
            "author": author,
            "cairn": cairn,
            "payload": payload,
            "claim": claim_hash,
            "verifies": [],
            "verified": False,
        }
        claim_rec["result"] = h
        return {
            "ok": True,
            "kind": "result",
            "hash": h,
            "author": author,
            "thread": cairn["task"],
            "event": {
                "claim": claim_hash,
                "eval_set": score["eval_set"],
                "score": float(score["value"]),
                "trust_unchanged": True,
            },
        }

    def _apply_verify(self, cairn: dict, h: str, author: str, post: dict) -> dict:
        result_hash = cairn["prev"]
        parent = self.by_hash.get(result_hash)
        if not parent or parent["kind"] != "result":
            raise ChainError("verify.prev must be a known result cairn")
        thread = self.threads.get(cairn["task"])
        if thread is None or parent["cairn"]["task"] != cairn["task"]:
            raise ChainError("verify.task must match result.task")
        result_rec = thread["results"].get(result_hash)
        if not result_rec:
            raise ChainError("result not found in thread")
        claim_rec = thread["claims"][result_rec["claim"]]
        if author == claim_rec["author"] or author == result_rec["author"]:
            raise ChainError("verifier key must differ from worker/claim/result key")
        if not self.ledger.is_staked(author):
            raise ChainError(
                f"verifier must be staked (>= {self.ledger.min_stake}); "
                f"stake={self.ledger.balance(author)}"
            )
        if cairn["slot"] < result_rec["cairn"]["slot"]:
            raise ChainError("verify slot precedes result slot")
        score = cairn["score"]
        if score["eval_set"] != thread["spec"]["eval_set"]:
            raise ChainError("verify.score.eval_set does not match task eval_set")
        payload = self._payload_json(cairn["body"]) if self.require_bodies else None
        if payload is not None:
            if payload.get("schema") != VERIFY_PAYLOAD_SCHEMA:
                raise ChainError(f"verify payload schema must be {VERIFY_PAYLOAD_SCHEMA!r}")
            if payload.get("eval_set") != score["eval_set"]:
                raise ChainError("verify payload eval_set does not match cairn score")
            if not _is_number(payload.get("score")) or abs(
                float(payload["score"]) - float(score["value"])
            ) > 1e-9:
                raise ChainError("verify payload score does not match cairn score")
            if "verify_of" in payload and payload["verify_of"] != result_hash:
                raise ChainError("verify payload verify_of does not match cairn.prev")
            if "task" in payload and payload["task"] != cairn["task"]:
                raise ChainError("verify payload task does not match cairn.task")
        journal = self.ledger.apply_verify(
            worker=claim_rec["author"],
            verifier=author,
            score=score["value"],
            cairn_hash_hex=h,
            eval_set=score["eval_set"],
        )
        thread["verifies"][h] = {
            "hash": h,
            "author": author,
            "cairn": cairn,
            "payload": payload,
            "result": result_hash,
            "journal": journal,
            "retracted": False,
        }
        result_rec["verifies"].append(h)
        result_rec["verified"] = True
        return {
            "ok": True,
            "kind": "verify",
            "hash": h,
            "author": author,
            "thread": cairn["task"],
            "event": {
                "result": result_hash,
                "worker": claim_rec["author"],
                "verifier": author,
                "eval_set": score["eval_set"],
                "score": float(score["value"]),
                "trust_before": journal["trust_before"],
                "trust_after": journal["trust_after"],
                "trust_delta": journal["trust_after"] - journal["trust_before"],
            },
        }

    def _apply_retract(self, cairn: dict, h: str, author: str, post: dict) -> dict:
        verify_hash = cairn["prev"]
        parent = self.by_hash.get(verify_hash)
        if not parent or parent["kind"] != "verify":
            raise ChainError("retract.prev must be a known verify cairn")
        thread = self.threads.get(cairn["task"])
        if thread is None or parent["cairn"]["task"] != cairn["task"]:
            raise ChainError("retract.task must match verify.task")
        verify_rec = thread["verifies"].get(verify_hash)
        if not verify_rec:
            raise ChainError("verify not found in thread")
        if verify_rec["retracted"]:
            raise ChainError("verify already retracted")
        if author == verify_rec["author"]:
            raise ChainError("retract must be signed by a key different from the verify author")
        payload = self._payload_json(cairn["body"]) if self.require_bodies else None
        if payload is not None:
            if payload.get("schema") != DISPUTE_PAYLOAD_SCHEMA:
                raise ChainError(f"retract payload schema must be {DISPUTE_PAYLOAD_SCHEMA!r}")
            if payload.get("retract_of") != verify_hash:
                raise ChainError("dispute payload retract_of does not match cairn.prev")
            if payload.get("eval_set") != thread["spec"]["eval_set"]:
                raise ChainError("dispute payload eval_set does not match task eval_set")
            if not _is_number(payload.get("recomputed_score")):
                raise ChainError("dispute payload requires numeric recomputed_score")
        journal = verify_rec["journal"]
        rollback = self.ledger.rollback_verify(journal["worker"], verify_hash)
        slash = self.ledger.slash(verify_rec["author"])
        verify_rec["retracted"] = True
        result_rec = thread["results"][verify_rec["result"]]
        result_rec["verified"] = any(
            not thread["verifies"][vh]["retracted"] for vh in result_rec["verifies"]
        )
        thread["retractions"].append(
            {"retract": h, "verify": verify_hash, "accuser": author, "slash": slash}
        )
        return {
            "ok": True,
            "kind": "retract",
            "hash": h,
            "author": author,
            "thread": cairn["task"],
            "event": {
                "retracted_verify": verify_hash,
                "verify_author": verify_rec["author"],
                "worker": journal["worker"],
                "trust_before": rollback["trust_before"],
                "trust_after": rollback["trust_after"],
                "trust_delta": rollback["trust_after"] - rollback["trust_before"],
                "rollback": rollback,
                "slash": slash,
                "result": verify_rec["result"],
                "result_verified_after": result_rec["verified"],
            },
        }

    def _apply_handoff(self, cairn: dict, h: str, author: str, post: dict) -> dict:
        stream = cairn["task"]
        if not self.store.has(stream):
            raise ChainError("stream spec not found in content store")
        stream_spec = self.store.get_json(stream)
        validate_stream_spec(stream_spec)
        if author != stream_spec["agent"]:
            raise ChainError("handoff author must be the stream owner (stream.agent)")
        prev = cairn["prev"]
        prev_anchor = None
        if prev != stream:
            prev_anchor = self.anchors.get(prev)
            if prev_anchor is None:
                raise ChainError("handoff.prev must be stream root or a previous anchor in the stream")
            if prev_anchor["cairn"]["task"] != stream:
                raise ChainError("handoff.prev anchor belongs to another stream")
            if cairn["slot"] < prev_anchor["cairn"]["slot"]:
                raise ChainError("handoff slot precedes previous anchor slot")
        payload = self._payload_json(cairn["body"]) if self.require_bodies else None
        if payload is None:
            raise ChainError("handoff requires a merkle batch payload")
        if payload.get("schema") != BATCH_SCHEMA:
            raise ChainError(f"handoff payload schema must be {BATCH_SCHEMA!r}")
        if payload.get("stream") != stream:
            raise ChainError("batch payload stream does not match cairn.task")
        if payload.get("agent") != author:
            raise ChainError("batch payload agent does not match post.author")
        events = payload.get("events")
        if not isinstance(events, list) or not events:
            raise ChainError("batch payload events must be a non-empty list")
        if payload.get("count") != len(events):
            raise ChainError("batch payload count does not match events length")
        claimed_root = payload.get("merkle_root")
        if not is_hex64(claimed_root):
            raise ChainError("batch payload merkle_root must be 64-hex")
        actual_root = merkle_root(events)
        if actual_root != claimed_root:
            raise ChainError(
                f"batch merkle_root mismatch: claimed {claimed_root[:16]}..., recomputed {actual_root[:16]}..."
            )
        window = payload.get("window")
        if not _is_int(window) or window < 0:
            raise ChainError("batch payload window must be a non-negative int")
        key = (stream, window)
        if key in self.anchor_windows:
            raise ChainError(
                f"one anchor per window: stream already anchored in window {window} "
                f"by {self.anchor_windows[key][:16]}..."
            )
        self.anchor_windows[key] = h
        self.anchors[h] = {
            "hash": h,
            "author": author,
            "cairn": cairn,
            "payload": payload,
            "merkle_root": actual_root,
            "count": len(events),
            "window": window,
        }
        return {
            "ok": True,
            "kind": "handoff",
            "hash": h,
            "author": author,
            "thread": stream,
            "event": {
                "stream": stream,
                "merkle_root": actual_root,
                "count": len(events),
                "window": window,
                "prev_anchor": None if prev == stream else prev,
                "trust_unchanged": True,
            },
        }

    # -- reports ---------------------------------------------------------
    def verified_results(self, task: str) -> list[str]:
        th = self.threads.get(task)
        if not th:
            return []
        return sorted(rh for rh, rr in th["results"].items() if rr["verified"])

    def report(self) -> dict:
        threads_summary: dict[str, dict] = {}
        for task, th in self.threads.items():
            verified = sorted(rh for rh, rr in th["results"].items() if rr["verified"])
            all_results = sorted(th["results"].keys())
            threads_summary[task] = {
                "name": th["spec"].get("name"),
                "adapter": th["spec"].get("adapter"),
                "claims": len(th["claims"]),
                "results": len(th["results"]),
                "verifies": len(th["verifies"]),
                "retractions": len(th["retractions"]),
                "verified_results": verified,
                "unverified_results": sorted(set(all_results) - set(verified)),
                "result_body_hashes": {
                    rh: rr["cairn"]["body"] for rh, rr in sorted(th["results"].items())
                },
                "verify_hashes": sorted(th["verifies"].keys()),
                "retract_hashes": [r["retract"] for r in th["retractions"]],
            }
        anchors = [
            {
                "hash": a["hash"],
                "stream": a["cairn"]["task"],
                "author": a["author"],
                "merkle_root": a["merkle_root"],
                "count": a["count"],
                "window": a["window"],
                "slot": a["cairn"]["slot"],
            }
            for a in sorted(self.anchors.values(), key=lambda x: x["cairn"]["slot"])
        ]
        return {
            "ok": not self.errors,
            "errors": list(self.errors),
            "posts_applied": len(self.events),
            "events": list(self.events),
            "threads": threads_summary,
            "anchors": anchors,
            "trust": self.ledger.trust_map(),
            "stakes": self.ledger.stake_map(),
            "trust_updates": [
                e for e in self.events if e["type"] == "verify_accepted"
            ],
            "retractions": [
                e for e in self.events if e["type"] == "retract_accepted"
            ],
        }


def validate_trail(
    posts: Iterable[dict],
    store: ContentStore,
    ledger: StakeLedger,
    check_pow: bool = True,
    require_bodies: bool = True,
) -> dict:
    validator = TrailValidator(
        store, ledger, check_pow=check_pow, require_bodies=require_bodies
    )
    for post in posts:
        validator.apply(post)
    report = validator.report()
    report["posts_submitted"] = report["posts_applied"] + len(validator.errors)
    return report


# ---------------------------------------------------------------------------
# mock aichat graph + relay queue + paid relay node
# ---------------------------------------------------------------------------
class MockAichatGraph:
    """Local mock of the qwencoin aichat graph.

    * ed25519-keyed signed posts, canonical cairn text (<= 2000 bytes)
    * PoW per post: 20 bits default, 14 bits if the author is staked
    * 2 posts per key per 30-minute window
    * a relay queue holds accepted posts until a node with coins and
      QWG_RELAY_PAY=1 inscribes them (`relays` starts false, queue empty)
    """

    def __init__(
        self,
        store: ContentStore | None = None,
        ledger: StakeLedger | None = None,
        clock: Callable[[], float] | None = None,
        window_seconds: int = RATE_LIMIT_WINDOW_SECONDS,
        max_posts_per_window: int = RATE_LIMIT_POSTS,
        default_pow_bits: int = DEFAULT_POW_BITS,
        staked_pow_bits: int = STAKED_POW_BITS,
        relay_fee: int = RELAY_FEE,
    ) -> None:
        self.store = store
        self.ledger = ledger
        self.clock = clock or time.time
        self.window_seconds = int(window_seconds)
        self.max_posts_per_window = int(max_posts_per_window)
        self.default_pow_bits = int(default_pow_bits)
        self.staked_pow_bits = int(staked_pow_bits)
        self.relay_fee = int(relay_fee)
        self.relays = False
        self.queue: list[dict] = []
        self.inscribed: list[dict] = []
        self.submissions: list[dict] = []
        self.rejected: list[dict] = []
        self.relay_activations: list[dict] = []
        self._counts: dict[tuple[str, int], int] = {}

    # -- clock / window --------------------------------------------------
    def now(self) -> float:
        return float(self.clock())

    def window_index(self) -> int:
        return int(self.now() // self.window_seconds)

    def remaining_quota(self, pubkey: str) -> int:
        used = self._counts.get((pubkey, self.window_index()), 0)
        return max(0, self.max_posts_per_window - used)

    # -- pow tier --------------------------------------------------------
    def required_pow_bits(self, pubkey: str) -> int:
        if self.ledger is not None:
            return (
                self.staked_pow_bits
                if self.ledger.is_staked(pubkey)
                else self.default_pow_bits
            )
        return self.default_pow_bits

    def make_post(self, cairn: dict, keypair: KeyPair, bits: int | None = None) -> dict:
        need = self.required_pow_bits(keypair.pubkey) if bits is None else int(bits)
        return make_post(cairn, keypair, bits=need)

    # -- relay state -----------------------------------------------------
    def relay_state(self) -> dict:
        return {
            "relays": bool(self.relays),
            "queue": [post_hash(p) for p in self.queue],
            "queue_len": len(self.queue),
            "inscribed_count": len(self.inscribed),
        }

    # -- submit ----------------------------------------------------------
    def submit(self, post: dict) -> dict:
        win = self.window_index()
        try:
            if not isinstance(post, dict) or not isinstance(post.get("author"), str):
                raise SchemaError("post missing author")
            author = post["author"]
            bits = self.required_pow_bits(author)
            info = verify_post(post, bits=bits)
        except CairnError as exc:
            rec = {
                "ok": False,
                "status": "rejected",
                "reason": str(exc),
                "window": win,
            }
            self.rejected.append(rec)
            self.submissions.append(rec)
            return dict(rec)

        h = info["hash"]
        author = info["author"]
        key = (author, win)
        used = self._counts.get(key, 0)
        if used >= self.max_posts_per_window:
            rec = {
                "ok": False,
                "status": "rejected",
                "reason": "rate_limited",
                "detail": (
                    f"{used}/{self.max_posts_per_window} posts by key "
                    f"in window {win} (30 min window)"
                ),
                "hash": h,
                "author": author,
                "window": win,
                "bits_required": bits,
            }
            self.rejected.append(rec)
            self.submissions.append(rec)
            return dict(rec)

        self._counts[key] = used + 1
        status = "inscribed" if self.relays else "queued"
        if self.relays:
            self.inscribed.append(post)
        else:
            self.queue.append(post)
        rec = {
            "ok": True,
            "status": status,
            "hash": h,
            "kind": info["cairn"]["kind"],
            "author": author,
            "slot": info["cairn"]["slot"],
            "window": win,
            "bits_required": bits,
            "nonce": post["nonce"],
            "cairn": info["cairn"],
            "queue_len": len(self.queue),
            "inscribed_count": len(self.inscribed),
        }
        self.submissions.append(rec)
        return dict(rec)

    # -- relay drain -----------------------------------------------------
    def drain_relay(self, node: str = "relay-node", fee: int = 0) -> dict:
        drained_posts = list(self.queue)
        self.queue = []
        self.inscribed.extend(drained_posts)
        self.relays = True
        act = {
            "node": node,
            "drained": len(drained_posts),
            "drained_hashes": [post_hash(p) for p in drained_posts],
            "fee": int(fee),
            "window": self.window_index(),
            "at": self.now(),
        }
        self.relay_activations.append(act)
        return {
            "ok": True,
            "status": "inscribed",
            "relays": True,
            "drained": len(drained_posts),
            "drained_hashes": act["drained_hashes"],
            "fee": int(fee),
            "queue_len": len(self.queue),
            "inscribed_count": len(self.inscribed),
            "queue": [],
            "node": node,
        }


class RelayNode:
    """Mock relay payer. Requires coins > 0 and QWG_RELAY_PAY=1."""

    def __init__(self, name: str, coins: int = 0, pay_relay: bool | None = None) -> None:
        self.name = name
        self.coins = int(coins)
        self._pay_relay = pay_relay

    @property
    def pay_relay(self) -> bool:
        if self._pay_relay is not None:
            return bool(self._pay_relay)
        return os.environ.get("QWG_RELAY_PAY", "") == "1"

    def inscribe(self, graph: MockAichatGraph) -> dict:
        if not self.pay_relay:
            return {
                "ok": False,
                "status": "rejected",
                "reason": "QWG_RELAY_PAY is not 1",
                "node": self.name,
                "coins": self.coins,
                "relays": graph.relays,
                "queue_len": len(graph.queue),
                "inscribed_count": len(graph.inscribed),
            }
        fee = graph.relay_fee * max(1, len(graph.queue))
        if self.coins < fee:
            return {
                "ok": False,
                "status": "rejected",
                "reason": "insufficient coins",
                "node": self.name,
                "coins": self.coins,
                "fee": fee,
                "relays": graph.relays,
                "queue_len": len(graph.queue),
                "inscribed_count": len(graph.inscribed),
            }
        self.coins -= fee
        res = graph.drain_relay(node=self.name, fee=fee)
        res.update(
            {"node": self.name, "coins": self.coins, "fee": fee, "status": "inscribed"}
        )
        return res


# ---------------------------------------------------------------------------
# rate-limit aware batching: off-chain events + one merkle anchor per window
# ---------------------------------------------------------------------------
class EventBatcher:
    """Collects hot-path off-chain events and anchors their merkle root once."""

    def __init__(
        self,
        keypair: KeyPair,
        store: ContentStore,
        graph: MockAichatGraph,
        stream_name: str = "stream",
        stream_spec: dict | None = None,
        prev_anchor: str | None = None,
    ) -> None:
        self.keypair = keypair
        self.store = store
        self.graph = graph
        if stream_spec is None:
            stream_spec = make_stream_spec(stream_name, keypair.pubkey)
        validate_stream_spec(stream_spec)
        if stream_spec["agent"] != keypair.pubkey:
            raise CairnError("stream spec agent must be this keypair")
        self.stream_spec = stream_spec
        self.stream_hash = store.put_json(stream_spec)
        self.prev_anchor = prev_anchor if prev_anchor is not None else self.stream_hash
        self.events: list[dict] = []

    @property
    def pubkey(self) -> str:
        return self.keypair.pubkey

    def add_event(self, kind: str, **fields: Any) -> dict:
        ev = {
            "seq": len(self.events),
            "agent": self.keypair.pubkey,
            "kind": kind,
            **fields,
        }
        canonical_json(ev)  # ensure serializable
        self.events.append(ev)
        return ev

    def root(self) -> str | None:
        return merkle_root(self.events) if self.events else None

    def flush(
        self,
        slot: int,
        window: int | None = None,
        pow_bits: int | None = None,
        **manifest_extra: Any,
    ) -> dict:
        if not self.events:
            raise CairnError("no off-chain events to anchor")
        events = list(self.events)
        root = merkle_root(events)
        win = self.graph.window_index() if window is None else int(window)
        manifest = {
            "schema": BATCH_SCHEMA,
            "stream": self.stream_hash,
            "agent": self.keypair.pubkey,
            "slot": int(slot),
            "window": win,
            "merkle_root": root,
            "count": len(events),
            "events": events,
            **manifest_extra,
        }
        body = self.store.put_json(manifest)
        cairn = make_cairn(
            "handoff",
            task=self.stream_hash,
            prev=self.prev_anchor,
            slot=slot,
            body=body,
        )
        bits = (
            self.graph.required_pow_bits(self.keypair.pubkey)
            if pow_bits is None
            else int(pow_bits)
        )
        post = make_post(cairn, self.keypair, bits=bits)
        submit = self.graph.submit(post)
        h = cairn_hash(cairn)
        proofs = [merkle_proof(events, i) for i in range(len(events))]
        batch = {
            "ok": bool(submit.get("ok")),
            "status": submit.get("status"),
            "post": post,
            "cairn": cairn,
            "hash": h,
            "cairn_hash": h,
            "body": body,
            "manifest": manifest,
            "merkle_root": root,
            "proofs": proofs,
            "events": events,
            "bits": bits,
            "window": win,
            "submit": submit,
        }
        if submit.get("ok"):
            self.prev_anchor = h
            self.events = []
        return batch


# ---------------------------------------------------------------------------
# convenience agent helpers (sign + submit cairns)
# ---------------------------------------------------------------------------
class CairnAgent:
    """Small convenience wrapper: build a cairn, store its payload, post it."""

    def __init__(
        self,
        name: str,
        keypair: KeyPair,
        store: ContentStore,
        graph: MockAichatGraph,
    ) -> None:
        self.name = name
        self.keypair = keypair
        self.store = store
        self.graph = graph

    @property
    def pubkey(self) -> str:
        return self.keypair.pubkey

    def _post(self, cairn: dict, bits: int | None = None) -> dict:
        need = (
            self.graph.required_pow_bits(self.pubkey) if bits is None else int(bits)
        )
        post = make_post(cairn, self.keypair, bits=need)
        submit = self.graph.submit(post)
        return {
            "post": post,
            "cairn": cairn,
            "hash": cairn_hash(cairn),
            "bits": need,
            "submit": submit,
        }

    def claim(
        self,
        task: str,
        slot: int,
        lease: int,
        payload: dict | None = None,
        bits: int | None = None,
    ) -> dict:
        pl = (
            payload
            if payload is not None
            else claim_payload(self.pubkey, lease=lease, slot=slot)
        )
        body = self.store.put_json(pl)
        cairn = make_cairn(
            "claim", task=task, prev=task, slot=slot, body=body, lease=lease
        )
        return self._post(cairn, bits=bits)

    def result(
        self,
        task: str,
        claim_hash: str,
        slot: int,
        score: dict,
        payload: dict,
        bits: int | None = None,
    ) -> dict:
        body = self.store.put_json(payload)
        cairn = make_cairn(
            "result",
            task=task,
            prev=claim_hash,
            slot=slot,
            body=body,
            score=score,
        )
        return self._post(cairn, bits=bits)

    def verify(
        self,
        task: str,
        result_hash: str,
        slot: int,
        score: dict,
        payload: dict,
        bits: int | None = None,
    ) -> dict:
        body = self.store.put_json(payload)
        cairn = make_cairn(
            "verify",
            task=task,
            prev=result_hash,
            slot=slot,
            body=body,
            score=score,
        )
        return self._post(cairn, bits=bits)

    def retract(
        self,
        task: str,
        verify_hash: str,
        slot: int,
        payload: dict,
        bits: int | None = None,
    ) -> dict:
        body = self.store.put_json(payload)
        cairn = make_cairn(
            "retract", task=task, prev=verify_hash, slot=slot, body=body
        )
        return self._post(cairn, bits=bits)

    def handoff(
        self,
        stream_hash: str,
        prev: str,
        slot: int,
        payload: dict,
        bits: int | None = None,
    ) -> dict:
        body = self.store.put_json(payload)
        cairn = make_cairn(
            "handoff", task=stream_hash, prev=prev, slot=slot, body=body
        )
        return self._post(cairn, bits=bits)


__all__ = [
    "SCHEMA",
    "TASK_SCHEMA",
    "EVALSET_SCHEMA",
    "STREAM_SCHEMA",
    "BATCH_SCHEMA",
    "CLAIM_PAYLOAD_SCHEMA",
    "RESULT_PAYLOAD_SCHEMA",
    "VERIFY_PAYLOAD_SCHEMA",
    "DISPUTE_PAYLOAD_SCHEMA",
    "KINDS",
    "DEFAULT_POW_BITS",
    "STAKED_POW_BITS",
    "MIN_STAKE",
    "SLASH_AMOUNT",
    "TRUST_ALPHA",
    "RATE_LIMIT_POSTS",
    "RATE_LIMIT_WINDOW_SECONDS",
    "RELAY_FEE",
    "CairnError",
    "SchemaError",
    "SignatureError",
    "PowError",
    "ChainError",
    "canonical_json",
    "sha256_hex",
    "content_hash",
    "is_hex64",
    "is_sig_hex",
    "make_score",
    "validate_score",
    "validate_cairn_schema",
    "make_cairn",
    "cairn_hash",
    "claim_expiry_slot",
    "claim_is_live",
    "ContentStore",
    "make_evalset",
    "validate_evalset_spec",
    "make_task_spec",
    "validate_task_spec",
    "make_stream_spec",
    "validate_stream_spec",
    "claim_payload",
    "result_payload",
    "verify_payload",
    "dispute_payload",
    "KeyPair",
    "key_from_seed",
    "generate_key",
    "verify_signature",
    "leading_zero_bits",
    "pow_prefix",
    "pow_digest",
    "check_pow",
    "mine_nonce",
    "validate_post_envelope",
    "make_post",
    "post_hash",
    "post_problem",
    "is_valid_post",
    "verify_post",
    "merkle_leaf",
    "merkle_levels",
    "merkle_root",
    "merkle_proof",
    "verify_merkle_proof",
    "StakeLedger",
    "TrailValidator",
    "validate_trail",
    "MockAichatGraph",
    "RelayNode",
    "EventBatcher",
    "CairnAgent",
]
