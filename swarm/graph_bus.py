"""swarm/graph_bus.py — the qwencoin graph as a cairn bus (REBUILD v2, step 2).

Terms (SPEC.md):
  * cairn    — a signed graph post whose text is one canonical JSON object with
               schema ``qwg/cairn/1``.
  * bond     — verifier stake enters a bond only through a *fresh* bond cairn.
  * verify   — a cairn kind carrying a score + eval-set hash. Only verify cairns
               from bonded swarm verifiers (never the worker) are verify evidence.
  * retract  — a dispute of a verify cairn; upheld when k other staked swarm
               verifiers side with it -> the bad verifier's bond is slashed and
               the verify is rolled back from evidence/trust.
  * f_read   — pure reader: f reads ONLY schema ``qwg/cairn/1`` posts. Old
               vouches, tips and social posts are never verify evidence, even
               after the schema ships.

Structural guarantees enforced here:
  1. schema-only reader (qwg/cairn/1), canonical-JSON-only, no legacy fallback.
  2. stake -> verifier bond only via a fresh, freshly-inscribed bond cairn from a
     swarm-registry key; legacy stake is never a bond.
  3. vouch stays social; tips/payments never touch trust.
  4. ed25519 signed posts + PoW; PoW tiers anonymous 20 / staked_anonymous 14 /
     swarm 8 bits; 2000-byte text cap; reply threads via prev.
  5. rate limits: anonymous + staked anonymous 2 posts / 30 min; swarm token
     bucket burst 60/min.
  6. relay queue: posts sit in the relay queue until a node with QWG_RELAY=1,
     QWG_RELAY_PAY=1 and coins drains them; only inscribed posts are visible to f.
  7. retract upheld by k=2 other staked verifier keys slashes the bad verifier's
     bond and rolls back trust/evidence; worker cannot verify its own result.

Structurally this is a local mock of the graph; no live posts, inscriptions or
wallet spends happen here.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import struct
from collections import defaultdict
from typing import Any, Callable, Iterable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCHEMA = "qwg/cairn/1"
CAIRN_HASH_SCHEMA = "qwg/cairnhash/1"

BOND_SCHEMA = "qwg/bond/1"
CLAIM_SCHEMA = "qwg/claim/1"
RESULT_SCHEMA = "qwg/result/1"
VERIFY_SCHEMA = "qwg/verify/1"
DISPUTE_SCHEMA = "qwg/dispute/1"
HANDOFF_SCHEMA = "qwg/handoff/1"
TASK_SCHEMA = "qwg/task/1"
EVALSET_SCHEMA = "qwg/evalset/1"

KINDS = ("claim", "result", "verify", "handoff", "retract", "bond")
BASE_FIELDS = ("schema", "kind", "task", "prev", "slot", "body")

ZERO_HASH = "0" * 64
HEX_CHARS = set("0123456789abcdef")

# SPEC §12/§13 first-test parameters + REBUILD v0.2 step 2.
K_RETRACT = 2
MIN_BOND = 100
TRUST_ALPHA = 0.5
DISPROOF_TOLERANCE = 0.05

POW_BITS = {"anonymous": 20, "staked_anonymous": 14, "swarm": 8}
MAX_TEXT_BYTES = 2000

ANON_WINDOW_SECONDS = 1800
ANON_BURST = 2
SWARM_BURST = 60
SWARM_WINDOW_SECONDS = 60
RELAY_FEE = 1


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class CairnError(Exception):
    pass


class SchemaError(CairnError):
    pass


class PostError(CairnError):
    pass


class SignatureError(PostError):
    pass


class PowError(PostError):
    pass


class RateLimitError(CairnError):
    pass


# ---------------------------------------------------------------------------
# Canonical JSON / hashing helpers
# ---------------------------------------------------------------------------


def canonical_json(obj: Any) -> bytes:
    """Canonical JSON bytes: sorted keys, no whitespace, UTF-8, no NaN/Inf."""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: Any) -> str:
    return sha256_hex(canonical_json(obj))


def is_hex64(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in HEX_CHARS for ch in value)
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


# ---------------------------------------------------------------------------
# Cairn schema / codec
# ---------------------------------------------------------------------------


def make_score(value: float, eval_set: str) -> dict:
    return {"value": float(value), "eval_set": eval_set}


def _validate_score(score: Any) -> None:
    if not isinstance(score, dict):
        raise SchemaError("bad_score")
    if set(score) != {"value", "eval_set"}:
        raise SchemaError("bad_score_fields")
    if not _is_finite_number(score["value"]):
        raise SchemaError("bad_score_value")
    if not is_hex64(score["eval_set"]):
        raise SchemaError("bad_score_eval_set")


def make_cairn(
    kind: str,
    task: str,
    prev: str,
    slot: int,
    body: str,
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
    return cairn


def validate_cairn_schema(cairn: Any) -> None:
    if not isinstance(cairn, dict):
        raise SchemaError("not_object")
    if cairn.get("schema") != SCHEMA:
        raise SchemaError("bad_schema")
    kind = cairn.get("kind")
    if kind not in KINDS:
        raise SchemaError("bad_kind")

    required = set(BASE_FIELDS)
    allowed = set(BASE_FIELDS)
    if kind == "claim":
        required.add("lease")
        allowed.add("lease")
    elif kind in ("result", "verify"):
        required.add("score")
        allowed.add("score")

    keys = set(cairn)
    if not required.issubset(keys):
        raise SchemaError("missing_field")
    if not keys.issubset(allowed):
        raise SchemaError("unexpected_field")

    for field in ("task", "prev", "body"):
        if not is_hex64(cairn[field]):
            raise SchemaError(f"bad_{field}")
    if not _is_int(cairn["slot"]) or cairn["slot"] < 0:
        raise SchemaError("bad_slot")

    if "lease" in allowed:
        lease = cairn["lease"]
        if not _is_int(lease) or lease <= 0:
            raise SchemaError("bad_lease")
    if "score" in allowed:
        _validate_score(cairn["score"])


def _reject_constant(name: str) -> Any:
    raise ValueError(f"bad_json_constant:{name}")


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate_json_key")
        out[key] = value
    return out


def parse_cairn_text(text: Any) -> dict | None:
    """Parse a graph post text as a qwg/cairn/1 cairn.

    Returns the cairn dict only if the text is *canonical* JSON for a
    schema-valid qwg/cairn/1 object. Everything else (social posts, legacy
    vouch/tip JSON, wrong schema, non-canonical whitespace/key-order) -> None.
    """
    if not isinstance(text, str):
        return None
    try:
        obj = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    try:
        if canonical_json(obj).decode("utf-8") != text:
            return None
    except Exception:
        return None
    try:
        validate_cairn_schema(obj)
    except SchemaError:
        return None
    return obj


def cairn_hash(cairn: dict, author_pubkey_hex: str) -> str:
    """Content hash of a cairn bound to its author key."""
    return sha256_hex(
        canonical_json(
            {"schema": CAIRN_HASH_SCHEMA, "cairn": cairn, "author": author_pubkey_hex}
        )
    )


# ---------------------------------------------------------------------------
# Content store (payloads stay off-chain at a content address, SPEC §0/§12)
# ---------------------------------------------------------------------------


class ContentStore:
    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    def put(self, payload: Any) -> str:
        h = content_hash(payload)
        self._data[h] = copy.deepcopy(payload)
        return h

    def get(self, h: str) -> Any:
        if h not in self._data:
            raise KeyError(h)
        return copy.deepcopy(self._data[h])

    def has(self, h: str) -> bool:
        return h in self._data

    def __len__(self) -> int:
        return len(self._data)

    def __contains__(self, h: str) -> bool:
        return h in self._data


# ---------------------------------------------------------------------------
# Keys / ed25519 signatures / posts / PoW
# ---------------------------------------------------------------------------


class KeyPair:
    def __init__(self, seed: bytes) -> None:
        self._priv = Ed25519PrivateKey.from_private_bytes(seed)
        self._pub = self._priv.public_key()
        raw = self._pub.public_bytes_raw()
        self.pubkey_hex = raw.hex()

    def sign(self, msg: bytes) -> str:
        if isinstance(msg, str):
            msg = msg.encode("utf-8")
        return self._priv.sign(msg).hex()

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"KeyPair({self.pubkey_hex[:12]}…)"


def key_from_seed(seed: str, label: str = "") -> KeyPair:
    material = f"qwg/key/1|{seed}|{label}".encode("utf-8")
    return KeyPair(hashlib.sha256(material).digest())


def verify_signature(pubkey_hex: Any, sig_hex: Any, msg: bytes) -> bool:
    if not isinstance(pubkey_hex, str) or not isinstance(sig_hex, str):
        return False
    if len(pubkey_hex) != 64 or len(sig_hex) != 128:
        return False
    try:
        pub_bytes = bytes.fromhex(pubkey_hex)
        sig_bytes = bytes.fromhex(sig_hex)
        pub = Ed25519PublicKey.from_public_bytes(pub_bytes)
        pub.verify(sig_bytes, msg)
        return True
    except (ValueError, InvalidSignature, Exception):
        return False


def pow_prefix(text: str, author: str, sig: str) -> bytes:
    return text.encode("utf-8") + b"|" + author.encode("utf-8") + b"|" + sig.encode("utf-8")


def _nonce_bytes(nonce: int) -> bytes:
    return struct.pack(">Q", nonce)


def check_pow(prefix: bytes, nonce: int, bits: int) -> bool:
    if not _is_int(nonce) or nonce < 0 or nonce >= (1 << 64):
        return False
    if not isinstance(bits, int) or bits < 0 or bits > 256:
        return False
    digest = hashlib.sha256(prefix + _nonce_bytes(nonce)).digest()
    full = bits // 8
    rem = bits % 8
    if full and digest[:full] != b"\x00" * full:
        return False
    if rem and digest[full] >= (1 << (8 - rem)):
        return False
    return True


def make_post(text: str, key: KeyPair, bits: int) -> dict:
    if not isinstance(text, str):
        raise PostError("text_not_str")
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise PostError("text_too_long")
    author = key.pubkey_hex
    sig = key.sign(text.encode("utf-8"))
    prefix = pow_prefix(text, author, sig)
    nonce = 0
    while not check_pow(prefix, nonce, bits):
        nonce += 1
    return {"text": text, "author": author, "sig": sig, "nonce": nonce}


def validate_post_envelope(post: Any) -> None:
    if not isinstance(post, dict):
        raise PostError("not_object")
    if set(post) != {"text", "author", "sig", "nonce"}:
        raise PostError("bad_envelope_fields")
    text = post["text"]
    if not isinstance(text, str):
        raise PostError("text_not_str")
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise PostError("text_too_long")
    if not is_hex64(post["author"]):
        raise PostError("bad_author")
    sig = post["sig"]
    if not (isinstance(sig, str) and len(sig) == 128 and all(c in HEX_CHARS for c in sig)):
        raise PostError("bad_signature")
    nonce = post["nonce"]
    if not _is_int(nonce) or nonce < 0 or nonce >= (1 << 64):
        raise PostError("bad_nonce")


def post_hash(post: dict) -> str:
    return sha256_hex(
        canonical_json(
            {
                "text": post["text"],
                "author": post["author"],
                "sig": post["sig"],
                "nonce": post["nonce"],
            }
        )
    )


def verify_post(post: dict, bits: int) -> None:
    validate_post_envelope(post)
    msg = post["text"].encode("utf-8")
    if not verify_signature(post["author"], post["sig"], msg):
        raise SignatureError("bad_signature")
    prefix = pow_prefix(post["text"], post["author"], post["sig"])
    if not check_pow(prefix, post["nonce"], bits):
        raise PowError(f"pow_below_{bits}_bits")


def cairn_hash_of_post(post: dict) -> str | None:
    cairn = parse_cairn_text(post.get("text"))
    if cairn is None:
        return None
    return cairn_hash(cairn, post["author"])


# ---------------------------------------------------------------------------
# Clocks, ledger, payments, rate limiter
# ---------------------------------------------------------------------------


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


class VerifierBondLedger:
    """Verifier bond ledger.

    Only fresh bond cairns call ``add_bond``. ``credit_legacy_stake`` records
    pre-schema stake, which can lower PoW to 14 bits but is NEVER a bond.
    """

    def __init__(self) -> None:
        self.records: dict[str, list[dict]] = defaultdict(list)
        self.bond_cairns: dict[str, str] = {}
        self.legacy_stake: dict[str, int] = defaultdict(int)
        self.slashed_totals: dict[str, int] = defaultdict(int)

    def credit_legacy_stake(self, pubkey: str, amount: int) -> None:
        self.legacy_stake[pubkey] += int(amount)

    def legacy_staked(self, pubkey: str) -> int:
        return self.legacy_stake.get(pubkey, 0)

    def add_bond(self, pubkey: str, amount: int, cairn: str, slot: int | None = None) -> None:
        self.records[pubkey].append(
            {"cairn": cairn, "amount": int(amount), "slot": slot, "active": True}
        )
        self.bond_cairns[cairn] = pubkey

    # compatibility alias
    bond = add_bond

    def bond_records(self, pubkey: str) -> list[dict]:
        return [copy.deepcopy(r) for r in self.records.get(pubkey, [])]

    def bonded(self, pubkey: str) -> int:
        return sum(r["amount"] for r in self.records.get(pubkey, []) if r.get("active"))

    def slashed(self, pubkey: str) -> int:
        return self.slashed_totals.get(pubkey, 0)

    def slashed_table(self) -> dict[str, int]:
        return {pk: amt for pk, amt in self.slashed_totals.items() if amt > 0}

    def slash_all(self, pubkey: str, reason: str = "") -> int:
        total = 0
        for rec in self.records.get(pubkey, []):
            if rec.get("active"):
                total += rec["amount"]
                rec["active"] = False
                rec["slashed_reason"] = reason
        self.slashed_totals[pubkey] += total
        return total

    def bonded_keys(self) -> list[str]:
        return sorted(set(self.bond_cairns.values()))


class PaymentLedger:
    """Tips/payments: allocation only. Never truth, never router/verify trust."""

    def __init__(self) -> None:
        self.tips: list[dict] = []
        self.balances: dict[str, int] = defaultdict(int)

    def tip(self, sender: str, recipient: str, amount: int, memo: str = "") -> dict:
        entry = {
            "schema": "qwg/tip/1",
            "from": sender,
            "to": recipient,
            "amount": int(amount),
            "memo": memo,
        }
        self.tips.append(entry)
        self.balances[sender] -= int(amount)
        self.balances[recipient] += int(amount)
        return entry


class RateLimiter:
    """Two classes of graph rate limit (REBUILD v0.2 step 2 settings).

    * anonymous + staked_anonymous: 2 posts / 30 min per key (continuous bucket).
    * swarm: token bucket, burst 60, refill 1 token/sec (60 posts/min).
    """

    def __init__(self) -> None:
        self.swarm_burst = SWARM_BURST
        self._buckets: dict[tuple[str, str], dict[str, float]] = {}

    @staticmethod
    def _params(cls: str) -> tuple[float, float]:
        if cls == "swarm":
            return float(SWARM_BURST), float(SWARM_BURST) / float(SWARM_WINDOW_SECONDS)
        return float(ANON_BURST), float(ANON_BURST) / float(ANON_WINDOW_SECONDS)

    def _refill(self, key: str, cls: str, now: float) -> dict[str, float]:
        cap, rate = self._params(cls)
        bucket = self._buckets.get((key, cls))
        if bucket is None:
            bucket = {"tokens": cap, "last": float(now), "window": int(float(now) // ANON_WINDOW_SECONDS)}
            self._buckets[(key, cls)] = bucket
        if cls == "swarm":
            # continuous token bucket: burst 60, refill 1 token/sec
            elapsed = max(0.0, float(now) - bucket["last"])
            bucket["tokens"] = min(cap, bucket["tokens"] + elapsed * rate)
            bucket["last"] = float(now)
        else:
            # discrete 30-min window: 2 posts per key per window
            window = int(float(now) // ANON_WINDOW_SECONDS)
            if bucket["window"] != window:
                bucket["window"] = window
                bucket["tokens"] = cap
            bucket["last"] = float(now)
        return bucket

    def allow(self, key: str, cls: str, now: float) -> bool:
        bucket = self._refill(key, cls, now)
        if bucket["tokens"] >= 1.0:
            bucket["tokens"] -= 1.0
            return True
        return False

    def remaining_swarm_tokens(self, key: str, now: float) -> float:
        bucket = self._refill(key, "swarm", now)
        return bucket["tokens"]


# ---------------------------------------------------------------------------
# Mock qwencoin graph + relay node
# ---------------------------------------------------------------------------


class MockQwencoinGraph:
    """In-memory mock of the qwencoin graph post bus.

    ``posts`` are inscribed/visible posts. ``relay_queue`` holds posts waiting
    for a node with QWG_RELAY=1 + QWG_RELAY_PAY=1 + coins to inscribe them.
    """

    def __init__(self, bus: "GraphBus | None" = None) -> None:
        self.bus = bus
        self.posts: list[dict] = []
        self.relay_queue: list[dict] = []
        self.relays = False
        self._inscribed_hashes: set[str] = set()
        self._queued_hashes: set[str] = set()
        self.legacy_hashes: set[str] = set()
        self.legacy_reasons: dict[str, str] = {}

    # -- inspection helpers ------------------------------------------------
    def is_legacy(self, post: dict) -> bool:
        return post_hash(post) in self.legacy_hashes

    # -- inscription -------------------------------------------------------
    def _inscribe(self, post: dict, *, legacy: bool = False, reason: str = "") -> dict:
        h = post_hash(post)
        self._queued_hashes.discard(h)
        self._inscribed_hashes.add(h)
        if legacy:
            self.legacy_hashes.add(h)
            self.legacy_reasons[h] = reason
        self.posts.append(post)
        return post

    def seed_legacy(self, text: str, key: KeyPair, bits: int = 20, reason: str = "") -> dict:
        """Seed a pre-schema (legacy) post directly onto the graph.

        Legacy posts are inscribed without the relay queue and marked so the
        schema-only reader can count them as ignored legacy traffic.
        """
        post = make_post(text, key, bits)
        return self._inscribe(post, legacy=True, reason=reason)

    def submit(self, post: dict) -> dict:
        """Validate + enqueue a post for the relay queue (not visible to f yet)."""
        if self.bus is not None:
            bits = self.bus.pow_bits_for(post.get("author"))
        else:
            bits = POW_BITS["anonymous"]
        verify_post(post, bits)
        h = post_hash(post)
        if h in self._inscribed_hashes or h in self._queued_hashes:
            raise PostError("duplicate_post")
        self.relay_queue.append(post)
        self._queued_hashes.add(h)
        return post


class RelayNode:
    """Mock relay/payer node. Inscribes queued posts only when it has both flags
    (QWG_RELAY=1, QWG_RELAY_PAY=1) and enough coins to pay RELAY_FEE per post."""

    def __init__(
        self,
        coins: int = 0,
        env: dict[str, str] | None = None,
        graph: MockQwencoinGraph | None = None,
    ) -> None:
        self.coins = int(coins)
        src = os.environ if env is None else env
        self.relays = src.get("QWG_RELAY") == "1"
        self.pays = src.get("QWG_RELAY_PAY") == "1"
        self.spent = 0
        self.inscribed_count = 0
        self.graph = graph
        if graph is not None and self.relays and self.pays:
            graph.relays = True

    def can_drain(self) -> bool:
        return bool(self.relays and self.pays and self.coins >= RELAY_FEE)

    def drain(self, graph: MockQwencoinGraph) -> list[dict]:
        if not (self.relays and self.pays):
            return []
        graph.relays = True
        drained: list[dict] = []
        while graph.relay_queue and self.coins >= RELAY_FEE:
            post = graph.relay_queue.pop(0)
            graph._inscribe(post)
            self.coins -= RELAY_FEE
            self.spent += RELAY_FEE
            self.inscribed_count += 1
            drained.append(post)
        return drained


# ---------------------------------------------------------------------------
# BusState: deterministic cairn state machine (used by GraphBus and f_read)
# ---------------------------------------------------------------------------


class BusState:
    def __init__(
        self,
        registry: Iterable[str] = (),
        ledger: VerifierBondLedger | None = None,
        store: ContentStore | None = None,
        k: int = K_RETRACT,
        min_bond: int = MIN_BOND,
        alpha: float = TRUST_ALPHA,
    ) -> None:
        self.registry = set(registry)
        self.ledger = ledger if ledger is not None else VerifierBondLedger()
        self.store = store if store is not None else ContentStore()
        self.k = int(k)
        self.min_bond = int(min_bond)
        self.alpha = float(alpha)

        self.claims: dict[str, dict] = {}
        self.results: dict[str, dict] = {}
        self.verifies: dict[str, dict] = {}
        self.retract_cairns: dict[str, str] = {}  # retract cairn hash -> target verify hash
        self.retracts: dict[str, dict] = {}  # target verify hash -> {supporters, upheld, ...}
        self.upheld_retracts: list[str] = []
        self.known: set[str] = set()
        self.processed: set[str] = set()

        self._evidence: list[dict] = []
        self._trust: dict[str, float] = {}

    # -- key classes -------------------------------------------------------
    def classify(self, pubkey: str) -> str:
        bonded = self.ledger.bonded(pubkey)
        if pubkey in self.registry and bonded >= self.min_bond:
            return "swarm"
        if bonded > 0 or self.ledger.legacy_staked(pubkey) > 0:
            return "staked_anonymous"
        return "anonymous"

    # -- trust / evidence views -------------------------------------------
    def trust(self, pubkey: str) -> float:
        return float(self._trust.get(pubkey, 0.0))

    def trust_table(self) -> dict[str, float]:
        return dict(self._trust)

    def verify_evidence(self) -> list[dict]:
        return copy.deepcopy(self._evidence)

    def retracts_public(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for target, entry in self.retracts.items():
            out[target] = {
                "supporters": list(entry["supporters"]),
                "upheld": bool(entry["upheld"]),
                "retract_cairns": list(entry["retract_cairns"]),
                "slashed": int(entry.get("slashed", 0)),
            }
        return out

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _rec(status: str, reason: str = "", **kw: Any) -> dict:
        rec = {"status": status}
        if reason:
            rec["reason"] = reason
        rec.update(kw)
        return rec

    def _ignored(self, cairn_hash_value: str, author: str, reason: str, **kw: Any) -> dict:
        self.processed.add(cairn_hash_value)
        return self._rec("ignored", reason, hash=cairn_hash_value, author=author, **kw)

    def _payload(self, cairn: dict) -> tuple[Any, bool]:
        try:
            return self.store.get(cairn["body"]), True
        except KeyError:
            return None, False

    # -- main dispatch -----------------------------------------------------
    def process(self, cairn: dict, cairn_h: str, author: str) -> dict:
        if cairn_h in self.processed:
            return self._rec("ignored", "duplicate", hash=cairn_h)
        try:
            validate_cairn_schema(cairn)
        except SchemaError as exc:
            return self._ignored(cairn_h, author, "schema_invalid", detail=str(exc))

        kind = cairn["kind"]
        handler = {
            "bond": self._process_bond,
            "claim": self._process_claim,
            "result": self._process_result,
            "verify": self._process_verify,
            "retract": self._process_retract,
            "handoff": self._process_handoff,
        }[kind]
        return handler(cairn, cairn_h, author)

    # -- bond --------------------------------------------------------------
    def _process_bond(self, cairn: dict, cairn_h: str, author: str) -> dict:
        payload, found = self._payload(cairn)
        if not found:
            return self._ignored(cairn_h, author, "payload_missing")
        if not isinstance(payload, dict):
            return self._ignored(cairn_h, author, "bad_bond_fields")
        if payload.get("schema") != BOND_SCHEMA:
            return self._ignored(cairn_h, author, "bad_bond_schema")
        if set(payload) != {"schema", "verifier", "amount"}:
            return self._ignored(cairn_h, author, "bad_bond_fields")
        if payload["verifier"] != author:
            return self._ignored(cairn_h, author, "bond_verifier_mismatch")
        amount = payload["amount"]
        if not _is_int(amount) or amount <= 0:
            return self._ignored(cairn_h, author, "bad_bond_amount")
        if author not in self.registry:
            return self._ignored(cairn_h, author, "not_in_swarm_registry")
        if cairn["prev"] != ZERO_HASH:
            return self._ignored(cairn_h, author, "bond_prev_not_genesis")

        self.ledger.add_bond(author, amount, cairn_h, slot=cairn["slot"])
        self.known.add(cairn_h)
        self.processed.add(cairn_h)
        return self._rec(
            "accepted", kind="bond", hash=cairn_h, verifier=author, amount=amount,
            bonded=self.ledger.bonded(author),
        )

    # -- claim -------------------------------------------------------------
    def _process_claim(self, cairn: dict, cairn_h: str, author: str) -> dict:
        if cairn["prev"] != cairn["task"]:
            return self._ignored(cairn_h, author, "claim_prev_not_task")
        self.claims[cairn_h] = {
            "hash": cairn_h,
            "author": author,
            "task": cairn["task"],
            "lease": cairn["lease"],
            "slot": cairn["slot"],
            "cairn": copy.deepcopy(cairn),
        }
        self.known.add(cairn_h)
        self.processed.add(cairn_h)
        return self._rec("accepted", kind="claim", hash=cairn_h, task=cairn["task"], author=author)

    # -- result ------------------------------------------------------------
    def _process_result(self, cairn: dict, cairn_h: str, author: str) -> dict:
        claim = self.claims.get(cairn["prev"])
        if claim is None:
            return self._ignored(cairn_h, author, "result_missing_claim")
        if claim["author"] != author:
            return self._ignored(cairn_h, author, "result_not_by_claimer")
        if claim["task"] != cairn["task"]:
            return self._ignored(cairn_h, author, "result_task_mismatch")
        score = cairn["score"]
        self.results[cairn_h] = {
            "hash": cairn_h,
            "worker": author,
            "task": cairn["task"],
            "claim": cairn["prev"],
            "eval_set": score["eval_set"],
            "value": score["value"],
            "slot": cairn["slot"],
            "cairn": copy.deepcopy(cairn),
        }
        self.known.add(cairn_h)
        self.processed.add(cairn_h)
        return self._rec(
            "accepted", kind="result", hash=cairn_h, task=cairn["task"], worker=author,
            eval_set=score["eval_set"], value=score["value"],
        )

    # -- verify ------------------------------------------------------------
    def _process_verify(self, cairn: dict, cairn_h: str, author: str) -> dict:
        result = self.results.get(cairn["prev"])
        if result is None:
            return self._ignored(cairn_h, author, "verify_missing_result")
        if result["task"] != cairn["task"]:
            return self._ignored(cairn_h, author, "verify_task_mismatch")
        if author == result["worker"]:
            return self._ignored(cairn_h, author, "self_verify")
        if self.classify(author) != "swarm":
            return self._ignored(cairn_h, author, "verifier_not_staked")
        score = cairn["score"]
        if score["eval_set"] != result["eval_set"]:
            return self._ignored(cairn_h, author, "verify_eval_set_mismatch")

        value = float(score["value"])
        worker = result["worker"]
        prev_trust = self._trust.get(worker, 0.0)
        self._trust[worker] = self.alpha * value + (1.0 - self.alpha) * prev_trust

        entry = {
            "verify": cairn_h,
            "schema": SCHEMA,
            "kind": "verify",
            "task": cairn["task"],
            "prev": cairn["prev"],
            "worker": worker,
            "verifier": author,
            "score": value,
            "eval_set": score["eval_set"],
            "slot": cairn["slot"],
            "body": cairn["body"],
        }
        self._evidence.append(entry)
        self.verifies[cairn_h] = copy.deepcopy(entry)
        self.known.add(cairn_h)
        self.processed.add(cairn_h)
        return self._rec(
            "accepted", kind="verify", hash=cairn_h, worker=worker, verifier=author,
            score=value, eval_set=score["eval_set"], trust=self._trust[worker],
        )

    # -- retract -----------------------------------------------------------
    def _dispute_payload(self, cairn: dict) -> tuple[dict | None, str]:
        payload, found = self._payload(cairn)
        if not found:
            return None, "payload_missing"
        if not isinstance(payload, dict):
            return None, "bad_dispute_fields"
        if payload.get("schema") != DISPUTE_SCHEMA:
            return None, "bad_dispute_schema"
        allowed = {"schema", "retract_of", "recomputed_score", "eval_set", "reason"}
        required = {"schema", "retract_of", "recomputed_score", "eval_set"}
        keys = set(payload)
        if not required.issubset(keys) or not keys.issubset(allowed):
            return None, "bad_dispute_fields"
        if not is_hex64(payload["retract_of"]):
            return None, "bad_dispute_fields"
        if not _is_finite_number(payload["recomputed_score"]):
            return None, "bad_dispute_fields"
        if not is_hex64(payload["eval_set"]):
            return None, "bad_dispute_fields"
        return payload, ""

    def _resolve_retract_target(self, cairn: dict, payload: dict) -> tuple[str | None, str]:
        prev = cairn["prev"]
        target = payload["retract_of"]
        if prev in self.verifies:
            if target != prev:
                return None, "retract_target_mismatch"
            return target, ""
        if prev in self.retract_cairns:
            if target != self.retract_cairns[prev]:
                return None, "retract_target_mismatch"
            return target, ""
        return None, "retract_missing_verify"

    def _process_retract(self, cairn: dict, cairn_h: str, author: str) -> dict:
        payload, reason = self._dispute_payload(cairn)
        if payload is None:
            return self._ignored(cairn_h, author, reason)
        target, reason = self._resolve_retract_target(cairn, payload)
        if target is None:
            return self._ignored(cairn_h, author, reason)
        verify = self.verifies.get(target)
        if verify is None:
            return self._ignored(cairn_h, author, "retract_missing_verify")
        if cairn["task"] != verify["task"]:
            return self._ignored(cairn_h, author, "retract_task_mismatch")
        if payload["eval_set"] != verify["eval_set"]:
            return self._ignored(cairn_h, author, "retract_eval_set_mismatch")
        recomputed = float(payload["recomputed_score"])
        if abs(recomputed - verify["score"]) <= DISPROOF_TOLERANCE:
            return self._ignored(cairn_h, author, "verify_not_disproved")

        self.processed.add(cairn_h)
        self.retract_cairns[cairn_h] = target
        self.known.add(cairn_h)
        entry = self.retracts.setdefault(
            target, {"supporters": [], "upheld": False, "retract_cairns": [], "slashed": 0}
        )
        entry["retract_cairns"].append(cairn_h)

        eligible = (
            self.classify(author) == "swarm"
            and author != verify["verifier"]
            and author != verify["worker"]
        )
        if eligible and author not in entry["supporters"]:
            entry["supporters"].append(author)

        if len(entry["supporters"]) >= self.k and not entry["upheld"]:
            entry["upheld"] = True
            entry["slashed"] = self._uphold_retract(target, verify)

        return self._rec(
            "accepted",
            kind="retract",
            hash=cairn_h,
            target=target,
            supporters=len(entry["supporters"]),
            upheld=bool(entry["upheld"]),
            task=cairn["task"],
            author=author,
        )

    def _uphold_retract(self, target: str, verify: dict) -> int:
        self.upheld_retracts.append(target)
        # remove the disproved verify cairn from evidence
        self._evidence = [e for e in self._evidence if e["verify"] != target]
        # recompute trust for that worker over the remaining accepted history
        worker = verify["worker"]
        remaining = [e for e in self._evidence if e["worker"] == worker]
        if remaining:
            ema = 0.0
            for e in remaining:
                ema = self.alpha * float(e["score"]) + (1.0 - self.alpha) * ema
            self._trust[worker] = ema
        else:
            self._trust.pop(worker, None)
        # slash the lying verifier's whole active bond
        return self.ledger.slash_all(verify["verifier"], f"upheld_retract:{target}")

    # -- handoff -----------------------------------------------------------
    def _process_handoff(self, cairn: dict, cairn_h: str, author: str) -> dict:
        if cairn["prev"] not in self.known:
            return self._ignored(cairn_h, author, "handoff_missing_prev")
        self.known.add(cairn_h)
        self.processed.add(cairn_h)
        return self._rec("accepted", kind="handoff", hash=cairn_h, task=cairn["task"], author=author)


# ---------------------------------------------------------------------------
# f reader — pure function over inscribed graph posts
# ---------------------------------------------------------------------------


def f_read(
    graph: MockQwencoinGraph,
    store: ContentStore,
    registry: Iterable[str] = (),
    at_slot: int | None = None,
    k: int = K_RETRACT,
    min_bond: int = MIN_BOND,
    alpha: float = TRUST_ALPHA,
) -> dict:
    """Deterministic reader used by the manifest function f (SPEC §13 + REBUILD v2).

    Reads ONLY posts whose text is a canonical qwg/cairn/1 object. Old vouches,
    tips and social posts are counted as ignored and never become evidence,
    trust or bonds. Does not mutate graph or store.
    """
    ledger = VerifierBondLedger()
    state = BusState(
        registry=set(registry or ()),
        ledger=ledger,
        store=store,
        k=k,
        min_bond=min_bond,
        alpha=alpha,
    )
    counts = {
        "inscribed_posts": len(graph.posts),
        "cairn_posts": 0,
        "non_cairn_ignored": 0,
        "legacy_ignored": 0,
        "skipped_after_slot": 0,
    }
    ignored: list[dict] = []

    for post in graph.posts:
        h_post = post_hash(post)
        is_legacy = h_post in getattr(graph, "legacy_hashes", set())
        cairn = parse_cairn_text(post.get("text"))
        if cairn is None:
            counts["non_cairn_ignored"] += 1
            if is_legacy:
                counts["legacy_ignored"] += 1
            continue
        if is_legacy:
            # legacy seeded posts are pre-schema traffic and are never read
            counts["legacy_ignored"] += 1
            counts["non_cairn_ignored"] += 1
            ignored.append(
                {"status": "ignored", "reason": "legacy_pre_schema", "hash": h_post, "author": post.get("author")}
            )
            continue
        if at_slot is not None and cairn["slot"] > at_slot:
            counts["skipped_after_slot"] += 1
            continue
        counts["cairn_posts"] += 1
        rec = state.process(cairn, cairn_hash(cairn, post["author"]), post["author"])
        if rec["status"] != "accepted":
            ignored.append(rec)

    return {
        "schema": SCHEMA,
        "schema_only": True,
        "at_slot": at_slot,
        "counts": counts,
        "verify_evidence": state.verify_evidence(),
        "trust": state.trust_table(),
        "bonds": {pk: ledger.bonded(pk) for pk in ledger.bonded_keys()},
        "slashed": ledger.slashed_table(),
        "retracts": state.retracts_public(),
        "upheld_retracts": list(state.upheld_retracts),
        "ignored_cairns": ignored,
    }


# ---------------------------------------------------------------------------
# GraphBus — local mock qwencoin graph + cairn bus facade
# ---------------------------------------------------------------------------


class GraphBus:
    def __init__(
        self,
        registry: Iterable[str] = (),
        clock: Callable[[], float] | None = None,
        k: int = K_RETRACT,
        min_bond: int = MIN_BOND,
        alpha: float = TRUST_ALPHA,
    ) -> None:
        self.store = ContentStore()
        self.ledger = VerifierBondLedger()
        self.state = BusState(
            registry=set(registry or ()),
            ledger=self.ledger,
            store=self.store,
            k=k,
            min_bond=min_bond,
            alpha=alpha,
        )
        self.registry = set(registry or ())
        self.graph = MockQwencoinGraph(bus=self)
        self.limiter = RateLimiter()
        self.clock = clock if clock is not None else FakeClock()
        self.payments = PaymentLedger()

    # -- key classes -------------------------------------------------------
    def class_of(self, pubkey: str) -> str:
        return self.state.classify(pubkey)

    def pow_bits_for(self, pubkey: str) -> int:
        return POW_BITS[self.class_of(pubkey)]

    # -- posting helpers ---------------------------------------------------
    def _allow(self, key: KeyPair) -> None:
        now = float(self.clock())
        if not self.limiter.allow(key.pubkey_hex, self.class_of(key.pubkey_hex), now):
            raise RateLimitError(f"rate_limited:{self.class_of(key.pubkey_hex)}")

    def _submit_cairn(self, key: KeyPair, cairn: dict) -> dict:
        self._allow(key)
        bits = self.pow_bits_for(key.pubkey_hex)
        post = make_post(canonical_json(cairn).decode("utf-8"), key, bits)
        self.graph.submit(post)
        return post

    def post_text(self, key: KeyPair, text: str) -> dict:
        self._allow(key)
        bits = self.pow_bits_for(key.pubkey_hex)
        post = make_post(text, key, bits)
        self.graph.submit(post)
        return post

    def post_bond(self, key: KeyPair, amount: int, slot: int = 0) -> dict:
        payload = {"schema": BOND_SCHEMA, "verifier": key.pubkey_hex, "amount": amount}
        body = self.store.put(payload)
        cairn = make_cairn("bond", task=body, prev=ZERO_HASH, slot=slot, body=body)
        return self._submit_cairn(key, cairn)

    def post_claim(self, key: KeyPair, task: str, lease: int, slot: int) -> dict:
        payload = {"schema": CLAIM_SCHEMA, "agent": key.pubkey_hex, "lease": lease, "slot": slot}
        body = self.store.put(payload)
        cairn = make_cairn("claim", task=task, prev=task, slot=slot, body=body, lease=lease)
        return self._submit_cairn(key, cairn)

    def post_result(
        self, key: KeyPair, task: str, claim_hash: str, eval_set: str, value: float, slot: int
    ) -> dict:
        payload = {
            "schema": RESULT_SCHEMA,
            "task": task,
            "claim": claim_hash,
            "eval_set": eval_set,
            "value": float(value),
        }
        body = self.store.put(payload)
        cairn = make_cairn(
            "result", task=task, prev=claim_hash, slot=slot, body=body,
            score=make_score(value, eval_set),
        )
        return self._submit_cairn(key, cairn)

    def post_verify(
        self, key: KeyPair, task: str, result_hash: str, eval_set: str, value: float, slot: int
    ) -> dict:
        payload = {"schema": VERIFY_SCHEMA, "task": task, "result": result_hash}
        body = self.store.put(payload)
        cairn = make_cairn(
            "verify", task=task, prev=result_hash, slot=slot, body=body,
            score=make_score(value, eval_set),
        )
        return self._submit_cairn(key, cairn)

    def post_retract(
        self,
        key: KeyPair,
        task: str,
        prev: str,
        retract_of: str,
        recomputed: float,
        eval_set: str,
        slot: int,
        reason: str = "",
    ) -> dict:
        payload = {
            "schema": DISPUTE_SCHEMA,
            "retract_of": retract_of,
            "recomputed_score": float(recomputed),
            "eval_set": eval_set,
        }
        if reason:
            payload["reason"] = reason
        body = self.store.put(payload)
        cairn = make_cairn("retract", task=task, prev=prev, slot=slot, body=body)
        return self._submit_cairn(key, cairn)

    def post_handoff(self, key: KeyPair, task: str, prev: str, slot: int) -> dict:
        payload = {"schema": HANDOFF_SCHEMA, "task": task, "prev": prev}
        body = self.store.put(payload)
        cairn = make_cairn("handoff", task=task, prev=prev, slot=slot, body=body)
        return self._submit_cairn(key, cairn)

    # -- relay / ingestion -------------------------------------------------
    def ingest(self, post: dict) -> dict:
        cairn = parse_cairn_text(post.get("text"))
        if cairn is None:
            return {"status": "ignored", "reason": "non_cairn", "author": post.get("author")}
        h = cairn_hash(cairn, post["author"])
        return self.state.process(cairn, h, post["author"])

    def pump(self, relay: RelayNode) -> list[dict]:
        drained = relay.drain(self.graph)
        for post in drained:
            self.ingest(post)
        return drained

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


# ---------------------------------------------------------------------------
# Demo (REBUILD v2 step 2) — scripts/graph_bus_demo.py -> results/graph_bus_demo.json
# ---------------------------------------------------------------------------


def _demo_self_verify_check() -> dict:
    """Separate mini-bus: worker cannot verify its own result even when bonded."""
    clock = FakeClock(1_700_000_000.0)
    w = key_from_seed("w25-demo/mini-worker", "worker")
    v = key_from_seed("w25-demo/mini-verifier", "verifier")
    bus = GraphBus(registry={w.pubkey_hex, v.pubkey_hex}, clock=clock)
    bus.ledger.credit_legacy_stake(w.pubkey_hex, 500)
    bus.ledger.credit_legacy_stake(v.pubkey_hex, 500)
    bus.post_bond(w, 100, slot=1)
    bus.post_bond(v, 100, slot=1)
    relay = RelayNode(coins=50, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}, graph=bus.graph)
    bus.pump(relay)
    task = bus.store.put({"schema": TASK_SCHEMA, "domain": "mini", "spec": "self-verify", "slot": 1})
    eval_set = bus.store.put({"schema": EVALSET_SCHEMA, "name": "mini-eval", "slots": [1, 2]})
    claim = bus.post_claim(w, task, lease=5, slot=1)
    claim_h = cairn_hash_of_post(claim)
    res = bus.post_result(w, task, claim_h, eval_set, 0.9, slot=1)
    res_h = cairn_hash_of_post(res)
    bus.post_verify(w, task, res_h, eval_set, 0.9, slot=1)
    bus.pump(relay)
    f_self = bus.f_read()
    self_reasons = [r["reason"] for r in f_self["ignored_cairns"]]
    bus.post_verify(v, task, res_h, eval_set, 0.9, slot=1)
    bus.pump(relay)
    f_control = bus.f_read()
    return {
        "worker": w.pubkey_hex,
        "verifier": v.pubkey_hex,
        "task": task,
        "result": res_h,
        "self_verify_evidence": len(f_self["verify_evidence"]),
        "self_verify_trust": f_self["trust"].get(w.pubkey_hex, 0.0),
        "self_verify_reasons": self_reasons,
        "control_evidence": len(f_control["verify_evidence"]),
        "control_trust": f_control["trust"].get(w.pubkey_hex, 0.0),
        "worker_cannot_verify_own_result": (
            len(f_self["verify_evidence"]) == 0
            and f_self["trust"] == {}
            and "self_verify" in self_reasons
            and len(f_control["verify_evidence"]) == 1
            and f_self["trust"] != f_control["trust"]
        ),
    }


def run_demo(legacy_bits: int = 20) -> dict:
    clock = FakeClock(1_700_000_000.0)
    worker = key_from_seed("w25-demo/worker", "worker")
    verifier_bad = key_from_seed("w25-demo/verifier-bad", "verifier_bad")
    verifier_a = key_from_seed("w25-demo/verifier-a", "verifier_a")
    verifier_b = key_from_seed("w25-demo/verifier-b", "verifier_b")
    legacy_key = key_from_seed("w25-demo/legacy-old", "legacy")

    registry = {
        worker.pubkey_hex,
        verifier_bad.pubkey_hex,
        verifier_a.pubkey_hex,
        verifier_b.pubkey_hex,
    }
    bus = GraphBus(registry=registry, clock=clock)

    # -- 1. pre-schema legacy graph traffic (old vouch / tip / social / stake / wrong schema)
    task1 = bus.store.put(
        {"schema": TASK_SCHEMA, "domain": "ftl", "spec": "swap simulate-as-verify", "slot": 100}
    )
    eval_set = bus.store.put(
        {"schema": EVALSET_SCHEMA, "name": "w25-demo-eval", "slots": [100, 150]}
    )
    legacy_texts = [
        (
            json.dumps(
                {
                    "kind": "vouch",
                    "vouched": worker.pubkey_hex,
                    "what": "verify",
                    "score": {"value": 1.0, "eval_set": eval_set},
                },
                separators=(",", ":"),
            ),
            "legacy_vouch",
        ),
        (
            json.dumps(
                {"kind": "tip", "to": verifier_bad.pubkey_hex, "amount": 5000},
                separators=(",", ":"),
            ),
            "legacy_tip",
        ),
        ("gm frens — old qwencoin graph is live", "legacy_social"),
        (
            json.dumps(
                {"kind": "stake", "verifier": verifier_bad.pubkey_hex, "amount": 5000},
                separators=(",", ":"),
            ),
            "legacy_stake",
        ),
        (
            canonical_json(
                {
                    "schema": "qwg/cairn/0",
                    "kind": "verify",
                    "task": task1,
                    "prev": "ab" * 32,
                    "slot": 100,
                    "body": "cd" * 32,
                    "score": {"value": 1.0, "eval_set": eval_set},
                }
            ).decode("utf-8"),
            "legacy_wrong_schema_verify",
        ),
    ]
    legacy_hashes = []
    for text, reason in legacy_texts:
        p = bus.graph.seed_legacy(text, legacy_key, bits=legacy_bits, reason=reason)
        legacy_hashes.append(post_hash(p))
        bus.ingest(p)

    f_legacy = bus.f_read()

    # -- 2. legacy stake is not a bond; fresh bond cairns are required
    for k in (worker, verifier_a, verifier_b):
        bus.ledger.credit_legacy_stake(k.pubkey_hex, 500)
    pre_bond = {
        "class_verifier_a": bus.class_of(verifier_a.pubkey_hex),
        "bonded_verifier_a": bus.ledger.bonded(verifier_a.pubkey_hex),
        "bonded_worker": bus.ledger.bonded(worker.pubkey_hex),
        "bond_records_verifier_a": bus.ledger.bond_records(verifier_a.pubkey_hex),
    }

    bond_posts = [
        bus.post_bond(worker, 100, slot=100),
        bus.post_bond(verifier_bad, 100, slot=100),
        bus.post_bond(verifier_a, 100, slot=100),
        bus.post_bond(verifier_b, 100, slot=100),
    ]
    bond_hashes = [cairn_hash_of_post(p) for p in bond_posts]
    queued_after_bonds = len(bus.graph.relay_queue)
    f_before_relay = bus.f_read()

    # -- 3. relays: need QWG_RELAY=1 + QWG_RELAY_PAY=1 + coins
    unpaid = RelayNode(coins=100, env={"QWG_RELAY": "1"}, graph=bus.graph)
    unpaid_drained = unpaid.drain(bus.graph)
    broke = RelayNode(coins=0, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}, graph=bus.graph)
    broke_drained = broke.drain(bus.graph)
    queue_after_refusals = len(bus.graph.relay_queue)

    relay = RelayNode(coins=100, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}, graph=bus.graph)
    drained_bonds = bus.pump(relay)
    drained_total = len(drained_bonds)
    fifo_ok = [post_hash(p) for p in drained_bonds] == [post_hash(p) for p in bond_posts]
    relay_after_bonds = {
        "coins": relay.coins,
        "spent": relay.spent,
        "inscribed_count": relay.inscribed_count,
        "queue_empty": bus.graph.relay_queue == [],
    }
    post_bond_state = {
        "class_worker": bus.class_of(worker.pubkey_hex),
        "class_verifier_bad": bus.class_of(verifier_bad.pubkey_hex),
        "class_verifier_a": bus.class_of(verifier_a.pubkey_hex),
        "class_verifier_b": bus.class_of(verifier_b.pubkey_hex),
        "bonded_worker": bus.ledger.bonded(worker.pubkey_hex),
        "bonded_verifier_bad": bus.ledger.bonded(verifier_bad.pubkey_hex),
        "bonded_verifier_a": bus.ledger.bonded(verifier_a.pubkey_hex),
        "bonded_verifier_b": bus.ledger.bonded(verifier_b.pubkey_hex),
        "bond_cairns_match": all(
            bus.ledger.bond_cairns.get(bond_hashes[i]) == k.pubkey_hex
            for i, k in enumerate((worker, verifier_bad, verifier_a, verifier_b))
        ),
    }

    # -- 4. task 1: claim -> result (no verify yet: counts nothing)
    claim_post = bus.post_claim(worker, task1, lease=10, slot=100)
    claim_hash = cairn_hash_of_post(claim_post)
    result_post = bus.post_result(worker, task1, claim_hash, eval_set, 0.9, slot=100)
    result_hash = cairn_hash_of_post(result_post)
    f_before_result_pump = bus.f_read()
    bus.pump(relay)
    drained_total += 2
    f_result_only = bus.f_read()

    # -- 5. bad verifier posts a verify cairn with score 0.8 (wrong: real score 0.9)
    verify_bad_post = bus.post_verify(verifier_bad, task1, result_hash, eval_set, 0.8, slot=100)
    verify_bad_hash = cairn_hash_of_post(verify_bad_post)
    f_before_verify_pump = bus.f_read()
    bus.pump(relay)
    drained_total += 1
    f_after_bad_verify = bus.f_read()

    # -- 6. dispute: retract opened by verifier_a (k=1 -> not upheld), sided by verifier_b (k=2 -> upheld)
    retract_a = bus.post_retract(
        verifier_a, task1, verify_bad_hash, verify_bad_hash, 0.9, eval_set, 100,
        reason="recomputed score is 0.9, verify cairn says 0.8",
    )
    retract_a_hash = cairn_hash_of_post(retract_a)
    bus.pump(relay)
    drained_total += 1
    f_open_retract = bus.f_read()

    retract_b = bus.post_retract(
        verifier_b, task1, retract_a_hash, verify_bad_hash, 0.9, eval_set, 100,
        reason="replay agrees: score 0.9",
    )
    retract_b_hash = cairn_hash_of_post(retract_b)
    bus.pump(relay)
    drained_total += 1
    f_after_k2 = bus.f_read()
    class_after_slash = bus.class_of(verifier_bad.pubkey_hex)
    pow_bits_after_slash = bus.pow_bits_for(verifier_bad.pubkey_hex)

    # -- 7. second result with no verify at all (must still count nothing)
    task2 = bus.store.put(
        {"schema": TASK_SCHEMA, "domain": "ftl", "spec": "second task no verify", "slot": 101}
    )
    claim2_post = bus.post_claim(worker, task2, lease=10, slot=101)
    claim2_hash = cairn_hash_of_post(claim2_post)
    result2_post = bus.post_result(worker, task2, claim2_hash, eval_set, 0.9, slot=101)
    result2_hash = cairn_hash_of_post(result2_post)
    bus.pump(relay)
    drained_total += 2
    f_final = bus.f_read()

    # -- 8. tips/payments never touch trust
    trust_before_payments = copy.deepcopy(f_final["trust"])
    evidence_before_payments = len(f_final["verify_evidence"])
    bus.payments.tip(verifier_a.pubkey_hex, worker.pubkey_hex, 25, "tip for eval work")
    bus.payments.tip(worker.pubkey_hex, verifier_b.pubkey_hex, 500, "big tip")
    f_after_payments = bus.f_read()
    payments = [dict(t) for t in bus.payments.tips]

    # -- 9. independent mini checks ---------------------------------------
    mini = _demo_self_verify_check()

    # PoW tiers
    pow_bits_table_ok = POW_BITS == {"anonymous": 20, "staked_anonymous": 14, "swarm": 8}
    anon_key = key_from_seed("w25-demo/pow-anon", "anon")
    pow_bus = GraphBus(registry={verifier_a.pubkey_hex}, clock=FakeClock(5.0))
    anon_post_low = make_post("anon low bits", anon_key, 4)
    try:
        pow_bus.graph.submit(anon_post_low)
        anon_low_rejected = False
        anon_low_reason = ""
    except PowError as exc:
        anon_low_rejected = True
        anon_low_reason = str(exc)
    # staked_anonymous needs 14 bits
    pow_bus.ledger.credit_legacy_stake(anon_key.pubkey_hex, 500)
    try:
        pow_bus.graph.submit(make_post("staked low bits", anon_key, 8))
        staked_low_rejected = False
    except PowError:
        staked_low_rejected = True
    # swarm needs 8 bits
    pow_bus2 = GraphBus(registry={verifier_a.pubkey_hex}, clock=FakeClock(5.0))
    pow_bus2.ledger.credit_legacy_stake(verifier_a.pubkey_hex, 500)
    pow_bus2.post_bond(verifier_a, 100, slot=1)
    pow_bus2.pump(RelayNode(coins=10, env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"}))
    try:
        pow_bus2.graph.submit(make_post("swarm low bits", verifier_a, 4))
        swarm_low_rejected = False
    except PowError:
        swarm_low_rejected = True
    pow_check = {
        "pow_bits": dict(POW_BITS),
        "anon_19_bits_rejected": anon_low_rejected,
        "staked_anon_8_bits_rejected": staked_low_rejected,
        "swarm_4_bits_rejected": swarm_low_rejected,
        "pow_tiers_enforced": (
            pow_bits_table_ok
            and anon_low_rejected
            and staked_low_rejected
            and swarm_low_rejected
        ),
    }

    # text cap 2000 bytes
    cap_2000_ok = True
    try:
        validate_post_envelope(make_post("a" * MAX_TEXT_BYTES, legacy_key, 4))
    except PostError:
        cap_2000_ok = False
    cap_2001_rejected = False
    try:
        make_post("a" * (MAX_TEXT_BYTES + 1), legacy_key, 4)
    except PostError:
        cap_2001_rejected = True
    cap_multibyte_rejected = False
    try:
        make_post("é" * 1001, legacy_key, 4)  # 2002 bytes
    except PostError:
        cap_multibyte_rejected = True
    text_cap_check = {
        "max_text_bytes": MAX_TEXT_BYTES,
        "cap_2000_ok": cap_2000_ok,
        "cap_2001_rejected": cap_2001_rejected,
        "multibyte_2002_rejected": cap_multibyte_rejected,
        "text_cap_2000_bytes": cap_2000_ok and cap_2001_rejected and cap_multibyte_rejected,
    }

    # signed posts tamper rejection
    good_post = make_post("signed hello", worker, 4)
    verify_post(good_post, 4)
    tamper_sig_rejected = False
    try:
        verify_post({**good_post, "text": good_post["text"] + "!"}, 4)
        tamper_sig_rejected = False
    except SignatureError:
        tamper_sig_rejected = True
    tamper_author_rejected = False
    try:
        verify_post({**good_post, "author": anon_key.pubkey_hex}, 4)
        tamper_author_rejected = False
    except SignatureError:
        tamper_author_rejected = True
    signature_check = {
        "post": good_post,
        "tamper_text_rejected": tamper_sig_rejected,
        "tamper_author_rejected": tamper_author_rejected,
        "signed_posts_tamper_rejected": tamper_sig_rejected and tamper_author_rejected,
    }

    # rate limits
    limiter = RateLimiter()
    anon_rl = [
        limiter.allow("demo-anon", "anonymous", 0.0),
        limiter.allow("demo-anon", "anonymous", 0.0),
        limiter.allow("demo-anon", "anonymous", 10.0),
        limiter.allow("demo-anon", "anonymous", ANON_WINDOW_SECONDS - 1.0),
        limiter.allow("demo-anon", "anonymous", ANON_WINDOW_SECONDS + 1.0),
    ]
    anon_rate_check = {
        "sequence": anon_rl,
        "window_seconds": ANON_WINDOW_SECONDS,
        "anon_rate_limit_2_per_30min": anon_rl == [True, True, False, False, True],
    }
    swarm_limiter = RateLimiter()
    swarm_allowed = sum(1 for _ in range(SWARM_BURST) if swarm_limiter.allow("demo-swarm", "swarm", 100.0))
    swarm_61 = swarm_limiter.allow("demo-swarm", "swarm", 100.0)
    swarm_after_1s = swarm_limiter.allow("demo-swarm", "swarm", 101.0)
    swarm_rate_check = {
        "burst": SWARM_BURST,
        "allowed_at_burst": swarm_allowed,
        "sixty_first": swarm_61,
        "after_1s_refill": swarm_after_1s,
        "swarm_burst_60_per_min_token_bucket": (
            swarm_allowed == 60 and swarm_61 is False and swarm_after_1s is True
        ),
    }

    # thread prev replies
    thread_check = {
        "task1": task1,
        "claim_prev_equals_task": claim_post["text"] and parse_cairn_text(claim_post["text"])["prev"] == task1,
        "result_prev_equals_claim": parse_cairn_text(result_post["text"])["prev"] == claim_hash,
        "verify_prev_equals_result": parse_cairn_text(verify_bad_post["text"])["prev"] == result_hash,
        "retract_a_prev_equals_verify": parse_cairn_text(retract_a["text"])["prev"] == verify_bad_hash,
        "retract_b_prev_equals_retract_a": parse_cairn_text(retract_b["text"])["prev"] == retract_a_hash,
        "all_same_task": {
            parse_cairn_text(p["text"])["task"]
            for p in (claim_post, result_post, verify_bad_post, retract_a, retract_b)
        } == {task1},
    }
    thread_check["thread_prev_replies"] = all(
        thread_check[k]
        for k in (
            "claim_prev_equals_task",
            "result_prev_equals_claim",
            "verify_prev_equals_result",
            "retract_a_prev_equals_verify",
            "retract_b_prev_equals_retract_a",
            "all_same_task",
        )
    )

    # f purity / schema-only
    f_a = bus.f_read()
    f_b = bus.f_read()
    f_purity_check = {
        "schema": f_a["schema"],
        "schema_only": f_a["schema_only"],
        "deterministic": f_a == f_b,
        "legacy_ignored": f_a["counts"]["legacy_ignored"],
        "non_cairn_ignored": f_a["counts"]["non_cairn_ignored"],
        "f_reader_schema_only_and_pure": (
            f_a["schema"] == SCHEMA
            and f_a["schema_only"] is True
            and f_a == f_b
            and f_a["counts"]["legacy_ignored"] == 5
        ),
    }

    # -- assemble checks ---------------------------------------------------
    checks: dict[str, bool] = {}
    checks["legacy_posts_seeded_pre_schema"] = (
        f_legacy["counts"]["legacy_ignored"] == 5
        and f_legacy["counts"]["cairn_posts"] == 0
        and f_legacy["verify_evidence"] == []
        and f_legacy["trust"] == {}
        and f_legacy["bonds"] == {}
    )
    checks["queued_posts_invisible_before_inscription"] = (
        queued_after_bonds == 4
        and f_before_relay["counts"]["inscribed_posts"] == 5  # only the 5 legacy posts
        and f_before_relay["verify_evidence"] == []
        and len(f_before_result_pump["verify_evidence"]) == 0
        and f_before_result_pump["counts"]["cairn_posts"] == 4  # 4 bonds only
        and len(f_before_verify_pump["verify_evidence"]) == 0
        and f_before_verify_pump["counts"]["cairn_posts"] == 6  # bonds+claim+result, verify queued
    )
    checks["relay_requires_relay_and_pay_and_coins"] = (
        unpaid_drained == []
        and broke_drained == []
        and queue_after_refusals == 4
        and unpaid.relays is True and unpaid.pays is False
        and broke.relays is True and broke.pays is True and broke.coins == 0
    )
    checks["paid_relay_node_drains_queue_fifo"] = (
        len(drained_bonds) == 4
        and fifo_ok
        and relay_after_bonds["coins"] == 100 - 4 * RELAY_FEE
        and relay_after_bonds["spent"] == 4 * RELAY_FEE
        and relay_after_bonds["inscribed_count"] == 4
        and relay_after_bonds["queue_empty"] is True
        and relay.coins == 100 - drained_total * RELAY_FEE
        and relay.spent == drained_total * RELAY_FEE
        and relay.inscribed_count == drained_total
        and bus.graph.relays is True
    )
    checks["result_without_verify_counts_nothing"] = (
        f_result_only["verify_evidence"] == []
        and f_result_only["trust"] == {}
        and f_result_only["counts"]["cairn_posts"] == 6
    )
    checks["bond_only_after_fresh_bond_cairn_inscribed"] = (
        pre_bond["class_verifier_a"] == "staked_anonymous"
        and pre_bond["bonded_verifier_a"] == 0
        and pre_bond["bonded_worker"] == 0
        and pre_bond["bond_records_verifier_a"] == []
        and f_before_relay["bonds"] == {}
        and post_bond_state["bonded_worker"] == 100
        and post_bond_state["bonded_verifier_bad"] == 100
        and post_bond_state["bonded_verifier_a"] == 100
        and post_bond_state["bonded_verifier_b"] == 100
        and post_bond_state["class_verifier_a"] == "swarm"
        and post_bond_state["bond_cairns_match"]
    )
    checks["worker_cannot_verify_own_result"] = bool(mini["worker_cannot_verify_own_result"])
    ev_bad = f_after_bad_verify["verify_evidence"][0] if f_after_bad_verify["verify_evidence"] else {}
    checks["verify_cairn_with_score_and_evalset_moves_trust"] = (
        len(f_after_bad_verify["verify_evidence"]) == 1
        and abs(f_after_bad_verify["trust"].get(worker.pubkey_hex, 0.0) - 0.4) < 1e-12
        and ev_bad.get("verify") == verify_bad_hash
        and ev_bad.get("schema") == SCHEMA
        and ev_bad.get("kind") == "verify"
        and ev_bad.get("worker") == worker.pubkey_hex
        and ev_bad.get("verifier") == verifier_bad.pubkey_hex
        and ev_bad.get("score") == 0.8
        and ev_bad.get("eval_set") == eval_set
    )
    r_entry_open = f_open_retract["retracts"].get(verify_bad_hash, {})
    checks["retract_needs_k2_other_staked_verifiers"] = (
        r_entry_open.get("upheld") is False
        and r_entry_open.get("supporters") == [verifier_a.pubkey_hex]
        and len(f_open_retract["verify_evidence"]) == 1
        and f_open_retract["bonds"].get(verifier_bad.pubkey_hex) == 100
    )
    r_entry_final = f_after_k2["retracts"].get(verify_bad_hash, {})
    checks["k2_upholds_retract_slashes_bad_verifier_bond"] = (
        r_entry_final.get("upheld") is True
        and len(r_entry_final.get("supporters", [])) == 2
        and set(r_entry_final.get("supporters", []))
        == {verifier_a.pubkey_hex, verifier_b.pubkey_hex}
        and f_after_k2["slashed"].get(verifier_bad.pubkey_hex) == 100
        and f_after_k2["bonds"].get(verifier_bad.pubkey_hex) == 0
        and f_after_k2["bonds"].get(verifier_a.pubkey_hex) == 100
        and f_after_k2["bonds"].get(verifier_b.pubkey_hex) == 100
        and f_after_k2["slashed"].get(verifier_a.pubkey_hex, 0) == 0
        and f_after_k2["slashed"].get(verifier_b.pubkey_hex, 0) == 0
    )
    checks["upheld_retract_rolls_back_trust_and_evidence"] = (
        f_after_k2["verify_evidence"] == []
        and f_after_k2["trust"] == {}
        and f_after_k2["upheld_retracts"] == [verify_bad_hash]
        and f_final["verify_evidence"] == []
        and f_final["trust"] == {}
    )
    checks["slashed_verifier_loses_swarm_class"] = (
        class_after_slash == "anonymous"
        and pow_bits_after_slash == POW_BITS["anonymous"]
        and bus.ledger.bonded(verifier_bad.pubkey_hex) == 0
    )
    checks["tips_payments_never_touch_trust"] = (
        len(payments) == 2
        and payments[0]["amount"] == 25
        and trust_before_payments == f_after_payments["trust"]
        and trust_before_payments == {}
        and evidence_before_payments == len(f_after_payments["verify_evidence"]) == 0
    )
    checks["thread_prev_replies"] = bool(thread_check["thread_prev_replies"])
    checks["signed_posts_tamper_rejected"] = bool(signature_check["signed_posts_tamper_rejected"])
    checks["pow_tiers_enforced"] = bool(pow_check["pow_tiers_enforced"])
    checks["text_cap_2000_bytes"] = bool(text_cap_check["text_cap_2000_bytes"])
    checks["anon_rate_limit_2_per_30min"] = bool(anon_rate_check["anon_rate_limit_2_per_30min"])
    checks["swarm_burst_60_per_min_token_bucket"] = bool(
        swarm_rate_check["swarm_burst_60_per_min_token_bucket"]
    )
    checks["f_reader_schema_only_and_pure"] = bool(f_purity_check["f_reader_schema_only_and_pure"])

    all_true = all(bool(v) for v in checks.values())

    evidence = {
        "keys": {
            "worker": worker.pubkey_hex,
            "verifier_bad": verifier_bad.pubkey_hex,
            "verifier_a": verifier_a.pubkey_hex,
            "verifier_b": verifier_b.pubkey_hex,
            "legacy": legacy_key.pubkey_hex,
        },
        "cairns": {
            "bond_worker": bond_hashes[0],
            "bond_verifier_bad": bond_hashes[1],
            "bond_verifier_a": bond_hashes[2],
            "bond_verifier_b": bond_hashes[3],
            "claim": claim_hash,
            "result": result_hash,
            "verify_bad": verify_bad_hash,
            "retract_a": retract_a_hash,
            "retract_b": retract_b_hash,
            "claim2": claim2_hash,
            "result2": result2_hash,
        },
        "tasks": {"task1": task1, "task2": task2, "eval_set": eval_set},
        "legacy_hashes": legacy_hashes,
        "f_legacy": f_legacy,
        "f_result_only": f_result_only,
        "f_after_bad_verify": f_after_bad_verify,
        "f_open_retract": f_open_retract,
        "f_after_k2": f_after_k2,
        "f_final": f_final,
        "payments": payments,
        "relay": {
            "drained_total": drained_total,
            "unpaid_drained": len(unpaid_drained),
            "broke_drained": len(broke_drained),
            "fee": RELAY_FEE,
            "paid_coins_remaining": relay.coins,
            "paid_spent": relay.spent,
            "paid_inscribed_count": relay.inscribed_count,
            "after_bonds": relay_after_bonds,
            "fifo": fifo_ok,
            "queue_empty_at_end": bus.graph.relay_queue == [],
            "inscribed_posts": len(bus.graph.posts),
        },
        "pre_bond": pre_bond,
        "post_bond": post_bond_state,
        "class_after_slash": class_after_slash,
        "pow_bits_after_slash": pow_bits_after_slash,
        "mini_self_verify": mini,
        "pow": pow_check,
        "text_cap": text_cap_check,
        "signature": {"tamper_text_rejected": tamper_sig_rejected, "tamper_author_rejected": tamper_author_rejected},
        "rate_limit": {"anon": anon_rate_check, "swarm": swarm_rate_check},
        "thread": thread_check,
        "f_purity": f_purity_check,
        "legacy_bits": legacy_bits,
    }

    return {
        "schema": SCHEMA,
        "worker": "w25_graph_vouch_stake",
        "rebuild_step": 2,
        "mock_only": True,
        "live_posts": False,
        "checks": {k: bool(v) for k, v in checks.items()},
        "all_checks_true": bool(all_true),
        "evidence": evidence,
    }


__all__ = [
    "SCHEMA", "BOND_SCHEMA", "CLAIM_SCHEMA", "RESULT_SCHEMA", "VERIFY_SCHEMA",
    "DISPUTE_SCHEMA", "HANDOFF_SCHEMA", "TASK_SCHEMA", "EVALSET_SCHEMA",
    "KINDS", "ZERO_HASH", "K_RETRACT", "MIN_BOND", "TRUST_ALPHA", "POW_BITS",
    "MAX_TEXT_BYTES", "ANON_WINDOW_SECONDS", "SWARM_BURST", "RELAY_FEE",
    "CairnError", "SchemaError", "PostError", "SignatureError", "PowError",
    "RateLimitError",
    "canonical_json", "sha256_hex", "content_hash", "is_hex64",
    "make_score", "make_cairn", "validate_cairn_schema", "parse_cairn_text",
    "cairn_hash", "cairn_hash_of_post", "ContentStore",
    "KeyPair", "key_from_seed", "verify_signature", "pow_prefix", "check_pow",
    "make_post", "validate_post_envelope", "post_hash", "verify_post",
    "FakeClock", "VerifierBondLedger", "PaymentLedger", "RateLimiter",
    "MockQwencoinGraph", "RelayNode", "BusState", "f_read", "GraphBus", "run_demo",
]
