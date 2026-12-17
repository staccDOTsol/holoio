"""Mock aichat graph, relay queue, Solana anchor memos and deterministic manifest.

SPEC v4 sections 12+13:
- relay queue holds posts until a node with QWG_RELAY=1 and QWG_RELAY_PAY=1 inscribes
- relays are OFF by default (anonymous keys)
- one cairn per event posted live straight to the graph (no off-chain batch workaround)
- every 1-minute (~150 slot) window a paid relay writes the merkle root of newly
  inscribed graph cairns into a mock Solana memo
- compute_manifest() consumes ONLY cairns covered by a finalized anchor at or
  before the requested slot; a missed window rolls into the next anchor
- trust changes only on verify cairns; a wrong verify can be retracted by another
  staked key and slashes the bad verifier's stake
"""
from __future__ import annotations

import json
import os
import statistics
from dataclasses import dataclass
from typing import Any, Optional

from .graph_settings import (
    ANCHOR_MEMO_SCHEMA,
    ANCHOR_WINDOW_SLOTS,
    CAIRN_KINDS,
    CAIRN_SCHEMA,
    FIRST_TEST_PARAMS,
    MAX_POST_TEXT_BYTES,
    SPEC_V4_PARAMS,
    SWARM_NODE_ENV,
    SWARM_STAKED_POW_BITS,
    AnonymousRateLimiter,
    Cairn,
    ConsensusParams,
    Ed25519Key,
    SignedPost,
    SwarmRegistry,
    TokenBucketRateLimiter,
    canonical_bytes,
    canonical_json,
    leading_zero_bits,
    merkle_root,
    pow_digest,
    pow_ok,
    sha256_hex,
    slot_to_anchor_window,
)

# ---------------------------------------------------------------------------
# Relay env flags
# ---------------------------------------------------------------------------

_TRUTHY = {"1", "true", "yes", "on"}


class RelayNotPaidError(PermissionError):
    """Raised when a node without QWG_RELAY=1 + QWG_RELAY_PAY=1 tries to inscribe."""


@dataclass(frozen=True)
class RelayConfig:
    relays: bool = False
    relay_pay: bool = False

    @property
    def can_inscribe(self) -> bool:
        return bool(self.relays and self.relay_pay)

    def to_dict(self) -> dict:
        return {
            "QWG_RELAY": self.relays,
            "QWG_RELAY_PAY": self.relay_pay,
            "can_inscribe": self.can_inscribe,
        }


def relay_config_from_env(env: Optional[dict[str, str]] = None) -> RelayConfig:
    source = os.environ if env is None else env
    relays = str(source.get("QWG_RELAY", "")).strip().lower() in _TRUTHY
    relay_pay = str(source.get("QWG_RELAY_PAY", "")).strip().lower() in _TRUTHY
    return RelayConfig(relays=relays, relay_pay=relay_pay)


class RelayNode:
    def __init__(self, name: str = "node", env: Optional[dict[str, str]] = None) -> None:
        self.name = name
        # Passing env=None means the real process environment; {} means clean mock env.
        self.config = relay_config_from_env({} if env is None else env)

    @property
    def can_inscribe(self) -> bool:
        return self.config.can_inscribe

    def to_dict(self) -> dict:
        out = {"name": self.name}
        out.update(self.config.to_dict())
        return out


# ---------------------------------------------------------------------------
# Mock aichat graph with relay queue
# ---------------------------------------------------------------------------


@dataclass
class InscribedPost:
    seq: int
    cairn_hash: str
    text: str
    pubkey: str
    sig: str
    nonce: int
    required_pow_bits: int
    profile: str
    received_at: float
    inscribed_at: float
    cairn: Optional[Cairn] = None

    @property
    def text_bytes(self) -> bytes:
        return self.text.encode("utf-8")

    def verify(self, required_bits: Optional[int] = None) -> bool:
        data = self.text_bytes
        if not Ed25519Key.verify_with_pubkey(self.pubkey, data, self.sig):
            return False
        bits = self.required_pow_bits if required_bits is None else int(required_bits)
        return pow_ok(self.pubkey, data, self.nonce, bits)

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "cairn_hash": self.cairn_hash,
            "text": self.text,
            "pubkey": self.pubkey,
            "sig": self.sig,
            "nonce": self.nonce,
            "required_pow_bits": self.required_pow_bits,
            "profile": self.profile,
            "received_at": self.received_at,
            "inscribed_at": self.inscribed_at,
            "cairn": self.cairn.to_dict() if self.cairn else None,
        }


