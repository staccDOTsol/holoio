"""SPEC v0.9 §2.9 items 7-13: tightened decentralized, bribe-resistant routing.

This module is a self-contained implementation of the v0.9 tightening of the
optimistic fraud-proof router:

7.  Beacon: seed = H(finalized slot hash at anchor_slot + D), D=32, combined
    with a threshold committee VRF (t/n = 3/5; any t shares reconstruct and
    reveal the same output).  If the committee has not revealed t shares by
    anchor_slot + 2D the window falls back to the slot hash alone and p_audit
    is doubled for that window.
8.  Stake sizing: fee_ref is the median per-call fee over the last 7 days of
    anchored receipts for the domain; kickback_cap = kappa * fee_ref
    (kappa=50); node stake >= kickback_cap / p_audit * 2 per concurrent
    request slot, SOL-valued at the anchor slot from the on-chain stake
    program (no external price oracle).  A domain is refused listing unless
    both fee_ref and p_audit are set.
9.  Lockup: stake withdrawal cooldown >= W + 2D + one anchor window.
10. Inclusion and withholding: a receipt is valid only if its hash appears in
    a finalized anchored cairn batch within one anchor window of serving; a
    signed receipt the node never anchored is a withholding proof that slashes
    the node like a failed replay and forfeits the fee (payment settles only
    against the anchored receipt).
11. Canonical trace encoding: deterministic CBOR (RFC 8949 §4.2), schema
    fields {f_version, slot, request_id, pool, node_set, chunks:[{chunk_idx,
    layers:[{layer, experts:[hash], weights:[int16]}]}]}; trace_hash =
    sha256(cbor).  RFC 8949 §4.2 sorts map keys by the bytewise lexicographic
    order of their deterministic encodings (the encoder does this regardless
    of input dict insertion order); the declared schema order above is the
    field order used to construct/validate the trace before encoding.
    Replay scores/weights are recomputed on a pinned reference kernel.  A
    replay mismatch counts ONLY if it reproduces on the pinned reference
    kernel: an unpinned/drifting kernel or a difference inside the tolerance
    band never slashes.
12. Verifier conflict graph: keys declare owner; edges link keys that
    co-sign, share funding paths, or repeatedly verify each other.  Verifier
    sampling is stake-weighted over declared keys at graph distance >= 2 from
    the node (its key and declared owner) and from the expert owner.
    Covering a mismatch slashes the verifier.
13. Audit confidence: catch probability 1 - (1 - c*p)^N after N calls when a
    node cheats on fraction c at audit rate p.  The item 8 simulation reports
    the catch-time distribution over >= 100 seeds and runs an honest node
    through disputes and tolerance-band noise with zero slashes.

No network calls, no external oracles, no disk writes happen in this module.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import random
import statistics
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

try:  # pragma: no cover - import path differs in some environments
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )

    _HAVE_ED25519 = True
except Exception:  # pragma: no cover - fallback for minimal stdlib envs
    _HAVE_ED25519 = False


# ---------------------------------------------------------------------------
# Parameters (SPEC v0.9 §2.9 open parameters)
# ---------------------------------------------------------------------------

D = 32                         # beacon delay in slots after the commit anchor
COMMITTEE_T = 3                # threshold shares needed
COMMITTEE_N = 5                # committee size
KAPPA = 50                     # default kickback cap multiplier
KICKBACK_MARGIN = 2            # stake margin multiplier ("x 2")
AUDIT_RATE_DEFAULT = 0.01      # p_audit 1% default
AUDIT_RATE_HIGH_VALUE = 0.10   # p_audit 10% high-value domains
CHALLENGE_WINDOW_W = 150       # W slots (§13 first-test params)
ANCHOR_WINDOW_SLOTS = 150      # one anchor window = 150 slots (~1 min)
SLOTS_PER_SECOND = 2.5
SECONDS_PER_DAY = 86400
SLOTS_PER_DAY = int(SLOTS_PER_SECOND * SECONDS_PER_DAY)  # 216000
FEE_REF_DAYS = 7
FEE_REF_WINDOW_SLOTS = FEE_REF_DAYS * SLOTS_PER_DAY     # 1,512,000 slots
WEIGHT_TOLERANCE_INT16 = 1      # tolerance band on quantized int16 weights
PINNED_KERNEL_ID = "holoio-pinned-reference-kernel-v1"
THRESHOLD_VRF_PRIME = 2 ** 255 - 19  # curve25519 field prime, > 2^254

BEACON_DOMAIN = "holoio-beacon-v09"
VRF_DOMAIN = "holoio-threshold-vrf-v09"
AUDIT_DOMAIN = "holoio-audit-v09"
TRACE_DOMAIN = "holoio-router-trace-v09"


class BribeV09Error(Exception):
    """Base error for this module."""


class BeaconError(BribeV09Error):
    pass


class CommitteePending(BeaconError):
    """Not enough committee shares revealed yet and the 2D deadline is open."""

    def __init__(self, target_slot: int, deadline_slot: int, reveals: int):
        super().__init__(
            f"committee reveal pending: {reveals}/{COMMITTEE_T} shares, "
            f"deadline slot {deadline_slot}"
        )
        self.target_slot = target_slot
        self.deadline_slot = deadline_slot
        self.reveals = reveals


class DomainListingRefused(BribeV09Error):
    """f refuses to list a domain without both p_audit and fee_ref set."""


class TraceError(BribeV09Error):
    pass


class CborError(BribeV09Error):
    pass


class ConflictGraphError(BribeV09Error):
    pass


class NoEligibleVerifier(ConflictGraphError):
    pass


# ---------------------------------------------------------------------------
# Small deterministic helpers
# ---------------------------------------------------------------------------

def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(bytes(data)).hexdigest()


def _normalize_32_hex(value: Any, field: str = "hash") -> str:
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) == 32:
            return raw.hex()
        return hashlib.sha256(raw).hexdigest()
    s = str(value)
    if s.startswith(("0x", "0X")):
        s = s[2:]
    if len(s) == 64:
        try:
            int(s, 16)
            return s.lower()
        except ValueError:
            pass
    raise BribeV09Error(f"{field}: expected 32-byte digest or 64-char hex, got {value!r}")


def _seed_bytes(seed: Any) -> bytes:
    """Coerce a seed/ticket to bytes without losing entropy."""
    if isinstance(seed, (bytes, bytearray, memoryview)):
        return bytes(seed)
    s = str(seed)
    if s.startswith(("0x", "0X")):
        s = s[2:]
    if len(s) == 64:
        try:
            return bytes.fromhex(s)
        except ValueError:
            pass
    return str(seed).encode("utf-8")


# ---------------------------------------------------------------------------
# Item 7: Beacon (slot hash + D, threshold committee VRF, stall fallback)
# ---------------------------------------------------------------------------

def slot_hash_seed(slot_hash: Any) -> str:
    """H(finalized slot hash): 32-byte digest -> sha256 hex."""
    raw = bytes.fromhex(_normalize_32_hex(slot_hash, "slot_hash"))
    return hashlib.sha256(raw).hexdigest()


def combine_beacon_seed(slot_hash: Any, vrf_output: str) -> str:
    """Combine the slot hash with the committee VRF output."""
    raw = bytes.fromhex(_normalize_32_hex(slot_hash, "slot_hash"))
    vrf = bytes.fromhex(_normalize_32_hex(vrf_output, "vrf_output"))
    return hashlib.sha256(raw + vrf).hexdigest()


def mock_slot_hash(slot: int, anchor: bytes | str = b"mock-finalized") -> str:
    """Deterministic stand-in for a finalized Solana slot hash (offline only)."""
    a = anchor if isinstance(anchor, (bytes, bytearray)) else str(anchor).encode("utf-8")
    return hashlib.sha256(
        b"holoio-finalized-slot-v09|" + str(int(slot)).encode("ascii") + b"|" + bytes(a)
    ).hexdigest()


def _lagrange_at_zero(points: Sequence[tuple[int, int]], prime: int) -> int:
    """Lagrange interpolation over GF(prime) evaluated at x=0."""
    secret = 0
    for i, (xi, yi) in enumerate(points):
        num = 1
        den = 1
        for j, (xj, _) in enumerate(points):
            if i == j:
                continue
            num = (num * (-xj)) % prime
            den = (den * (xi - xj)) % prime
        if den == 0:
            raise BeaconError("duplicate committee share index")
        secret = (secret + yi * num * pow(den, prime - 2, prime)) % prime
    return secret


class CommitteeVRF:
    """Threshold VRF over Shamir shares in GF(2^255-19).

    The committee secret a0 is shared by a degree-(t-1) polynomial chosen
    deterministically from the committee seed.  Any t distinct member shares
    reconstruct a0 (and therefore the identical VRF output for a context);
    t-1 shares reveal no information about a0.  This is the threshold-reveal
    model required by SPEC §2.9 item 7 (every t shares reconstruct/reveal, any
    t suffices); production would replace the field with the VRF group.
    """

    def __init__(
        self,
        n: int = COMMITTEE_N,
        t: int = COMMITTEE_T,
        seed: bytes | str = b"holoio-committee-vrf-v09-seed",
    ) -> None:
        if not (1 <= t <= n):
            raise BeaconError("require 1 <= t <= n")
        self.n = int(n)
        self.t = int(t)
        self.seed = seed if isinstance(seed, bytes) else str(seed).encode("utf-8")
        self.members = [f"committee-{i}" for i in range(self.n)]
        self._member_index = {m: i + 1 for i, m in enumerate(self.members)}
        # Coefficients a_0..a_{t-1} in 1..p-1 (a0 nonzero, others any).
        self.coefficients: list[int] = []
        for j in range(self.t):
            h = hashlib.sha256(
                b"holoio-shamir-v09|" + self.seed + b"|coeff|" + str(j).encode("ascii")
            ).digest()
            val = int.from_bytes(h, "big") % THRESHOLD_VRF_PRIME
            if j == 0 and val == 0:
                val = 1
            self.coefficients.append(val)
        self._shares: dict[str, tuple[int, int]] = {}
        for member in self.members:
            x = self._member_index[member]
            y = 0
            for coeff in reversed(self.coefficients):
                y = (y * x + coeff) % THRESHOLD_VRF_PRIME
            self._shares[member] = (x, y)

    @property
    def secret(self) -> int:
        return self.coefficients[0]

    def reveal(self, member: str | int) -> dict:
        if isinstance(member, int):
            member = self.members[member]
        if member not in self._shares:
            raise BeaconError(f"unknown committee member {member!r}")
        x, y = self._shares[member]
        return {"member": member, "x": x, "y": y}

    def reveals(self, members: Iterable[str | int]) -> list[dict]:
        return [self.reveal(m) for m in members]

    def reconstruct_secret(self, reveals: Sequence[Mapping[str, Any]]) -> int:
        """Reconstruct the secret from >= t distinct honest committee shares."""
        seen_x: set[int] = set()
        points: list[tuple[int, int]] = []
        for r in reveals:
            member = r.get("member")
            if member is not None and member not in self._shares:
                raise BeaconError(f"unknown committee member {member!r}")
            x = int(r.get("x", 0))
            y = int(r.get("y", 0))
            if member is not None:
                expected_x = self._member_index[str(member)]
                if x != expected_x:
                    raise BeaconError(f"share index mismatch for {member!r}")
                # Detect a lying share if it does not lie on the polynomial.
                if y != self._shares[str(member)][1]:
                    raise BeaconError(f"invalid share for {member!r}")
            if not (1 <= x <= self.n):
                raise BeaconError(f"share index out of range: {x}")
            if not (0 <= y < THRESHOLD_VRF_PRIME):
                raise BeaconError("share value out of field")
            if x in seen_x:
                raise BeaconError(f"duplicate share index {x}")
            seen_x.add(x)
            points.append((x, y))
        if len(points) < self.t:
            raise BeaconError(f"need {self.t} shares, got {len(points)}")
        # Use exactly t points (any t suffices; extra honest points agree).
        return _lagrange_at_zero(points[: self.t], THRESHOLD_VRF_PRIME)

    def output(self, context: Any, reveals: Sequence[Mapping[str, Any]]) -> str:
        """Threshold VRF output H(context || reconstructed secret)."""
        secret = self.reconstruct_secret(reveals)
        if secret != self.secret:
            raise BeaconError("reconstructed secret does not match committee secret")
        ctx = _seed_bytes(context)
        return hashlib.sha256(
            VRF_DOMAIN.encode("ascii")
            + b"|"
            + ctx
            + b"|"
            + secret.to_bytes(32, "big")
        ).hexdigest()

    def output_from_members(self, context: Any, members: Iterable[str | int]) -> str:
        return self.output(context, self.reveals(members))


_DEFAULT_COMMITTEE_VRF: CommitteeVRF | None = None


def default_committee_vrf() -> CommitteeVRF:
    global _DEFAULT_COMMITTEE_VRF
    if _DEFAULT_COMMITTEE_VRF is None:
        _DEFAULT_COMMITTEE_VRF = CommitteeVRF()
    return _DEFAULT_COMMITTEE_VRF


@dataclass(frozen=True)
class BeaconResult:
    anchor_slot: int
    target_slot: int          # anchor_slot + D
    deadline_slot: int        # anchor_slot + 2D
    status: str               # "committee" | "fallback"
    seed: str                 # 32-byte hex audit selection seed
    slot_hash: str            # finalized slot hash at target_slot
    slot_seed: str            # H(slot_hash)
    vrf_output: str | None
    p_audit_configured: float
    p_audit_effective: float
    committee_t: int
    committee_n: int
    reveals_count: int
    reason: str

    def to_dict(self) -> dict:
        return {
            "anchor_slot": self.anchor_slot,
            "target_slot": self.target_slot,
            "deadline_slot": self.deadline_slot,
            "status": self.status,
            "seed": self.seed,
            "slot_hash": self.slot_hash,
            "slot_seed": self.slot_seed,
            "vrf_output": self.vrf_output,
            "p_audit_configured": self.p_audit_configured,
            "p_audit_effective": self.p_audit_effective,
            "committee_t": self.committee_t,
            "committee_n": self.committee_n,
            "reveals_count": self.reveals_count,
            "reason": self.reason,
        }


def _resolve_slot_hash(slot_hashes: Any, slot: int) -> str:
    if callable(slot_hashes):
        value = slot_hashes(slot)
    elif isinstance(slot_hashes, Mapping):
        if slot not in slot_hashes:
            raise BeaconError(f"no finalized slot hash for slot {slot}")
        value = slot_hashes[slot]
    elif hasattr(slot_hashes, "slot_hash"):
        value = slot_hashes.slot_hash(slot)
    else:
        raise BeaconError("slot_hashes must be mapping, callable, or have .slot_hash(slot)")
    if value is None:
        raise BeaconError(f"slot {slot} is not finalized / has no slot hash")
    return _normalize_32_hex(value, "slot_hash")


def derive_beacon(
    anchor_slot: int,
    slot_hashes: Any,
    reveals: Sequence[Mapping[str, Any] | str | int] | None = None,
    *,
    now_slot: int | None = None,
    d: int = D,
    t: int = COMMITTEE_T,
    n: int = COMMITTEE_N,
    committee_vrf: CommitteeVRF | None = None,
    p_audit: float = AUDIT_RATE_DEFAULT,
) -> BeaconResult:
    """Derive the audit seed for a receipt batch committed at ``anchor_slot``.

    Target slot is ``anchor_slot + D``; the committee has until
    ``anchor_slot + 2D`` to reveal at least ``t`` shares.  If it has not done
    so by ``now_slot >= anchor_slot + 2D`` the window falls back to the slot
    hash alone and doubles ``p_audit``.
    """
    anchor_slot = int(anchor_slot)
    d = int(d)
    if d <= 0:
        raise BeaconError("D must be positive")
    if not (0.0 < float(p_audit) <= 1.0):
        raise BeaconError("p_audit must be in (0, 1]")
    vrf = committee_vrf or default_committee_vrf()
    if vrf.t != int(t) or vrf.n != int(n):
        raise BeaconError("committee parameters do not match committee_vrf")
    target_slot = anchor_slot + d
    deadline_slot = anchor_slot + 2 * d
    sh = _resolve_slot_hash(slot_hashes, target_slot)
    s_seed = slot_hash_seed(sh)

    raw_reveals: list[Mapping[str, Any]] = []
    for r in reveals or ():
        if isinstance(r, Mapping):
            raw_reveals.append(r)
        else:
            raw_reveals.append(vrf.reveal(r))

    vrf_out: str | None = None
    valid_count = 0
    if raw_reveals:
        # Count distinct, valid committee shares; malformed shares do not count.
        seen: set[int] = set()
        valid: list[Mapping[str, Any]] = []
        for r in raw_reveals:
            member = r.get("member")
            x = int(r.get("x", 0))
            if member is not None:
                if member not in vrf._member_index:
                    continue
                if x != vrf._member_index[str(member)]:
                    continue
                if int(r.get("y", -1)) != vrf._shares[str(member)][1]:
                    continue
            elif not (1 <= x <= vrf.n):
                continue
            if x in seen:
                continue
            seen.add(x)
            valid.append(r)
        valid_count = len(valid)
        if valid_count >= int(t):
            vrf_out = vrf.output(s_seed, valid[: int(t)])

    if vrf_out is not None:
        seed = combine_beacon_seed(sh, vrf_out)
        return BeaconResult(
            anchor_slot=anchor_slot,
            target_slot=target_slot,
            deadline_slot=deadline_slot,
            status="committee",
            seed=seed,
            slot_hash=sh,
            slot_seed=s_seed,
            vrf_output=vrf_out,
            p_audit_configured=float(p_audit),
            p_audit_effective=float(p_audit),
            committee_t=int(t),
            committee_n=int(n),
            reveals_count=valid_count,
            reason="slot_hash_combine_committee_vrf",
        )

    if now_slot is None or int(now_slot) < deadline_slot:
        raise CommitteePending(target_slot, deadline_slot, valid_count)

    # Committee stalled past 2D: slot hash alone, p_audit doubled.
    return BeaconResult(
        anchor_slot=anchor_slot,
        target_slot=target_slot,
        deadline_slot=deadline_slot,
        status="fallback",
        seed=s_seed,
        slot_hash=sh,
        slot_seed=s_seed,
        vrf_output=None,
        p_audit_configured=float(p_audit),
        p_audit_effective=min(1.0, float(p_audit) * 2.0),
        committee_t=int(t),
        committee_n=int(n),
        reveals_count=valid_count,
        reason="committee_stalled_past_2D_fallback_slot_hash_only",
    )


def audit_ticket(receipt_id: str, seed: str) -> str:
    """Deterministic audit ticket for one receipt under a beacon seed."""
    return hashlib.sha256(
        AUDIT_DOMAIN.encode("ascii") + b"|" + _seed_bytes(seed) + b"|" + str(receipt_id).encode("utf-8")
    ).hexdigest()


def audit_fraction(receipt_id: str, seed: str) -> float:
    return int(audit_ticket(receipt_id, seed), 16) / float(1 << 256)


def is_audited(receipt_id: str, seed: str, p_audit: float) -> bool:
    if not (0.0 <= float(p_audit) <= 1.0):
        raise ValueError("p_audit must be in [0, 1]")
    return audit_fraction(receipt_id, seed) < float(p_audit)


def select_audited_receipts(
    receipt_ids: Iterable[str], seed: str, p_audit: float
) -> list[str]:
    """Order-independent deterministic audit draw."""
    tickets = [
        (audit_ticket(rid, seed), rid)
        for rid in receipt_ids
        if is_audited(rid, seed, p_audit)
    ]
    tickets.sort()
    return [rid for _, rid in tickets]


# ---------------------------------------------------------------------------
# Item 8: Stake sizing (7-day median fee_ref, kappa=50, 2x slot margin)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FeeRecord:
    receipt_id: str
    domain: str
    fee_sol: float
    served_slot: int
    anchor_slot: int | None = None
    anchored: bool = True


def _coerce_fee_record(rec: Any) -> FeeRecord:
    if isinstance(rec, FeeRecord):
        return rec
    if isinstance(rec, Mapping):
        return FeeRecord(
            receipt_id=str(rec.get("receipt_id", rec.get("id", ""))),
            domain=str(rec["domain"]),
            fee_sol=float(rec["fee_sol"]),
            served_slot=int(rec.get("served_slot", rec.get("slot", 0))),
            anchor_slot=rec.get("anchor_slot"),
            anchored=bool(rec.get("anchored", rec.get("anchor_slot") is not None)),
        )
    return FeeRecord(
        receipt_id=str(getattr(rec, "receipt_id")),
        domain=str(getattr(rec, "domain")),
        fee_sol=float(getattr(rec, "fee_sol")),
        served_slot=int(getattr(rec, "served_slot")),
        anchor_slot=getattr(rec, "anchor_slot", None),
        anchored=bool(getattr(rec, "anchored", getattr(rec, "anchor_slot", None) is not None)),
    )


def median_fee_ref(
    records: Iterable[Any],
    domain: str,
    anchor_slot: int,
    *,
    window_slots: int = FEE_REF_WINDOW_SLOTS,
) -> float | None:
    """Median per-call fee over the last 7 days of anchored receipts.

    Only receipts for ``domain`` that are anchored (``anchored`` true and an
    ``anchor_slot`` set) with ``anchor_slot - window_slots <= anchor_slot <=
    anchor_slot_now`` count.  Returns None if there is no anchored receipt in
    the window (i.e. fee_ref is not set).
    """
    lo = int(anchor_slot) - int(window_slots)
    hi = int(anchor_slot)
    fees: list[float] = []
    for raw in records:
        r = _coerce_fee_record(raw)
        if r.domain != domain or not r.anchored or r.anchor_slot is None:
            continue
        a = int(r.anchor_slot)
        if lo <= a <= hi:
            fees.append(float(r.fee_sol))
    if not fees:
        return None
    return float(statistics.median(fees))


@dataclass(frozen=True)
class StakeRequirement:
    domain: str
    anchor_slot: int
    fee_ref_sol: float
    kappa: float
    kickback_cap_sol: float
    p_audit: float
    concurrent_request_slots: int
    margin: float
    required_stake_sol: float
    required_stake_lamports: int

    def to_dict(self) -> dict:
        return {
            "domain": self.domain,
            "anchor_slot": self.anchor_slot,
            "fee_ref_sol": self.fee_ref_sol,
            "kappa": self.kappa,
            "kickback_cap_sol": self.kickback_cap_sol,
            "p_audit": self.p_audit,
            "concurrent_request_slots": self.concurrent_request_slots,
            "margin": self.margin,
            "required_stake_sol": self.required_stake_sol,
            "required_stake_lamports": self.required_stake_lamports,
        }


def compute_stake_requirement(
    records: Iterable[Any],
    domain: str,
    anchor_slot: int,
    p_audit: float | None,
    *,
    kappa: float = KAPPA,
    concurrent_request_slots: int = 1,
    margin: float = KICKBACK_MARGIN,
    window_slots: int = FEE_REF_WINDOW_SLOTS,
) -> StakeRequirement:
    """Required node stake in SOL at the anchor slot.

    required = (kappa * fee_ref / p_audit) * margin * concurrent_slots.
    All values are SOL-denominated; no external price oracle is used.
    """
    if p_audit is None or float(p_audit) <= 0.0 or float(p_audit) > 1.0:
        raise DomainListingRefused("p_audit is not set (must be in (0, 1])")
    if int(concurrent_request_slots) < 1:
        raise ValueError("concurrent_request_slots must be >= 1")
    if float(kappa) <= 0 or float(margin) <= 0:
        raise ValueError("kappa and margin must be positive")
    fee_ref = median_fee_ref(records, domain, anchor_slot, window_slots=window_slots)
    if fee_ref is None:
        raise DomainListingRefused(
            f"fee_ref is not set for domain {domain!r}: no anchored receipts in last 7 days"
        )
    cap = float(kappa) * float(fee_ref)
    req_sol = cap / float(p_audit) * float(margin) * int(concurrent_request_slots)
    req_sol = round(req_sol, 9)
    lamports = int(math.ceil(req_sol * 1_000_000_000))
    return StakeRequirement(
        domain=str(domain),
        anchor_slot=int(anchor_slot),
        fee_ref_sol=float(fee_ref),
        kappa=float(kappa),
        kickback_cap_sol=round(cap, 9),
        p_audit=float(p_audit),
        concurrent_request_slots=int(concurrent_request_slots),
        margin=float(margin),
        required_stake_sol=req_sol,
        required_stake_lamports=lamports,
    )


def evaluate_domain_listing(
    records: Iterable[Any],
    domain: str,
    anchor_slot: int,
    p_audit: float | None,
    *,
    kappa: float = KAPPA,
    concurrent_request_slots: int = 1,
    margin: float = KICKBACK_MARGIN,
    window_slots: int = FEE_REF_WINDOW_SLOTS,
) -> dict:
    """f's domain listing decision: refuses unless BOTH fee_ref and p_audit set."""
    missing: list[str] = []
    fee_ref = median_fee_ref(records, domain, anchor_slot, window_slots=window_slots)
    if p_audit is None or float(p_audit) <= 0.0:
        missing.append("p_audit")
    if fee_ref is None:
        missing.append("fee_ref")
    if missing:
        return {
            "domain": str(domain),
            "listed": False,
            "reason": "refused_missing_" + "_and_".join(missing),
            "missing": missing,
            "p_audit_set": "p_audit" not in missing,
            "fee_ref_set": "fee_ref" not in missing,
            "fee_ref_sol": fee_ref,
            "requirement": None,
        }
    req = compute_stake_requirement(
        records,
        domain,
        anchor_slot,
        p_audit,
        kappa=kappa,
        concurrent_request_slots=concurrent_request_slots,
        margin=margin,
        window_slots=window_slots,
    )
    return {
        "domain": str(domain),
        "listed": True,
        "reason": "both_p_audit_and_fee_ref_set",
        "missing": [],
        "p_audit_set": True,
        "fee_ref_set": True,
        "fee_ref_sol": fee_ref,
        "requirement": req.to_dict(),
    }


