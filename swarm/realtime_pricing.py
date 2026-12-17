"""Realtime bonding-curve style charges (deterministic integer micro-USD).

Mechanic
--------
Each domain / expert has a price curve:

    price(t) = clamp(base + decayed_bumps(t), floor, ceiling)
    decayed_bumps(t) = sum_i bump * units_i * 0.5 ** ((t - ts_i) / half_life)

- On every paid use at time ts_i the curve bumps by ``bump_micro_usd * units``.
- Between uses the bump decays smoothly (exponential half-life).
- The result is clamped to [floor_micro_usd, ceiling_micro_usd].
- All arithmetic is deterministic fixed-point Q32 integer math, so every node
  computes the exact same price at a given timestamp from the same event list.

Routing value (never buys routing weight, only exposes price to selection):

    value(expert) = arrow_score * trust / effective_price_micro_usd

The lowest-cost / highest-trust / best Arrow-fit provider wins ties by id.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Sequence, Tuple

Q = 1 << 32  # fixed-point denominator (Q32)

__all__ = [
    "Q",
    "PriceCurve",
    "decay_factor_q32",
    "decayed_bump_micro_usd",
    "price_micro_usd",
    "add_use",
    "best_value_choice",
    "simulate_curve",
]


def decay_factor_q32(half_life_seconds: int) -> int:
    """Per-second multiplicative decay in Q32 fixed point for a half-life.

    ``factor ** half_life_seconds == 0.5`` (within fixed-point rounding).
    """
    if not isinstance(half_life_seconds, int) or half_life_seconds < 1:
        raise ValueError("half_life_seconds must be an int >= 1")
    return int(round((0.5 ** (1.0 / float(half_life_seconds))) * Q))


def _fmul(a: int, b: int) -> int:
    return (a * b) >> 32


def _fpow(base_q: int, exponent: int) -> int:
    """Fixed-point Q32 exponentiation by squaring."""
    if exponent < 0:
        raise ValueError("exponent must be >= 0")
    result = Q
    b = base_q
    e = exponent
    while e:
        if e & 1:
            result = _fmul(result, b)
        e >>= 1
        if e:
            b = _fmul(b, b)
    return result


@dataclass(frozen=True)
class PriceCurve:
    floor_micro_usd: int
    base_micro_usd: int
    ceiling_micro_usd: int
    bump_micro_usd: int
    half_life_seconds: int = 60

    def __post_init__(self) -> None:
        for name in ("floor_micro_usd", "base_micro_usd", "ceiling_micro_usd", "bump_micro_usd"):
            v = getattr(self, name)
            if not isinstance(v, int) or isinstance(v, bool):
                raise ValueError(f"{name} must be an int")
        if self.floor_micro_usd < 0:
            raise ValueError("floor_micro_usd must be >= 0")
        if self.bump_micro_usd < 0:
            raise ValueError("bump_micro_usd must be >= 0")
        if self.base_micro_usd < 0 or self.base_micro_usd > self.ceiling_micro_usd:
            raise ValueError("require 0 <= base <= ceiling")
        if not isinstance(self.half_life_seconds, int) or self.half_life_seconds < 1:
            raise ValueError("half_life_seconds must be an int >= 1")
        object.__setattr__(self, "decay_q32", decay_factor_q32(self.half_life_seconds))


def _normalize_events(events: Iterable[Tuple[int, int]], now: int) -> List[Tuple[int, int]]:
    if not isinstance(now, int) or isinstance(now, bool) or now < 0:
        raise ValueError("now must be a non-negative int timestamp")
    out: List[Tuple[int, int]] = []
    for ev in events:
        if len(ev) != 2:
            raise ValueError("event must be (timestamp_s, units)")
        ts, units = ev
        if not isinstance(ts, int) or isinstance(ts, bool) or ts < 0:
            raise ValueError("event timestamp must be a non-negative int")
        if ts > now:
            raise ValueError("event timestamp is in the future")
        if not isinstance(units, int) or isinstance(units, bool) or units < 0:
            raise ValueError("event units must be a non-negative int")
        if units:
            out.append((ts, units))
    return out


def decayed_bump_micro_usd(
    curve: PriceCurve,
    events: Iterable[Tuple[int, int]],
    now: int,
) -> int:
    """Total decayed bump in integer micro-USD at timestamp ``now``."""
    if not isinstance(curve, PriceCurve):
        raise TypeError("curve must be a PriceCurve")
    evs = _normalize_events(events, now)
    if not evs or curve.bump_micro_usd == 0:
        return 0
    total_q = 0  # sum of bump * units * decay_q32(age)  (units: micro_usd * Q)
    for ts, units in evs:
        remaining_q = _fpow(curve.decay_q32, now - ts)
        total_q += curve.bump_micro_usd * units * remaining_q
    return total_q >> 32


def price_micro_usd(
    curve: PriceCurve,
    events: Iterable[Tuple[int, int]],
    now: int,
) -> int:
    """Effective price in micro-USD at ``now`` (floor..ceiling clamped)."""
    bump = decayed_bump_micro_usd(curve, events, now)
    raw = curve.base_micro_usd + bump
    if raw < curve.floor_micro_usd:
        return curve.floor_micro_usd
    if raw > curve.ceiling_micro_usd:
        return curve.ceiling_micro_usd
    return raw


def add_use(events: Iterable[Tuple[int, int]], timestamp_s: int, units: int = 1) -> Tuple[Tuple[int, int], ...]:
    """Return a new event tuple with a use bump appended."""
    evs = list(events)
    if not isinstance(timestamp_s, int) or isinstance(timestamp_s, bool) or timestamp_s < 0:
        raise ValueError("timestamp_s must be a non-negative int")
    if not isinstance(units, int) or isinstance(units, bool) or units < 0:
        raise ValueError("units must be a non-negative int")
    if units:
        evs.append((timestamp_s, units))
    return tuple(sorted(evs))


def best_value_choice(
    candidates: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Pick best value = arrow_score * trust / price_usd.

    Each candidate dict must contain id, arrow_score, trust, price_micro_usd.
    Ties break deterministically by lowest id. Buying routing weight is not a
    field here on purpose.
    """
    if not candidates:
        raise ValueError("no candidates")
    best = None
    best_key = None
    for c in candidates:
        cid = str(c["id"])
        score = float(c["arrow_score"])
        trust = float(c["trust"])
        price = int(c["price_micro_usd"])
        if price <= 0:
            raise ValueError("price_micro_usd must be > 0")
        if score < 0 or trust < 0:
            raise ValueError("arrow_score and trust must be >= 0")
        # Compare exactly with cross-multiplication? Use float value with
        # deterministic id tie-break; values are small and finite.
        value = (score * trust) / float(price)
        key = (-value, cid)
        if best_key is None or key < best_key:
            best = c
            best_key = key
    assert best is not None
    return dict(best)