class MockAIChatGraph:
    """Local mock of aichat.fyi graph + qwencoin relay queue.

    The graph never touches the network. Posts are validated (ed25519 signature,
    PoW for the key's registry profile, 2000-byte text cap, rate/burst limiter) and
    placed into a pending relay queue. Only drain() on a paid relay node inscribes
    them, assigning the ordered graph sequence used by Solana anchors.
    """

    def __init__(
        self,
        registry: Optional[SwarmRegistry] = None,
        env: Optional[dict[str, str]] = None,
        max_text_bytes: int = MAX_POST_TEXT_BYTES,
    ) -> None:
        self.registry = registry or SwarmRegistry()
        self.max_text_bytes = int(max_text_bytes)
        # Default mock graph env is clean: relays off unless a paid node is attached.
        self.relay_node = RelayNode("graph-default", env={} if env is None else env)
        self.anonymous_limiter = AnonymousRateLimiter()
        self.staked_limiter = TokenBucketRateLimiter()
        self.queue: list[dict] = []
        self.inscribed: list[InscribedPost] = []
        self.rejected: list[dict] = []
        self.now = 0.0
        self._next_queued_seq = 0

    # -- helpers ---------------------------------------------------------
    def _reject(self, reason: str, **details: Any) -> dict:
        rec = {"status": "rejected", "reason": reason}
        rec.update(details)
        self.rejected.append(rec)
        return rec

    def post(self, post: SignedPost | dict, now: Optional[float] = None) -> dict:
        if now is None:
            now = self.now
        now = float(now)
        if now > self.now:
            self.now = now
        if isinstance(post, dict):
            post = SignedPost.from_dict(post)
        if not isinstance(post, SignedPost):
            return self._reject("bad_post_object")

        text = post.text
        try:
            text_bytes = text.encode("utf-8")
        except Exception:
            return self._reject("bad_text_encoding")

        # Validate pubkey hex.
        try:
            bytes.fromhex(post.pubkey)
        except ValueError:
            return self._reject("bad_pubkey", pubkey=post.pubkey)

        settings = self.registry.settings(post.pubkey)

        # Signature over the post text bytes.
        if not Ed25519Key.verify_with_pubkey(post.pubkey, text_bytes, post.sig):
            return self._reject("bad_signature", pubkey=post.pubkey)

        # 2000-byte max post text.
        text_limit = min(self.max_text_bytes, settings.max_text_bytes)
        if len(text_bytes) > text_limit:
            return self._reject(
                "text_too_long",
                pubkey=post.pubkey,
                length=len(text_bytes),
                max_text_bytes=text_limit,
            )

        # PoW floor for this key's profile (8 bits swarm staked, 20 anonymous, 14 anon staked).
        if not pow_ok(post.pubkey, text_bytes, post.nonce, settings.pow_bits):
            actual = leading_zero_bits(
                pow_digest(post.pubkey, text_bytes, post.nonce)
            )
            return self._reject(
                "pow_insufficient",
                pubkey=post.pubkey,
                required_bits=settings.pow_bits,
                actual_bits=actual,
                profile=settings.name,
            )

        # Rate/burst limiter.
        if settings.burst_capacity is not None:
            allowed, reason = self.staked_limiter.allow(post.pubkey, now)
        else:
            allowed, reason = self.anonymous_limiter.allow(post.pubkey, now)
        if not allowed:
            return self._reject(reason, pubkey=post.pubkey, profile=settings.name, now=now)

        cairn: Optional[Cairn] = None
        try:
            parsed = Cairn.from_text(text)
            cairn = parsed
        except Exception:
            cairn = None

        entry = {
            "queued_seq": self._next_queued_seq,
            "post_hash": sha256_hex(text_bytes),
            "text": text,
            "pubkey": post.pubkey,
            "sig": post.sig,
            "nonce": post.nonce,
            "required_pow_bits": settings.pow_bits,
            "profile": settings.name,
            "received_at": now,
            "cairn": cairn,
        }
        self._next_queued_seq += 1
        self.queue.append(entry)
        return {
            "status": "queued",
            "post_hash": entry["post_hash"],
            "queue_len": len(self.queue),
            "inscribed_len": len(self.inscribed),
            "profile": settings.name,
            "required_pow_bits": settings.pow_bits,
        }

    def drain(
        self, relay_node: Optional[RelayNode] = None, now: Optional[float] = None
    ) -> list[InscribedPost]:
        node = self.relay_node if relay_node is None else relay_node
        if not node.can_inscribe:
            return []
        if now is None:
            now = self.now
        now = float(now)
        if now > self.now:
            self.now = now
        moved: list[InscribedPost] = []
        pending, self.queue = self.queue, []
        for entry in pending:
            seq = len(self.inscribed)
            rec = InscribedPost(
                seq=seq,
                cairn_hash=entry["post_hash"],
                text=entry["text"],
                pubkey=entry["pubkey"],
                sig=entry["sig"],
                nonce=entry["nonce"],
                required_pow_bits=entry["required_pow_bits"],
                profile=entry["profile"],
                received_at=entry["received_at"],
                inscribed_at=now,
                cairn=entry["cairn"],
            )
            self.inscribed.append(rec)
            moved.append(rec)
        return moved

    def status(self) -> dict:
        return {
            "queue_len": len(self.queue),
            "inscribed_len": len(self.inscribed),
            "rejected_len": len(self.rejected),
            "default_relay": self.relay_node.to_dict(),
            "inscribed_hashes": [p.cairn_hash for p in self.inscribed],
        }


