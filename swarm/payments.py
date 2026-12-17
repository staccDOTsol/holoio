"""HoloIO-Swarm payments: x402/PayAI-style challenge mock, integer splits along
routed weights + lineage royalties, and hard separation between payment and
verification (SPEC v0.5 sections 0 and 6).

Everything in this module is a local, deterministic mock:

* **Quotes** are exact integer satoshi amounts derived from a frozen
  :class:`PricingModel` (no floats, no wall clock, no randomness).  A quote id
  is the sha256 of its canonical JSON fields.
* **Challenges** follow the x402 shape (``x402_version`` / ``accepts`` with
  ``scheme``/``network``/``asset``/``max_amount_required_sats``/``pay_to``/
  ``resource``/``expires_at_slot``).  ``expires_at_slot`` is a mock finalized
  slot, never a wall-clock timestamp, so tests are fully deterministic.
* **Payments** are settled by a :class:`PaymentGateway` mock (the "facilitator"
  role PayAI plays for x402).  It enforces idempotency keys (a retry with the
  same key returns the original receipt and charges once; the same key with a
  different request raises :class:`IdempotencyConflict`) and replay protection
  (a challenge nonce or a ``tx_sig`` can be consumed exactly once).
* **Splits** (:func:`split_payment`) distribute an integer satoshi amount by
  routed weight using the largest-remainder (Hamilton) method, pay royalties
  up the lineage chain via parent pointers with a hard cap on the total bps
  per chain, honour per-expert caps, and push cap overflow to a treasury
  account.  Every step conserves the exact integer total:
  ``sum(payouts.values()) == amount_sats``.
* **Hard separation** (SPEC section 0): a receipt carries three separate
  fields -- ``payment`` (a demand signal), ``verification`` (the only input to
  trust and training eligibility) and ``slot`` (the mock finalized slot that
  fixes which manifest was eligible).  :class:`SeparationLedger` records
  payments as demand only; :meth:`SeparationLedger.apply_verification` is the
  only mutator of trust and of the training set, and it reads only the
  ``verification`` (plus the non-payment ``slot.expert_id``) fields.

Honest boundaries: no live Solana slots, no real x402/PayAI HTTP calls, no
wallet spends, no chain transactions.  The mock tx signature is a sha256
digest, clearly labelled ``mock-tx:`` by the network name.  This module
implements the payment side only; the independent verifier itself (schema
checker, reference replay, logit challenge) belongs to the receipt/verifier
workers -- here it is a caller-supplied verification record.
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# constants / errors
# ---------------------------------------------------------------------------
RECEIPT_SCHEMA_VERSION = "holoio-swarm-payment-receipt-v1"
DEMO_SCHEMA_VERSION = "holoio/swarm-payments-demo/v1"
X402_VERSION = 1
SCHEME = "exact"
NETWORK = "mock-solana"
ASSET = "SATS"
BPS_DENOMINATOR = 10_000
DEFAULT_MAX_TOTAL_ROYALTY_BPS = 1_000  # 10% cap on the whole lineage chain
DEFAULT_TTL_SLOTS = 150
DEFAULT_TREASURY_ACCOUNT = "treasury"
DEFAULT_F_VERSION = "f/1"
TRUST_ALPHA_DEFAULT = 0.5
TRUST_BOOTSTRAP_DEFAULT = 0.5
TRUST_DECAY_DEFAULT = 1.0
PAYMENT_RECEIPT_TOP_KEYS = ("schema_version", "receipt_id", "payment", "verification", "slot")
VERIFICATION_METHODS = ("exact_replay", "reference_replay", "schema_check")
_HEX = "0123456789abcdef"


class PaymentError(Exception):
    """Base error for the payment mock."""


class QuoteError(PaymentError):
    pass


class ChallengeError(PaymentError):
    pass


class ChallengeExpired(ChallengeError):
    pass


class PaymentVerificationError(PaymentError):
    pass


class ReplayError(PaymentError):
    pass


class IdempotencyConflict(PaymentError):
    pass


class SplitError(PaymentError):
    pass


class LineageError(SplitError):
    pass


class VerificationRecordError(PaymentError):
    pass


# ---------------------------------------------------------------------------
# canonical JSON / hashing / integer validation
# ---------------------------------------------------------------------------
def canonical_json(obj: Any) -> str:
    """Deterministic JSON: sorted keys, no whitespace, no NaN/Infinity."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def sha256_hex(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def hash_obj(obj: Any) -> str:
    return sha256_hex(canonical_json(obj))