@dataclass
class StakeAccount:
    node_id: str
    balance_sol: float
    cooldown_slots: int | None = None
    withdrawal_requested_slot: int | None = None


class OnChainStakeProgram:
    """Mock of the on-chain stake program (SOL balances only, no oracle).

    Stake is valued from on-chain snapshots at the anchor slot: each snapshot
    records a SOL balance effective at a slot.  ``stake_at(node, slot)``
    returns the latest snapshot at or before the anchor slot.  No external
    price oracle is consulted; requirements and balances are SOL-denominated.
    """

    def __init__(self) -> None:
        self._snapshots: dict[str, list[tuple[int, float]]] = {}
        self._cooldowns: dict[str, int] = {}
        self._withdrawal_requests: dict[str, int] = {}

    def set_stake(self, node_id: str, balance_sol: float, effective_slot: int) -> None:
        if float(balance_sol) < 0:
            raise ValueError("stake balance cannot be negative")
        snaps = self._snapshots.setdefault(str(node_id), [])
        snaps.append((int(effective_slot), round(float(balance_sol), 9)))
        snaps.sort(key=lambda t: t[0])

    def stake_at(self, node_id: str, anchor_slot: int) -> float:
        snaps = self._snapshots.get(str(node_id), [])
        best: float | None = None
        for slot, amount in snaps:
            if slot <= int(anchor_slot):
                best = amount
            else:
                break
        if best is None:
            return 0.0
        return round(best, 9)

    def set_cooldown(self, node_id: str, cooldown_slots: int) -> None:
        self._cooldowns[str(node_id)] = int(cooldown_slots)

    def cooldown_of(self, node_id: str) -> int | None:
        return self._cooldowns.get(str(node_id))

    def request_withdrawal(self, node_id: str, request_slot: int) -> dict:
        node_id = str(node_id)
        cooldown = self._cooldowns.get(node_id)
        if cooldown is None:
            raise DomainListingRefused("withdrawal cooldown not set")
        check = check_withdrawal(request_slot, request_slot, cooldown)
        if not check["allowed"]:
            # At request time elapsed must be 0, so check only the minimum.
            if check["reason"] == "cooldown_below_min":
                raise DomainListingRefused(check["reason"])
        self._withdrawal_requests[node_id] = int(request_slot)
        return {
            "node_id": node_id,
            "request_slot": int(request_slot),
            "cooldown_slots": cooldown,
            "unlock_slot": int(request_slot) + cooldown,
            "required_min_cooldown_slots": check["required_cooldown_slots"],
        }

    def withdrawal_status(self, node_id: str, now_slot: int) -> dict:
        node_id = str(node_id)
        if node_id not in self._withdrawal_requests:
            raise BribeV09Error("no withdrawal request")
        cooldown = self._cooldowns.get(node_id)
        if cooldown is None:
            raise DomainListingRefused("withdrawal cooldown not set")
        return check_withdrawal(
            self._withdrawal_requests[node_id], now_slot, cooldown
        )

    def meets_requirement(
        self, node_id: str, requirement: StakeRequirement
    ) -> dict:
        balance = self.stake_at(node_id, requirement.anchor_slot)
        ok = round(balance, 9) >= round(requirement.required_stake_sol, 9)
        return {
            "node_id": str(node_id),
            "anchor_slot": requirement.anchor_slot,
            "stake_sol_at_anchor": balance,
            "required_stake_sol": requirement.required_stake_sol,
            "meets": ok,
            "shortfall_sol": round(max(0.0, requirement.required_stake_sol - balance), 9),
        }