# ---------------------------------------------------------------------------
# Mock Solana anchor memos (1-minute ~150-slot window)
# ---------------------------------------------------------------------------


@dataclass
class AnchorMemo:
    slot: int
    window: int
    root: str
    count: int
    upto_seq: int
    text: str
    finalized: bool = False
    finalized_at: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "schema": ANCHOR_MEMO_SCHEMA,
            "slot": self.slot,
            "window": self.window,
            "root": self.root,
            "count": self.count,
            "upto_seq": self.upto_seq,
            "text": self.text,
            "finalized": self.finalized,
            "finalized_at": self.finalized_at,
        }


def parse_anchor_memo(text: str) -> dict:
    import json

    obj = json.loads(text)
    if not isinstance(obj, dict) or obj.get("schema") != ANCHOR_MEMO_SCHEMA:
        raise ValueError("invalid anchor memo schema")
    for key in ("window", "slot", "root", "count", "upto_seq"):
        if key not in obj:
            raise ValueError(f"anchor memo missing {key}")
    if not isinstance(obj["root"], str) or len(obj["root"]) != 64:
        raise ValueError("anchor memo root must be sha256 hex")
    bytes.fromhex(obj["root"])
    return obj


class MockSolanaMemoChain:
    """Mock Solana ledger: finalized slots and memo transactions carrying anchor roots."""

    def __init__(
        self,
        seconds_per_slot: float = 0.4,
        anchor_window_slots: int = ANCHOR_WINDOW_SLOTS,
    ) -> None:
        self.seconds_per_slot = float(seconds_per_slot)
        self.anchor_window_slots = int(anchor_window_slots)
        self.memos: list[AnchorMemo] = []
        self.finalized_slot = -1
        self.latest_slot = 0

    def slot_for_seconds(self, seconds: float) -> int:
        return int(float(seconds) / self.seconds_per_slot)

    def seconds_for_slot(self, slot: int) -> float:
        return int(slot) * self.seconds_per_slot

    def advance_to_slot(self, slot: int) -> None:
        self.latest_slot = max(self.latest_slot, int(slot))

    def write_memo(self, slot: int, text: str) -> AnchorMemo:
        parsed = parse_anchor_memo(text)
        slot = int(slot)
        if int(parsed["slot"]) != slot:
            raise ValueError("memo slot mismatch")
        memo = AnchorMemo(
            slot=slot,
            window=int(parsed["window"]),
            root=parsed["root"],
            count=int(parsed["count"]),
            upto_seq=int(parsed["upto_seq"]),
            text=canonical_json(parsed),
        )
        self.memos.append(memo)
        self.advance_to_slot(slot)
        return memo

    def finalize(self, slot: int) -> list[AnchorMemo]:
        slot = int(slot)
        self.finalized_slot = max(self.finalized_slot, slot)
        self.advance_to_slot(slot)
        newly: list[AnchorMemo] = []
        for memo in self.memos:
            if not memo.finalized and memo.slot <= slot:
                memo.finalized = True
                memo.finalized_at = slot
                newly.append(memo)
        return newly

    def finalized_memos(self, up_to_slot: Optional[int] = None) -> list[AnchorMemo]:
        out = []
        for memo in self.memos:
            if not memo.finalized:
                continue
            if memo.finalized_at is None:
                continue
            if up_to_slot is not None:
                s = int(up_to_slot)
                if memo.slot > s or memo.finalized_at > s:
                    continue
            out.append(memo)
        return sorted(out, key=lambda m: (m.slot, m.upto_seq, m.root))

    def to_dict(self) -> dict:
        return {
            "seconds_per_slot": self.seconds_per_slot,
            "anchor_window_slots": self.anchor_window_slots,
            "finalized_slot": self.finalized_slot,
            "latest_slot": self.latest_slot,
            "memos": [m.to_dict() for m in self.memos],
        }