def simulate_curve(curve: PriceCurve, use_times: Sequence[int], horizon_s: int) -> List[Dict[str, int]]:
    """Sample the curve at each event time and every ``horizon_s`` step."""
    events: Tuple[Tuple[int, int], ...] = ()
    out: List[Dict[str, int]] = []
    for ts in sorted(use_times):
        events = add_use(events, ts)
        out.append({"t": ts, "event": 1, "price_micro_usd": price_micro_usd(curve, events, ts)})
    if use_times:
        last = max(use_times)
        for t in range(last + horizon_s, last + 5 * curve.half_life_seconds + 1, horizon_s):
            out.append({"t": t, "event": 0, "price_micro_usd": price_micro_usd(curve, events, t)})
    return out


# ---------------------------------------------------------------------------
# Scoped realtime rates: global, base-model, variant (category/adapter), node
# ---------------------------------------------------------------------------

BPS = 10_000


@dataclass(frozen=True)
class RateScope:
    """One independent surge curve (e.g. global, base, variant, node).

    Each scope has its own bump size in bps, its own half-life, and its own
    ceiling. Effective surge for the scope is 10000 + decayed_bump_bps,
    clamped to ceiling_bps (default 50000 = up to 5x).
    """

    bump_bps: int
    half_life_seconds: int = 60
    ceiling_bps: int = 50_000

    def __post_init__(self) -> None:
        if not isinstance(self.bump_bps, int) or isinstance(self.bump_bps, bool) or self.bump_bps < 0:
            raise ValueError("bump_bps must be an int >= 0")
        if not isinstance(self.ceiling_bps, int) or isinstance(self.ceiling_bps, bool) or self.ceiling_bps < BPS:
            raise ValueError("ceiling_bps must be an int >= 10000")
        if not isinstance(self.half_life_seconds, int) or isinstance(self.half_life_seconds, bool) or self.half_life_seconds < 1:
            raise ValueError("half_life_seconds must be an int >= 1")
        object.__setattr__(self, "decay_q32", decay_factor_q32(self.half_life_seconds))