def is_int(value: Any) -> bool:
    """True for real ints only (bools are not integers here)."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_hex64(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(c in _HEX for c in value)
    )


def _require_int(value: Any, name: str, *, min_value: int | None = None,
                 max_value: int | None = None) -> int:
    if not is_int(value):
        raise PaymentError(f"{name}: expected integer, got {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise PaymentError(f"{name}: expected >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise PaymentError(f"{name}: expected <= {max_value}, got {value}")
    return int(value)


def _require_nonempty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or len(value) == 0:
        raise PaymentError(f"{name}: expected non-empty string")
    return value


# ---------------------------------------------------------------------------
# deterministic integer satoshi pricing / quotes
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PricingModel:
    """Frozen integer pricing schedule.

    ``quote_amount(units) = clamp(base_fee_sats + units * sats_per_unit,
    min_amount_sats, max_amount_sats)``.  Pure integer arithmetic: no floats,
    no rounding ambiguity, no clock.
    """

    base_fee_sats: int
    sats_per_unit: int
    min_amount_sats: int = 0
    max_amount_sats: int | None = None

    def __post_init__(self) -> None:
        _require_int(self.base_fee_sats, "pricing.base_fee_sats", min_value=0)
        _require_int(self.sats_per_unit, "pricing.sats_per_unit", min_value=0)
        _require_int(self.min_amount_sats, "pricing.min_amount_sats", min_value=0)
        if self.max_amount_sats is not None:
            _require_int(self.max_amount_sats, "pricing.max_amount_sats", min_value=0)
            if self.max_amount_sats < self.min_amount_sats:
                raise QuoteError("pricing.max_amount_sats < pricing.min_amount_sats")

    def quote_amount(self, units: int) -> int:
        units = _require_int(units, "units", min_value=0)
        amount = self.base_fee_sats + units * self.sats_per_unit
        if amount < self.min_amount_sats:
            amount = self.min_amount_sats
        if self.max_amount_sats is not None and amount > self.max_amount_sats:
            amount = self.max_amount_sats
        return int(amount)


@dataclass(frozen=True)
class Quote:
    quote_id: str
    resource: str
    units: int
    amount_sats: int
    asset: str
    network: str
    pay_to: str
    expires_at_slot: int

    def to_dict(self) -> dict:
        return {
            "quote_id": self.quote_id,
            "resource": self.resource,
            "units": self.units,
            "amount_sats": self.amount_sats,
            "asset": self.asset,
            "network": self.network,
            "pay_to": self.pay_to,
            "expires_at_slot": self.expires_at_slot,
        }


def make_quote(
    *,
    resource: str,
    units: int,
    pricing: PricingModel,
    pay_to: str,
    expires_at_slot: int,
    asset: str = ASSET,
    network: str = NETWORK,
) -> Quote:
    """Deterministic quote: same inputs -> same ``quote_id`` and amount."""
    _require_nonempty_str(resource, "resource")
    _require_nonempty_str(pay_to, "pay_to")
    _require_int(expires_at_slot, "expires_at_slot", min_value=0)
    units = _require_int(units, "units", min_value=0)
    if not isinstance(pricing, PricingModel):
        raise QuoteError("pricing: expected PricingModel")
    amount_sats = pricing.quote_amount(units)
    fields = {
        "resource": resource,
        "units": units,
        "amount_sats": amount_sats,
        "asset": asset,
        "network": network,
        "pay_to": pay_to,
        "expires_at_slot": expires_at_slot,
    }
    return Quote(
        quote_id=hash_obj({"schema": "holoio/x402-quote/v1", **fields}),
        resource=resource,
        units=units,
        amount_sats=amount_sats,
        asset=asset,
        network=network,
        pay_to=pay_to,
        expires_at_slot=expires_at_slot,
    )


# ---------------------------------------------------------------------------
# x402-style challenge + payload
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Challenge:
    """A mock x402 402 Payment Required challenge."""

    challenge_id: str
    quote_id: str
    nonce: str
    resource: str
    units: int
    amount_sats: int
    asset: str
    network: str
    pay_to: str
    scheme: str
    x402_version: int
    expires_at_slot: int
    ttl_slots: int
    description: str = ""

    def to_dict(self) -> dict:
        """Render in the x402 ``accepts`` shape (single accepted option)."""
        return {
            "x402_version": self.x402_version,
            "error": "payment_required",
            "challenge_id": self.challenge_id,
            "accepts": [
                {
                    "scheme": self.scheme,
                    "network": self.network,
                    "asset": self.asset,
                    "max_amount_required_sats": self.amount_sats,
                    "resource": self.resource,
                    "description": self.description,
                    "pay_to": self.pay_to,
                    "max_timeout_slots": self.ttl_slots,
                    "expires_at_slot": self.expires_at_slot,
                    "units": self.units,
                    "extra": {
                        "quote_id": self.quote_id,
                        "nonce": self.nonce,
                        "challenge_id": self.challenge_id,
                    },
                }
            ],
        }


@dataclass(frozen=True)
class PaymentPayload:
    """Client-side x402 payment payload (mock; no real signature/wallet)."""

    x402_version: int
    scheme: str
    network: str
    challenge_id: str
    nonce: str
    payer: str
    amount_sats: int
    asset: str
    pay_to: str
    tx_sig: str
    idempotency_key: str

    def to_dict(self) -> dict:
        return {
            "x402_version": self.x402_version,
            "scheme": self.scheme,
            "network": self.network,
            "payload": {
                "challenge_id": self.challenge_id,
                "nonce": self.nonce,
                "payer": self.payer,
                "amount_sats": self.amount_sats,
                "asset": self.asset,
                "pay_to": self.pay_to,
                "tx_sig": self.tx_sig,
            },
            "idempotency_key": self.idempotency_key,
        }


# ---------------------------------------------------------------------------
# routing / lineage policy + integer split engine
# ---------------------------------------------------------------------------
def normalize_route(
    routed_weights: Mapping[str, int] | Iterable[Sequence[Any]],
) -> tuple[tuple[str, int], ...]:
    """Normalize routed weights into a deterministic, positive-weight tuple.

    Accepts ``{expert_id: weight}`` or ``[(expert_id, weight), ...]``.
    Duplicate expert ids are summed, zero weights are dropped.  The total
    weight must be positive.  All weights must be non-negative integers.
    """
    merged: dict[str, int] = {}
    order: list[str] = []
    if isinstance(routed_weights, Mapping):
        items = list(routed_weights.items())
    else:
        items = []
        for entry in routed_weights:
            if not isinstance(entry, (tuple, list)) or len(entry) != 2:
                raise SplitError("routed_weights entries must be (expert_id, weight)")
            items.append((entry[0], entry[1]))
    for expert_id, weight in items:
        _require_nonempty_str(expert_id, "routed_weights.expert_id")
        if not is_int(weight):
            raise SplitError(
                f"routed_weights[{expert_id!r}]: expected integer weight, got {type(weight).__name__}"
            )
        if weight < 0:
            raise SplitError(f"routed_weights[{expert_id!r}]: negative weight {weight}")
        if expert_id not in merged:
            merged[expert_id] = 0
            order.append(expert_id)
        merged[expert_id] += int(weight)
    route = tuple((e, merged[e]) for e in order if merged[e] > 0)
    if not route:
        raise SplitError("routed_weights: total weight must be positive")
    return route


def _largest_remainder(total: int, weights: Sequence[tuple[str, int]]) -> tuple[dict[str, int], int, tuple[str, ...]]:
    """Hamilton / largest-remainder integer apportionment.

    Returns ``(shares, remainder_sats, remainder_recipients)`` where
    ``sum(shares.values()) == total`` exactly.  Deterministic tie-break:
    larger fractional remainder, then larger weight, then expert id ascending.
    """
    total = _require_int(total, "total", min_value=0)
    weight_sum = sum(w for _, w in weights)
    if weight_sum <= 0:
        raise SplitError("weights: total must be positive")
    shares = {e: (total * w) // weight_sum for e, w in weights}
    allocated = sum(shares.values())
    remainder = total - allocated
    if remainder < 0:  # pragma: no cover - guard only
        raise SplitError("largest-remainder under-allocation")
    ranked = sorted(
        weights,
        key=lambda ew: (-((total * ew[1]) % weight_sum), -ew[1], ew[0]),
    )
    recipients: list[str] = []
    for expert_id, _ in ranked[:remainder]:
        shares[expert_id] += 1
        recipients.append(expert_id)
    if sum(shares.values()) != total:  # pragma: no cover - invariant guard
        raise AssertionError("largest-remainder failed to conserve the total")
    return shares, int(remainder), tuple(sorted(recipients))


@dataclass(frozen=True)
class RoutePolicy:
    """Server-side routing + settlement policy attached to one call.

    ``lineage`` maps a payee/expert id to its parent pointer (``None`` for a
    root).  ``royalty_bps`` maps a child id to the bps rate paid on its edge to
    its parent.  ``max_total_royalty_bps`` caps the sum of effective royalty
    bps along any routed expert's whole chain (nearest ancestor first).
    ``per_expert_caps`` caps the total sats an account can receive (direct net
    share + royalties); overflow goes to ``treasury_account``.
    """

    expert_id: str | None = None
    routed_weights: Mapping[str, int] | Sequence[tuple[str, int]] = field(default_factory=dict)
    lineage: Mapping[str, str | None] = field(default_factory=dict)
    royalty_bps: Mapping[str, int] = field(default_factory=dict)
    max_total_royalty_bps: int = DEFAULT_MAX_TOTAL_ROYALTY_BPS
    per_expert_caps: Mapping[str, int] = field(default_factory=dict)
    treasury_account: str = DEFAULT_TREASURY_ACCOUNT
    manifest_slot: int | None = None
    f_version: str = DEFAULT_F_VERSION

    def fingerprint_fields(self) -> dict:
        """Canonical, JSON-ready description used in idempotency fingerprints."""
        return {
            "expert_id": self.expert_id,
            "routed_weights": [[e, w] for e, w in normalize_route(self.routed_weights)],
            "lineage": {k: self.lineage[k] for k in sorted(self.lineage)},
            "royalty_bps": {k: int(self.royalty_bps[k]) for k in sorted(self.royalty_bps)},
            "max_total_royalty_bps": int(self.max_total_royalty_bps),
            "per_expert_caps": {k: int(self.per_expert_caps[k]) for k in sorted(self.per_expert_caps)},
            "treasury_account": self.treasury_account,
            "manifest_slot": self.manifest_slot,
            "f_version": self.f_version,
        }


@dataclass(frozen=True)
class SplitResult:
    amount_sats: int
    routed_weights: tuple[tuple[str, int], ...]
    gross_by_expert: dict[str, int]
    payouts: dict[str, int]
    treasury_sats: int
    cap_overflow_sats: int
    caps_applied: tuple[dict, ...]
    lines: tuple[dict, ...]
    chains: dict[str, tuple[dict, ...]]
    remainder_sats: int
    remainder_recipients: tuple[str, ...]
    total_royalty_sats: int

    @property
    def total_payout_sats(self) -> int:
        return sum(self.payouts.values())

    @property
    def conserved(self) -> bool:
        return self.total_payout_sats == self.amount_sats

    def to_dict(self) -> dict:
        return {
            "amount_sats": self.amount_sats,
            "routed_weights": [[e, w] for e, w in self.routed_weights],
            "gross_by_expert": dict(self.gross_by_expert),
            "payouts": dict(self.payouts),
            "treasury_sats": self.treasury_sats,
            "cap_overflow_sats": self.cap_overflow_sats,
            "caps_applied": [dict(c) for c in self.caps_applied],
            "lines": [dict(line) for line in self.lines],
            "chains": {k: [dict(hop) for hop in v] for k, v in self.chains.items()},
            "remainder_sats": self.remainder_sats,
            "remainder_recipients": list(self.remainder_recipients),
            "total_royalty_sats": self.total_royalty_sats,
            "total_payout_sats": self.total_payout_sats,
            "conserved": self.conserved,
        }


def _validate_bps_map(royalty_bps: Mapping[str, int]) -> None:
    if not isinstance(royalty_bps, Mapping):
        raise SplitError("royalty_bps: expected mapping")
    for child, bps in royalty_bps.items():
        _require_nonempty_str(child, "royalty_bps.child")
        if not is_int(bps):
            raise SplitError(f"royalty_bps[{child!r}]: expected integer, got {type(bps).__name__}")
        if bps < 0 or bps > BPS_DENOMINATOR:
            raise SplitError(f"royalty_bps[{child!r}]: {bps} outside [0,{BPS_DENOMINATOR}]")


def _validate_caps(caps: Mapping[str, int]) -> None:
    if not isinstance(caps, Mapping):
        raise SplitError("per_expert_caps: expected mapping")
    for account, cap in caps.items():
        _require_nonempty_str(account, "per_expert_caps.account")
        if not is_int(cap):
            raise SplitError(f"per_expert_caps[{account!r}]: expected integer, got {type(cap).__name__}")
        if cap < 0:
            raise SplitError(f"per_expert_caps[{account!r}]: negative cap {cap}")


def _lineage_chain(
    expert_id: str,
    lineage: Mapping[str, str | None],
    royalty_bps: Mapping[str, int],
) -> list[tuple[str, str, int]]:
    """Walk parent pointers to the root; return ``[(child, parent, edge_bps)]``.

    Raises :class:`LineageError` on a cycle.  A missing lineage entry or a
    ``None`` parent ends the chain.
    """
    chain: list[tuple[str, str, int]] = []
    visited = {expert_id}
    child = expert_id
    while True:
        parent = lineage.get(child)
        if parent is None:
            break
        if not isinstance(parent, str) or len(parent) == 0:
            raise LineageError(f"lineage[{child!r}]: parent must be a non-empty string or None")
        if parent in visited:
            raise LineageError(f"lineage cycle detected at {parent!r} (chain from {expert_id!r})")
        edge_bps = royalty_bps.get(child, 0)
        if not is_int(edge_bps) or edge_bps < 0 or edge_bps > BPS_DENOMINATOR:
            raise LineageError(f"royalty_bps[{child!r}]: invalid rate {edge_bps!r}")
        chain.append((child, parent, int(edge_bps)))
        visited.add(parent)
        child = parent
    return chain


def split_payment(
    amount_sats: int,
    routed_weights: Mapping[str, int] | Iterable[Sequence[Any]],
    *,
    lineage: Mapping[str, str | None] | None = None,
    royalty_bps: Mapping[str, int] | None = None,
    max_total_royalty_bps: int = DEFAULT_MAX_TOTAL_ROYALTY_BPS,
    per_expert_caps: Mapping[str, int] | None = None,
    treasury_account: str = DEFAULT_TREASURY_ACCOUNT,
) -> SplitResult:
    """Split ``amount_sats`` by routed weight, then pay lineage royalties.

    Exact integer steps (all sums conserved):

    1. **Weighted split** -- largest-remainder apportionment of
       ``amount_sats`` across the routed experts by integer weight.  Any
       division remainder is handed out one satoshi at a time to the experts
       with the largest fractional remainders (deterministic tie-break).
    2. **Lineage royalties** -- each routed expert's gross share pays royalties
       up its parent chain.  Effective bps on each hop is
       ``min(edge_bps, cap - already_used_bps)``, so the sum of effective bps
       along a chain never exceeds ``max_total_royalty_bps`` (and the cap
       itself is validated ``<= 10000``).  Each royalty is
       ``gross * effective_bps // 10000``; the rounding dust stays with the
       earning expert (net share), so no satoshi is created or lost.
       Ancestors may be routed experts or external owners.
    3. **Per-expert caps** -- after royalties are credited, any account whose
       total received exceeds its cap is clipped to the cap; the clipped
       overflow is credited to ``treasury_account`` and reported in
       ``cap_overflow_sats``.  This never redistributes to other experts, so
       one expert's cap cannot silently inflate another's payout.

    ``sum(result.payouts.values()) == amount_sats`` always holds.
    """
    amount_sats = _require_int(amount_sats, "amount_sats", min_value=0)
    route = normalize_route(routed_weights)
    lineage = dict(lineage or {})
    royalty_bps = dict(royalty_bps or {})
    per_expert_caps = dict(per_expert_caps or {})
    _validate_bps_map(royalty_bps)
    _validate_caps(per_expert_caps)
    max_total_royalty_bps = _require_int(
        max_total_royalty_bps, "max_total_royalty_bps", min_value=0,
        max_value=BPS_DENOMINATOR,
    )
    _require_nonempty_str(treasury_account, "treasury_account")

    # Build + validate every routed expert's lineage chain up front (so a
    # cycle or bad bps is caught even when the amount is zero or capped).
    chains: dict[str, tuple[dict, ...]] = {}
    all_accounts: list[str] = []
    seen_accounts: set[str] = set()

    def _touch(account: str) -> None:
        if account not in seen_accounts:
            seen_accounts.add(account)
            all_accounts.append(account)

    for expert_id, _weight in route:
        _touch(expert_id)
    for expert_id, _weight in route:
        raw_chain = _lineage_chain(expert_id, lineage, royalty_bps)
        used = 0
        hops: list[dict] = []
        for child, parent, edge_bps in raw_chain:
            remaining = max_total_royalty_bps - used
            effective = min(edge_bps, remaining)
            used += effective
            hops.append(
                {
                    "child": child,
                    "parent": parent,
                    "requested_bps": edge_bps,
                    "effective_bps": effective,
                    "capped": effective < edge_bps,
                }
            )
            _touch(parent)
        chains[expert_id] = tuple(hops)

    if treasury_account in seen_accounts:
        raise SplitError(
            f"treasury_account {treasury_account!r} collides with a payee account"
        )

    gross, remainder_sats, remainder_recipients = _largest_remainder(amount_sats, route)

    totals: dict[str, int] = {account: 0 for account in all_accounts}
    lines: list[dict] = []
    total_royalty_sats = 0

    for expert_id, _weight in route:
        expert_gross = gross[expert_id]
        royalty_out = 0
        for hop in chains[expert_id]:
            effective = hop["effective_bps"]
            if effective <= 0:
                continue
            parent = hop["parent"]
            royalty = (expert_gross * effective) // BPS_DENOMINATOR
            if royalty > 0:
                totals[parent] += royalty
                royalty_out += royalty
                lines.append(
                    {
                        "kind": "royalty",
                        "from": expert_id,
                        "to": parent,
                        "sats": royalty,
                        "requested_bps": hop["requested_bps"],
                        "effective_bps": effective,
                        "capped": hop["capped"],
                    }
                )
        net = expert_gross - royalty_out
        totals[expert_id] += net
        total_royalty_sats += royalty_out
        lines.append(
            {
                "kind": "direct",
                "from": expert_id,
                "to": expert_id,
                "sats": net,
                "gross_sats": expert_gross,
                "royalty_out_sats": royalty_out,
            }
        )

    # Per-expert caps on total received (direct net + royalties received).
    caps_applied: list[dict] = []
    cap_overflow_sats = 0
    for account in sorted(totals):
        cap = per_expert_caps.get(account)
        if cap is not None and totals[account] > cap:
            excess = totals[account] - cap
            caps_applied.append(
                {
                    "account": account,
                    "cap_sats": int(cap),
                    "requested_sats": totals[account],
                    "overflow_sats": excess,
                }
            )
            totals[account] = int(cap)
            cap_overflow_sats += excess
            lines.append(
                {
                    "kind": "cap_overflow",
                    "from": account,
                    "to": treasury_account,
                    "sats": excess,
                    "cap_sats": int(cap),
                }
            )

    totals[treasury_account] = totals.get(treasury_account, 0) + cap_overflow_sats

    payouts = {account: int(totals.get(account, 0)) for account in sorted(all_accounts + [treasury_account])}
    if sum(payouts.values()) != amount_sats:  # pragma: no cover - invariant guard
        raise AssertionError(
            f"split_payment lost sats: {sum(payouts.values())} != {amount_sats}"
        )

    return SplitResult(
        amount_sats=amount_sats,
        routed_weights=route,
        gross_by_expert={e: int(gross[e]) for e, _ in route},
        payouts=payouts,
        treasury_sats=int(payouts[treasury_account]),
        cap_overflow_sats=int(cap_overflow_sats),
        caps_applied=tuple(caps_applied),
        lines=tuple(lines),
        chains=chains,
        remainder_sats=int(remainder_sats),
        remainder_recipients=remainder_recipients,
        total_royalty_sats=int(total_royalty_sats),
    )


# ---------------------------------------------------------------------------
# receipts: three separate fields (payment / verification / slot)
# ---------------------------------------------------------------------------
def pending_verification() -> dict:
    """Verification placeholder on a fresh payment receipt (separate field)."""
    return {
        "status": "pending",
        "method": None,
        "verified": None,
        "correct": None,
        "verifier": None,
        "reference_hash": None,
        "result_hash": None,
        "checked_at_slot": None,
    }


def make_receipt_id(payment: Mapping[str, Any], slot: Mapping[str, Any]) -> str:
    """Receipt id covers the call identity (payment + slot), never verification.

    Attaching a verification outcome is expected for every call (SPEC 0) and
    must not change which call the receipt names, so the verification field is
    deliberately excluded from the id.
    """
    return hash_obj(
        {
            "schema_version": RECEIPT_SCHEMA_VERSION,
            "payment": payment,
            "slot": slot,
        }
    )


def make_receipt(payment: Mapping[str, Any], slot: Mapping[str, Any],
                 verification: Mapping[str, Any] | None = None) -> dict:
    """Assemble a three-field receipt (deep-copied, canonical id)."""
    payment_d = copy.deepcopy(dict(payment))
    slot_d = copy.deepcopy(dict(slot))
    verification_d = copy.deepcopy(dict(verification)) if verification is not None else pending_verification()
    return {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "receipt_id": make_receipt_id(payment_d, slot_d),
        "payment": payment_d,
        "verification": verification_d,
        "slot": slot_d,
    }


def verification_passed(verification: Mapping[str, Any] | None) -> bool:
    """True only for a passing verification record.

    Reads ONLY the verification field.  Requires ``verified is True``,
    ``correct is True``, a non-empty verifier, a known method, and matching
    64-hex ``reference_hash`` / ``result_hash``.  Payment is not visible here.
    """
    if not isinstance(verification, Mapping):
        return False
    if verification.get("verified") is not True:
        return False
    if verification.get("correct") is not True:
        return False
    verifier = verification.get("verifier")
    if not isinstance(verifier, str) or not verifier:
        return False
    if verification.get("method") not in VERIFICATION_METHODS:
        return False
    reference = verification.get("reference_hash")
    result = verification.get("result_hash")
    if not (is_hex64(reference) and is_hex64(result) and reference == result):
        return False
    checked = verification.get("checked_at_slot")
    if checked is not None and not is_int(checked):
        return False
    return True


def training_eligible(receipt: Mapping[str, Any]) -> bool:
    """Training eligibility reads ONLY ``receipt['verification']``."""
    if not isinstance(receipt, Mapping):
        return False
    return verification_passed(receipt.get("verification"))


def select_training(receipts: Iterable[Mapping[str, Any]]) -> list[str]:
    """Return deduped receipt ids whose verification field passes.

    Never reads ``payment``: a receipt without a payment key is still selected
    if its verification passes, and a receipt with a huge payment is dropped if
    its verification fails.
    """
    selected: list[str] = []
    seen: set[str] = set()
    for receipt in receipts:
        if not training_eligible(receipt):
            continue
        rid = receipt.get("receipt_id")
        if rid is not None:
            key = str(rid)
            if key in seen:
                continue
            seen.add(key)
            selected.append(key)
    return selected


def attach_verification(
    receipt: Mapping[str, Any],
    *,
    verified: bool | None,
    correct: bool | None,
    verifier: str | None,
    method: str | None = "reference_replay",
    reference_hash: str | None = None,
    result_hash: str | None = None,
    checked_at_slot: int | None = None,
    allow_overwrite: bool = False,
) -> dict:
    """Return a copy of ``receipt`` with only the ``verification`` field replaced.

    ``payment``, ``slot`` and ``receipt_id`` are preserved byte-for-byte: the
    verification path cannot mutate payment fields and payment cannot mutate
    verification fields.
    """
    if not isinstance(receipt, Mapping) or set(receipt.keys()) != set(PAYMENT_RECEIPT_TOP_KEYS):
        raise VerificationRecordError("attach_verification: receipt must have exactly the 5 receipt keys")
    existing = receipt.get("verification") or {}
    if existing.get("status") != "pending" and not allow_overwrite:
        raise VerificationRecordError("attach_verification: receipt already has a verification")
    if verified is not None and not isinstance(verified, bool):
        raise VerificationRecordError("verified: expected bool or None")
    if correct is not None and not isinstance(correct, bool):
        raise VerificationRecordError("correct: expected bool or None")
    if verifier is not None:
        _require_nonempty_str(verifier, "verifier")
    if method is not None and method not in VERIFICATION_METHODS:
        raise VerificationRecordError(f"method: expected one of {VERIFICATION_METHODS}")
    for name, h in (("reference_hash", reference_hash), ("result_hash", result_hash)):
        if h is not None and not is_hex64(h):
            raise VerificationRecordError(f"{name}: expected 64 lowercase hex chars")
    if checked_at_slot is not None:
        _require_int(checked_at_slot, "checked_at_slot", min_value=0)

    passed = verification_passed(
        {
            "verified": verified,
            "correct": correct,
            "verifier": verifier,
            "method": method,
            "reference_hash": reference_hash,
            "result_hash": result_hash,
            "checked_at_slot": checked_at_slot,
        }
    )
    verification = {
        "status": "verified" if passed else "failed",
        "method": method,
        "verified": verified,
        "correct": correct,
        "verifier": verifier,
        "reference_hash": reference_hash,
        "result_hash": result_hash,
        "checked_at_slot": checked_at_slot,
    }
    out = copy.deepcopy(dict(receipt))
    out["verification"] = verification
    return out


# ---------------------------------------------------------------------------
# mock x402/PayAI facilitator + gateway
# ---------------------------------------------------------------------------
class PaymentGateway:
    """Mock x402/PayAI facilitator: challenges, settlement, idempotency, replay.

    Deterministic for a fixed ``seed``: challenge nonces/tx signatures are
    derived by hashing the seed and sequence numbers, never by randomness or
    wall-clock time.  ``current_slot`` is a mock finalized slot passed by the
    caller.
    """

    def __init__(
        self,
        pricing: PricingModel,
        pay_to: str,
        *,
        seed: str = "holoio-payments-mock-v1",
        asset: str = ASSET,
        network: str = NETWORK,
    ) -> None:
        if not isinstance(pricing, PricingModel):
            raise PaymentError("pricing: expected PricingModel")
        _require_nonempty_str(pay_to, "pay_to")
        _require_nonempty_str(seed, "seed")
        self.pricing = pricing
        self.pay_to = pay_to
        self.asset = asset
        self.network = network
        self.seed = seed
        self._seq = 0
        self._challenges: dict[str, Challenge] = {}
        self._consumed_challenges: set[str] = set()
        self._consumed_nonces: set[str] = set()
        self._used_tx_sigs: set[str] = set()
        self._settlements: dict[str, dict] = {}
        self._idem: dict[str, dict] = {}
        self._metrics = {
            "challenges_issued": 0,
            "payments_settled": 0,
            "idempotent_replays": 0,
            "rejected_replays": 0,
            "rejected_idempotency_conflicts": 0,
            "total_charged_sats": 0,
            "unique_payers": 0,
        }
        self._payers: set[str] = set()

    # -- challenge issuing --------------------------------------------------
    def create_challenge(
        self,
        *,
        resource: str,
        units: int,
        current_slot: int,
        ttl_slots: int = DEFAULT_TTL_SLOTS,
        description: str = "",
    ) -> Challenge:
        _require_nonempty_str(resource, "resource")
        _require_int(units, "units", min_value=0)
        _require_int(current_slot, "current_slot", min_value=0)
        _require_int(ttl_slots, "ttl_slots", min_value=0)
        expires_at_slot = int(current_slot) + int(ttl_slots)
        quote = make_quote(
            resource=resource,
            units=units,
            pricing=self.pricing,
            pay_to=self.pay_to,
            expires_at_slot=expires_at_slot,
            asset=self.asset,
            network=self.network,
        )
        self._seq += 1
        nonce = sha256_hex(
            canonical_json({"kind": "nonce", "seed": self.seed, "seq": self._seq, "quote_id": quote.quote_id})
        )
        challenge_id = sha256_hex(
            canonical_json(
                {
                    "kind": "challenge",
                    "seed": self.seed,
                    "seq": self._seq,
                    "quote_id": quote.quote_id,
                    "nonce": nonce,
                }
            )
        )
        challenge = Challenge(
            challenge_id=challenge_id,
            quote_id=quote.quote_id,
            nonce=nonce,
            resource=resource,
            units=units,
            amount_sats=quote.amount_sats,
            asset=quote.asset,
            network=quote.network,
            pay_to=quote.pay_to,
            scheme=SCHEME,
            x402_version=X402_VERSION,
            expires_at_slot=expires_at_slot,
            ttl_slots=ttl_slots,
            description=description,
        )
        self._challenges[challenge_id] = challenge
        self._metrics["challenges_issued"] += 1
        return challenge

    def get_challenge(self, challenge_id: str) -> Challenge:
        if challenge_id not in self._challenges:
            raise ChallengeError(f"unknown challenge {challenge_id!r}")
        return self._challenges[challenge_id]

    # -- client payment payload --------------------------------------------
    def mock_tx_sig(self, challenge_id: str, payer: str, idempotency_key: str) -> str:
        """Deterministic mock transaction signature (not a real chain tx)."""
        return sha256_hex(
            canonical_json(
                {
                    "kind": "mock-tx",
                    "seed": self.seed,
                    "challenge_id": challenge_id,
                    "payer": payer,
                    "idempotency_key": idempotency_key,
                }
            )
        )

    def make_payment(
        self,
        challenge: Challenge,
        *,
        payer: str,
        idempotency_key: str,
        tx_sig: str | None = None,
    ) -> PaymentPayload:
        if not isinstance(challenge, Challenge):
            raise ChallengeError("make_payment: challenge must be a Challenge")
        if challenge.challenge_id not in self._challenges:
            raise ChallengeError("make_payment: challenge was not issued by this gateway")
        _require_nonempty_str(payer, "payer")
        _require_nonempty_str(idempotency_key, "idempotency_key")
        if len(idempotency_key) > 200:
            raise PaymentError("idempotency_key: too long (max 200 chars)")
        if tx_sig is None:
            tx_sig = self.mock_tx_sig(challenge.challenge_id, payer, idempotency_key)
        elif not is_hex64(tx_sig):
            raise PaymentError("tx_sig: expected 64 lowercase hex chars")
        return PaymentPayload(
            x402_version=X402_VERSION,
            scheme=challenge.scheme,
            network=challenge.network,
            challenge_id=challenge.challenge_id,
            nonce=challenge.nonce,
            payer=payer,
            amount_sats=challenge.amount_sats,
            asset=challenge.asset,
            pay_to=challenge.pay_to,
            tx_sig=tx_sig,
            idempotency_key=idempotency_key,
        )

    # -- payload coercion / fingerprinting ---------------------------------
    @staticmethod
    def _coerce_payload(payload: PaymentPayload | Mapping[str, Any]) -> PaymentPayload:
        if isinstance(payload, PaymentPayload):
            return payload
        if not isinstance(payload, Mapping):
            raise PaymentVerificationError("payload: expected PaymentPayload or mapping")
        inner = payload.get("payload")
        if not isinstance(inner, Mapping):
            raise PaymentVerificationError("payload.payload: expected mapping")
        try:
            return PaymentPayload(
                x402_version=payload["x402_version"],
                scheme=payload["scheme"],
                network=payload["network"],
                challenge_id=inner["challenge_id"],
                nonce=inner["nonce"],
                payer=inner["payer"],
                amount_sats=inner["amount_sats"],
                asset=inner["asset"],
                pay_to=inner["pay_to"],
                tx_sig=inner["tx_sig"],
                idempotency_key=payload["idempotency_key"],
            )
        except KeyError as exc:
            raise PaymentVerificationError(f"payload missing field {exc}") from exc

    def _request_fingerprint(self, payload: PaymentPayload, route: RoutePolicy | None) -> str:
        route_fields = route.fingerprint_fields() if route is not None else None
        return hash_obj(
            {
                "x402_version": payload.x402_version,
                "scheme": payload.scheme,
                "network": payload.network,
                "challenge_id": payload.challenge_id,
                "nonce": payload.nonce,
                "payer": payload.payer,
                "amount_sats": payload.amount_sats,
                "asset": payload.asset,
                "pay_to": payload.pay_to,
                "tx_sig": payload.tx_sig,
                "route": route_fields,
            }
        )

    # -- settlement ---------------------------------------------------------
    def pay(
        self,
        payload: PaymentPayload | Mapping[str, Any],
        *,
        current_slot: int,
        route: RoutePolicy | None = None,
    ) -> dict:
        """Verify + settle one mock payment and return a three-field receipt.

        Order of checks matters: an idempotent retry (same key, same request)
        is answered from the settled record before replay checks, because its
        challenge nonce is already consumed.  Any other reuse of a consumed
        challenge nonce or tx_sig raises :class:`ReplayError` and is rejected
        without charging.  Validation failures never consume a challenge.
        """
        payload = self._coerce_payload(payload)
        _require_int(current_slot, "current_slot", min_value=0)
        idem = _require_nonempty_str(payload.idempotency_key, "idempotency_key")
        _require_nonempty_str(payload.payer, "payer")
        if route is not None and not isinstance(route, RoutePolicy):
            raise PaymentError("route: expected RoutePolicy or None")

        fingerprint = self._request_fingerprint(payload, route)

        # 1. idempotency: same key + same request -> replay stored receipt.
        if idem in self._idem:
            record = self._idem[idem]
            if record["fingerprint"] == fingerprint:
                self._metrics["idempotent_replays"] += 1
                return copy.deepcopy(record["receipt"])
            self._metrics["rejected_idempotency_conflicts"] += 1
            raise IdempotencyConflict(
                f"idempotency_key {idem!r} already used for a different request"
            )

        # 2. envelope validation.
        if payload.x402_version != X402_VERSION:
            raise PaymentVerificationError(f"x402_version: expected {X402_VERSION}")
        if payload.scheme != SCHEME:
            raise PaymentVerificationError(f"scheme: expected {SCHEME!r}")
        if payload.network != self.network:
            raise PaymentVerificationError(f"network: expected {self.network!r}")
        if not is_hex64(payload.tx_sig):
            raise PaymentVerificationError("tx_sig: expected 64 lowercase hex chars")

        # 3. challenge lookup + field agreement.
        challenge = self._challenges.get(payload.challenge_id)
        if challenge is None:
            raise ChallengeError(f"unknown challenge {payload.challenge_id!r}")
        if payload.nonce != challenge.nonce:
            raise PaymentVerificationError("nonce does not match challenge")
        if payload.pay_to != challenge.pay_to:
            raise PaymentVerificationError("pay_to does not match challenge")
        if payload.asset != challenge.asset:
            raise PaymentVerificationError("asset does not match challenge")
        if not is_int(payload.amount_sats) or payload.amount_sats != challenge.amount_sats:
            raise PaymentVerificationError(
                f"amount_sats {payload.amount_sats!r} != required {challenge.amount_sats}"
            )

        # 4. expiry against the mock finalized slot (not wall clock).
        if current_slot > challenge.expires_at_slot:
            raise ChallengeExpired(
                f"challenge expired at slot {challenge.expires_at_slot}, paid at {current_slot}"
            )

        # 5. replay protection: nonce/challenge and tx_sig are single-use.
        if payload.challenge_id in self._consumed_challenges or payload.nonce in self._consumed_nonces:
            self._metrics["rejected_replays"] += 1
            raise ReplayError("challenge nonce replay: challenge already consumed")
        if payload.tx_sig in self._used_tx_sigs:
            self._metrics["rejected_replays"] += 1
            raise ReplayError("tx_sig replay: transaction already settled")

        # 6. routing/split (computed before state mutation so a split error
        #    does not consume the challenge).
        split_result: SplitResult | None = None
        if route is not None:
            split_result = split_payment(
                challenge.amount_sats,
                route.routed_weights,
                lineage=route.lineage,
                royalty_bps=route.royalty_bps,
                max_total_royalty_bps=route.max_total_royalty_bps,
                per_expert_caps=route.per_expert_caps,
                treasury_account=route.treasury_account,
            )

        # 7. settle.
        manifest_slot = (
            int(route.manifest_slot)
            if route is not None and route.manifest_slot is not None
            else int(current_slot)
        )
        payment = {
            "payer": payload.payer,
            "pay_to": challenge.pay_to,
            "amount_sats": challenge.amount_sats,
            "asset": challenge.asset,
            "network": challenge.network,
            "scheme": challenge.scheme,
            "quote_id": challenge.quote_id,
            "challenge_id": challenge.challenge_id,
            "nonce": challenge.nonce,
            "tx_sig": payload.tx_sig,
            "idempotency_key": idem,
            "resource": challenge.resource,
            "units": challenge.units,
            "expires_at_slot": challenge.expires_at_slot,
            "split": split_result.to_dict() if split_result is not None else None,
        }
        slot = {
            "slot": int(current_slot),
            "manifest_slot": manifest_slot,
            "f_version": route.f_version if route is not None else DEFAULT_F_VERSION,
            "expert_id": route.expert_id if route is not None else None,
        }
        receipt = make_receipt(payment, slot, pending_verification())

        self._consumed_challenges.add(challenge.challenge_id)
        self._consumed_nonces.add(challenge.nonce)
        self._used_tx_sigs.add(payload.tx_sig)
        self._settlements[receipt["receipt_id"]] = copy.deepcopy(receipt)
        self._idem[idem] = {"fingerprint": fingerprint, "receipt": copy.deepcopy(receipt)}
        self._metrics["payments_settled"] += 1
        self._metrics["total_charged_sats"] += int(challenge.amount_sats)
        if payload.payer not in self._payers:
            self._payers.add(payload.payer)
            self._metrics["unique_payers"] = len(self._payers)
        return copy.deepcopy(receipt)

    # -- observability ------------------------------------------------------
    def stats(self) -> dict:
        total_challenges = self._metrics["challenges_issued"]
        return {**self._metrics, "challenges_issued": total_challenges}

    def settled_receipts(self) -> list[dict]:
        return [copy.deepcopy(r) for r in self._settlements.values()]


# ---------------------------------------------------------------------------
# hard separation: demand records vs. verification-only trust/training
# ---------------------------------------------------------------------------
class TrustLedger:
    """Trust EMA where verification is the only mutator.

    Mirrors the receipt worker's ledger contract: ``apply_payment`` exists only
    to raise, documenting that paid volume can never touch trust.
    """

    def __init__(
        self,
        expert_ids: Iterable[str],
        *,
        alpha: float = TRUST_ALPHA_DEFAULT,
        bootstrap: float = TRUST_BOOTSTRAP_DEFAULT,
        decay_per_epoch: float = TRUST_DECAY_DEFAULT,
    ) -> None:
        expert_ids = list(expert_ids)
        if not expert_ids:
            raise PaymentError("TrustLedger: at least one expert id required")
        if not (0.0 < alpha <= 1.0):
            raise PaymentError("alpha must be in (0, 1]")
        if not (0.0 <= bootstrap <= 1.0):
            raise PaymentError("bootstrap must be in [0, 1]")
        if not (0.0 <= decay_per_epoch <= 1.0):
            raise PaymentError("decay_per_epoch must be in [0, 1]")
        self.expert_ids = expert_ids
        self.alpha = float(alpha)
        self.bootstrap = float(bootstrap)
        self.decay_per_epoch = float(decay_per_epoch)
        self.trust: dict[str, float] = {e: float(bootstrap) for e in expert_ids}
        self.last_epoch: dict[str, int] = {e: 0 for e in expert_ids}
        self.events: list[dict] = []

    def decay_to(self, expert_id: str, epoch: int) -> float:
        if expert_id not in self.trust:
            raise KeyError(f"unknown expert {expert_id!r}")
        dt = max(0, int(epoch) - self.last_epoch[expert_id])
        if dt > 0:
            self.trust[expert_id] *= self.decay_per_epoch ** dt
            self.last_epoch[expert_id] = int(epoch)
        return self.trust[expert_id]

    def apply_verification(self, expert_id: str, verified_correct: bool,
                           epoch: int = 0, receipt_id: str | None = None) -> float:
        """EMA of verified-correct results.  Never takes a payment argument."""
        if expert_id not in self.trust:
            raise KeyError(f"unknown expert {expert_id!r}")
        self.decay_to(expert_id, epoch)
        observation = 1.0 if verified_correct else 0.0
        before = self.trust[expert_id]
        self.trust[expert_id] = self.alpha * observation + (1.0 - self.alpha) * before
        self.events.append(
            {
                "expert_id": expert_id,
                "epoch": int(epoch),
                "verified_correct": bool(verified_correct),
                "observation": observation,
                "trust_before": before,
                "trust_after": self.trust[expert_id],
                "receipt_id": receipt_id,
            }
        )
        return self.trust[expert_id]

    def apply_payment(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError(
            "payment is a demand signal only and cannot modify the trust ledger"
        )

    def snapshot(self) -> dict[str, float]:
        return {e: float(self.trust[e]) for e in self.expert_ids}


class SeparationLedger:
    """Records demand (payments) and truth (verifications) in separate lanes.

    * :meth:`record_payment` reads only ``receipt['payment']`` and updates only
      demand statistics (paid sats, call counts, per-expert demand).  It never
      touches trust or the training set.
    * :meth:`apply_verification` reads only ``receipt['verification']`` plus
      the non-payment ``receipt['slot']['expert_id']`` and is the only code
      path that updates trust and the training set.
    * :meth:`training_eligible` / :func:`select_training` read only the
      verification field.
    """

    def __init__(
        self,
        expert_ids: Iterable[str],
        *,
        alpha: float = TRUST_ALPHA_DEFAULT,
        bootstrap: float = TRUST_BOOTSTRAP_DEFAULT,
        decay_per_epoch: float = TRUST_DECAY_DEFAULT,
    ) -> None:
        self.trust_ledger = TrustLedger(
            expert_ids, alpha=alpha, bootstrap=bootstrap, decay_per_epoch=decay_per_epoch
        )
        self.payment_records: list[dict] = []
        self._payment_seen: set[str] = set()
        self.demand_by_expert: dict[str, int] = {}
        self.demand_total_sats = 0
        self.verification_events: list[dict] = []
        self._verification_seen: dict[str, dict] = {}
        self.training_set: list[dict] = []
        self.rejected_verifications: list[dict] = []

    # -- demand lane (payment fields only) ---------------------------------
    def record_payment(self, receipt: Mapping[str, Any]) -> dict:
        if not isinstance(receipt, Mapping) or "payment" not in receipt:
            raise PaymentError("record_payment: receipt has no payment field")
        rid = receipt.get("receipt_id")
        if not isinstance(rid, str) or not rid:
            raise PaymentError("record_payment: receipt_id required")
        trust_before = self.trust_ledger.snapshot()
        training_before = len(self.training_set)
        if rid in self._payment_seen:
            return {
                "recorded": False,
                "duplicate_idempotent_replay": True,
                "receipt_id": rid,
                "trust_changed": False,
                "training_changed": False,
            }
        payment = receipt["payment"]
        amount = payment.get("amount_sats")
        if not is_int(amount) or amount < 0:
            raise PaymentError("record_payment: payment.amount_sats must be a non-negative integer")
        # Slot expert id is a routing label, not payment data; keep demand
        # attribution separate from trust.
        slot = receipt.get("slot") if isinstance(receipt.get("slot"), Mapping) else {}
        expert_id = slot.get("expert_id")
        record = {
            "receipt_id": rid,
            "payer": payment.get("payer"),
            "amount_sats": int(amount),
            "asset": payment.get("asset"),
            "expert_id": expert_id,
            "idempotency_key": payment.get("idempotency_key"),
            "quote_id": payment.get("quote_id"),
        }
        self._payment_seen.add(rid)
        self.payment_records.append(record)
        self.demand_total_sats += int(amount)
        if isinstance(expert_id, str) and expert_id:
            self.demand_by_expert[expert_id] = self.demand_by_expert.get(expert_id, 0) + int(amount)
        if self.trust_ledger.snapshot() != trust_before or len(self.training_set) != training_before:
            raise AssertionError("payment path mutated trust/training (bug)")
        return {
            "recorded": True,
            "duplicate_idempotent_replay": False,
            "receipt_id": rid,
            "amount_sats": int(amount),
            "trust_changed": False,
            "training_changed": False,
        }

    # -- truth lane (verification fields only) -----------------------------
    def apply_verification(self, receipt: Mapping[str, Any], epoch: int = 0) -> dict:
        """Apply one receipt's verification outcome.  Payment is never read."""
        if not isinstance(receipt, Mapping) or "verification" not in receipt or "slot" not in receipt:
            raise VerificationRecordError("apply_verification: receipt needs verification and slot fields")
        rid = receipt.get("receipt_id")
        if not isinstance(rid, str) or not rid:
            raise VerificationRecordError("apply_verification: receipt_id required")
        if rid in self._verification_seen:
            return {
                **copy.deepcopy(self._verification_seen[rid]),
                "applied": False,
                "duplicate": True,
            }
        verification = receipt["verification"]
        slot = receipt["slot"]
        if not isinstance(slot, Mapping):
            raise VerificationRecordError("apply_verification: slot must be a mapping")
        expert_id = slot.get("expert_id")
        if not isinstance(expert_id, str) or expert_id not in self.trust_ledger.trust:
            raise VerificationRecordError(f"apply_verification: unknown expert {expert_id!r}")
        if not isinstance(verification, Mapping):
            raise VerificationRecordError("apply_verification: verification must be a mapping")

        passed = verification_passed(verification)
        before = self.trust_ledger.snapshot()[expert_id]
        after = self.trust_ledger.apply_verification(expert_id, passed, epoch=epoch, receipt_id=rid)
        event = {
            "applied": True,
            "duplicate": False,
            "receipt_id": rid,
            "expert_id": expert_id,
            "epoch": int(epoch),
            "passed": passed,
            "trust_before": before,
            "trust_after": after,
            "trust_delta": after - before,
            "verifier": verification.get("verifier"),
            "method": verification.get("method"),
            "reference_hash": verification.get("reference_hash"),
            "result_hash": verification.get("result_hash"),
            "checked_at_slot": verification.get("checked_at_slot"),
        }
        self._verification_seen[rid] = event
        self.verification_events.append(copy.deepcopy(event))
        if passed:
            self.training_set.append(
                {
                    "receipt_id": rid,
                    "expert_id": expert_id,
                    "verifier": verification.get("verifier"),
                    "method": verification.get("method"),
                    "result_hash": verification.get("result_hash"),
                }
            )
        else:
            self.rejected_verifications.append(
                {
                    "receipt_id": rid,
                    "expert_id": expert_id,
                    "reason": "verification_not_passed",
                    "verified": verification.get("verified"),
                    "correct": verification.get("correct"),
                }
            )
        return event

    @staticmethod
    def training_eligible(receipt: Mapping[str, Any]) -> bool:
        return training_eligible(receipt)

    @staticmethod
    def select_training(receipts: Iterable[Mapping[str, Any]]) -> list[str]:
        return select_training(receipts)

    # -- snapshots ---------------------------------------------------------
    def trust_snapshot(self) -> dict[str, float]:
        return self.trust_ledger.snapshot()

    def training_receipt_ids(self) -> list[str]:
        return [entry["receipt_id"] for entry in self.training_set]

    def demand_snapshot(self) -> dict:
        return {
            "call_count": len(self.payment_records),
            "total_sats": int(self.demand_total_sats),
            "by_expert_sats": dict(self.demand_by_expert),
        }