def write_anchor_memo(
    graph: MockAIChatGraph,
    chain: MockSolanaMemoChain,
    relay_node: RelayNode,
    slot: int,
) -> AnchorMemo:
    """Write merkle root of graph cairns inscribed since the last anchor to a Solana memo."""
    if not relay_node.can_inscribe:
        raise RelayNotPaidError(
            "anchor relay requires QWG_RELAY=1 and QWG_RELAY_PAY=1"
        )
    slot = int(slot)
    prior = [m.upto_seq for m in chain.memos]
    last_covered = max(prior) if prior else -1
    pending = sorted(
        [p for p in graph.inscribed if p.seq > last_covered], key=lambda p: p.seq
    )
    root = merkle_root([p.cairn_hash for p in pending])
    upto_seq = pending[-1].seq if pending else last_covered
    window = slot_to_anchor_window(slot, chain.anchor_window_slots)
    memo_obj = {
        "schema": ANCHOR_MEMO_SCHEMA,
        "window": window,
        "slot": slot,
        "root": root,
        "count": len(pending),
        "upto_seq": upto_seq,
    }
    memo = chain.write_memo(slot, canonical_json(memo_obj))
    return memo


class AnchorRelay:
    """Relay policy: anchor at most once per 1-minute window (paid node only)."""

    def __init__(self, name: str = "anchor-relay", env: Optional[dict[str, str]] = None):
        self.name = name
        self.env = {} if env is None else dict(env)
        self.node = RelayNode(name, env=self.env)
        self.last_window: Optional[int] = None
        self.anchors_written = 0

    def anchor(self, graph: MockAIChatGraph, chain: MockSolanaMemoChain, slot: int) -> Optional[AnchorMemo]:
        window = slot_to_anchor_window(slot, chain.anchor_window_slots)
        if self.last_window == window:
            return None
        memo = write_anchor_memo(graph, chain, self.node, slot)
        self.last_window = window
        self.anchors_written += 1
        return memo


# ---------------------------------------------------------------------------
# Deterministic manifest f (spec section 13)
# ---------------------------------------------------------------------------

GENESIS_MANIFEST_HASH = "0" * 64


def _post_record(post: InscribedPost | dict) -> dict:
    if isinstance(post, InscribedPost):
        return {
            "seq": post.seq,
            "cairn_hash": post.cairn_hash,
            "text": post.text,
            "pubkey": post.pubkey,
            "profile": post.profile,
            "sig": post.sig,
            "nonce": post.nonce,
            "required_pow_bits": post.required_pow_bits,
        }
    if isinstance(post, dict):
        text = str(post["text"])
        return {
            "seq": int(post["seq"]),
            "cairn_hash": str(post.get("cairn_hash") or sha256_hex(text)),
            "text": text,
            "pubkey": str(post["pubkey"]),
            "profile": post.get("profile", "unknown"),
            "sig": post.get("sig"),
            "nonce": post.get("nonce"),
            "required_pow_bits": post.get("required_pow_bits"),
        }
    raise TypeError("post must be InscribedPost or dict")


def _anchor_record(anchor: AnchorMemo | dict) -> dict:
    if isinstance(anchor, AnchorMemo):
        return {
            "slot": anchor.slot,
            "window": anchor.window,
            "root": anchor.root,
            "count": anchor.count,
            "upto_seq": anchor.upto_seq,
            "finalized": anchor.finalized,
            "finalized_at": anchor.finalized_at,
        }
    if isinstance(anchor, dict):
        return {
            "slot": int(anchor["slot"]),
            "window": int(anchor["window"]),
            "root": str(anchor["root"]),
            "count": int(anchor["count"]),
            "upto_seq": int(anchor["upto_seq"]),
            "finalized": bool(anchor.get("finalized", True)),
            "finalized_at": (
                None
                if anchor.get("finalized_at") is None
                else int(anchor["finalized_at"])
            ),
        }
    raise TypeError("anchor must be AnchorMemo or dict")


def _recompute_trust(state: dict, params: ConsensusParams) -> None:
    events: dict[str, list[float]] = {}
    for vhash in state["verify_order"]:
        v = state["verifies"].get(vhash)
        if not v or v["status"] != "active":
            continue
        r = state["results"].get(v["result_hash"])
        if not r:
            continue
        events.setdefault(r["body"], []).append(float(v["score"]["value"]))
    trust: dict[str, float] = {}
    for expert_id in sorted(events):
        t: Optional[float] = None
        for score in events[expert_id]:
            if t is None:
                t = score
            else:
                t = (1.0 - params.trust_alpha) * t + params.trust_alpha * score
        if t is not None:
            trust[expert_id] = round(float(t), 6)
    state["trust"] = trust


def _ignored(state: dict, post: dict, cairn: Cairn, reason: str) -> None:
    state["ignored"].append(
        {
            "cairn_hash": post["cairn_hash"],
            "kind": cairn.kind,
            "pubkey": post["pubkey"],
            "slot": cairn.slot,
            "reason": reason,
        }
    )