# ---------------------------------------------------------------------------
# Item 9: Withdrawal lockup
# ---------------------------------------------------------------------------

def min_withdrawal_cooldown(
    *,
    W: int = CHALLENGE_WINDOW_W,
    d: int = D,
    anchor_window_slots: int = ANCHOR_WINDOW_SLOTS,
) -> int:
    """Minimum cooldown: W + 2D + one full anchor window."""
    return int(W) + 2 * int(d) + int(anchor_window_slots)


def check_withdrawal(
    request_slot: int,
    now_slot: int,
    cooldown_slots: int,
    *,
    W: int = CHALLENGE_WINDOW_W,
    d: int = D,
    anchor_window_slots: int = ANCHOR_WINDOW_SLOTS,
) -> dict:
    required = min_withdrawal_cooldown(W=W, d=d, anchor_window_slots=anchor_window_slots)
    if int(cooldown_slots) < required:
        return {
            "allowed": False,
            "reason": "cooldown_below_min",
            "required_cooldown_slots": required,
            "configured_cooldown_slots": int(cooldown_slots),
            "unlock_slot": int(request_slot) + int(cooldown_slots),
            "now_slot": int(now_slot),
        }
    unlock = int(request_slot) + int(cooldown_slots)
    if int(now_slot) < unlock:
        return {
            "allowed": False,
            "reason": "locked",
            "required_cooldown_slots": required,
            "configured_cooldown_slots": int(cooldown_slots),
            "unlock_slot": unlock,
            "now_slot": int(now_slot),
        }
    return {
        "allowed": True,
        "reason": "cooldown_elapsed_and_ge_min",
        "required_cooldown_slots": required,
        "configured_cooldown_slots": int(cooldown_slots),
        "unlock_slot": unlock,
        "now_slot": int(now_slot),
    }