# ---------------------------------------------------------------------------
# scenario simulation: 2 experts + lineage + 1 bad receipt
# ---------------------------------------------------------------------------
def _verification_outcome(receipt: dict, *, verified: bool, correct: bool, verifier: str,
                          reference_hash: str, result_hash: str, checked_at_slot: int,
                          method: str = "reference_replay") -> dict:
    return attach_verification(
        receipt,
        verified=verified,
        correct=correct,
        verifier=verifier,
        method=method,
        reference_hash=reference_hash,
        result_hash=result_hash,
        checked_at_slot=checked_at_slot,
    )


def _mutate_payment(receipt: Mapping[str, Any], *, amount_sats: int, payer: str) -> dict:
    out = copy.deepcopy(dict(receipt))
    out["payment"]["amount_sats"] = int(amount_sats)
    out["payment"]["payer"] = payer
    return out


def run_scenario() -> dict:
    """Deterministic demo scenario (writes no files; see scripts/payments_demo.py).

    Two routed experts (``exp-b`` and ``exp-a``) with lineage
    ``exp-b -> exp-a -> owner-root`` and edge royalties 600 bps / 250 bps under
    an 800 bps chain cap.  Three paid calls:

    1. a good call split 7:3 with a remainder and a capped second-hop royalty;
    2. an idempotent retry of call 1 (same key -> same receipt, one charge);
    3. a capped call split 1:1 where ``exp-a``'s total hits a 500-sat cap and
       the overflow goes to treasury;
    4. one paid-but-wrong receipt (6,000,050 sats, verification failed) that
       counts as demand only: never enters training and never raises trust.

    Also exercises nonce replay, tx replay, expired challenge and idempotency
    conflict rejections, and a payment-mutation probe proving trust and
    training selection are identical when every payment amount is replaced by
    a huge value.
    """
    pricing = PricingModel(
        base_fee_sats=50,
        sats_per_unit=3,
        min_amount_sats=50,
        max_amount_sats=10_000_000_000,
    )
    pay_to = "payai-mock:holoio-swarm"
    seed = "w16-payment-split-demo-v1"
    gateway = PaymentGateway(pricing, pay_to, seed=seed, asset=ASSET, network=NETWORK)

    lineage = {"exp-b": "exp-a", "exp-a": "owner-root", "owner-root": None}
    royalty_bps = {"exp-b": 600, "exp-a": 250}
    max_total_royalty_bps = 800
    experts = ["exp-a", "exp-b"]
    f_version = DEFAULT_F_VERSION
    manifest_slot = 1150

    def route(expert_id: str, weights: dict, caps: dict | None = None) -> RoutePolicy:
        return RoutePolicy(
            expert_id=expert_id,
            routed_weights=weights,
            lineage=lineage,
            royalty_bps=royalty_bps,
            max_total_royalty_bps=max_total_royalty_bps,
            per_expert_caps=caps or {},
            manifest_slot=manifest_slot,
            f_version=f_version,
        )

    # -- call 1: good call, 7:3 split, remainder + chain-capped royalty -----
    ch1 = gateway.create_challenge(
        resource="holo://experts/exp-b/infer",
        units=333,
        current_slot=1200,
        ttl_slots=150,
        description="w16 demo good call 1",
    )
    quote1_repro = make_quote(
        resource=ch1.resource,
        units=ch1.units,
        pricing=pricing,
        pay_to=pay_to,
        expires_at_slot=ch1.expires_at_slot,
        asset=ch1.asset,
        network=ch1.network,
    )
    payload1 = gateway.make_payment(ch1, payer="payer:alice", idempotency_key="idem-call-1")
    route1 = route("exp-b", {"exp-b": 7, "exp-a": 3})
    r1 = gateway.pay(payload1, current_slot=1210, route=route1)

    # -- idempotent retry of call 1: same key, same request ----------------
    stats_before_retry = gateway.stats()
    r1_retry = gateway.pay(payload1, current_slot=1211, route=route1)
    stats_after_retry = gateway.stats()

    # -- rejected: same idempotency key, different request ------------------
    ch_conflict = gateway.create_challenge(
        resource="holo://experts/exp-b/infer",
        units=400,
        current_slot=1200,
        ttl_slots=150,
        description="w16 demo idempotency conflict attempt",
    )
    payload_conflict = gateway.make_payment(ch_conflict, payer="payer:alice", idempotency_key="idem-call-1")
    conflict_attempt = {"rejected": False, "error": None, "message": None}
    try:
        gateway.pay(payload_conflict, current_slot=1212, route=route1)
        conflict_attempt["rejected"] = True  # should not reach here; flagged below
    except IdempotencyConflict as exc:
        conflict_attempt = {"rejected": True, "error": "IdempotencyConflict", "message": str(exc)}

    # -- rejected: replay of the consumed challenge nonce, new idem key ----
    payload_replay_nonce = gateway.make_payment(
        ch1, payer="payer:mallory", idempotency_key="idem-replay-nonce"
    )
    nonce_replay_attempt = {"rejected": False, "error": None, "message": None}
    try:
        gateway.pay(payload_replay_nonce, current_slot=1213, route=route1)
    except ReplayError as exc:
        nonce_replay_attempt = {"rejected": True, "error": "ReplayError", "message": str(exc)}

    # -- rejected: replay of a settled tx_sig on a fresh challenge ---------
    ch_tx_replay = gateway.create_challenge(
        resource="holo://experts/exp-a/infer",
        units=10,
        current_slot=1220,
        ttl_slots=50,
        description="w16 demo tx replay attempt",
    )
    payload_replay_tx = gateway.make_payment(
        ch_tx_replay,
        payer="payer:mallory",
        idempotency_key="idem-replay-tx",
        tx_sig=r1["payment"]["tx_sig"],
    )
    route_tx_replay = route("exp-a", {"exp-a": 1})
    tx_replay_attempt = {"rejected": False, "error": None, "message": None}
    try:
        gateway.pay(payload_replay_tx, current_slot=1230, route=route_tx_replay)
    except ReplayError as exc:
        tx_replay_attempt = {"rejected": True, "error": "ReplayError", "message": str(exc)}

    # -- rejected: expired challenge (mock slots, not wall clock) ----------
    ch_expired = gateway.create_challenge(
        resource="holo://experts/exp-a/infer",
        units=10,
        current_slot=1200,
        ttl_slots=10,
        description="w16 demo expired challenge",
    )
    payload_expired = gateway.make_payment(
        ch_expired, payer="payer:mallory", idempotency_key="idem-expired"
    )
    expired_attempt = {"rejected": False, "error": None, "message": None}
    try:
        gateway.pay(payload_expired, current_slot=1250, route=route("exp-a", {"exp-a": 1}))
    except ChallengeExpired as exc:
        expired_attempt = {"rejected": True, "error": "ChallengeExpired", "message": str(exc)}

    # -- call 2: good call with per-expert cap on exp-a ---------------------
    ch2 = gateway.create_challenge(
        resource="holo://experts/exp-a/infer",
        units=1000,
        current_slot=1300,
        ttl_slots=150,
        description="w16 demo good call 2 (capped)",
    )
    payload2 = gateway.make_payment(ch2, payer="payer:bob", idempotency_key="idem-call-2")
    route2 = route("exp-a", {"exp-b": 1, "exp-a": 1}, caps={"exp-a": 500})
    r2 = gateway.pay(payload2, current_slot=1310, route=route2)

    # -- call 3: paid-but-wrong (huge payment, failed verification) ---------
    ch3 = gateway.create_challenge(
        resource="holo://experts/exp-b/infer",
        units=2_000_000,
        current_slot=1400,
        ttl_slots=150,
        description="w16 demo paid-but-wrong receipt",
    )
    payload3 = gateway.make_payment(ch3, payer="payer:carol", idempotency_key="idem-call-bad")
    route3 = route("exp-b", {"exp-b": 1})
    r3 = gateway.pay(payload3, current_slot=1410, route=route3)

    # -- attach verifications (separate field, receipt id unchanged) --------
    good_hash_1 = sha256_hex("reference:call-1-expected-output")
    good_hash_2 = sha256_hex("reference:call-2-expected-output")
    bad_reference_hash = sha256_hex("reference:call-bad-expected-output")
    bad_result_hash = sha256_hex("model:call-bad-wrong-output")

    r1_verified = _verification_outcome(
        r1, verified=True, correct=True, verifier="verifier-1",
        reference_hash=good_hash_1, result_hash=good_hash_1, checked_at_slot=1412,
    )
    r2_verified = _verification_outcome(
        r2, verified=True, correct=True, verifier="verifier-1",
        reference_hash=good_hash_2, result_hash=good_hash_2, checked_at_slot=1413,
    )
    r3_verified = _verification_outcome(
        r3, verified=False, correct=False, verifier="verifier-1",
        reference_hash=bad_reference_hash, result_hash=bad_result_hash, checked_at_slot=1414,
    )

    # -- separation ledger: payments first, verifications second ------------
    ledger = SeparationLedger(experts, alpha=0.5, bootstrap=0.5)
    initial_trust = ledger.trust_snapshot()
    payment_phase = [ledger.record_payment(r) for r in (r1, r2, r3)]
    retry_payment_phase = ledger.record_payment(r1_retry)
    after_payments_trust = ledger.trust_snapshot()
    training_after_payments = ledger.training_receipt_ids()

    ev1 = ledger.apply_verification(r1_verified, epoch=1210)
    ev2 = ledger.apply_verification(r2_verified, epoch=1310)
    ev3 = ledger.apply_verification(r3_verified, epoch=1410)
    ev1_duplicate = ledger.apply_verification(r1_verified, epoch=1210)
    final_trust = ledger.trust_snapshot()
    final_training_ids = ledger.training_receipt_ids()

    # -- payment-mutation probe: identical verification outcome regardless --
    #    of payment contents (same verification, huge mutated payment).
    probe_a = SeparationLedger(experts, alpha=0.5, bootstrap=0.5)
    probe_b = SeparationLedger(experts, alpha=0.5, bootstrap=0.5)
    probe_receipts = [r1_verified, r2_verified, r3_verified]
    for rc in probe_receipts:
        probe_a.record_payment(rc)
        probe_b.record_payment(_mutate_payment(rc, amount_sats=999_999_999_999, payer="payer:whale"))
    for rc in probe_receipts:
        probe_a.apply_verification(rc, epoch=1420)
        probe_b.apply_verification(
            _mutate_payment(rc, amount_sats=999_999_999_999, payer="payer:whale"), epoch=1420
        )
    probe_a_trust = probe_a.trust_snapshot()
    probe_b_trust = probe_b.trust_snapshot()

    # training selection without payment field at all
    no_payment_good = {
        "receipt_id": r1_verified["receipt_id"],
        "verification": copy.deepcopy(r1_verified["verification"]),
    }
    no_payment_bad = {
        "receipt_id": r3_verified["receipt_id"],
        "verification": copy.deepcopy(r3_verified["verification"]),
    }

    # -- checks -------------------------------------------------------------
    splits = {"call-1": r1["payment"]["split"], "call-2": r2["payment"]["split"],
              "call-bad": r3["payment"]["split"]}
    all_payouts_int = all(
        is_int(v) for s in splits.values() for v in s["payouts"].values()
    )
    split_conservation = {
        name: s["total_payout_sats"] == s["amount_sats"] and s["conserved"]
        for name, s in splits.items()
    }
    chain_cap_ok = all(
        sum(hop["effective_bps"] for hop in chain) <= max_total_royalty_bps
        for split in splits.values()
        for chain in split["chains"].values()
    )
    bad_chain = splits["call-1"]["chains"]["exp-b"]
    chain_cap_demonstrated = (
        sum(hop["requested_bps"] for hop in bad_chain) == 850
        and sum(hop["effective_bps"] for hop in bad_chain) == 800
        and bad_chain[-1]["effective_bps"] == 200
        and bad_chain[-1]["capped"] is True
    )
    exp_a_cap = splits["call-2"]["payouts"]["exp-a"]
    cap_ok = (
        exp_a_cap == 500
        and splits["call-2"]["cap_overflow_sats"] == 1078
        and splits["call-2"]["treasury_sats"] == 1078
    )

    good_deltas = {ev1["expert_id"]: ev1["trust_delta"], ev2["expert_id"]: ev2["trust_delta"]}
    bad_not_training = r3["receipt_id"] not in final_training_ids and not training_eligible(r3_verified)
    bad_did_not_raise_trust = ev3["trust_delta"] < 0.0 and final_trust["exp-b"] < initial_trust["exp-b"]
    payments_not_trust = (
        after_payments_trust == initial_trust
        and training_after_payments == []
        and all(
            p["recorded"] is True and p["trust_changed"] is False and p["training_changed"] is False
            for p in payment_phase
        )
        and retry_payment_phase["recorded"] is False
        and retry_payment_phase["duplicate_idempotent_replay"] is True
    )
    verification_only = (
        ev1["passed"] is True and ev2["passed"] is True and ev3["passed"] is False
        and ev1["trust_after"] > ev1["trust_before"]
        and ev2["trust_after"] > ev2["trust_before"]
        and ev3["trust_after"] < ev3["trust_before"]
        and ev1_duplicate["applied"] is False
        and final_training_ids == [r1["receipt_id"], r2["receipt_id"]]
    )
    payment_mutation_identical = (
        probe_a_trust == probe_b_trust
        and probe_a.training_receipt_ids() == probe_b.training_receipt_ids()
        and probe_a.demand_snapshot()["total_sats"] != probe_b.demand_snapshot()["total_sats"]
    )
    selection_ignores_payment = (
        training_eligible(no_payment_good) is True
        and training_eligible(no_payment_bad) is False
        and select_training([no_payment_good, no_payment_bad]) == [r1_verified["receipt_id"]]
    )
    idempotency_ok = (
        r1_retry == r1
        and r1_retry["receipt_id"] == r1["receipt_id"]
        and stats_after_retry["payments_settled"] == stats_before_retry["payments_settled"]
        and stats_after_retry["idempotent_replays"] == 1
        and stats_after_retry["total_charged_sats"] == stats_before_retry["total_charged_sats"]
    )
    replay_ok = (
        nonce_replay_attempt["rejected"] and nonce_replay_attempt["error"] == "ReplayError"
        and tx_replay_attempt["rejected"] and tx_replay_attempt["error"] == "ReplayError"
        and conflict_attempt["rejected"] and conflict_attempt["error"] == "IdempotencyConflict"
        and expired_attempt["rejected"] and expired_attempt["error"] == "ChallengeExpired"
    )
    stats = gateway.stats()
    expected_total_charged = (
        splits["call-1"]["amount_sats"] + splits["call-2"]["amount_sats"] + splits["call-bad"]["amount_sats"]
    )
    charge_ok = (
        stats["payments_settled"] == 3
        and stats["total_charged_sats"] == expected_total_charged
        and stats["rejected_replays"] == 2
        and stats["rejected_idempotency_conflicts"] == 1
    )
    quote_ok = (
        quote1_repro.quote_id == ch1.quote_id
        and quote1_repro.amount_sats == ch1.amount_sats == 1049
        and pricing.quote_amount(333) == 1049
        and pricing.quote_amount(1000) == 3050
        and pricing.quote_amount(2_000_000) == 6_000_050
    )
    receipt_shape_ok = all(
        set(rc.keys()) == set(PAYMENT_RECEIPT_TOP_KEYS)
        and rc["verification"]["status"] == "pending"
        and rc["slot"]["slot"] == slot
        for rc, slot in ((r1, 1210), (r2, 1310), (r3, 1410))
    ) and (
        r1_verified["receipt_id"] == r1["receipt_id"]
        and r1_verified["payment"] == r1["payment"]
        and r1_verified["slot"] == r1["slot"]
        and r1_verified["verification"]["status"] == "verified"
    )
    slot_pinning_ok = all(
        rc["slot"]["manifest_slot"] == manifest_slot and rc["slot"]["f_version"] == f_version
        for rc in (r1, r2, r3)
    )

    checks = {
        "deterministic_integer_quote": quote_ok,
        "split_sum_conservation": all(split_conservation.values()),
        "split_integer_only": all_payouts_int,
        "remainder_handled": splits["call-1"]["remainder_sats"] == 1
        and splits["call-1"]["remainder_recipients"] == ["exp-a"],
        "royalty_chain_cap_enforced": chain_cap_ok and chain_cap_demonstrated,
        "per_expert_cap_enforced": cap_ok,
        "idempotent_retry_single_charge": idempotency_ok,
        "replay_and_conflict_rejected": replay_ok,
        "charges_accounted": charge_ok,
        "receipt_three_separate_fields": receipt_shape_ok,
        "slot_pinned_to_manifest": slot_pinning_ok,
        "payment_never_mutates_trust": payments_not_trust,
        "trust_only_from_verification": verification_only,
        "bad_receipt_not_training_eligible": bad_not_training,
        "bad_receipt_never_raises_trust": bad_did_not_raise_trust,
        "payment_mutation_probe_identical": payment_mutation_identical,
        "training_selection_ignores_payment": selection_ignores_payment,
    }
    if not all(checks.values()):
        failed = [k for k, v in checks.items() if not v]
        raise AssertionError(f"scenario checks failed: {failed}")

    return {
        "schema": DEMO_SCHEMA_VERSION,
        "deterministic": True,
        "params": {
            "pricing": {
                "base_fee_sats": pricing.base_fee_sats,
                "sats_per_unit": pricing.sats_per_unit,
                "min_amount_sats": pricing.min_amount_sats,
                "max_amount_sats": pricing.max_amount_sats,
                "asset": ASSET,
                "network": NETWORK,
                "pay_to": pay_to,
            },
            "gateway_seed": seed,
            "experts": experts,
            "lineage": lineage,
            "royalty_bps": royalty_bps,
            "max_total_royalty_bps": max_total_royalty_bps,
            "per_expert_caps_call2": {"exp-a": 500},
            "manifest_slot": manifest_slot,
            "f_version": f_version,
            "trust_alpha": 0.5,
            "trust_bootstrap": 0.5,
        },
        "challenges": {
            "call-1": ch1.to_dict(),
            "call-2": ch2.to_dict(),
            "call-bad": ch3.to_dict(),
            "conflict-attempt": ch_conflict.to_dict(),
            "tx-replay-attempt": ch_tx_replay.to_dict(),
            "expired-attempt": ch_expired.to_dict(),
        },
        "quotes": {
            "call-1": quote1_repro.to_dict(),
            "deterministic_quote_id_matches_challenge": quote1_repro.quote_id == ch1.quote_id,
        },
        "calls": {
            "call-1": {
                "payload": payload1.to_dict(),
                "receipt": r1,
                "split": splits["call-1"],
                "verified_receipt": r1_verified,
            },
            "call-2": {
                "payload": payload2.to_dict(),
                "receipt": r2,
                "split": splits["call-2"],
                "verified_receipt": r2_verified,
            },
            "call-bad": {
                "payload": payload3.to_dict(),
                "receipt": r3,
                "split": splits["call-bad"],
                "verified_receipt": r3_verified,
            },
        },
        "idempotency": {
            "idempotency_key": "idem-call-1",
            "first_receipt_id": r1["receipt_id"],
            "retry_receipt_id": r1_retry["receipt_id"],
            "same_receipt": r1_retry == r1,
            "payments_settled_before_retry": stats_before_retry["payments_settled"],
            "payments_settled_after_retry": stats_after_retry["payments_settled"],
            "idempotent_replays": stats_after_retry["idempotent_replays"],
            "total_charged_before_retry_sats": stats_before_retry["total_charged_sats"],
            "total_charged_after_retry_sats": stats_after_retry["total_charged_sats"],
        },
        "rejections": {
            "nonce_replay": nonce_replay_attempt,
            "tx_replay": tx_replay_attempt,
            "idempotency_conflict": conflict_attempt,
            "expired_challenge": expired_attempt,
        },
        "splits": {
            "call-1": splits["call-1"],
            "call-2": splits["call-2"],
            "call-bad": splits["call-bad"],
            "conservation": split_conservation,
            "chain_cap_demonstration": {
                "routed_expert": "exp-b",
                "chain": list(bad_chain),
                "requested_total_bps": sum(hop["requested_bps"] for hop in bad_chain),
                "effective_total_bps": sum(hop["effective_bps"] for hop in bad_chain),
                "cap_bps": max_total_royalty_bps,
            },
            "cap_demonstration": {
                "account": "exp-a",
                "cap_sats": 500,
                "requested_sats": 500 + splits["call-2"]["cap_overflow_sats"],
                "paid_sats": exp_a_cap,
                "overflow_to_treasury_sats": splits["call-2"]["cap_overflow_sats"],
            },
        },
        "gateway_stats": stats,
        "trust_separation": {
            "initial_trust": initial_trust,
            "after_payments_only": {
                "trust": after_payments_trust,
                "training_receipt_ids": training_after_payments,
                "payment_records": payment_phase + [retry_payment_phase],
            },
            "verification_events": [ev1, ev2, ev3],
            "duplicate_verification_event": ev1_duplicate,
            "final_trust": final_trust,
            "final_training_receipt_ids": final_training_ids,
            "rejected_verifications": ledger.rejected_verifications,
            "bad_receipt": {
                "receipt_id": r3["receipt_id"],
                "expert_id": "exp-b",
                "paid_sats": r3["payment"]["amount_sats"],
                "verification": r3_verified["verification"],
                "trust_before": ev3["trust_before"],
                "trust_after": ev3["trust_after"],
                "trust_delta": ev3["trust_delta"],
                "in_training_set": r3["receipt_id"] in final_training_ids,
                "training_eligible": training_eligible(r3_verified),
            },
            "good_receipt_trust_deltas": good_deltas,
            "payment_mutation_probe": {
                "original_trust": probe_a_trust,
                "mutated_payment_trust": probe_b_trust,
                "trust_identical": probe_a_trust == probe_b_trust,
                "training_identical": probe_a.training_receipt_ids() == probe_b.training_receipt_ids(),
                "original_demand_sats": probe_a.demand_snapshot()["total_sats"],
                "mutated_demand_sats": probe_b.demand_snapshot()["total_sats"],
            },
            "demand": {
                "total_paid_sats": ledger.demand_snapshot()["total_sats"],
                "by_expert_sats": ledger.demand_snapshot()["by_expert_sats"],
                "call_count": ledger.demand_snapshot()["call_count"],
                "bad_receipt_share_bps": (r3["payment"]["amount_sats"] * BPS_DENOMINATOR)
                // ledger.demand_snapshot()["total_sats"],
                "training_eligible_count": len(final_training_ids),
            },
            "training_selection_without_payment": {
                "good_selected": training_eligible(no_payment_good),
                "bad_selected": training_eligible(no_payment_bad),
                "selected_ids": select_training([no_payment_good, no_payment_bad]),
            },
        },
        "checks": checks,
        "summary": {
            "all_checks_pass": all(checks.values()),
            "experts": experts,
            "calls_settled": stats["payments_settled"],
            "total_paid_sats": ledger.demand_snapshot()["total_sats"],
            "bad_receipt_paid_sats": r3["payment"]["amount_sats"],
            "training_receipt_count": len(final_training_ids),
            "bad_receipt_in_training": r3["receipt_id"] in final_training_ids,
            "final_trust": final_trust,
            "treasury_sats_call_2": splits["call-2"]["treasury_sats"],
            "royalty_chain_capped_from_bps": 850,
            "royalty_chain_capped_to_bps": 800,
        },
    }