def _apply_post(
    state: dict,
    post: dict,
    cairn: Cairn,
    params: ConsensusParams,
) -> None:
    chash = post["cairn_hash"]
    if chash in state["_seen"]:
        state["ignored"].append(
            {"cairn_hash": chash, "kind": cairn.kind, "pubkey": post["pubkey"], "reason": "duplicate_cairn"}
        )
        return
    state["_seen"].add(chash)
    state["cairns_applied"].append(chash)
    key = post["pubkey"]

    if cairn.kind == "claim":
        task = cairn.task
        if cairn.prev != task:
            _ignored(state, post, cairn, "claim_prev_not_task")
            return
        active = state["active_claims"].get(task)
        if active is not None and active["expires_slot"] > cairn.slot:
            _ignored(state, post, cairn, "task_has_live_claim")
            return
        claim = {
            "hash": chash,
            "task": task,
            "key": key,
            "slot": cairn.slot,
            "lease": cairn.lease,
            "expires_slot": cairn.slot + int(cairn.lease),
            "body": cairn.body,
            "prev": cairn.prev,
        }
        state["claims"][chash] = claim
        state["active_claims"][task] = {
            "claim_hash": chash,
            "key": key,
            "expires_slot": claim["expires_slot"],
        }
        state["tasks"].setdefault(task, {"claims": [], "results": [], "verifies": [], "retracts": []})[
            "claims"
        ].append(chash)
        return

    if cairn.kind == "result":
        claim = state["claims"].get(cairn.prev)
        if claim is None:
            _ignored(state, post, cairn, "result_prev_not_claim")
            return
        if claim["task"] != cairn.task:
            _ignored(state, post, cairn, "result_task_mismatch")
            return
        if claim["key"] != key:
            _ignored(state, post, cairn, "result_key_not_claim_owner")
            return
        if cairn.slot > claim["expires_slot"]:
            _ignored(state, post, cairn, "result_after_lease_expiry")
            return
        # Payment never enters this state machine; a result alone never moves trust.
        result = {
            "hash": chash,
            "task": cairn.task,
            "key": key,
            "body": cairn.body,
            "slot": cairn.slot,
            "score": cairn.score.to_dict(),
            "prev": cairn.prev,
            "claim_hash": cairn.prev,
            "verifies": [],
            "retracted": False,
            "dropped_at_slot": None,
        }
        state["results"][chash] = result
        state["tasks"].setdefault(
            cairn.task, {"claims": [], "results": [], "verifies": [], "retracts": []}
        )["results"].append(chash)
        return

    if cairn.kind == "verify":
        result = state["results"].get(cairn.prev)
        if result is None:
            _ignored(state, post, cairn, "verify_prev_not_result")
            return
        if result["task"] != cairn.task:
            _ignored(state, post, cairn, "verify_task_mismatch")
            return
        if key == result["key"]:
            # Never the same key for verify.
            _ignored(state, post, cairn, "verifier_same_as_worker")
            return
        if int(state["stakes"].get(key, 0)) <= 0:
            _ignored(state, post, cairn, "verify_key_not_staked")
            return
        if result["retracted"]:
            _ignored(state, post, cairn, "result_already_retracted")
            return

        trust_before = dict(state["trust"])
        verify = {
            "hash": chash,
            "result_hash": cairn.prev,
            "key": key,
            "task": cairn.task,
            "body": cairn.body,
            "slot": cairn.slot,
            "score": cairn.score.to_dict(),
            "status": "active",
            "staked_at_verify": True,
        }
        state["verifies"][chash] = verify
        state["verify_order"].append(chash)
        result["verifies"].append(chash)
        state["tasks"].setdefault(
            cairn.task, {"claims": [], "results": [], "verifies": [], "retracts": []}
        )["verifies"].append(chash)
        _recompute_trust(state, params)
        state["trust_events"].append(
            {
                "event": "verify",
                "cairn_hash": chash,
                "verify_hash": chash,
                "result_hash": cairn.prev,
                "expert_id": result["body"],
                "pubkey": key,
                "score": verify["score"]["value"],
                "trust_before": trust_before.get(result["body"]),
                "trust_after": state["trust"].get(result["body"]),
                "slot": cairn.slot,
            }
        )
        return

    if cairn.kind == "retract":
        verify = state["verifies"].get(cairn.prev)
        if verify is None:
            _ignored(state, post, cairn, "retract_prev_not_verify")
            return
        if key == verify["key"]:
            _ignored(state, post, cairn, "retract_by_same_key_as_verify")
            return
        if int(state["stakes"].get(key, 0)) <= 0:
            _ignored(state, post, cairn, "retract_key_not_staked")
            return
        result = state["results"].get(verify["result_hash"])
        if result is None:
            _ignored(state, post, cairn, "retract_verify_without_result")
            return
        retract = {
            "hash": chash,
            "target_verify": cairn.prev,
            "key": key,
            "task": cairn.task,
            "body": cairn.body,
            "slot": cairn.slot,
            "prev": cairn.prev,
        }
        state["retracts"][chash] = retract
        state["tasks"].setdefault(
            cairn.task, {"claims": [], "results": [], "verifies": [], "retracts": []}
        )["retracts"].append(chash)

        if verify["status"] != "active" or result["retracted"]:
            return
        # Count distinct staked retractor keys siding against this verify.
        side = {
            r["key"]
            for r in state["retracts"].values()
            if r["target_verify"] == verify["hash"]
            and r["key"] != verify["key"]
            and int(state["stakes"].get(r["key"], 0)) > 0
        }
        if len(side) < max(1, int(params.retract_quorum)):
            return

        trust_before = dict(state["trust"])
        verify["status"] = "invalidated"
        state["invalid_verifies"].append(verify["hash"])
        result["retracted"] = True
        result["dropped_at_slot"] = cairn.slot

        bad_key = verify["key"]
        before_stake = int(state["stakes"].get(bad_key, 0))
        slash = min(before_stake, int(params.slash_amount))
        state["stakes"][bad_key] = before_stake - slash
        state["slashed"].append(
            {
                "key": bad_key,
                "amount": slash,
                "reason": "upheld_retract",
                "verify_hash": verify["hash"],
                "retract_hash": chash,
                "slot": cairn.slot,
                "stake_before": before_stake,
                "stake_after": state["stakes"][bad_key],
            }
        )
        _recompute_trust(state, params)
        state["trust_events"].append(
            {
                "event": "retract",
                "cairn_hash": chash,
                "verify_hash": verify["hash"],
                "result_hash": result["hash"],
                "expert_id": result["body"],
                "pubkey": key,
                "trust_before": trust_before.get(result["body"]),
                "trust_after": state["trust"].get(result["body"]),
                "slashed_key": bad_key,
                "slash_amount": slash,
                "slot": cairn.slot,
            }
        )
        return

    if cairn.kind == "handoff":
        known = (
            cairn.prev in state["claims"]
            or cairn.prev in state["results"]
            or cairn.prev in state["verifies"]
        )
        if not known:
            _ignored(state, post, cairn, "handoff_prev_unknown")
            return
        state["handoffs"].append(
            {
                "hash": chash,
                "prev": cairn.prev,
                "key": key,
                "task": cairn.task,
                "body": cairn.body,
                "slot": cairn.slot,
            }
        )
        return

    _ignored(state, post, cairn, "unknown_kind")