@dataclass(frozen=True)
class ScopedPricingProfile:
    """Domain price bounds plus independent surge curves per scope."""

    floor_micro_usd: int
    base_micro_usd: int
    ceiling_micro_usd: int
    scopes: Dict[str, RateScope]
    scope_order: Tuple[str, ...] = ("global", "base", "variant", "node")

    def __post_init__(self) -> None:
        if not (isinstance(self.floor_micro_usd, int) and self.floor_micro_usd >= 0):
            raise ValueError("floor_micro_usd must be an int >= 0")
        if not (isinstance(self.ceiling_micro_usd, int) and self.ceiling_micro_usd >= self.floor_micro_usd):
            raise ValueError("ceiling_micro_usd must be >= floor_micro_usd")
        if not (isinstance(self.base_micro_usd, int) and 0 <= self.base_micro_usd <= self.ceiling_micro_usd):
            raise ValueError("require 0 <= base <= ceiling")
        if not isinstance(self.scopes, dict) or not self.scopes:
            raise ValueError("scopes must be a non-empty dict")
        for name, scope in self.scopes.items():
            if not isinstance(name, str) or not name:
                raise ValueError("scope names must be non-empty strings")
            if not isinstance(scope, RateScope):
                raise TypeError(f"scope {name!r} must be a RateScope")
        for name in self.scope_order:
            if name not in self.scopes:
                raise ValueError(f"profile missing scope {name!r}")


def _normalize_scoped_events(
    events_by_scope: Dict[str, Iterable[Tuple[int, int]]],
    now: int,
) -> Dict[str, Tuple[Tuple[int, int], ...]]:
    if not isinstance(events_by_scope, dict):
        raise TypeError("events_by_scope must be a dict")
    out: Dict[str, Tuple[Tuple[int, int], ...]] = {}
    for scope, evs in events_by_scope.items():
        norm = _normalize_events(evs, now)
        out[scope] = tuple(sorted(norm))
    return out


def scoped_use(
    events_by_scope: Dict[str, Iterable[Tuple[int, int]]],
    scopes: Iterable[str],
    timestamp_s: int,
    units: int = 1,
) -> Dict[str, Tuple[Tuple[int, int], ...]]:
    """Return a new event map with a bump appended to every listed scope."""
    if not isinstance(timestamp_s, int) or isinstance(timestamp_s, bool) or timestamp_s < 0:
        raise ValueError("timestamp_s must be a non-negative int")
    if not isinstance(units, int) or isinstance(units, bool) or units < 0:
        raise ValueError("units must be a non-negative int")
    out: Dict[str, Tuple[Tuple[int, int], ...]] = {
        k: tuple(v) for k, v in (events_by_scope or {}).items()
    }
    for scope in scopes:
        cur = list(out.get(scope, ()))
        if units:
            cur.append((timestamp_s, units))
            cur.sort()
        out[scope] = tuple(cur)
    return out


def _mult_q32_from_bps(bump_bps: int) -> int:
    """Fixed-point Q32 multiplier for one use: 1 + bump_bps/10000."""
    return (Q * (BPS + bump_bps)) // BPS


def _advance_decay_q32(m_q: int, decay_q: int, dt_s: int) -> int:
    """Decay excess above 1.0 (Q) by decay_q**dt_s in Q32."""
    if dt_s <= 0:
        return m_q
    if m_q <= Q:
        return Q
    f = _fpow(decay_q, dt_s)
    return Q + _fmul(m_q - Q, f)