# ---------------------------------------------------------------------------
# Item 10: Inclusion / withholding and stake ledger
# ---------------------------------------------------------------------------

def _ed25519_private(seed: Any):
    raw = _seed_bytes(seed)
    if len(raw) != 32:
        raw = hashlib.sha256(raw).digest()
    return Ed25519PrivateKey.from_private_bytes(raw)


class SigningKey:
    """Deterministic ed25519 signing key (mock node/client key)."""

    def __init__(self, seed: bytes | str) -> None:
        if not _HAVE_ED25519:  # pragma: no cover
            raise BribeV09Error("cryptography package required for ed25519")
        self._priv = _ed25519_private(seed)
        self.pubkey_hex = self._priv.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        ).hex()

    def sign(self, msg: bytes) -> str:
        return self._priv.sign(bytes(msg)).hex()

    @staticmethod
    def verify(pubkey_hex: str, msg: bytes, sig_hex: str) -> bool:
        if not _HAVE_ED25519:  # pragma: no cover
            raise BribeV09Error("cryptography package required for ed25519")
        try:
            pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
            pub.verify(bytes.fromhex(sig_hex), bytes(msg))
            return True
        except (InvalidSignature, ValueError, TypeError):
            return False


@dataclass
class SignedReceipt:
    receipt_id: str
    node_id: str
    domain: str
    served_slot: int
    fee_sol: float
    trace_hash: str
    request_id: str = ""
    pool: str = ""
    node_pubkey: str = ""
    signature: str = ""

    def body_dict(self) -> dict:
        return {
            "receipt_id": self.receipt_id,
            "node_id": self.node_id,
            "domain": self.domain,
            "served_slot": int(self.served_slot),
            "fee_sol": round(float(self.fee_sol), 9),
            "trace_hash": self.trace_hash,
            "request_id": self.request_id,
            "pool": self.pool,
        }

    def to_dict(self) -> dict:
        d = self.body_dict()
        d["node_pubkey"] = self.node_pubkey
        d["signature"] = self.signature
        return d


def receipt_hash(receipt: SignedReceipt | Mapping[str, Any]) -> str:
    """Hash of the receipt body (the value anchored in the cairn batch)."""
    if isinstance(receipt, SignedReceipt):
        body = receipt.body_dict()
    else:
        body = dict(receipt)
        body.pop("signature", None)
        body.pop("node_pubkey", None)
        body.setdefault("served_slot", int(body.get("slot", 0)))
        body.setdefault("fee_sol", 0.0)
        body.setdefault("trace_hash", "")
        body.setdefault("request_id", "")
        body.setdefault("pool", "")
        body.setdefault("receipt_id", "")
        body.setdefault("node_id", "")
        body.setdefault("domain", "")
    return sha256_hex(canonical_json(body))


def sign_receipt(receipt: SignedReceipt, key: SigningKey) -> SignedReceipt:
    body = receipt.body_dict()
    msg = canonical_json(body)
    receipt.node_pubkey = key.pubkey_hex
    receipt.signature = key.sign(msg)
    return receipt


def verify_receipt_signature(receipt: SignedReceipt) -> bool:
    if not receipt.node_pubkey or not receipt.signature:
        return False
    return SigningKey.verify(
        receipt.node_pubkey, canonical_json(receipt.body_dict()), receipt.signature
    )


def _merkle_root_hex(leaves: Sequence[str]) -> str:
    if not leaves:
        return sha256_hex(b"")
    level = sorted(leaves)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level = level + [level[-1]]
        nxt = []
        for i in range(0, len(level), 2):
            nxt.append(sha256_hex(level[i] + level[i + 1]))
        level = nxt
    return level[0]


@dataclass
class AnchorBatch:
    anchor_slot: int
    receipt_hashes: tuple[str, ...]
    merkle_root: str
    finalized: bool = True
    domain: str = ""

    def verify(self) -> bool:
        return self.merkle_root == _merkle_root_hex(list(self.receipt_hashes))


def build_anchor_batch(
    anchor_slot: int,
    receipt_hashes_or_receipts: Iterable[str | SignedReceipt],
    *,
    finalized: bool = True,
    domain: str = "",
) -> AnchorBatch:
    hashes: list[str] = []
    for item in receipt_hashes_or_receipts:
        if isinstance(item, SignedReceipt):
            hashes.append(receipt_hash(item))
        else:
            hashes.append(str(item))
    hashes_sorted = tuple(sorted(hashes))
    batch = AnchorBatch(
        anchor_slot=int(anchor_slot),
        receipt_hashes=hashes_sorted,
        merkle_root=_merkle_root_hex(list(hashes_sorted)),
        finalized=bool(finalized),
        domain=str(domain),
    )
    return batch


def check_inclusion(
    receipt: SignedReceipt | str,
    batches: Iterable[AnchorBatch],
    *,
    served_slot: int | None = None,
    anchor_window_slots: int = ANCHOR_WINDOW_SLOTS,
    verify_signature: bool = True,
) -> dict:
    """Valid only if receipt hash is in a finalized anchor batch within one window."""
    if isinstance(receipt, SignedReceipt):
        if verify_signature and not verify_receipt_signature(receipt):
            return {
                "valid": False,
                "reason": "invalid_signature",
                "anchor_slot": None,
                "receipt_hash": receipt_hash(receipt),
            }
        rhash = receipt_hash(receipt)
        slot = int(receipt.served_slot if served_slot is None else served_slot)
    else:
        rhash = str(receipt)
        if served_slot is None:
            raise ValueError("served_slot required when checking a bare receipt hash")
        slot = int(served_slot)
    found_unfinalized = False
    found_early = False
    found_late = False
    found_late_slot: int | None = None
    for batch in batches:
        if not getattr(batch, "verify", lambda: True)():
            continue
        if rhash not in batch.receipt_hashes:
            continue
        if not batch.finalized:
            found_unfinalized = True
            continue
        a = int(batch.anchor_slot)
        if a < slot:
            found_early = True
            continue
        if a - slot > int(anchor_window_slots):
            found_late = True
            found_late_slot = a
            continue
        return {
            "valid": True,
            "reason": "included_within_one_anchor_window",
            "anchor_slot": a,
            "delay_slots": a - slot,
            "anchor_window_slots": int(anchor_window_slots),
            "batch_merkle_root": batch.merkle_root,
            "receipt_hash": rhash,
        }
    if found_late:
        reason = "anchored_late"
    elif found_unfinalized:
        reason = "not_finalized"
    elif found_early:
        reason = "anchored_before_serving"
    else:
        reason = "not_anchored"
    return {
        "valid": False,
        "reason": reason,
        "anchor_slot": found_late_slot,
        "receipt_hash": rhash,
        "anchor_window_slots": int(anchor_window_slots),
    }


class StakeLedger:
    """Node/verifier stake ledger with deterministic slashes and fee forfeits."""

    def __init__(self, stakes: Mapping[str, float] | None = None) -> None:
        self._stakes: dict[str, float] = {
            str(k): round(float(v), 9) for k, v in (stakes or {}).items()
        }
        self._trust: dict[str, float] = {str(k): 1.0 for k in (stakes or {})}
        self.events: list[dict] = []
        self._applied: set[str] = set()
        self.forfeited_fee_sol = 0.0
        self.paid_fee_sol = 0.0

    def stake(self, node_id: str) -> float:
        return round(self._stakes.get(str(node_id), 0.0), 9)

    def trust(self, node_id: str) -> float:
        return self._trust.get(str(node_id), 0.0)

    def deposit(self, node_id: str, amount_sol: float) -> float:
        node_id = str(node_id)
        self._stakes[node_id] = round(self.stake(node_id) + float(amount_sol), 9)
        self._trust.setdefault(node_id, 1.0)
        return self._stakes[node_id]

    def slash(
        self,
        node_id: str,
        *,
        reason: str,
        receipt_ids: Sequence[str] = (),
        fraction: float = 1.0,
        slash_id: str | None = None,
        forfeit_fee_sol: float = 0.0,
    ) -> dict:
        node_id = str(node_id)
        rids = sorted(str(x) for x in receipt_ids)
        if slash_id is None:
            slash_id = sha256_hex(
                canonical_json(
                    {
                        "domain": "holoio-slash-v09",
                        "node_id": node_id,
                        "reason": reason,
                        "receipt_ids": rids,
                    }
                )
            )
        if slash_id in self._applied:
            return {
                "applied": False,
                "duplicate": True,
                "slash_id": slash_id,
                "node_id": node_id,
                "amount_sol": 0.0,
                "stake_before": self.stake(node_id),
                "stake_after": self.stake(node_id),
                "reason": reason,
                "forfeited_fee_sol": 0.0,
            }
        before = self.stake(node_id)
        amount = round(max(0.0, min(before, before * float(fraction))), 9)
        after = round(before - amount, 9)
        self._stakes[node_id] = after
        trust_before = self.trust(node_id)
        self._trust[node_id] = 0.0
        forfeit = round(max(0.0, float(forfeit_fee_sol)), 9)
        if forfeit:
            self.forfeited_fee_sol = round(self.forfeited_fee_sol + forfeit, 9)
        event = {
            "applied": True,
            "duplicate": False,
            "slash_id": slash_id,
            "node_id": node_id,
            "reason": reason,
            "receipt_ids": rids,
            "fraction": float(fraction),
            "amount_sol": amount,
            "stake_before": before,
            "stake_after": after,
            "trust_before": trust_before,
            "trust_after": 0.0,
            "forfeited_fee_sol": forfeit,
        }
        self.events.append(event)
        self._applied.add(slash_id)
        return event

    def snapshot(self) -> dict:
        nodes = sorted(set(self._stakes) | {e["node_id"] for e in self.events})
        return {
            "stakes": {n: self.stake(n) for n in nodes},
            "trust": {n: self.trust(n) for n in nodes},
            "slashes": [dict(e) for e in self.events],
            "forfeited_fee_sol": self.forfeited_fee_sol,
            "paid_fee_sol": self.paid_fee_sol,
        }