def _build_experts(
    state: dict,
    params: ConsensusParams,
    slot: int,
    attestations: Optional[dict[str, list[str]]],
) -> tuple[dict, dict]:
    att = attestations or {}
    experts: dict[str, dict] = {}
    availability: dict[str, list[str]] = {}

    ordered_results = sorted(
        state["results"].values(), key=lambda r: (r["slot"], r["hash"])
    )
    for r in ordered_results:
        expert_id = r["body"]
        active_verifies = [
            state["verifies"][vh]
            for vh in r["verifies"]
            if state["verifies"].get(vh, {}).get("status") == "active"
        ]
        active_verifies = sorted(active_verifies, key=lambda v: (v["slot"], v["hash"]))
        distinct_keys = sorted(
            {
                v["key"]
                for v in active_verifies
                if v["key"] != r["key"] and v.get("staked_at_verify")
            }
        )
        scores = [float(v["score"]["value"]) for v in active_verifies]
        median_score = round(float(statistics.median(scores)), 6) if scores else None
        nodes = sorted(set(att.get(expert_id, [])))
        availability[expert_id] = nodes

        canonical = False
        if r["retracted"]:
            status = "dropped"
        elif not active_verifies:
            status = "unverified"
        elif len(distinct_keys) < params.k:
            status = "pending_k"
        elif median_score is not None and median_score < params.score_bar:
            status = "below_bar"
        elif slot < r["slot"] + params.W:
            status = "challenge_window"
        elif len(nodes) < params.m:
            status = "needs_availability"
        else:
            status = "canonical"
            canonical = True

        experts[r["hash"]] = {
            "expert_id": expert_id,
            "result_hash": r["hash"],
            "owner": r["key"],
            "task": r["task"],
            "body": r["body"],
            "result_slot": r["slot"],
            "result_score": r["score"],
            "verify_scores": [v["score"] for v in active_verifies],
            "verifiers": distinct_keys,
            "valid_verify_hashes": [v["hash"] for v in active_verifies],
            "score_median": median_score,
            "trust": state["trust"].get(expert_id),
            "status": status,
            "canonical": canonical,
            "availability_attestations": nodes,
            "retracted": r["retracted"],
            "dropped_at_slot": r["dropped_at_slot"],
        }
    return experts, availability


