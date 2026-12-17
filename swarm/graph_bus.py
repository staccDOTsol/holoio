"""swarm/graph_bus.py — qwencoin graph as the cairn bus (REBUILD v2, step 2).

The qwencoin graph (signed posts, PoW, relay queue, vouch/tip/stake) becomes
the swarm's cairn bus:

* Posts are envelopes ``{text, author, sig, nonce}``: ed25519-signed text,
  PoW over ``sha256(prefix || nonce_u64le)``, 2000-byte text cap.
* A *cairn* is a post whose ``text`` is one canonical JSON object with schema
  ``qwg/cairn/1``.  Kinds: claim, result, verify, handoff, retract, plus the
  graph-bus ``bond`` cairn that moves stake into a verifier bond.
* ``f`` / readers read **only** cairns with ``schema == "qwg/cairn/1"``.  Old
  vouches, tips, social posts and posts under any other schema are ignored
  forever, even after the schema ships.
* A ``verify`` cairn is verify evidence only if it carries a score with an
  eval-set hash, is posted by a bonded swarm verifier, and is not authored by
  the worker that produced the result.
* Vouch stays social: only ``verify`` cairns move trust.  Tips / payments go
  to a separate PaymentLedger and never touch trust or manifest evidence.
* Stake enters a verifier bond **only** through a fresh (inscribed)
  ``kind: "bond"`` cairn whose off-chain payload names the verifier and
  amount.  Legacy/pre-schema stake never becomes a bond.
* Rate limits: swarm-registry keys with an active bond use a 60 posts/min
  token bucket and an 8-bit PoW spam floor; anonymous keys keep 2 posts per
  30 min and 20-bit PoW; legacy-staked non-swarm keys keep 14-bit PoW and the
  2/30min cap.
* A relay queue holds submitted posts until a mock node with
  ``QWG_RELAY=1`` and ``QWG_RELAY_PAY=1`` (and coins) drains it, inscribing
  posts FIFO.  Queued posts are not visible to ``f``.
* Disproved vouch: a retract cairn against a verify (dispute payload with a
  recomputed score) that is sided with by ``k=2`` other staked verifier keys
  is upheld: the bad verifier's bond is slashed, the verify is removed from
  evidence and its trust contribution is rolled back.

No live network, chain, wallet or HF access: everything here is a local mock.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from collections import defaultdict
from typing import Any, Callable, Iterable

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

SCHEMA = "qwg/cairn/1"
BOND_SCHEMA = "qwg/bond/1"
DISPUTE_SCHEMA = "qwg/dispute/1"
CLAIM_SCHEMA = "qwg/claim/1"
RESULT_SCHEMA = "qwg/result/1"
VERIFY_SCHEMA = "qwg/verify/1"
HANDOFF_SCHEMA = "qwg/handoff/1"
TASK_SCHEMA = "qwg/task/1"
EVALSET_SCHEMA = "qwg/evalset/1"

# The five SPEC 12 kinds plus the graph-bus `bond` cairn (REBUILD v2: stake
# enters a verifier bond only by a fresh cairn).
KINDS = ("claim", "result", "verify", "handoff", "retract", "bond")

ZERO_HASH = "0" * 64

MAX_TEXT_BYTES = 2000

# Swarm key classes (SPEC 12 + v4 graph settings).
KEY_CLASSES = ("anonymous", "staked_anonymous", "swarm")
POW_BITS = {"anonymous": 20, "staked_anonymous": 14, "swarm": 8}

SWARM_BURST = 60
SWARM_REFILL_PER_SEC = 1.0
ANON_MAX_POSTS = 2
ANON_WINDOW_SECONDS = 1800
LEGACY_MIN_STAKE = 100

MIN_BOND = 100
K_RETRACT = 2
TRUST_ALPHA = 0.5
SCORE_TOL = 1e-9
RELAY_FEE = 1

# Legacy post kinds that predate the cairn schema.  Kept only so the reader
# can count/ignore them; `f` never reads their content.
LEGACY_KINDS = ("vouch", "tip", "social", "stake")


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class GraphBusError(Exception):
    """Base error for the cairn graph bus."""


class SchemaError(GraphBusError):
    """Cairn/post schema violation."""


class SignatureError(GraphBusError):
    """Bad ed25519 signature."""


class PowError(GraphBusError):
    """Insufficient proof of work."""


class PostError(GraphBusError):
    """Malformed or duplicate post."""


class RateLimitError(GraphBusError):
    """Key class rate limit / burst exhausted."""


# --------------------------------------------------------------------------
# Canonical JSON / hashing helpers
# --------------------------------------------------------------------------


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise GraphBusError(msg)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def is_hex64(v: Any) -> bool:
    if not isinstance(v, str) or len(v) != 64:
        return False
    try:
        bytes.fromhex(v)
    except ValueError:
        return False
    return True


def is_sig_hex(v: Any) -> bool:
    if not isinstance(v, str) or len(v) != 128:
        return False
    try:
        bytes.fromhex(v)
    except ValueError:
        return False
    return True


def canonical_json(obj: Any) -> bytes:
    """Canonical JSON bytes: sorted keys, no whitespace, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: Any) -> str:
    return sha256_hex(canonical_json(obj))


def make_score(value: float, eval_set: str) -> dict:
    _require(_is_number(value), "score value must be a finite number")
    _require(is_hex64(eval_set), "eval_set must be 64-hex")
    return {"value": value, "eval_set": eval_set}


def validate_score(score: Any) -> dict:
    if not isinstance(score, dict):
        raise SchemaError("score must be an object")
    if set(score) != {"value", "eval_set"}:
        raise SchemaError("score keys must be exactly value,eval_set")
    if not _is_number(score["value"]):
        raise SchemaError("score.value must be a finite number")
    if not is_hex64(score["eval_set"]):
        raise SchemaError("score.eval_set must be 64-hex")
    return score


# --------------------------------------------------------------------------
# Cairn schema (qwg/cairn/1, exact field checker)
# --------------------------------------------------------------------------

_BASE_FIELDS = {"schema", "kind", "task", "prev", "slot", "body"}


def validate_cairn_schema(cairn: Any) -> dict:
    """Strict qwg/cairn/1 checker.  Returns the cairn or raises SchemaError."""
    if not isinstance(cairn, dict):
        raise SchemaError("cairn must be an object")
    if cairn.get("schema") != SCHEMA:
        raise SchemaError("cairn.schema must be qwg/cairn/1")
    kind = cairn.get("kind")
    if kind not in KINDS:
        raise SchemaError(f"cairn.kind must be one of {KINDS}")

    allowed = set(_BASE_FIELDS)
    required = set(_BASE_FIELDS)
    if kind == "claim":
        allowed.add("lease")
        required.add("lease")
    if kind in ("result", "verify"):
        allowed.add("score")
        required.add("score")

    extra = set(cairn) - allowed
    if extra:
        raise SchemaError(f"unexpected cairn fields: {sorted(extra)}")
    missing = required - set(cairn)
    if missing:
        raise SchemaError(f"missing cairn fields: {sorted(missing)}")

    # schema/kind were checked by lookup above; validate exact string.
    if not isinstance(cairn["schema"], str):
        raise SchemaError("schema must be a string")
    for f in ("task", "prev", "body"):
        if not is_hex64(cairn[f]):
            raise SchemaError(f"cairn.{f} must be 64-hex")
    if not _is_int(cairn["slot"]) or cairn["slot"] < 0:
        raise SchemaError("cairn.slot must be a non-negative int")
    if "lease" in cairn:
        if not _is_int(cairn["lease"]) or cairn["lease"] <= 0:
            raise SchemaError("cairn.lease must be a positive int")
    if "score" in cairn:
        validate_score(cairn["score"])
    return cairn


def make_cairn(
    kind: str,
    task: str,
    prev: str,
    slot: int,
    body: str,
    *,
    lease: int | None = None,
    score: dict | None = None,
) -> dict:
    cairn: dict[str, Any] = {
        "schema": SCHEMA,
        "kind": kind,
        "task": task,
        "prev": prev,
        "slot": slot,
        "body": body,
    }
    if lease is not None:
        cairn["lease"] = lease
    if score is not None:
        cairn["score"] = score
    return validate_cairn_schema(cairn)