def prove_withholding(
    receipt: SignedReceipt,
    batches: Iterable[AnchorBatch],
    now_slot: int,
    *,
    anchor_window_slots: int = ANCHOR_WINDOW_SLOTS,
    ledger: StakeLedger | None = None,
    slash_fraction: float = 1.0,
) -> dict:
    """A signed receipt never anchored within one window proves withholding."""
    if not verify_receipt_signature(receipt):
        return {
            "withholding": False,
            "reason": "invalid_signature",
            "slashed": False,
            "fee_forfeited_sol": 0.0,
        }
    inc = check_inclusion(
        receipt, batches, anchor_window_slots=anchor_window_slots, verify_signature=False
    )
    if inc["valid"]:
        return {
            "withholding": False,
            "reason": "included",
            "anchor_slot": inc["anchor_slot"],
            "slashed": False,
            "fee_forfeited_sol": 0.0,
        }
    deadline_slot = int(receipt.served_slot) + int(anchor_window_slots)
    if int(now_slot) <= deadline_slot:
        return {
            "withholding": False,
            "reason": "anchor_window_still_open",
            "deadline_slot": deadline_slot,
            "slashed": False,
            "fee_forfeited_sol": 0.0,
        }
    slash_event = None
    if ledger is not None:
        slash_event = ledger.slash(
            receipt.node_id,
            reason="withholding",
            receipt_ids=[receipt.receipt_id],
            fraction=slash_fraction,
            slash_id=sha256_hex(
                canonical_json(
                    {
                        "domain": "holoio-withholding-v09",
                        "node_id": receipt.node_id,
                        "receipt_id": receipt.receipt_id,
                        "receipt_hash": receipt_hash(receipt),
                    }
                )
            ),
            forfeit_fee_sol=receipt.fee_sol,
        )
    return {
        "withholding": True,
        "reason": "signed_unanchored_receipt_past_anchor_window",
        "slashed": slash_event is not None and slash_event["applied"],
        "slash_event": slash_event,
        "fee_forfeited_sol": round(float(receipt.fee_sol), 9),
        "receipt_hash": receipt_hash(receipt),
        "deadline_slot": deadline_slot,
        "now_slot": int(now_slot),
    }


def settle_payment(
    receipt: SignedReceipt,
    batches: Iterable[AnchorBatch],
    now_slot: int,
    ledger: StakeLedger,
    *,
    anchor_window_slots: int = ANCHOR_WINDOW_SLOTS,
    slash_fraction: float = 1.0,
) -> dict:
    """Payment settles only against an anchored receipt; otherwise it forfeits."""
    inc = check_inclusion(
        receipt, batches, anchor_window_slots=anchor_window_slots, verify_signature=True
    )
    if inc["valid"]:
        paid = round(float(receipt.fee_sol), 9)
        ledger.paid_fee_sol = round(ledger.paid_fee_sol + paid, 9)
        return {
            "settled": True,
            "paid_sol": paid,
            "reason": "anchored_receipt",
            "anchor_slot": inc["anchor_slot"],
            "receipt_hash": inc["receipt_hash"],
        }
    wh = prove_withholding(
        receipt,
        batches,
        now_slot,
        anchor_window_slots=anchor_window_slots,
        ledger=ledger,
        slash_fraction=slash_fraction,
    )
    if wh["withholding"]:
        return {
            "settled": False,
            "paid_sol": 0.0,
            "reason": "withholding_forfeit",
            "forfeited_fee_sol": wh["fee_forfeited_sol"],
            "slashed": wh["slashed"],
            "slash_event": wh["slash_event"],
            "receipt_hash": wh["receipt_hash"],
        }
    return {
        "settled": False,
        "paid_sol": 0.0,
        "reason": wh["reason"],
        "withholding": False,
        "receipt_hash": inc["receipt_hash"],
    }


# ---------------------------------------------------------------------------
# Item 11: Canonical trace CBOR (RFC 8949 §4.2) + pinned reference kernel
# ---------------------------------------------------------------------------

def _cbor_head(major: int, n: int) -> bytes:
    if n < 0:
        raise CborError("negative length/value")
    if n < 24:
        return bytes([(major << 5) | n])
    if n < 256:
        return bytes([(major << 5) | 24, n])
    if n < 65536:
        return bytes([(major << 5) | 25]) + n.to_bytes(2, "big")
    if n < 2 ** 32:
        return bytes([(major << 5) | 26]) + n.to_bytes(4, "big")
    if n < 2 ** 64:
        return bytes([(major << 5) | 27]) + n.to_bytes(8, "big")
    raise CborError("integer too large for CBOR")


def cbor_encode(obj: Any) -> bytes:
    """Deterministic CBOR encoding (RFC 8949 §4.2 core deterministic).

    Definite lengths only, shortest integer forms, map keys sorted by the
    bytewise lexicographic order of their deterministic encodings, no
    indefinite encodings, no tags, no floats (trace weights are int16).
    """
    if obj is None:
        return b"\xf6"
    if isinstance(obj, bool):
        return b"\xf5" if obj else b"\xf4"
    if isinstance(obj, int):
        if obj >= 0:
            return _cbor_head(0, obj)
        return _cbor_head(1, -1 - obj)
    if isinstance(obj, (bytes, bytearray, memoryview)):
        raw = bytes(obj)
        return _cbor_head(2, len(raw)) + raw
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(obj, (list, tuple)):
        return _cbor_head(4, len(obj)) + b"".join(cbor_encode(x) for x in obj)
    if isinstance(obj, Mapping):
        items = []
        for k, v in obj.items():
            ek = cbor_encode(k)
            ev = cbor_encode(v)
            items.append((ek, ev))
        items.sort(key=lambda kv: kv[0])  # bytewise lexicographic (§4.2)
        for i in range(1, len(items)):
            if items[i][0] == items[i - 1][0]:
                raise CborError("duplicate encoded map key")
        body = b"".join(ek + ev for ek, ev in items)
        return _cbor_head(5, len(items)) + body
    if isinstance(obj, float):
        raise CborError(
            "canonical trace has no floats; quantize weights to int16"
        )
    raise CborError(f"unsupported CBOR type {type(obj).__name__}")


def cbor_decode(data: bytes) -> Any:
    """Minimal decoder for the deterministic subset produced by cbor_encode."""
    raw = bytes(data)
    pos = 0

    def read_len(ai: int) -> int:
        nonlocal pos
        if ai < 24:
            return ai
        if ai == 24:
            v = raw[pos]; pos += 1; return v
        if ai == 25:
            v = int.from_bytes(raw[pos:pos + 2], "big"); pos += 2; return v
        if ai == 26:
            v = int.from_bytes(raw[pos:pos + 4], "big"); pos += 4; return v
        if ai == 27:
            v = int.from_bytes(raw[pos:pos + 8], "big"); pos += 8; return v
        raise CborError(f"unsupported additional info {ai}")

    def decode() -> Any:
        nonlocal pos
        if pos >= len(raw):
            raise CborError("truncated CBOR")
        ib = raw[pos]; pos += 1
        major = ib >> 5
        ai = ib & 0x1F
        if major == 0:
            return read_len(ai)
        if major == 1:
            return -1 - read_len(ai)
        if major == 2:
            n = read_len(ai)
            v = raw[pos:pos + n]; pos += n
            if len(v) != n:
                raise CborError("truncated byte string")
            return v
        if major == 3:
            n = read_len(ai)
            v = raw[pos:pos + n]; pos += n
            if len(v) != n:
                raise CborError("truncated text string")
            return v.decode("utf-8")
        if major == 4:
            n = read_len(ai)
            return [decode() for _ in range(n)]
        if major == 5:
            n = read_len(ai)
            out = {}
            for _ in range(n):
                k = decode()
                v = decode()
                out[k] = v
            return out
        if major == 7:
            if ib == 0xF4:
                return False
            if ib == 0xF5:
                return True
            if ib == 0xF6:
                return None
            if ib == 0xF7:
                return None
        raise CborError(f"unsupported CBOR major {major}")

    value = decode()
    if pos != len(raw):
        raise CborError("trailing CBOR bytes")
    return value


TRACE_FIELDS = ("f_version", "slot", "request_id", "pool", "node_set", "chunks")
CHUNK_FIELDS = ("chunk_idx", "layers")
LAYER_FIELDS = ("layer", "experts", "weights")