__all__ = [
    "RECEIPT_SCHEMA_VERSION",
    "DEMO_SCHEMA_VERSION",
    "X402_VERSION",
    "SCHEME",
    "NETWORK",
    "ASSET",
    "BPS_DENOMINATOR",
    "DEFAULT_MAX_TOTAL_ROYALTY_BPS",
    "DEFAULT_TTL_SLOTS",
    "DEFAULT_TREASURY_ACCOUNT",
    "DEFAULT_F_VERSION",
    "PAYMENT_RECEIPT_TOP_KEYS",
    "VERIFICATION_METHODS",
    "PaymentError",
    "QuoteError",
    "ChallengeError",
    "ChallengeExpired",
    "PaymentVerificationError",
    "ReplayError",
    "IdempotencyConflict",
    "SplitError",
    "LineageError",
    "VerificationRecordError",
    "canonical_json",
    "sha256_hex",
    "hash_obj",
    "is_int",
    "is_hex64",
    "PricingModel",
    "Quote",
    "make_quote",
    "Challenge",
    "PaymentPayload",
    "RoutePolicy",
    "SplitResult",
    "normalize_route",
    "split_payment",
    "pending_verification",
    "make_receipt_id",
    "make_receipt",
    "verification_passed",
    "training_eligible",
    "select_training",
    "attach_verification",
    "PaymentGateway",
    "TrustLedger",
    "SeparationLedger",
    "run_scenario",
]