def cairn_hash(cairn: dict, author: str) -> str:
    """Identity hash of a cairn post: includes the signing key (envelope author).

    Two different keys can post the same cairn JSON (e.g. two verifiers
    attesting the same score, or a self-verify attempt next to a real one);
    the signer is part of the cairn's identity, so it is part of the hash
    used in `prev` links and `retract_of`.  This value is what `prev` points
    at (claims point at the task spec content hash instead).
    """
    if not isinstance(author, str) or not is_hex64(author):
        raise SchemaError("cairn author must be 64-hex")
    return content_hash({"author": author, "cairn": cairn})


def parse_cairn_text(text: Any) -> dict | None:
    """Return the cairn if `text` is canonical JSON for a valid qwg/cairn/1.

    Anything else (plain social text, old vouch/tip JSON, wrong schema,
    non-canonical encoding, invalid fields) returns None.  This is the only
    gate readers use: old vouches, tips and social posts are never read as
    verify even after the schema ships.
    """
    if not isinstance(text, str):
        return None
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        return None
    try:
        obj = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict) or obj.get("schema") != SCHEMA:
        return None
    try:
        if canonical_json(obj).decode("utf-8") != text:
            return None
        validate_cairn_schema(obj)
    except (GraphBusError, ValueError, TypeError):
        return None
    return obj


# --------------------------------------------------------------------------
# Off-chain payload store (content addressed; payloads stay off-chain)
# --------------------------------------------------------------------------


class ContentStore:
    """Mock content-addressed payload store (R2/HF stand-in)."""

    def __init__(self) -> None:
        self._items: dict[str, Any] = {}

    def put(self, payload: Any) -> str:
        h = content_hash(payload)
        self._items[h] = payload
        return h

    def get(self, h: str) -> Any:
        if h not in self._items:
            raise KeyError(f"payload not found: {h}")
        return self._items[h]

    def has(self, h: str) -> bool:
        return h in self._items

    def __len__(self) -> int:
        return len(self._items)


# --------------------------------------------------------------------------
# Keys / signatures (ed25519 via cryptography)
# --------------------------------------------------------------------------


def _seed_bytes(seed: Any) -> bytes:
    if isinstance(seed, bytes):
        return seed
    return str(seed).encode("utf-8")


class KeyPair:
    """Ed25519 keypair derived deterministically from a seed."""

    def __init__(self, seed: Any, name: str = "key") -> None:
        digest = hashlib.sha256(_seed_bytes(seed)).digest()
        self._priv = Ed25519PrivateKey.from_private_bytes(digest)
        self._pub = self._priv.public_key()
        self.pubkey_hex = self._pub.public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        self.name = name

    def sign(self, msg: bytes) -> str:
        return self._priv.sign(msg).hex()

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"KeyPair({self.name}, {self.pubkey_hex[:12]}…)"


def key_from_seed(seed: Any, name: str = "key") -> KeyPair:
    return KeyPair(seed, name)


def generate_key(name: str = "key") -> KeyPair:
    return KeyPair(os.urandom(32), name)


def verify_signature(pubkey_hex: str, sig_hex: str, msg: bytes) -> bool:
    if not is_hex64(pubkey_hex) or not is_sig_hex(sig_hex):
        return False
    try:
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
        pub.verify(bytes.fromhex(sig_hex), msg)
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------
# Post envelope + PoW
# --------------------------------------------------------------------------

_POST_KEYS = {"text", "author", "sig", "nonce"}


def validate_post_envelope(post: Any) -> dict:
    if not isinstance(post, dict):
        raise PostError("post must be an object")
    if set(post) != _POST_KEYS:
        raise PostError("post envelope keys must be exactly text,author,sig,nonce")
    if not isinstance(post["text"], str):
        raise PostError("post.text must be a string")
    if len(post["text"].encode("utf-8")) > MAX_TEXT_BYTES:
        raise PostError(f"post.text exceeds {MAX_TEXT_BYTES}-byte cap")
    if not is_hex64(post["author"]):
        raise PostError("post.author must be 64-hex ed25519 pubkey")
    if not is_sig_hex(post["sig"]):
        raise PostError("post.sig must be 128-hex ed25519 signature")
    if not _is_int(post["nonce"]) or post["nonce"] < 0:
        raise PostError("post.nonce must be a non-negative int")
    return post


def pow_prefix(text: str, author: str, sig: str) -> bytes:
    return canonical_json({"author": author, "sig": sig, "text": text})


def pow_digest(prefix: bytes, nonce: int) -> bytes:
    return hashlib.sha256(prefix + int(nonce).to_bytes(8, "little")).digest()


def leading_zero_bits(digest: bytes) -> int:
    count = 0
    for byte in digest:
        if byte == 0:
            count += 8
            continue
        count += 8 - byte.bit_length()
        break
    return count


def check_pow(prefix: bytes, nonce: int, bits: int) -> bool:
    if bits <= 0:
        return True
    return leading_zero_bits(pow_digest(prefix, nonce)) >= bits


def mine_nonce(prefix: bytes, bits: int, start: int = 0, max_iter: int | None = None) -> int:
    """Find a nonce with `bits` leading zero bits.  Raises GraphBusError if capped."""
    if bits <= 0:
        return start
    full, rem = divmod(bits, 8)
    zero_bytes = b"\x00" * full
    threshold = (1 << (8 - rem)) if rem else 0
    sha = hashlib.sha256
    nonce = start
    iters = 0
    while True:
        d = sha(prefix + nonce.to_bytes(8, "little")).digest()
        if d[:full] == zero_bytes and (rem == 0 or d[full] < threshold):
            return nonce
        nonce += 1
        iters += 1
        if max_iter is not None and iters >= max_iter:
            raise PowError(f"could not mine {bits} bits in {max_iter} iterations")


def make_post(text: str, keypair: KeyPair, bits: int) -> dict:
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise PostError(f"post.text exceeds {MAX_TEXT_BYTES}-byte cap")
    sig = keypair.sign(text.encode("utf-8"))
    prefix = pow_prefix(text, keypair.pubkey_hex, sig)
    nonce = mine_nonce(prefix, bits)
    post = {"text": text, "author": keypair.pubkey_hex, "sig": sig, "nonce": nonce}
    validate_post_envelope(post)
    return post


def post_hash(post: dict) -> str:
    return content_hash(post)


def verify_post(post: Any, bits_required: int) -> dict:
    validate_post_envelope(post)
    if not verify_signature(post["author"], post["sig"], post["text"].encode("utf-8")):
        raise SignatureError("post signature does not verify")
    prefix = pow_prefix(post["text"], post["author"], post["sig"])
    if not check_pow(prefix, post["nonce"], bits_required):
        raise PowError(f"post needs {bits_required} leading zero bits")
    return post


# --------------------------------------------------------------------------
# Key classes, stake / verifier bond ledger, payments
# --------------------------------------------------------------------------


def key_class(pubkey: str, ledger: "VerifierBondLedger", registry: Iterable[str], min_bond: int = MIN_BOND) -> str:
    """Swarm key class from registry membership + active verifier bond."""
    reg = registry if isinstance(registry, (set, frozenset, list, tuple, dict)) else set(registry)
    if pubkey in reg and ledger.bonded(pubkey) >= min_bond:
        return "swarm"
    if ledger.legacy_stake.get(pubkey, 0) >= LEGACY_MIN_STAKE or ledger.bonded(pubkey) > 0:
        return "staked_anonymous"
    return "anonymous"