def canonical_trace(trace: Mapping[str, Any]) -> dict:
    """Validate schema and return a fresh dict in declared field order."""
    if not isinstance(trace, Mapping):
        raise TraceError("trace must be a mapping")
    keys = set(trace.keys())
    if keys != set(TRACE_FIELDS):
        raise TraceError(
            f"trace fields must be exactly {TRACE_FIELDS}, got {tuple(trace.keys())}"
        )
    f_version = trace["f_version"]
    if not isinstance(f_version, str) or not f_version:
        raise TraceError("f_version must be a non-empty string")
    slot = trace["slot"]
    if isinstance(slot, bool) or not isinstance(slot, int) or slot < 0:
        raise TraceError("slot must be a non-negative int")
    request_id = trace["request_id"]
    if not isinstance(request_id, str) or not request_id:
        raise TraceError("request_id must be a non-empty string")
    pool = trace["pool"]
    if not isinstance(pool, str) or not pool:
        raise TraceError("pool must be a non-empty string")
    node_set = trace["node_set"]
    if not isinstance(node_set, (list, tuple)) or not node_set:
        raise TraceError("node_set must be a non-empty list of strings")
    if any(not isinstance(x, str) or not x for x in node_set):
        raise TraceError("node_set entries must be non-empty strings")
    chunks = trace["chunks"]
    if not isinstance(chunks, (list, tuple)) or not chunks:
        raise TraceError("chunks must be a non-empty list")
    norm_chunks = []
    for chunk in chunks:
        if not isinstance(chunk, Mapping) or set(chunk.keys()) != set(CHUNK_FIELDS):
            raise TraceError(f"chunk fields must be exactly {CHUNK_FIELDS}")
        ci = chunk["chunk_idx"]
        if isinstance(ci, bool) or not isinstance(ci, int) or ci < 0:
            raise TraceError("chunk_idx must be a non-negative int")
        layers = chunk["layers"]
        if not isinstance(layers, (list, tuple)) or not layers:
            raise TraceError("chunk layers must be a non-empty list")
        norm_layers = []
        for layer in layers:
            if not isinstance(layer, Mapping) or set(layer.keys()) != set(LAYER_FIELDS):
                raise TraceError(f"layer fields must be exactly {LAYER_FIELDS}")
            li = layer["layer"]
            if isinstance(li, bool) or not isinstance(li, int) or li < 0:
                raise TraceError("layer must be a non-negative int")
            experts = layer["experts"]
            weights = layer["weights"]
            if not isinstance(experts, (list, tuple)) or not experts:
                raise TraceError("experts must be a non-empty list")
            if any(not isinstance(e, str) or not e for e in experts):
                raise TraceError("experts must be non-empty hash strings")
            if not isinstance(weights, (list, tuple)) or len(weights) != len(experts):
                raise TraceError("weights must be a list of int16 with one per expert")
            norm_weights = []
            for w in weights:
                if isinstance(w, bool) or not isinstance(w, int):
                    raise TraceError("weights must be int16 integers")
                if not (-32768 <= w <= 32767):
                    raise TraceError(f"weight {w} outside int16 range")
                norm_weights.append(w)
            norm_layers.append(
                {"layer": li, "experts": list(experts), "weights": norm_weights}
            )
        norm_chunks.append({"chunk_idx": ci, "layers": norm_layers})
    return {
        "f_version": f_version,
        "slot": slot,
        "request_id": request_id,
        "pool": pool,
        "node_set": list(node_set),
        "chunks": norm_chunks,
    }


def trace_cbor(trace: Mapping[str, Any]) -> bytes:
    return cbor_encode(canonical_trace(trace))


def trace_hash(trace: Mapping[str, Any]) -> str:
    return sha256_hex(trace_cbor(trace))


@dataclass(frozen=True)
class ReplayRequest:
    f_version: str
    slot: int
    request_id: str
    pool: str
    node_set: tuple[str, ...]
    candidate_experts: tuple[str, ...]
    top_k: int = 2
    dim: int = 8


def _kernel_vector(tag: str, key: Any, dim: int) -> list[int]:
    h = hashlib.sha256(
        TRACE_DOMAIN.encode("ascii") + b"|" + tag.encode("ascii") + b"|" + str(key).encode("utf-8")
    ).digest()
    return [int.from_bytes(h[i:i + 2], "big") % 97 for i in range(0, dim * 2, 2)]