def compute_manifest(
    slot: int,
    anchors: list[AnchorMemo | dict],
    posts: list[InscribedPost | dict],
    params: ConsensusParams = FIRST_TEST_PARAMS,
    prev_manifest: Optional[dict] = None,
    genesis_stakes: Optional[dict[str, int]] = None,
    attestations: Optional[dict[str, list[str]]] = None,
) -> dict:
    """Pure deterministic manifest state at `slot`.

    Only anchors that are finalized and whose anchor slot AND finalization slot are
    <= requested slot are eligible. Cairns not covered by such anchors are ignored.
    A missed window simply means the next anchor covers all pending cairns.
    """
    slot = int(slot)
    post_recs = sorted([_post_record(p) for p in posts], key=lambda p: p["seq"])
    seen_seq: set[int] = set()
    for p in post_recs:
        if p["seq"] in seen_seq:
            raise ValueError(f"duplicate graph sequence {p['seq']}")
        seen_seq.add(p["seq"])

    anchor_recs = sorted(
        [_anchor_record(a) for a in anchors],
        key=lambda a: (a["slot"], a["upto_seq"], a["root"]),
    )

    covered_posts: list[dict] = []
    anchors_used: list[dict] = []
    anchor_errors: list[dict] = []
    last_covered = -1

    for a in anchor_recs:
        if not a["finalized"] or a["finalized_at"] is None:
            continue
        if a["slot"] > slot or int(a["finalized_at"]) > slot:
            continue
        pending = [
            p for p in post_recs if p["seq"] > last_covered and p["seq"] <= a["upto_seq"]
        ]
        root = merkle_root([p["cairn_hash"] for p in pending])
        if root != a["root"] or len(pending) != a["count"]:
            anchor_errors.append(
                {
                    "slot": a["slot"],
                    "window": a["window"],
                    "expected_root": a["root"],
                    "computed_root": root,
                    "expected_count": a["count"],
                    "computed_count": len(pending),
                }
            )
            continue
        covered_posts.extend(pending)
        last_covered = max(last_covered, a["upto_seq"])
        anchors_used.append(
            {
                "slot": a["slot"],
                "window": a["window"],
                "root": a["root"],
                "count": a["count"],
                "upto_seq": a["upto_seq"],
                "finalized_at": int(a["finalized_at"]),
            }
        )

    state: dict = {
        "claims": {},
        "results": {},
        "verifies": {},
        "verify_order": [],
        "retracts": {},
        "invalid_verifies": [],
        "handoffs": [],
        "tasks": {},
        "active_claims": {},
        "trust": {},
        "trust_events": [],
        "stakes": {},
        "slashed": [],
        "ignored": [],
        "cairns_applied": [],
        "_seen": set(),
    }
    genesis = dict(sorted((genesis_stakes or {}).items()))
    state["stakes"] = {k: int(v) for k, v in genesis.items()}

    for post in covered_posts:
        try:
            cairn = Cairn.from_text(post["text"])
        except Exception as exc:
            state["ignored"].append(
                {
                    "cairn_hash": post["cairn_hash"],
                    "kind": None,
                    "pubkey": post["pubkey"],
                    "reason": f"invalid_cairn: {exc}",
                }
            )
            continue
        _apply_post(state, post, cairn, params)

    experts, availability = _build_experts(state, params, slot, attestations)

    manifest: dict[str, Any] = {
        "schema": "qwg/manifest/0.6",
        "f_version": params.f_version,
        "slot": slot,
        "prev_manifest_hash": (
            prev_manifest.get("manifest_hash", GENESIS_MANIFEST_HASH)
            if isinstance(prev_manifest, dict)
            else GENESIS_MANIFEST_HASH
        ),
        "params": params.to_dict(),
        "anchors_used": anchors_used,
        "anchor_errors": anchor_errors,
        "last_covered_seq": last_covered,
        "cairns_consumed": state["cairns_applied"],
        "cairns_consumed_count": len(state["cairns_applied"]),
        "ignored": state["ignored"],
        "trust": state["trust"],
        "trust_events": state["trust_events"],
        "experts": experts,
        "availability": availability,
        "stakes": state["stakes"],
        "slashed": state["slashed"],
        "invalid_verifies": state["invalid_verifies"],
        "claims": state["claims"],
        "results": state["results"],
        "verifies": state["verifies"],
        "retracts": state["retracts"],
        "handoffs": state["handoffs"],
        "tasks": state["tasks"],
    }
    payload = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    manifest["manifest_hash"] = sha256_hex(canonical_bytes(payload))
    return manifest


# ---------------------------------------------------------------------------
# Trail validation helper
# ---------------------------------------------------------------------------