class VerifierBondLedger:
    """Verifier bonds + legacy (non-swarm) stake + slashes.

    Bonds are only created from inscribed `kind: "bond"` cairns via the
    internal `_record_bond_cairn` hook that `BusState` calls after schema,
    signature, PoW, registry and payload checks all pass.  There is no public
    method that credits a bond directly.

    `credit_legacy_stake` records pre-schema stake.  It only affects the
    posting tier (14-bit staked-anonymous) and never counts as a bond.
    """

    def __init__(self) -> None:
        self.legacy_stake: dict[str, int] = defaultdict(int)
        self.bonds: dict[str, list[dict]] = defaultdict(list)
        self.slashed_total: dict[str, int] = defaultdict(int)
        self.bond_cairns: dict[str, str] = {}  # cairn hash -> verifier

    # -- legacy tier only, never a bond -----------------------------------
    def credit_legacy_stake(self, pubkey: str, amount: int) -> None:
        if not _is_int(amount) or amount <= 0:
            raise GraphBusError("legacy stake amount must be a positive int")
        self.legacy_stake[pubkey] += amount

    # -- bond bookkeeping (called by BusState on a fresh bond cairn) ------
    def _record_bond_cairn(self, pubkey: str, cairn_hash_hex: str, amount: int) -> None:
        if not _is_int(amount) or amount <= 0:
            raise SchemaError("bond amount must be a positive int")
        if cairn_hash_hex in self.bond_cairns:
            raise GraphBusError("bond cairn already applied")
        self.bond_cairns[cairn_hash_hex] = pubkey
        self.bonds[pubkey].append(
            {"cairn": cairn_hash_hex, "amount": amount, "slashed": False, "slash_reason": None}
        )

    def bonded(self, pubkey: str) -> int:
        return sum(b["amount"] for b in self.bonds.get(pubkey, []) if not b["slashed"])

    def bond_records(self, pubkey: str) -> list[dict]:
        return list(self.bonds.get(pubkey, []))

    def slashed(self, pubkey: str) -> int:
        return self.slashed_total.get(pubkey, 0)

    def slash_all(self, pubkey: str, reason: str) -> int:
        """Slash every active bond of `pubkey`; returns slashed amount."""
        total = 0
        for rec in self.bonds.get(pubkey, []):
            if rec["slashed"]:
                continue
            rec["slashed"] = True
            rec["slash_reason"] = reason
            total += rec["amount"]
        if total:
            self.slashed_total[pubkey] += total
        return total


class PaymentLedger:
    """Tips / payments.  Never read by f, never affects trust or evidence."""

    def __init__(self) -> None:
        self.tips: list[dict] = []
        self.balances: dict[str, int] = defaultdict(int)

    def tip(self, sender: str, receiver: str, amount: int, memo: str = "") -> dict:
        if not _is_int(amount) or amount <= 0:
            raise GraphBusError("tip amount must be a positive int")
        rec = {"sender": sender, "receiver": receiver, "amount": amount, "memo": memo}
        self.tips.append(rec)
        self.balances[sender] -= amount
        self.balances[receiver] += amount
        return rec


# --------------------------------------------------------------------------
# Rate limiter: swarm token bucket vs anonymous fixed window
# --------------------------------------------------------------------------


class RateLimiter:
    def __init__(
        self,
        swarm_burst: int = SWARM_BURST,
        swarm_refill: float = SWARM_REFILL_PER_SEC,
        anon_max: int = ANON_MAX_POSTS,
        anon_window: float = ANON_WINDOW_SECONDS,
    ) -> None:
        self.swarm_burst = swarm_burst
        self.swarm_refill = swarm_refill
        self.anon_max = anon_max
        self.anon_window = anon_window
        self._swarm: dict[str, list[float]] = {}  # key -> [tokens, last_ts]
        self._anon: dict[str, list[float]] = defaultdict(list)

    def allow(self, pubkey: str, kclass: str, now: float) -> bool:
        if kclass == "swarm":
            if pubkey in self._swarm:
                tokens, last = self._swarm[pubkey]
            else:
                tokens, last = float(self.swarm_burst), now
            elapsed = max(0.0, now - last)
            tokens = min(float(self.swarm_burst), tokens + elapsed * self.swarm_refill)
            if tokens < 1.0:
                self._swarm[pubkey] = [tokens, now]
                return False
            tokens -= 1.0
            self._swarm[pubkey] = [tokens, now]
            return True
        stamps = [t for t in self._anon[pubkey] if now - t < self.anon_window]
        if len(stamps) >= self.anon_max:
            self._anon[pubkey] = stamps
            return False
        stamps.append(now)
        self._anon[pubkey] = stamps
        return True

    def remaining_swarm_tokens(self, pubkey: str, now: float) -> float:
        if pubkey not in self._swarm:
            return float(self.swarm_burst)
        tokens, last = self._swarm[pubkey]
        return min(float(self.swarm_burst), tokens + max(0.0, now - last) * self.swarm_refill)


# --------------------------------------------------------------------------
# Bus state machine: bonds, claims/results/verify evidence, retracts, trust
# --------------------------------------------------------------------------