class PinnedReferenceKernel:
    """Pinned CPU reference kernel for replaying router traces.

    Pure deterministic function: scores/weights are recomputed from the
    request header, chunk/layer indices, and expert hashes.  In production
    this is the pinned fixed-point kernel set of §13; any node-side drift in
    the last digits is covered by the tolerance band, while an off-trace pick
    or a weight outside tolerance reproduces exactly on this kernel.
    """

    kernel_id = PINNED_KERNEL_ID
    pinned = True

    def compute_layer(
        self, request: ReplayRequest, chunk_idx: int, layer: int
    ) -> tuple[list[str], list[int]]:
        dim = int(request.dim)
        x = _kernel_vector(
            "x", f"{request.request_id}|{request.slot}|{request.pool}|{chunk_idx}|{layer}", dim
        )
        scored = []
        for expert in request.candidate_experts:
            v = _kernel_vector("expert", expert, dim)
            dot = sum(a * b for a, b in zip(x, v))
            scored.append((abs(dot), expert))
        # Deterministic top-k: higher score first, tie break by expert hash.
        scored.sort(key=lambda t: (-t[0], t[1]))
        chosen = scored[: int(request.top_k)]
        total = sum(s for s, _ in chosen)
        if total <= 0:
            weights = [32767 // len(chosen)] * len(chosen)
        else:
            weights = [int(round(32767 * s / total)) for s, _ in chosen]
            # Keep int16 bounds and deterministic sum repair.
            weights = [max(-32768, min(32767, w)) for w in weights]
        return [e for _, e in chosen], weights

    def replay(self, request: ReplayRequest, template_trace: Mapping[str, Any]) -> dict:
        """Return the expected canonical trace for the same chunk/layer shape."""
        trace = canonical_trace(template_trace)
        out_chunks = []
        for chunk in trace["chunks"]:
            out_layers = []
            for layer in chunk["layers"]:
                experts, weights = self.compute_layer(
                    request, int(chunk["chunk_idx"]), int(layer["layer"])
                )
                out_layers.append(
                    {"layer": int(layer["layer"]), "experts": experts, "weights": weights}
                )
            out_chunks.append({"chunk_idx": int(chunk["chunk_idx"]), "layers": out_layers})
        return {
            "f_version": trace["f_version"],
            "slot": trace["slot"],
            "request_id": trace["request_id"],
            "pool": trace["pool"],
            "node_set": list(trace["node_set"]),
            "chunks": out_chunks,
        }


def make_honest_trace(
    request: ReplayRequest,
    kernel: PinnedReferenceKernel | None = None,
    *,
    chunk_indices: Sequence[int] = (0,),
    layers: Sequence[int] = (0, 1),
) -> dict:
    """Build the exact trace a pinned kernel produces for ``request``."""
    kernel = kernel or PinnedReferenceKernel()
    chunks = []
    for ci in chunk_indices:
        out_layers = []
        for layer in layers:
            experts, weights = kernel.compute_layer(request, int(ci), int(layer))
            out_layers.append({"layer": int(layer), "experts": experts, "weights": weights})
        chunks.append({"chunk_idx": int(ci), "layers": out_layers})
    return canonical_trace(
        {
            "f_version": request.f_version,
            "slot": int(request.slot),
            "request_id": request.request_id,
            "pool": request.pool,
            "node_set": list(request.node_set),
            "chunks": chunks,
        }
    )


def compare_traces(
    expected: Mapping[str, Any],
    actual: Mapping[str, Any],
    *,
    weight_tolerance: int = WEIGHT_TOLERANCE_INT16,
) -> dict:
    """Compare two canonical traces; tolerance band applies to int16 weights."""
    exp = canonical_trace(expected)
    act = canonical_trace(actual)
    mismatches: list[dict] = []
    for field in ("f_version", "slot", "request_id", "pool", "node_set"):
        if exp[field] != act[field]:
            mismatches.append({"kind": "header", "field": field,
                               "expected": exp[field], "actual": act[field]})
    if len(exp["chunks"]) != len(act["chunks"]):
        mismatches.append({"kind": "structure", "detail": "chunk_count"})
    else:
        for ec, ac in zip(exp["chunks"], act["chunks"]):
            if ec["chunk_idx"] != ac["chunk_idx"]:
                mismatches.append({"kind": "structure", "detail": "chunk_idx",
                                   "expected": ec["chunk_idx"], "actual": ac["chunk_idx"]})
            if len(ec["layers"]) != len(ac["layers"]):
                mismatches.append({"kind": "structure", "detail": "layer_count"})
                continue
            for el, al in zip(ec["layers"], ac["layers"]):
                if el["layer"] != al["layer"]:
                    mismatches.append({"kind": "structure", "detail": "layer",
                                       "expected": el["layer"], "actual": al["layer"]})
                if el["experts"] != al["experts"]:
                    mismatches.append(
                        {
                            "kind": "experts",
                            "layer": el["layer"],
                            "expected": el["experts"],
                            "actual": al["experts"],
                        }
                    )
                elif len(el["weights"]) != len(al["weights"]):
                    mismatches.append({"kind": "weights_len", "layer": el["layer"]})
                else:
                    diffs = [abs(a - b) for a, b in zip(el["weights"], al["weights"])]
                    if any(d > int(weight_tolerance) for d in diffs):
                        mismatches.append(
                            {
                                "kind": "weights_outside_tolerance",
                                "layer": el["layer"],
                                "max_abs_diff": max(diffs),
                                "tolerance": int(weight_tolerance),
                                "expected": el["weights"],
                                "actual": al["weights"],
                            }
                        )
    return {
        "match": len(mismatches) == 0,
        "mismatches": mismatches,
        "weight_tolerance": int(weight_tolerance),
    }


def apply_tolerance_noise(
    trace: Mapping[str, Any],
    seed: Any,
    *,
    max_delta: int = WEIGHT_TOLERANCE_INT16,
) -> dict:
    """Apply deterministic noise inside the tolerance band (honest drift)."""
    out = canonical_trace(trace)
    if max_delta <= 0:
        return out
    stream = _seed_bytes(seed)
    counter = 0
    for chunk in out["chunks"]:
        for layer in chunk["layers"]:
            nw = []
            for w in layer["weights"]:
                h = hashlib.sha256(stream + b"|noise|" + str(counter).encode("ascii")).digest()
                counter += 1
                delta = (h[0] % (2 * int(max_delta) + 1)) - int(max_delta)
                nw.append(max(-32768, min(32767, int(w) + delta)))
            layer["weights"] = nw
    return out


def verify_trace_replay(
    request: ReplayRequest,
    trace: Mapping[str, Any],
    *,
    kernel: Any | None = None,
    reruns: int = 2,
    weight_tolerance: int = WEIGHT_TOLERANCE_INT16,
) -> dict:
    """Replay a trace on the pinned reference kernel.

    A mismatch counts (slashable) only if it reproduces on the pinned
    reference kernel: the kernel must be pinned, repeated reference runs must
    agree, and the mismatch must appear in every run.  Any unpinned kernel,
    internal reference drift, or within-tolerance difference never slashes.
    """
    kernel = kernel or PinnedReferenceKernel()
    if not getattr(kernel, "pinned", False):
        return {
            "match": None,
            "slashable": False,
            "reason": "unpinned_kernel_mismatch_does_not_count",
            "kernel_id": getattr(kernel, "kernel_id", "unknown"),
            "mismatches": [],
        }
    try:
        actual = canonical_trace(trace)
    except TraceError as exc:
        return {
            "match": False,
            "slashable": True,
            "reason": "invalid_trace_schema_reproduced",
            "kernel_id": getattr(kernel, "kernel_id", "pinned"),
            "mismatches": [{"kind": "schema", "detail": str(exc)}],
        }
    reference_traces = []
    for _ in range(max(1, int(reruns))):
        expected = kernel.replay(request, actual)
        reference_traces.append(trace_hash(expected))
    if len(set(reference_traces)) != 1:
        return {
            "match": None,
            "slashable": False,
            "reason": "reference_kernel_nondeterministic_no_slash",
            "kernel_id": getattr(kernel, "kernel_id", "pinned"),
            "mismatches": [],
        }
    expected = kernel.replay(request, actual)
    comparison = compare_traces(expected, actual, weight_tolerance=weight_tolerance)
    if comparison["match"]:
        return {
            "match": True,
            "slashable": False,
            "reason": "match_on_pinned_reference_kernel",
            "kernel_id": getattr(kernel, "kernel_id", "pinned"),
            "reference_trace_hash": reference_traces[0],
            "mismatches": [],
            "weight_tolerance": int(weight_tolerance),
        }
    return {
        "match": False,
        "slashable": True,
        "reason": "mismatch_reproduced_on_pinned_reference_kernel",
        "kernel_id": getattr(kernel, "kernel_id", "pinned"),
        "reference_trace_hash": reference_traces[0],
        "mismatches": comparison["mismatches"],
        "reference_reruns_agree": True,
        "weight_tolerance": int(weight_tolerance),
    }


# ---------------------------------------------------------------------------
# Item 12: Verifier conflict graph
# ---------------------------------------------------------------------------

def owner_node(owner: str) -> str:
    return f"owner:{owner}"


def _funding_components(paths: Iterable[Any]) -> set[str]:
    comps: set[str] = set()
    for p in paths or ():
        if isinstance(p, (list, tuple)):
            parts = [str(x) for x in p]
        else:
            parts = [x for x in str(p).replace("->", "/").split("/") if x]
        comps.update(parts)
    return comps


class ConflictGraph:
    """Undirected conflict graph over keys and declared owner nodes.

    * Keys declare an owner (owner declaration is mandatory).
    * Edges: key-owner declaration edge; co-signing keys (clique); keys that
      share any funding-path component; key pairs whose verification events
      reach ``repeated_verify_threshold`` (default 2, either direction).
    * Verifier sampling is stake-weighted over declared keys at graph
      distance >= 2 from the serving node (key and declared owner) and from
      the expert owner.
    """

    def __init__(self, repeated_verify_threshold: int = 2) -> None:
        self.repeated_verify_threshold = int(repeated_verify_threshold)
        self._adj: dict[str, set[str]] = {}
        self.declarations: dict[str, dict] = {}
        self._funding: dict[str, set[str]] = {}
        self._funding_users: dict[str, set[str]] = {}
        self._verify_counts: dict[tuple[str, str], int] = {}

    def _node(self, name: str) -> None:
        self._adj.setdefault(name, set())

    def _edge(self, a: str, b: str) -> None:
        if a == b:
            return
        self._node(a)
        self._node(b)
        self._adj[a].add(b)
        self._adj[b].add(a)

    def declare_key(
        self,
        key_id: str,
        owner: str,
        stake: float,
        *,
        funding_paths: Iterable[Any] = (),
    ) -> dict:
        key_id = str(key_id)
        owner = str(owner)
        if not key_id or not owner:
            raise ConflictGraphError("key_id and owner are required")
        if key_id.startswith("owner:"):
            raise ConflictGraphError("key ids may not start with 'owner:'")
        if float(stake) < 0:
            raise ConflictGraphError("stake cannot be negative")
        self.declarations[key_id] = {
            "key_id": key_id,
            "owner": owner,
            "stake": round(float(stake), 9),
            "funding_paths": list(funding_paths),
        }
        self._node(key_id)
        self._edge(key_id, owner_node(owner))
        for comp in _funding_components(funding_paths):
            self._funding.setdefault(key_id, set()).add(comp)
            users = self._funding_users.setdefault(comp, set())
            for other in users:
                self._edge(key_id, other)
            users.add(key_id)
            self._funding[key_id].add(comp)
        return dict(self.declarations[key_id])

    def add_funding_path(self, key_id: str, path: Any) -> None:
        self._require_key(key_id)
        for comp in _funding_components([path]):
            self._funding.setdefault(key_id, set()).add(comp)
            users = self._funding_users.setdefault(comp, set())
            for other in users:
                self._edge(key_id, other)
            users.add(key_id)

    def add_cosign(self, keys: Iterable[str]) -> None:
        ks = [str(k) for k in keys]
        if len(ks) < 2:
            raise ConflictGraphError("co-sign needs at least two keys")
        for k in ks:
            self._require_key(k)
        for i in range(len(ks)):
            for j in range(i + 1, len(ks)):
                self._edge(ks[i], ks[j])

    def record_verify(self, verifier_key: str, target_key: str) -> dict:
        self._require_key(verifier_key)
        self._require_key(target_key)
        a, b = sorted((str(verifier_key), str(target_key)))
        if a == b:
            # Self-verification is already distance 0 from the node itself.
            return {"pair": (a, b), "count": self._verify_counts.get((a, b), 0) + 1,
                    "edge": False, "self": True}
        count = self._verify_counts.get((a, b), 0) + 1
        self._verify_counts[(a, b)] = count
        edged = False
        if count >= self.repeated_verify_threshold:
            self._edge(a, b)
            edged = True
        return {"pair": (a, b), "count": count, "edge": edged, "self": False}

    def _require_key(self, key_id: str) -> None:
        if str(key_id) not in self.declarations:
            raise ConflictGraphError(f"key {key_id!r} must declare an owner first")

    def stake(self, key_id: str) -> float:
        d = self.declarations.get(str(key_id))
        return float(d["stake"]) if d else 0.0

    def neighbors(self, node: str) -> list[str]:
        return sorted(self._adj.get(str(node), set()))

    def distance(self, a: str, b: str) -> int | None:
        """Graph distance; None if disconnected or unknown."""
        a, b = str(a), str(b)
        if a == b:
            return 0
        if a not in self._adj or b not in self._adj:
            return None
        seen = {a}
        frontier = [a]
        dist = 0
        while frontier:
            dist += 1
            nxt = []
            for cur in frontier:
                for nb in self._adj[cur]:
                    if nb == b:
                        return dist
                    if nb not in seen:
                        seen.add(nb)
                        nxt.append(nb)
            frontier = nxt
        return None

    def _dist_ok(self, key_id: str, target: str) -> bool:
        d = self.distance(key_id, target)
        return d is None or d >= 2

    def eligible_verifiers(
        self, node_key: str, expert_owner: str, *, node_owner: str | None = None
    ) -> list[str]:
        node_key = str(node_key)
        if node_key not in self.declarations:
            raise ConflictGraphError(f"node key {node_key!r} not declared")
        if node_owner is None:
            node_owner = self.declarations[node_key]["owner"]
        node_owner_node = owner_node(str(node_owner))
        expert_owner_node = owner_node(str(expert_owner))
        eligible = []
        for key, decl in self.declarations.items():
            if key == node_key:
                continue
            if float(decl["stake"]) <= 0.0:
                continue
            if not self._dist_ok(key, node_key):
                continue
            if not self._dist_ok(key, node_owner_node):
                continue
            if not self._dist_ok(key, expert_owner_node):
                continue
            eligible.append(key)
        return sorted(eligible)

    def sample_verifier(
        self,
        node_key: str,
        expert_owner: str,
        seed: Any,
        *,
        node_owner: str | None = None,
        exclude: Iterable[str] = (),
    ) -> dict:
        """Stake-weighted deterministic verifier draw at distance >= 2."""
        elig = [k for k in self.eligible_verifiers(node_key, expert_owner, node_owner=node_owner)
                if k not in set(exclude)]
        if not elig:
            raise NoEligibleVerifier("no eligible verifier at graph distance >= 2")
        weights = [self.stake(k) for k in elig]
        total = sum(weights)
        seed_bytes = _seed_bytes(seed)
        draw_bytes = hashlib.sha256(
            b"holoio-verifier-sample-v09|" + seed_bytes + b"|" + str(node_key).encode("utf-8")
            + b"|" + str(expert_owner).encode("utf-8")
        ).digest()
        u = int.from_bytes(draw_bytes, "big") / float(1 << 256)
        target = u * total
        acc = 0.0
        chosen = elig[-1]
        for k, w in zip(elig, weights):
            acc += w
            if target < acc:
                chosen = k
                break
        return {
            "verifier": chosen,
            "stake": self.stake(chosen),
            "total_eligible_stake": round(total, 9),
            "eligible": elig,
            "u": u,
            "distance_key": self.distance(chosen, node_key),
            "distance_node_owner": self.distance(chosen, owner_node(str(node_owner or self.declarations[node_key]["owner"]))),
            "distance_expert_owner": self.distance(chosen, owner_node(str(expert_owner))),
        }


def slash_covering_verifier(
    ledger: StakeLedger,
    verifier_key: str,
    receipt_id: str,
    *,
    mismatch_reproduced_on_pinned_kernel: bool = True,
    retract_upheld_by: int = 2,
    k_required: int = 2,
    fraction: float = 1.0,
) -> dict:
    """Slash a verifier that covered a mismatch (retract upheld by k others)."""
    if not mismatch_reproduced_on_pinned_kernel:
        return {
            "slashed": False,
            "reason": "mismatch_not_reproduced_on_pinned_kernel",
            "slash_event": None,
        }
    if int(retract_upheld_by) < int(k_required):
        return {
            "slashed": False,
            "reason": "retract_not_upheld_by_k_others",
            "slash_event": None,
        }
    event = ledger.slash(
        verifier_key,
        reason="covered_mismatch",
        receipt_ids=[receipt_id],
        fraction=fraction,
        slash_id=sha256_hex(
            canonical_json(
                {
                    "domain": "holoio-verifier-cover-slash-v09",
                    "verifier": str(verifier_key),
                    "receipt_id": str(receipt_id),
                }
            )
        ),
    )
    return {
        "slashed": bool(event["applied"]),
        "reason": "covering_mismatch_slash",
        "slash_event": event,
    }


# ---------------------------------------------------------------------------
# Item 13: Audit confidence and item 8 simulation
# ---------------------------------------------------------------------------

def catch_probability(c: float, p: float, N: int) -> float:
    """1 - (1 - c*p)^N for cheat fraction c, audit rate p, N calls."""
    c = float(c)
    p = float(p)
    if not (0.0 <= c <= 1.0) or not (0.0 <= p <= 1.0):
        raise ValueError("c and p must be in [0, 1]")
    if int(N) < 0:
        raise ValueError("N must be >= 0")
    return 1.0 - (1.0 - c * p) ** int(N)


def calls_for_confidence(c: float, p: float, confidence: float) -> int:
    """Smallest N with catch_probability(c, p, N) >= confidence."""
    q = float(c) * float(p)
    if q <= 0.0:
        return 10 ** 18 if float(confidence) > 0.0 else 0
    if q >= 1.0:
        return 1 if float(confidence) > 0.0 else 0
    if not (0.0 < float(confidence) < 1.0):
        raise ValueError("confidence must be in (0, 1)")
    return int(math.ceil(math.log(1.0 - float(confidence)) / math.log(1.0 - q)))


def _quantile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return float("nan")
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (len(sorted_vals) - 1) * float(q)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac)