def scope_multiplier_q32(scope: RateScope, events: Iterable[Tuple[int, int]], now: int) -> int:
    """Compounding multiplicative surge multiplier in Q32 at ``now``.

    Each use multiplies the current multiplier by (1 + bump_bps/10000); between
    uses the excess above 1.0 decays exponentially with the scope half-life.
    Clamped to [1.0, ceiling_bps/10000].
    """
    if not isinstance(scope, RateScope):
        raise TypeError("scope must be a RateScope")
    evs = _normalize_events(events, now)
    if not evs or scope.bump_bps == 0:
        return Q
    mult_q = _mult_q32_from_bps(scope.bump_bps)
    ceiling_q = (Q * scope.ceiling_bps) // BPS
    m = Q
    last_t = evs[0][0]
    for ts, units in evs:
        if ts > last_t:
            m = _advance_decay_q32(m, scope.decay_q32, ts - last_t)
        if units:
            m = _fmul(m, _fpow(mult_q, units))
            if m > ceiling_q:
                m = ceiling_q
        last_t = ts
    if now > last_t:
        m = _advance_decay_q32(m, scope.decay_q32, now - last_t)
    if m < Q:
        m = Q
    if m > ceiling_q:
        m = ceiling_q
    return m


def scope_surge_bps(scope: RateScope, events: Iterable[Tuple[int, int]], now: int) -> int:
    """Multiplier in bps for one scope at ``now`` (>= 10000)."""
    m = scope_multiplier_q32(scope, events, now)
    return int((m * BPS + Q // 2) // Q)


def decayed_bump_bps(scope: RateScope, events: Iterable[Tuple[int, int]], now: int) -> int:
    """Equivalent additive bps above 10000 (surge_bps - 10000) for traces."""
    return max(0, scope_surge_bps(scope, events, now) - BPS)


def _effective_price_trace(
    profile: ScopedPricingProfile,
    base_micro_usd: int,
    events_by_scope: Dict[str, Iterable[Tuple[int, int]]],
    now: int,
    scopes: Sequence[str] = (),
) -> Dict[str, Any]:
    if not isinstance(profile, ScopedPricingProfile):
        raise TypeError("profile must be a ScopedPricingProfile")
    if not isinstance(base_micro_usd, int) or isinstance(base_micro_usd, bool) or base_micro_usd < 0:
        raise ValueError("base_micro_usd must be an int >= 0")
    norm = _normalize_scoped_events(events_by_scope, now)
    order = tuple(scopes) if scopes else profile.scope_order
    per_scope: Dict[str, Dict[str, Any]] = {}
    numer = base_micro_usd
    denom = 1
    for name in order:
        if name not in profile.scopes:
            continue
        sc = profile.scopes[name]
        bump = decayed_bump_bps(sc, norm.get(name, ()), now)
        surge = scope_surge_bps(sc, norm.get(name, ()), now)
        per_scope[name] = {
            "surge_bps": surge,
            "decayed_bump_bps": bump,
            "bump_bps": sc.bump_bps,
            "half_life_seconds": sc.half_life_seconds,
            "ceiling_bps": sc.ceiling_bps,
        }
        numer *= surge
        denom *= BPS
    raw = (numer + denom // 2) // denom
    clamped = profile.floor_micro_usd if raw < profile.floor_micro_usd else (
        profile.ceiling_micro_usd if raw > profile.ceiling_micro_usd else raw
    )
    # Operator base within global bounds itself; if out of bounds expose clamp.
    return {
        "base_micro_usd": base_micro_usd,
        "raw_price_micro_usd": raw,
        "price_micro_usd": clamped,
        "clamped_floor": clamped == profile.floor_micro_usd and raw < profile.floor_micro_usd,
        "clamped_ceiling": clamped == profile.ceiling_micro_usd and raw > profile.ceiling_micro_usd,
        "scopes": per_scope,
    }


def effective_price_micro_usd(
    profile: ScopedPricingProfile,
    base_micro_usd: int,
    events_by_scope: Dict[str, Iterable[Tuple[int, int]]],
    now: int,
    scopes: Sequence[str] = (),
) -> int:
    """Final clamped price combining all independent scope surge curves."""
    return int(_effective_price_trace(profile, base_micro_usd, events_by_scope, now, scopes)["price_micro_usd"])


def pricing_trace(
    profile: ScopedPricingProfile,
    base_micro_usd: int,
    events_by_scope: Dict[str, Iterable[Tuple[int, int]]],
    now: int,
    scopes: Sequence[str] = (),
) -> Dict[str, Any]:
    """Full per-scope trace for receipts/verification."""
    return _effective_price_trace(profile, base_micro_usd, events_by_scope, now, scopes)


__all__.extend([
    "BPS",
    "RateScope",
    "ScopedPricingProfile",
    "scoped_use",
    "decayed_bump_bps",
    "scope_surge_bps",
    "effective_price_micro_usd",
    "pricing_trace",
])


# ---------------------------------------------------------------------------
# Sub-credit units and exact micro-USD debit (no forced round-up to 1 credit)
# ---------------------------------------------------------------------------

# Top-up contract: $1 = 20,000 credits = 1,000,000 micro-USD -> 1 credit = 50 micro-USD.
MICRO_USD_PER_CREDIT = 50


def credits_to_micro_usd(credits: int) -> int:
    """Convert integer credits to exact micro-USD (1 credit = 50 micro-USD)."""
    if not isinstance(credits, int) or isinstance(credits, bool) or credits < 0:
        raise ValueError("credits must be a non-negative int")
    return credits * MICRO_USD_PER_CREDIT


def micro_usd_to_credits_str(micro_usd: int) -> str:
    """Exact decimal credits string for a micro-USD amount (2 dp is exact)."""
    if not isinstance(micro_usd, int) or isinstance(micro_usd, bool) or micro_usd < 0:
        raise ValueError("micro_usd must be a non-negative int")
    whole, rem = divmod(micro_usd, MICRO_USD_PER_CREDIT)
    if rem == 0:
        return str(whole)
    # 1 micro-USD = 1/50 credit = 0.02 credit exactly.
    return f"{whole}.{rem * 2:02d}"


def charge_quote_micro_usd(
    base_micro_usd: int,
    price_micro_usd: int,
    min_charge_micro_usd: int = 0,
    max_charge_micro_usd: int = 0,
) -> int:
    """Final integer micro-USD charge for one call.

    - exact integer micro-USD, no rounding to whole credits
    - optional domain minimum charge (default 0: sub-1-credit quotes allowed)
    - optional domain max charge (0 = no extra cap beyond profile ceiling)
    """
    for name, v in (("base_micro_usd", base_micro_usd), ("price_micro_usd", price_micro_usd),
                    ("min_charge_micro_usd", min_charge_micro_usd), ("max_charge_micro_usd", max_charge_micro_usd)):
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            raise ValueError(f"{name} must be a non-negative int")
    charge = max(price_micro_usd, min_charge_micro_usd)
    if max_charge_micro_usd > 0 and charge > max_charge_micro_usd:
        charge = max_charge_micro_usd
    if charge > base_micro_usd and max_charge_micro_usd == 0:
        # base_micro_usd is only used as sanity bound for the uncapped path; callers can raise it.
        pass
    return charge


def debit_micro_usd(balance_micro_usd: int, charge_micro_usd: int) -> Dict[str, Any]:
    """Debit an exact integer micro-USD charge from a micro-USD balance."""
    if not isinstance(balance_micro_usd, int) or isinstance(balance_micro_usd, bool) or balance_micro_usd < 0:
        raise ValueError("balance_micro_usd must be a non-negative int")
    if not isinstance(charge_micro_usd, int) or isinstance(charge_micro_usd, bool) or charge_micro_usd < 0:
        raise ValueError("charge_micro_usd must be a non-negative int")
    ok = balance_micro_usd >= charge_micro_usd
    after = balance_micro_usd - charge_micro_usd if ok else balance_micro_usd
    return {
        "ok": ok,
        "balance_before_micro_usd": balance_micro_usd,
        "charge_micro_usd": charge_micro_usd,
        "balance_after_micro_usd": after,
        "charge_credits": micro_usd_to_credits_str(charge_micro_usd),
        "balance_after_credits": micro_usd_to_credits_str(after),
    }


__all__.extend([
    "MICRO_USD_PER_CREDIT",
    "credits_to_micro_usd",
    "micro_usd_to_credits_str",
    "charge_quote_micro_usd",
    "debit_micro_usd",
])