class BusState:
    """Deterministic replay machine over inscribed cairns (used live and by f).

    Only `process` mutates state; only a valid `kind: "bond"` cairn can create
    a verifier bond; only accepted `kind: "verify"` cairns create evidence and
    move trust; an upheld retract (k distinct staked verifier keys, none the
    bad verifier or the result's worker) slashes and rolls back.
    """

    def __init__(
        self,
        registry: Iterable[str] | None = None,
        ledger: VerifierBondLedger | None = None,
        store: ContentStore | None = None,
        k: int = K_RETRACT,
        min_bond: int = MIN_BOND,
        alpha: float = TRUST_ALPHA,
    ) -> None:
        self.registry: set[str] = registry if isinstance(registry, set) else set(registry or [])
        self.ledger = ledger if ledger is not None else VerifierBondLedger()
        self.store = store if store is not None else ContentStore()
        self.k = k
        self.min_bond = min_bond
        self.alpha = alpha

        self.seen: set[str] = set()
        self.cairns: dict[str, dict] = {}
        self.order: list[str] = []
        self.claims: dict[str, dict] = {}
        self.results: dict[str, dict] = {}
        self.all_verifies: dict[str, dict] = {}
        self.verifies: dict[str, dict] = {}  # active verify evidence (not retracted)
        self.retracts: dict[str, dict] = {}  # verify hash -> dispute record
        self.retract_targets: dict[str, str] = {}  # retract cairn hash -> verify hash
        self.trust_journal: dict[str, list[str]] = defaultdict(list)
        self.ignored: list[dict] = []
        self.upheld_retracts: list[str] = []

    # -- helpers ----------------------------------------------------------
    def classify(self, pubkey: str) -> str:
        return key_class(pubkey, self.ledger, self.registry, self.min_bond)

    def _payload(self, body_hash: str) -> Any | None:
        try:
            return self.store.get(body_hash)
        except KeyError:
            return None

    def _ignore(self, h: str | None, reason: str, author: str | None = None, kind: str | None = None) -> dict:
        rec = {"status": "ignored", "hash": h, "reason": reason, "author": author, "kind": kind}
        self.ignored.append(rec)
        return rec

    def _accept(self, h: str, cairn: dict, author: str) -> dict:
        self.cairns[h] = cairn
        self.order.append(h)
        return {"status": "accepted", "hash": h, "kind": cairn["kind"], "author": author}

    # -- main replay step -------------------------------------------------
    def process(self, cairn: dict, h: str | None = None, author: str | None = None) -> dict:
        try:
            validate_cairn_schema(cairn)
        except SchemaError as exc:
            return self._ignore(h, f"schema:{exc}", author, cairn.get("kind") if isinstance(cairn, dict) else None)
        if h is None:
            h = cairn_hash(cairn, author)
        kind = cairn["kind"]
        if not isinstance(author, str) or not is_hex64(author):
            return self._ignore(h, "bad_author", author, kind)
        if h in self.seen:
            return self._ignore(h, "duplicate", author, kind)
        self.seen.add(h)

        handler = getattr(self, f"_process_{kind}")
        return handler(cairn, h, author)

    def _process_claim(self, cairn: dict, h: str, author: str) -> dict:
        if cairn["prev"] != cairn["task"]:
            return self._ignore(h, "claim_prev_not_task", author, "claim")
        self.claims[h] = {
            "author": author,
            "task": cairn["task"],
            "lease": cairn["lease"],
            "slot": cairn["slot"],
            "body": cairn["body"],
        }
        return self._accept(h, cairn, author)

    def _process_handoff(self, cairn: dict, h: str, author: str) -> dict:
        if cairn["prev"] not in self.cairns:
            return self._ignore(h, "handoff_missing_prev", author, "handoff")
        return self._accept(h, cairn, author)

    def _process_result(self, cairn: dict, h: str, author: str) -> dict:
        claim = self.claims.get(cairn["prev"])
        if claim is None:
            return self._ignore(h, "result_missing_claim", author, "result")
        if claim["task"] != cairn["task"]:
            return self._ignore(h, "result_task_mismatch", author, "result")
        if claim["author"] != author:
            return self._ignore(h, "result_not_by_claimer", author, "result")
        self.results[h] = {
            "author": author,
            "task": cairn["task"],
            "claim": cairn["prev"],
            "score": cairn["score"]["value"],
            "eval_set": cairn["score"]["eval_set"],
            "slot": cairn["slot"],
            "body": cairn["body"],
        }
        return self._accept(h, cairn, author)

    def _process_verify(self, cairn: dict, h: str, author: str) -> dict:
        res = self.results.get(cairn["prev"])
        if res is None:
            return self._ignore(h, "verify_missing_result", author, "verify")
        if res["task"] != cairn["task"]:
            return self._ignore(h, "verify_task_mismatch", author, "verify")
        if author == res["author"]:
            return self._ignore(h, "self_verify", author, "verify")
        if cairn["score"]["eval_set"] != res["eval_set"]:
            return self._ignore(h, "verify_eval_set_mismatch", author, "verify")
        if self.classify(author) != "swarm":
            return self._ignore(h, "verifier_not_staked", author, "verify")
        rec = {
            "schema": SCHEMA,
            "kind": "verify",
            "verify": h,
            "result": cairn["prev"],
            "task": cairn["task"],
            "worker": res["author"],
            "verifier": author,
            "score": cairn["score"]["value"],
            "eval_set": cairn["score"]["eval_set"],
            "slot": cairn["slot"],
        }
        self.all_verifies[h] = rec
        self.verifies[h] = rec
        self.trust_journal[res["author"]].append(h)
        return self._accept(h, cairn, author)

    def _process_retract(self, cairn: dict, h: str, author: str) -> dict:
        payload = self._payload(cairn["body"])
        if not isinstance(payload, dict):
            return self._ignore(h, "payload_missing", author, "retract")
        if payload.get("schema") != DISPUTE_SCHEMA:
            return self._ignore(h, "bad_dispute_schema", author, "retract")
        if set(payload) - {"schema", "retract_of", "recomputed_score", "eval_set", "reason"}:
            return self._ignore(h, "bad_dispute_fields", author, "retract")
        for f in ("retract_of", "eval_set"):
            if not is_hex64(payload.get(f)):
                return self._ignore(h, "bad_dispute_fields", author, "retract")
        if not _is_number(payload.get("recomputed_score")):
            return self._ignore(h, "bad_dispute_score", author, "retract")

        # Opening retract answers the verify; siding retract answers an
        # earlier retract in the same dispute.
        if cairn["prev"] in self.all_verifies:
            target = cairn["prev"]
        elif cairn["prev"] in self.retract_targets:
            target = self.retract_targets[cairn["prev"]]
        else:
            return self._ignore(h, "retract_missing_verify", author, "retract")

        ev = self.all_verifies[target]
        if cairn["task"] != ev["task"]:
            return self._ignore(h, "retract_task_mismatch", author, "retract")
        if payload["retract_of"] != target:
            return self._ignore(h, "retract_target_mismatch", author, "retract")
        if payload["eval_set"] != ev["eval_set"]:
            return self._ignore(h, "retract_eval_set_mismatch", author, "retract")
        if abs(payload["recomputed_score"] - ev["score"]) <= SCORE_TOL:
            return self._ignore(h, "verify_not_disproved", author, "retract")

        self.retract_targets[h] = target
        self._accept(h, cairn, author)
        dispute = self.retracts.get(target)
        if dispute is None:
            dispute = {
                "verify": target,
                "result": ev["result"],
                "task": ev["task"],
                "worker": ev["worker"],
                "bad_verifier": ev["verifier"],
                "supporters": [],
                "cairns": [],
                "upheld": False,
            }
            self.retracts[target] = dispute
        dispute["cairns"].append(h)

        # Only a currently bonded swarm verifier counts toward k, and it must
        # be someone other than the bad verifier and the result's worker.
        eligible = (
            self.classify(author) == "swarm"
            and author != ev["verifier"]
            and author != ev["worker"]
        )
        if eligible and author not in dispute["supporters"]:
            dispute["supporters"].append(author)

        if not dispute["upheld"] and len(dispute["supporters"]) >= self.k:
            dispute["upheld"] = True
            self.upheld_retracts.append(target)
            self.ledger.slash_all(ev["verifier"], f"retract_upheld:{target}")
            self.verifies.pop(target, None)
            journal = self.trust_journal.get(ev["worker"])
            if journal and target in journal:
                journal.remove(target)
        return {
            "status": "accepted",
            "hash": h,
            "kind": "retract",
            "author": author,
            "target": target,
            "supporters": len(dispute["supporters"]),
            "upheld": dispute["upheld"],
        }

    def _process_bond(self, cairn: dict, h: str, author: str) -> dict:
        if author not in self.registry:
            return self._ignore(h, "not_in_swarm_registry", author, "bond")
        if cairn["prev"] != ZERO_HASH:
            return self._ignore(h, "bond_prev_not_genesis", author, "bond")
        payload = self._payload(cairn["body"])
        if not isinstance(payload, dict):
            return self._ignore(h, "payload_missing", author, "bond")
        if payload.get("schema") != BOND_SCHEMA:
            return self._ignore(h, "bad_bond_schema", author, "bond")
        if set(payload) != {"schema", "verifier", "amount"}:
            return self._ignore(h, "bad_bond_fields", author, "bond")
        if payload.get("verifier") != author:
            return self._ignore(h, "bond_verifier_mismatch", author, "bond")
        amount = payload.get("amount")
        if not _is_int(amount) or amount <= 0:
            return self._ignore(h, "bad_bond_amount", author, "bond")
        self.ledger._record_bond_cairn(author, h, amount)
        return self._accept(h, cairn, author)

    # -- derived views ----------------------------------------------------
    def trust_table(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for worker, hashes in self.trust_journal.items():
            if not hashes:
                continue
            t = 0.0
            for vh in hashes:
                rec = self.all_verifies[vh]
                t = (1.0 - self.alpha) * t + self.alpha * rec["score"]
            out[worker] = t
        return out

    def trust(self, pubkey: str) -> float:
        return self.trust_table().get(pubkey, 0.0)

    def verify_evidence(self) -> list[dict]:
        return [self.verifies[h] for h in self.all_verifies if h in self.verifies]

    def retract_summary(self) -> dict[str, dict]:
        return {
            vh: {
                "verify": vh,
                "bad_verifier": d["bad_verifier"],
                "supporters": list(d["supporters"]),
                "cairns": list(d["cairns"]),
                "upheld": d["upheld"],
            }
            for vh, d in self.retracts.items()
        }


# --------------------------------------------------------------------------
# Mock qwencoin graph: signed posts + PoW, rate limits, legacy posts, relay
# --------------------------------------------------------------------------


class MockQwencoinGraph:
    """In-memory qwencoin graph mock.

    `posts` holds *inscribed* envelopes in inscription order; `relay_queue`
    holds submitted posts waiting for a paying relay node.  Legacy pre-schema
    posts are inscribed directly by `seed_legacy`.
    """

    def __init__(
        self,
        ledger: VerifierBondLedger | None = None,
        registry: set[str] | None = None,
        limiter: RateLimiter | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.ledger = ledger if ledger is not None else VerifierBondLedger()
        self.registry = registry if registry is not None else set()
        self.limiter = limiter if limiter is not None else RateLimiter()
        self.clock = clock if clock is not None else time.time
        self.posts: list[dict] = []
        self.relay_queue: list[dict] = []
        self.relays: bool = False
        self.legacy_hashes: set[str] = set()
        self.legacy_log: list[dict] = []
        self._inscribed_hashes: set[str] = set()
        self._queued_hashes: set[str] = set()

    # -- key class / PoW tier --------------------------------------------
    def class_of(self, pubkey: str) -> str:
        return key_class(pubkey, self.ledger, self.registry)

    def pow_bits_for(self, pubkey: str) -> int:
        return POW_BITS[self.class_of(pubkey)]

    # -- pre-schema legacy posts -----------------------------------------
    def seed_legacy(self, text: str, key: KeyPair, bits: int = 20, reason: str = "legacy") -> dict:
        """Inscribe a pre-schema graph post (old vouch/tip/social/stake).

        Legacy posts stay on the graph forever so readers can be tested
        against them; `f` must ignore them because they are not qwg/cairn/1.
        """
        post = make_post(text, key, bits)
        self._inscribe(post)
        h = post_hash(post)
        self.legacy_hashes.add(h)
        self.legacy_log.append({"hash": h, "reason": reason, "author": key.pubkey_hex, "kind": reason})
        return post

    def _inscribe(self, post: dict) -> None:
        self.posts.append(post)
        self._inscribed_hashes.add(post_hash(post))

    # -- submit / inscribe -------------------------------------------------
    def submit(self, post: dict) -> dict:
        """Validate + enqueue a signed, PoW'd post (does not inscribe it)."""
        validate_post_envelope(post)
        author = post["author"]
        if not verify_signature(author, post["sig"], post["text"].encode("utf-8")):
            raise SignatureError("post signature does not verify")
        h = post_hash(post)
        if h in self._inscribed_hashes or h in self._queued_hashes:
            raise PostError("duplicate post")
        kclass = self.class_of(author)
        bits = POW_BITS[kclass]
        prefix = pow_prefix(post["text"], author, post["sig"])
        if not check_pow(prefix, post["nonce"], bits):
            raise PowError(f"post needs {bits} leading zero bits ({kclass} key class)")
        now = self.clock()
        if not self.limiter.allow(author, kclass, now):
            raise RateLimitError(f"rate limit exceeded for {kclass} key")
        self.relay_queue.append(post)
        self._queued_hashes.add(h)
        return post

    def inscribe(self, post: dict) -> dict:
        """Inscribe a queued post (called by a paying relay node)."""
        h = post_hash(post)
        if h in self._inscribed_hashes:
            raise PostError("post already inscribed")
        if self.relay_queue and self.relay_queue[0] is post:
            self.relay_queue.pop(0)
        else:
            for i, q in enumerate(self.relay_queue):
                if post_hash(q) == h:
                    self.relay_queue.pop(i)
                    break
        self._queued_hashes.discard(h)
        self._inscribe(post)
        return post

    def inscribed_cairn_posts(self) -> list[dict]:
        return [p for p in self.posts if parse_cairn_text(p["text"]) is not None]


class RelayNode:
    """Mock qwencoin relay node gated by QWG_RELAY=1 + QWG_RELAY_PAY=1 + coins."""

    def __init__(
        self,
        coins: int = 100,
        env: dict | None = None,
        fee: int = RELAY_FEE,
        graph: MockQwencoinGraph | None = None,
    ) -> None:
        self.env = os.environ if env is None else env
        self.coins = coins
        self.fee = fee
        self.relays = self.env.get("QWG_RELAY") == "1"
        self.pays = self.env.get("QWG_RELAY_PAY") == "1"
        self.inscribed_count = 0
        self.spent = 0
        if graph is not None and self.relays:
            graph.relays = True

    def can_drain(self) -> bool:
        return bool(self.relays and self.pays and self.coins >= self.fee)

    def drain(self, graph: MockQwencoinGraph) -> list[dict]:
        """Inscribe queued posts FIFO while this node can pay the relay fee."""
        if self.relays:
            graph.relays = True
        if not self.can_drain():
            return []
        out: list[dict] = []
        while graph.relay_queue and self.coins >= self.fee:
            post = graph.relay_queue.pop(0)
            h = post_hash(post)
            graph._queued_hashes.discard(h)
            graph._inscribe(post)
            self.coins -= self.fee
            self.spent += self.fee
            self.inscribed_count += 1
            out.append(post)
        return out


# --------------------------------------------------------------------------
# f reader: only qwg/cairn/1 verify cairns with score + eval-set hash count
# --------------------------------------------------------------------------


def f_read(
    graph: MockQwencoinGraph,
    store: ContentStore,
    registry: Iterable[str] | None = None,
    at_slot: int | None = None,
    k: int = K_RETRACT,
    min_bond: int = MIN_BOND,
    alpha: float = TRUST_ALPHA,
) -> dict:
    """Pure manifest/trust reader `f` over inscribed graph posts.

    Reads ONLY posts whose text is a canonical qwg/cairn/1 cairn.  Legacy
    vouches, tips, social posts, pre-schema stake posts and any other schema
    are counted and ignored, even after the schema ships.  Trust and verify
    evidence come only from accepted `kind: "verify"` cairns (score + eval-set
    hash, bonded swarm verifier, never the result's worker) that survive
    retract resolution.  Tips/payments are never consulted.
    """
    state = BusState(registry=registry, store=store, k=k, min_bond=min_bond, alpha=alpha)
    counts = {
        "inscribed_posts": len(graph.posts),
        "cairn_posts": 0,
        "non_cairn_ignored": 0,
        "legacy_ignored": 0,
        "skipped_after_slot": 0,
    }
    for post in graph.posts:
        text = post["text"]
        cairn = parse_cairn_text(text)
        if cairn is None:
            counts["non_cairn_ignored"] += 1
            if post_hash(post) in graph.legacy_hashes:
                counts["legacy_ignored"] += 1
            continue
        if at_slot is not None and cairn["slot"] > at_slot:
            counts["skipped_after_slot"] += 1
            continue
        counts["cairn_posts"] += 1
        state.process(cairn, cairn_hash(cairn, post["author"]), post["author"])

    bonds = {pk: state.ledger.bonded(pk) for pk in state.ledger.bonds}
    slashed = {pk: v for pk, v in state.ledger.slashed_total.items() if v}
    return {
        "schema": SCHEMA,
        "f_version": "f/graph-bus.1",
        "schema_only": True,
        "counts": counts,
        "verify_evidence": state.verify_evidence(),
        "trust": state.trust_table(),
        "bonds": bonds,
        "slashed": slashed,
        "upheld_retracts": list(state.upheld_retracts),
        "retracts": state.retract_summary(),
        "ignored_cairns": list(state.ignored),
    }


# --------------------------------------------------------------------------
# GraphBus: high-level posting + relay pump + f facade
# --------------------------------------------------------------------------


def cairn_hash_of_post(post: dict) -> str:
    cairn = parse_cairn_text(post["text"])
    if cairn is None:
        raise PostError("post text is not a qwg/cairn/1 cairn")
    return cairn_hash(cairn, post["author"])


class GraphBus:
    """The cairn bus: graph mock + content store + bond ledger + f view."""

    def __init__(
        self,
        registry: Iterable[str] | None = None,
        clock: Callable[[], float] | None = None,
        swarm_burst: int = SWARM_BURST,
        swarm_refill: float = SWARM_REFILL_PER_SEC,
        anon_max: int = ANON_MAX_POSTS,
        anon_window: float = ANON_WINDOW_SECONDS,
        k: int = K_RETRACT,
        min_bond: int = MIN_BOND,
        alpha: float = TRUST_ALPHA,
    ) -> None:
        self.registry: set[str] = set(registry or [])
        self.ledger = VerifierBondLedger()
        self.payments = PaymentLedger()
        self.store = ContentStore()
        self.clock = clock if clock is not None else time.time
        self.limiter = RateLimiter(swarm_burst, swarm_refill, anon_max, anon_window)
        self.graph = MockQwencoinGraph(
            ledger=self.ledger, registry=self.registry, limiter=self.limiter, clock=self.clock
        )
        self.state = BusState(
            registry=self.registry, ledger=self.ledger, store=self.store, k=k, min_bond=min_bond, alpha=alpha
        )
        self.ingest_log: list[dict] = []

    # -- registry / classes ------------------------------------------------
    def register_swarm_key(self, pubkey: str) -> None:
        self.registry.add(pubkey)

    def class_of(self, pubkey: str) -> str:
        return key_class(pubkey, self.ledger, self.registry)

    def pow_bits_for(self, pubkey: str) -> int:
        return POW_BITS[self.class_of(pubkey)]

    # -- low-level posting -------------------------------------------------
    def post_text(self, key: KeyPair, text: str) -> dict:
        """Post arbitrary (social / non-cairn) text at the key's PoW tier."""
        bits = self.pow_bits_for(key.pubkey_hex)
        post = make_post(text, key, bits)
        return self.graph.submit(post)

    def post_cairn(self, key: KeyPair, cairn: dict) -> dict:
        validate_cairn_schema(cairn)
        text = canonical_json(cairn).decode("utf-8")
        bits = self.pow_bits_for(key.pubkey_hex)
        post = make_post(text, key, bits)
        return self.graph.submit(post)

    # -- cairn helper constructors ----------------------------------------
    def post_bond(self, key: KeyPair, amount: int, slot: int = 0) -> dict:
        payload = {"schema": BOND_SCHEMA, "verifier": key.pubkey_hex, "amount": amount}
        body = self.store.put(payload)
        cairn = make_cairn("bond", task=body, prev=ZERO_HASH, slot=slot, body=body)
        return self.post_cairn(key, cairn)

    def post_claim(
        self, key: KeyPair, task: str, lease: int, slot: int, payload: dict | None = None
    ) -> dict:
        if payload is None:
            payload = {"schema": CLAIM_SCHEMA, "agent": key.pubkey_hex, "lease": lease, "slot": slot}
        body = self.store.put(payload)
        cairn = make_cairn("claim", task=task, prev=task, slot=slot, body=body, lease=lease)
        return self.post_cairn(key, cairn)

    def post_result(
        self,
        key: KeyPair,
        task: str,
        claim_hash: str,
        eval_set: str,
        value: float,
        slot: int,
        payload: dict | None = None,
    ) -> dict:
        if payload is None:
            payload = {
                "schema": RESULT_SCHEMA,
                "task": task,
                "claim": claim_hash,
                "eval_set": eval_set,
                "value": value,
            }
        body = self.store.put(payload)
        cairn = make_cairn(
            "result", task=task, prev=claim_hash, slot=slot, body=body, score=make_score(value, eval_set)
        )
        return self.post_cairn(key, cairn)

    def post_verify(
        self,
        key: KeyPair,
        task: str,
        result_hash: str,
        eval_set: str,
        value: float,
        slot: int,
        payload: dict | None = None,
    ) -> dict:
        if payload is None:
            payload = {
                "schema": VERIFY_SCHEMA,
                "task": task,
                "result": result_hash,
                "eval_set": eval_set,
                "value": value,
            }
        body = self.store.put(payload)
        cairn = make_cairn(
            "verify", task=task, prev=result_hash, slot=slot, body=body, score=make_score(value, eval_set)
        )
        return self.post_cairn(key, cairn)

    def post_retract(
        self,
        key: KeyPair,
        task: str,
        prev: str,
        verify_hash: str,
        recomputed_score: float,
        eval_set: str,
        slot: int,
        reason: str = "",
    ) -> dict:
        payload: dict[str, Any] = {
            "schema": DISPUTE_SCHEMA,
            "retract_of": verify_hash,
            "recomputed_score": recomputed_score,
            "eval_set": eval_set,
        }
        if reason:
            payload["reason"] = reason
        body = self.store.put(payload)
        cairn = make_cairn("retract", task=task, prev=prev, slot=slot, body=body)
        return self.post_cairn(key, cairn)

    def post_handoff(
        self, key: KeyPair, task: str, prev: str, slot: int, payload: dict | None = None
    ) -> dict:
        if payload is None:
            payload = {"schema": HANDOFF_SCHEMA, "agent": key.pubkey_hex, "slot": slot}
        body = self.store.put(payload)
        cairn = make_cairn("handoff", task=task, prev=prev, slot=slot, body=body)
        return self.post_cairn(key, cairn)

    # -- relay pump + ingest ----------------------------------------------
    def ingest(self, post: dict) -> dict:
        """Feed one inscribed post into the bus state machine.

        Non-cairn posts (legacy vouch/tip/social, wrong schema, plain text)
        are recorded as ignored and never touch bonds, evidence or trust.
        """
        cairn = parse_cairn_text(post["text"])
        if cairn is None:
            rec = {"status": "ignored", "hash": post_hash(post), "reason": "non_cairn", "author": post.get("author")}
        else:
            rec = self.state.process(cairn, cairn_hash(cairn, post["author"]), post["author"])
        self.ingest_log.append(rec)
        return rec

    def pump(self, relay: RelayNode) -> list[dict]:
        """Drain the relay queue through `relay`, then ingest what got inscribed."""
        new_posts = relay.drain(self.graph)
        for post in new_posts:
            self.ingest(post)
        return new_posts

    # -- reader ------------------------------------------------------------
    def f_read(self, at_slot: int | None = None) -> dict:
        return f_read(
            self.graph,
            self.store,
            registry=self.registry,
            at_slot=at_slot,
            k=self.state.k,
            min_bond=self.state.min_bond,
            alpha=self.state.alpha,
        )


# --------------------------------------------------------------------------
# Demo: full step-2 walkthrough, all checks true
# --------------------------------------------------------------------------


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


def run_demo(legacy_bits: int = 20) -> dict:
    """Run the full graph-bus demo and return machine-readable evidence."""
    clock = FakeClock()
    worker = key_from_seed("w25/worker", "worker")
    vbad = key_from_seed("w25/verifier-bad", "verifier_bad")
    va = key_from_seed("w25/verifier-a", "verifier_a")
    vb = key_from_seed("w25/verifier-b", "verifier_b")
    anon = key_from_seed("w25/anon", "anon")
    old = key_from_seed("w25/legacy-old-key", "legacy_old")

    registry = {worker.pubkey_hex, vbad.pubkey_hex, va.pubkey_hex, vb.pubkey_hex}
    bus = GraphBus(registry=registry, clock=clock)

    # ---- pre-schema era: old vouches, tips, social posts, old stake ------
    legacy_texts = [
        (
            "legacy_vouch",
            json.dumps(
                {
                    "kind": "vouch",
                    "vouched": worker.pubkey_hex,
                    "what": "verify",
                    "score": {"value": 1.0, "eval_set": "ab" * 32},
                },
                separators=(",", ":"),
            ),
        ),
        (
            "legacy_tip",
            json.dumps({"kind": "tip", "to": vbad.pubkey_hex, "amount": 50}, separators=(",", ":")),
        ),
        ("legacy_social", "gm. shipping cairns soon."),
        (
            "legacy_stake",
            json.dumps({"kind": "stake", "verifier": vbad.pubkey_hex, "amount": 500}, separators=(",", ":")),
        ),
        (
            "legacy_wrong_schema_verify",
            canonical_json(
                {
                    "schema": "qwg/cairn/0",
                    "kind": "verify",
                    "task": "aa" * 32,
                    "prev": "bb" * 32,
                    "slot": 9,
                    "body": "cc" * 32,
                    "score": {"value": 1.0, "eval_set": "dd" * 32},
                }
            ).decode("utf-8"),
        ),
    ]
    legacy_posts = [
        bus.graph.seed_legacy(text, old, bits=legacy_bits, reason=name) for name, text in legacy_texts
    ]
    # pre-schema stake recorded on the old ledger: never counts as a bond.
    bus.ledger.credit_legacy_stake(old.pubkey_hex, 500)
    bus.ledger.credit_legacy_stake(vbad.pubkey_hex, 500)

    f_legacy = bus.f_read()
    legacy_ok = (
        len(legacy_posts) == 5
        and f_legacy["counts"]["legacy_ignored"] == 5
        and f_legacy["verify_evidence"] == []
        and f_legacy["trust"] == {}
        and bus.ledger.bonded(vbad.pubkey_hex) == 0
        and bus.class_of(vbad.pubkey_hex) == "staked_anonymous"
    )

    # ---- schema ships: task + eval set content addresses -----------------
    eval_set = bus.store.put(
        {"schema": EVALSET_SCHEMA, "name": "old-faithful/ftl-sim/v0", "slots": [1000, 1150]}
    )
    task_hash = bus.store.put(
        {"schema": TASK_SCHEMA, "domain": "ftl-verify", "spec": "simulate tx at named slot", "slot": 1000}
    )

    # ---- phase 1a: bonds + claim + result queued (not yet inscribed) -----
    posts: dict[str, dict] = {}
    posts["bond_worker"] = bus.post_bond(worker, 100, slot=1000)
    posts["bond_bad"] = bus.post_bond(vbad, 100, slot=1000)
    posts["bond_a"] = bus.post_bond(va, 100, slot=1000)
    posts["bond_b"] = bus.post_bond(vb, 100, slot=1000)
    posts["claim"] = bus.post_claim(worker, task_hash, lease=10, slot=1000)
    claim_h = cairn_hash_of_post(posts["claim"])
    # Worker is still an anonymous key (its bond is queued, not inscribed), so
    # it has used its 2 posts/30min window (bond + claim).  Advance the clock
    # one window: the next post is allowed.
    clock.advance(ANON_WINDOW_SECONDS + 1)
    worker_class_at_result = bus.class_of(worker.pubkey_hex)
    posts["result"] = bus.post_result(worker, task_hash, claim_h, eval_set, 0.9, slot=1000)
    result_h = cairn_hash_of_post(posts["result"])
    queued_after_1a = len(bus.graph.relay_queue)
    anon_window_ok = worker_class_at_result == "anonymous" and queued_after_1a == 6

    pre_f = bus.f_read()
    pre_ok = (
        len(bus.graph.posts) == 5  # only legacy posts are inscribed
        and queued_after_1a == 6
        and pre_f["verify_evidence"] == []
        and pre_f["trust"] == {}
        and bus.ledger.bonded(vbad.pubkey_hex) == 0
        and bus.class_of(vbad.pubkey_hex) == "staked_anonymous"
        and bus.graph.pow_bits_for(anon.pubkey_hex) == 20
    )

    # relay gating: QWG_RELAY=1 alone is not enough; zero coins is not enough
    relay_unpaid = RelayNode(coins=100, env={"QWG_RELAY": "1"}, graph=bus.graph)
    drained_unpaid = relay_unpaid.drain(bus.graph)
    relay_broke = RelayNode(coins=0, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"})
    drained_broke = relay_broke.drain(bus.graph)
    relay_gate_ok = (
        drained_unpaid == []
        and drained_broke == []
        and len(bus.graph.relay_queue) == queued_after_1a
    )

    relay = RelayNode(coins=50, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}, graph=bus.graph)
    drained_1a = bus.pump(relay)
    f_result_only = bus.f_read()
    result_only_ok = (
        len(drained_1a) == 6
        and relay.coins == 44
        and bus.graph.relay_queue == []
        and f_result_only["verify_evidence"] == []
        and f_result_only["trust"] == {}
        and bus.ledger.bonded(vbad.pubkey_hex) == 100
        and bus.class_of(vbad.pubkey_hex) == "swarm"
    )

    # ---- phase 1b: worker self-verify attempt + bad verifier's verify ----
    posts["self_verify"] = bus.post_verify(worker, task_hash, result_h, eval_set, 0.9, slot=1000)
    self_verify_h = cairn_hash_of_post(posts["self_verify"])
    posts["verify_bad"] = bus.post_verify(vbad, task_hash, result_h, eval_set, 0.8, slot=1000)
    verify_bad_h = cairn_hash_of_post(posts["verify_bad"])
    drained_1b = bus.pump(relay)
    f_phase1 = bus.f_read()
    phase1_ok = (
        len(drained_1b) == 2
        and relay.coins == 42
        and len(f_phase1["verify_evidence"]) == 1
        and f_phase1["verify_evidence"][0]["verify"] == verify_bad_h
        and f_phase1["verify_evidence"][0]["score"] == 0.8
        and f_phase1["verify_evidence"][0]["eval_set"] == eval_set
        and f_phase1["trust"].get(worker.pubkey_hex) == 0.4
        and bus.state.trust(worker.pubkey_hex) == 0.4
        and any(
            rec.get("reason") == "self_verify" and rec.get("hash") == self_verify_h
            for rec in bus.state.ignored
        )
    )

    # ---- phase 2: opening retract (1 staked verifier) + post-schema social -
    posts["retract_open"] = bus.post_retract(
        va,
        task_hash,
        verify_bad_h,
        verify_bad_h,
        0.9,
        eval_set,
        slot=1000,
        reason="verify score wrong; recomputed 0.9",
    )
    retract_open_h = cairn_hash_of_post(posts["retract_open"])
    posts["social_after_schema"] = bus.post_text(anon, "gm frens, schema is live")
    drained_2 = bus.pump(relay)
    f_open = bus.f_read()
    open_ok = (
        len(drained_2) == 2
        and relay.coins == 40
        and len(f_open["verify_evidence"]) == 1
        and f_open["trust"].get(worker.pubkey_hex) == 0.4
        and f_open["bonds"].get(vbad.pubkey_hex) == 100
        and f_open["slashed"] == {}
        and f_open["retracts"][verify_bad_h]["upheld"] is False
        and f_open["retracts"][verify_bad_h]["supporters"] == [va.pubkey_hex]
        and f_open["counts"]["non_cairn_ignored"] == 6
    )

    # ---- phase 3: second independent staked verifier sides -> k=2 upheld --
    posts["retract_side"] = bus.post_retract(
        vb,
        task_hash,
        retract_open_h,
        verify_bad_h,
        0.9,
        eval_set,
        slot=1000,
        reason="siding: rerun confirms 0.9",
    )
    drained_3 = bus.pump(relay)
    f_final = bus.f_read()
    final_ok = (
        len(drained_3) == 1
        and relay.coins == 39
        and f_final["verify_evidence"] == []
        and f_final["trust"] == {}
        and bus.state.trust(worker.pubkey_hex) == 0.0
        and f_final["bonds"].get(vbad.pubkey_hex, 0) == 0
        and f_final["slashed"].get(vbad.pubkey_hex) == 100
        and f_final["retracts"][verify_bad_h]["upheld"] is True
        and sorted(f_final["retracts"][verify_bad_h]["supporters"]) == sorted([va.pubkey_hex, vb.pubkey_hex])
        and bus.class_of(vbad.pubkey_hex) == "staked_anonymous"
        and bus.class_of(vbad.pubkey_hex) != "swarm"
        and bus.ledger.bonded(va.pubkey_hex) == 100
        and bus.ledger.bonded(vb.pubkey_hex) == 100
    )

    # ---- tips / payments never touch trust or evidence --------------------
    f_before_tip = bus.f_read()
    bus.payments.tip(vbad.pubkey_hex, worker.pubkey_hex, 25, "tip for fast claim")
    bus.payments.tip(worker.pubkey_hex, va.pubkey_hex, 10, "good retract")
    f_after_tip = bus.f_read()
    tips_ok = f_before_tip == f_after_tip and len(bus.payments.tips) == 2 and f_after_tip is not None

    # ---- thread prev chain ------------------------------------------------
    claim_cairn = parse_cairn_text(posts["claim"]["text"])
    result_cairn = parse_cairn_text(posts["result"]["text"])
    verify_cairn = parse_cairn_text(posts["verify_bad"]["text"])
    open_cairn = parse_cairn_text(posts["retract_open"]["text"])
    side_cairn = parse_cairn_text(posts["retract_side"]["text"])
    thread_ok = (
        claim_cairn["prev"] == task_hash
        and claim_cairn["task"] == task_hash
        and result_cairn["prev"] == claim_h
        and verify_cairn["prev"] == result_h
        and open_cairn["prev"] == verify_bad_h
        and side_cairn["prev"] == retract_open_h
    )

    # ---- signed posts + PoW + 2000-byte cap -------------------------------
    good_post = posts["verify_bad"]
    tampered_text_post = dict(good_post)
    tampered_text_post["text"] = good_post["text"] + " "
    try:
        bus.graph.submit(tampered_text_post)
        tamper_rejected = False
    except SignatureError:
        tamper_rejected = True

    prefix = pow_prefix(good_post["text"], good_post["author"], good_post["sig"])
    bits_ok = check_pow(prefix, good_post["nonce"], 8) and not check_pow(prefix, good_post["nonce"], 9 + 16)
    # an anonymous key posting an 8-bit PoW post must be rejected
    anon_msg = "anon post with too little work"
    sig = anon.sign(anon_msg.encode("utf-8"))
    anon_prefix = pow_prefix(anon_msg, anon.pubkey_hex, sig)
    anon_nonce = mine_nonce(anon_prefix, 8)
    anon_low = {"text": anon_msg, "author": anon.pubkey_hex, "sig": sig, "nonce": anon_nonce}
    try:
        bus.graph.submit(anon_low)
        anon_low_rejected = False
    except PowError:
        anon_low_rejected = True

    overlong = "x" * (MAX_TEXT_BYTES + 1)
    try:
        bus.graph.submit(
            {"text": overlong, "author": anon.pubkey_hex, "sig": "00" * 64, "nonce": 0}
        )
        cap_rejected = False
    except PostError:
        cap_rejected = True
    at_limit_post = bus.graph.seed_legacy("y" * MAX_TEXT_BYTES, old, bits=legacy_bits, reason="cap_boundary")
    cap_ok = cap_rejected and len(at_limit_post["text"].encode("utf-8")) == MAX_TEXT_BYTES and anon_low_rejected
    pow_sig_ok = tamper_rejected and bits_ok and cap_ok

    # ---- anonymous 2 posts / 30 min (separate mini bus) -------------------
    mini_clock = FakeClock()
    mini = GraphBus(clock=mini_clock)
    anon2 = key_from_seed("w25/anon-rate", "anon_rate")
    started = 0
    rate_rejected = False
    for i in range(3):
        post = make_post(f"anon post {i}", anon2, POW_BITS["anonymous"])
        try:
            mini.graph.submit(post)
            started += 1
        except RateLimitError:
            rate_rejected = True
    stored_before = len(mini.graph.relay_queue)
    mini_clock.advance(ANON_WINDOW_SECONDS + 1)
    post_after = make_post("anon post after window", anon2, POW_BITS["anonymous"])
    mini.graph.submit(post_after)
    anon_rate_ok = (
        started == 2
        and rate_rejected
        and stored_before == 2
        and len(mini.graph.relay_queue) == 3
    )

    # ---- swarm burst 60 posts/min (RateLimiter on the bonded worker) ------
    swarm_limiter = RateLimiter()
    t0 = 0.0
    allowed = sum(1 for _ in range(SWARM_BURST) if swarm_limiter.allow(vbad.pubkey_hex, "swarm", t0))
    denied = swarm_limiter.allow(vbad.pubkey_hex, "swarm", t0)
    refill_ok = swarm_limiter.allow(vbad.pubkey_hex, "swarm", t0 + 1.0)
    swarm_burst_ok = allowed == SWARM_BURST and denied is False and refill_ok is True

    # ---- reader purity + counts ------------------------------------------
    f_final_again = bus.f_read()
    f_now = bus.f_read()
    # graph posts at this point: 5 legacy + 1 cap_boundary legacy + 10 queued
    # cairns + 1 post-schema social post = 17.
    pure_ok = (
        f_now == f_final_again
        and len(bus.graph.posts) == 17
        and f_now["counts"]["cairn_posts"] == 10
        and f_now["counts"]["legacy_ignored"] == 6
        and f_now["counts"]["non_cairn_ignored"] == 7
        and all(e["kind"] == "verify" and e["schema"] == SCHEMA for e in f_phase1["verify_evidence"])
        and f_now["schema"] == SCHEMA
        and f_now["schema_only"] is True
        and bus.state.verify_evidence() == f_now["verify_evidence"]
        and bus.state.trust_table() == f_now["trust"]
    )

    checks = {
        "legacy_posts_seeded_pre_schema": legacy_ok,
        "queued_posts_invisible_before_inscription": pre_ok,
        "relay_requires_relay_and_pay_and_coins": relay_gate_ok,
        "paid_relay_node_drains_queue_fifo": result_only_ok,
        "result_without_verify_counts_nothing": result_only_ok,
        "bond_only_after_fresh_bond_cairn_inscribed": pre_ok and result_only_ok,
        "worker_cannot_verify_own_result": phase1_ok,
        "verify_cairn_with_score_and_evalset_moves_trust": phase1_ok,
        "retract_needs_k2_other_staked_verifiers": open_ok and final_ok,
        "k2_upholds_retract_slashes_bad_verifier_bond": final_ok,
        "upheld_retract_rolls_back_trust_and_evidence": final_ok,
        "slashed_verifier_loses_swarm_class": final_ok,
        "tips_payments_never_touch_trust": tips_ok,
        "thread_prev_replies": thread_ok,
        "signed_posts_tamper_rejected": pow_sig_ok,
        "pow_tiers_enforced": pow_sig_ok and pre_ok and result_only_ok,
        "text_cap_2000_bytes": cap_ok,
        "anon_rate_limit_2_per_30min": anon_rate_ok,
        "anon_window_refills_after_30min": anon_window_ok,
        "swarm_burst_60_per_min_token_bucket": swarm_burst_ok,
        "f_reader_schema_only_and_pure": pure_ok,
    }

    summary = {
        "module": "swarm/graph_bus.py",
        "task": "REBUILD v2 step 2 — qwencoin graph as cairn bus",
        "schema": SCHEMA,
        "f_version": "f/graph-bus.1",
        "all_checks_true": all(bool(v) for v in checks.values()),
        "checks": {k: bool(v) for k, v in checks.items()},
        "evidence": {
            "keys": {
                "worker": worker.pubkey_hex,
                "verifier_bad": vbad.pubkey_hex,
                "verifier_a": va.pubkey_hex,
                "verifier_b": vb.pubkey_hex,
                "anonymous": anon.pubkey_hex,
                "legacy_old": old.pubkey_hex,
            },
            "task_hash": task_hash,
            "eval_set": eval_set,
            "cairns": {
                "claim": claim_h,
                "result": result_h,
                "self_verify_ignored": self_verify_h,
                "verify_bad": verify_bad_h,
                "retract_open": retract_open_h,
                "retract_side": cairn_hash_of_post(posts["retract_side"]),
            },
            "legacy_posts": bus.graph.legacy_log,
            "relay": {
                "fee": RELAY_FEE,
                "queued_before_drain": queued_after_1a,
                "unpaid_drained": len(drained_unpaid),
                "broke_drained": len(drained_broke),
                "coins_start": 50,
                "coins_end": relay.coins,
                "drained_total": relay.inscribed_count,
            },
            "f_legacy": f_legacy,
            "f_result_only": f_result_only,
            "f_after_bad_verify": f_phase1,
            "f_open_retract": f_open,
            "f_final": f_final,
            "payments": list(bus.payments.tips),
            "pow": {
                "anonymous_bits": POW_BITS["anonymous"],
                "staked_anonymous_bits": POW_BITS["staked_anonymous"],
                "swarm_bits": POW_BITS["swarm"],
                "swarm_burst": SWARM_BURST,
                "anon_max_posts": ANON_MAX_POSTS,
                "anon_window_seconds": ANON_WINDOW_SECONDS,
            },
            "params": {"k": K_RETRACT, "min_bond": MIN_BOND, "alpha": TRUST_ALPHA, "text_cap": MAX_TEXT_BYTES},
        },
    }
    return summary