def simulate_catch_times(
    *,
    seeds: int = 100,
    c: float = 0.05,
    p: float = 0.01,
    max_calls: int = 20000,
    seed_prefix: str = "holoio-v09-item8",
) -> dict:
    """Item 8 catch-time distribution over >= 100 deterministic seeds.

    Each call is cheated with probability c and audited (independently) with
    probability p, so per-call catch probability is c*p and survival is
    (1 - c*p)^N.  One uniform draw per call (cheat AND audit) is equivalent
    to two independent draws and keeps the simulation reproducible.
    """
    if int(seeds) < 100:
        raise ValueError("SPEC §2.9 item 13 requires at least 100 seeds")
    if int(max_calls) < 1:
        raise ValueError("max_calls must be >= 1")
    q = float(c) * float(p)
    catch_times: list[int | None] = []
    audits = 0
    cheat_calls = 0
    for i in range(int(seeds)):
        digest = hashlib.sha256(
            seed_prefix.encode("utf-8") + b"|" + str(i).encode("ascii")
        ).digest()
        rng = random.Random(int.from_bytes(digest[:8], "big"))
        caught_at: int | None = None
        for call in range(1, int(max_calls) + 1):
            u = rng.random()
            if u < q:
                caught_at = call
                break
        catch_times.append(caught_at)
    caught_vals = sorted(t for t in catch_times if t is not None)
    caught_count = len(caught_vals)
    distribution = {
        "min": int(caught_vals[0]) if caught_vals else None,
        "p10": _quantile(caught_vals, 0.10) if caught_vals else None,
        "p25": _quantile(caught_vals, 0.25) if caught_vals else None,
        "median": _quantile(caught_vals, 0.50) if caught_vals else None,
        "mean": round(sum(caught_vals) / caught_count, 3) if caught_vals else None,
        "p75": _quantile(caught_vals, 0.75) if caught_vals else None,
        "p90": _quantile(caught_vals, 0.90) if caught_vals else None,
        "p95": _quantile(caught_vals, 0.95) if caught_vals else None,
        "p99": _quantile(caught_vals, 0.99) if caught_vals else None,
        "max": int(caught_vals[-1]) if caught_vals else None,
    }
    horizons = [1000, 9200, int(max_calls)]
    empirical_by_horizon = {}
    for h in horizons:
        if h <= int(max_calls):
            emp = sum(1 for t in catch_times if t is not None and t <= h) / float(seeds)
        else:
            emp = None
        empirical_by_horizon[str(h)] = {
            "empirical_catch_fraction": emp,
            "formula_catch_probability": catch_probability(c, p, h),
        }
    return {
        "seeds": int(seeds),
        "c": float(c),
        "p": float(p),
        "max_calls": int(max_calls),
        "per_call_catch_prob": q,
        "caught": caught_count,
        "censored": int(seeds) - caught_count,
        "empirical_catch_fraction": caught_count / float(seeds),
        "formula_catch_probability_at_max": catch_probability(c, p, max_calls),
        "distribution": distribution,
        "by_horizon": empirical_by_horizon,
        "theoretical": {
            "mean_calls": round(1.0 / q, 3) if q > 0 else None,
            "median_calls": round(math.log(0.5) / math.log(1.0 - q), 3) if 0 < q < 1 else None,
            "calls_for_99pct_confidence": calls_for_confidence(c, p, 0.99) if q > 0 else None,
        },
        "catch_times": catch_times,
    }


def simulate_honest_node(
    *,
    seeds: int = 100,
    p_audit: float = 0.01,
    calls_per_seed: int = 5000,
    disputes_per_seed: int = 3,
    seed_prefix: str = "holoio-v09-honest",
) -> dict:
    """Honest node: tolerance-band noise + disputes -> zero slashes."""
    if int(seeds) < 100:
        raise ValueError("item 8 requires at least 100 seeds")
    start_stake = 100.0
    total_audits = 0
    total_disputes = 0
    total_rejected = 0
    total_slashes = 0
    all_zero = True
    tolerance_diffs = 0
    for i in range(int(seeds)):
        digest = hashlib.sha256(
            seed_prefix.encode("utf-8") + b"|" + str(i).encode("ascii")
        ).digest()
        rng = random.Random(int.from_bytes(digest[:8], "big"))
        ledger = StakeLedger({"honest-node": start_stake})
        kernel = PinnedReferenceKernel()
        request = ReplayRequest(
            f_version="f1",
            slot=1000 + i,
            request_id=f"honest-{i}",
            pool="pool-solana-idl",
            node_set=("node-honest",),
            candidate_experts=(f"expert-{i}-a", f"expert-{i}-b", f"expert-{i}-c"),
            top_k=2,
        )
        base_trace = make_honest_trace(request, kernel)
        for call in range(1, int(calls_per_seed) + 1):
            if rng.random() < p_audit:
                total_audits += 1
                # Tolerance-band noise: within tolerance, never slashable.
                noisy = apply_tolerance_noise(
                    base_trace, f"{seed_prefix}|{i}|{call}", max_delta=WEIGHT_TOLERANCE_INT16
                )
                # Count how often noise actually perturbed a weight.
                if noisy != base_trace:
                    tolerance_diffs += 1
                res = verify_trace_replay(
                    request, noisy, kernel=kernel, weight_tolerance=WEIGHT_TOLERANCE_INT16
                )
                if res["slashable"]:
                    ledger.slash("honest-node", reason="false_mismatch", slash_id=f"false-{i}-{call}")
                    total_slashes += 1
                    all_zero = False
        # Disputes filed against the honest node: replay rejects them.
        for d in range(int(disputes_per_seed)):
            total_disputes += 1
            noisy = apply_tolerance_noise(
                base_trace, f"{seed_prefix}|dispute|{i}|{d}", max_delta=WEIGHT_TOLERANCE_INT16
            )
            res = verify_trace_replay(
                request, noisy, kernel=kernel, weight_tolerance=WEIGHT_TOLERANCE_INT16
            )
            if res["slashable"]:
                ledger.slash("honest-node", reason="dispute_upheld", slash_id=f"disp-{i}-{d}")
                total_slashes += 1
                all_zero = False
            else:
                total_rejected += 1
        if ledger.events or ledger.stake("honest-node") != start_stake or ledger.trust("honest-node") != 1.0:
            all_zero = False
    return {
        "seeds": int(seeds),
        "calls_per_seed": int(calls_per_seed),
        "p_audit": float(p_audit),
        "audits_run": total_audits,
        "disputes_filed": total_disputes,
        "disputes_rejected": total_rejected,
        "slashes": total_slashes,
        "honest_zero_slashes": bool(all_zero),
        "tolerance_band_noise_events": tolerance_diffs,
        "weight_tolerance_int16": WEIGHT_TOLERANCE_INT16,
    }


__all__ = [
    "D", "COMMITTEE_T", "COMMITTEE_N", "KAPPA", "KICKBACK_MARGIN",
    "AUDIT_RATE_DEFAULT", "AUDIT_RATE_HIGH_VALUE", "CHALLENGE_WINDOW_W",
    "ANCHOR_WINDOW_SLOTS", "FEE_REF_WINDOW_SLOTS", "PINNED_KERNEL_ID",
    "BeaconError", "CommitteePending", "DomainListingRefused", "TraceError",
    "CborError", "ConflictGraphError", "NoEligibleVerifier",
    "slot_hash_seed", "combine_beacon_seed", "mock_slot_hash",
    "CommitteeVRF", "default_committee_vrf", "BeaconResult", "derive_beacon",
    "audit_ticket", "audit_fraction", "is_audited", "select_audited_receipts",
    "FeeRecord", "median_fee_ref", "StakeRequirement", "compute_stake_requirement",
    "evaluate_domain_listing", "StakeAccount", "OnChainStakeProgram",
    "min_withdrawal_cooldown", "check_withdrawal",
    "SigningKey", "SignedReceipt", "receipt_hash", "sign_receipt",
    "verify_receipt_signature", "AnchorBatch", "build_anchor_batch",
    "check_inclusion", "StakeLedger", "prove_withholding", "settle_payment",
    "cbor_encode", "cbor_decode", "canonical_trace", "trace_cbor", "trace_hash",
    "ReplayRequest", "PinnedReferenceKernel", "make_honest_trace",
    "compare_traces", "apply_tolerance_noise", "verify_trace_replay",
    "owner_node", "ConflictGraph", "slash_covering_verifier",
    "catch_probability", "calls_for_confidence", "simulate_catch_times",
    "simulate_honest_node",
]