def validate_cairn_trail(
    posts: list[InscribedPost | dict],
    registry: Optional[SwarmRegistry] = None,
    genesis_stakes: Optional[dict[str, int]] = None,
    params: ConsensusParams = FIRST_TEST_PARAMS,
    expected_pow_bits: Optional[int] = SWARM_STAKED_POW_BITS,
) -> dict:
    """Validate signatures, PoW, schema and prev-chain rules over ordered posts."""
    recs = sorted([_post_record(p) for p in posts], key=lambda p: p["seq"])
    errors: list[str] = []
    counts: dict[str, int] = {k: 0 for k in CAIRN_KINDS}
    claims: dict[str, dict] = {}
    results: dict[str, dict] = {}
    verifies: dict[str, dict] = {}
    stakes = dict(genesis_stakes or {})

    for p in recs:
        text_bytes = p["text"].encode("utf-8")
        if len(text_bytes) > MAX_POST_TEXT_BYTES:
            errors.append(f"seq {p['seq']}: text exceeds {MAX_POST_TEXT_BYTES} bytes")
        if p.get("required_pow_bits") is not None:
            settings_bits = int(p["required_pow_bits"])
        elif registry is not None:
            settings_bits = registry.settings(p["pubkey"]).pow_bits
        else:
            settings_bits = expected_pow_bits
        if expected_pow_bits is not None and settings_bits != expected_pow_bits:
            errors.append(
                f"seq {p['seq']}: pow bits {settings_bits} != expected {expected_pow_bits}"
            )
        # Envelope signature/PoW may already be checked at graph.post; verify again here.
        if p.get("sig") is None or p.get("nonce") is None:
            errors.append(f"seq {p['seq']}: missing signature or pow nonce")
        else:
            if not Ed25519Key.verify_with_pubkey(p["pubkey"], text_bytes, p["sig"]):
                errors.append(f"seq {p['seq']}: bad ed25519 signature")
            bits = expected_pow_bits if expected_pow_bits is not None else int(p.get("required_pow_bits") or 0)
            if not pow_ok(p["pubkey"], text_bytes, int(p["nonce"]), bits):
                errors.append(f"seq {p['seq']}: pow < {bits} bits")
        try:
            obj = json.loads(p["text"])
            if not isinstance(obj, dict):
                errors.append(f"seq {p['seq']}: post text is not one JSON object")
                continue
            if obj.get("schema") != CAIRN_SCHEMA:
                errors.append(f"seq {p['seq']}: bad cairn schema")
                continue
            cairn = Cairn.from_dict(obj)
        except Exception as exc:
            errors.append(f"seq {p['seq']}: invalid cairn ({exc})")
            continue

        h = p["cairn_hash"]
        key = p["pubkey"]
        counts[cairn.kind] = counts.get(cairn.kind, 0) + 1

        if cairn.kind == "claim":
            if cairn.prev != cairn.task:
                errors.append(f"seq {p['seq']}: claim prev != task")
            claims[h] = {"task": cairn.task, "key": key, "lease": cairn.lease, "slot": cairn.slot}
        elif cairn.kind == "result":
            claim = claims.get(cairn.prev)
            if claim is None:
                errors.append(f"seq {p['seq']}: result prev not a claim")
            else:
                if claim["key"] != key:
                    errors.append(f"seq {p['seq']}: result key != claim owner")
                if claim["task"] != cairn.task:
                    errors.append(f"seq {p['seq']}: result task != claim task")
            results[h] = {"key": key, "task": cairn.task}
        elif cairn.kind == "verify":
            result = results.get(cairn.prev)
            if result is None:
                errors.append(f"seq {p['seq']}: verify prev not a result")
            else:
                if result["key"] == key:
                    errors.append(f"seq {p['seq']}: verifier same key as worker")
                if int(stakes.get(key, 0)) <= 0:
                    errors.append(f"seq {p['seq']}: verifier is not staked")
            verifies[h] = {"key": key, "result_hash": cairn.prev}
        elif cairn.kind == "retract":
            v = verifies.get(cairn.prev)
            if v is None:
                errors.append(f"seq {p['seq']}: retract prev not a verify")
            else:
                if v["key"] == key:
                    errors.append(f"seq {p['seq']}: retract by same key as verify")
                if int(stakes.get(key, 0)) <= 0:
                    errors.append(f"seq {p['seq']}: retract key not staked")
        elif cairn.kind == "handoff":
            if not (cairn.prev in claims or cairn.prev in results or cairn.prev in verifies):
                errors.append(f"seq {p['seq']}: handoff prev unknown")
    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "posts_checked": len(recs),
        "kind_counts": counts,
    }


__all__ = [
    "RelayConfig",
    "RelayNode",
    "RelayNotPaidError",
    "relay_config_from_env",
    "InscribedPost",
    "MockAIChatGraph",
    "AnchorMemo",
    "parse_anchor_memo",
    "MockSolanaMemoChain",
    "write_anchor_memo",
    "AnchorRelay",
    "GENESIS_MANIFEST_HASH",
    "compute_manifest",
    "validate_cairn_trail",
    "SPEC_V4_PARAMS",
    "FIRST_TEST_PARAMS",
    "SWARM_NODE_ENV",
]
