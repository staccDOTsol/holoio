"""HOLOIO as an x402 rail and agent-economy primitive (SPEC §18.7 + §18.8).

Offline implementation only. Nothing here touches remote gateways, live
services, or a minted token: on 2026-12-17 the coin is NOT minted, the public
gateways emit only a stub ``X-Holo-Receipt`` header (Gate 1 = HEADER_ONLY),
and PayAI settlement of arbitrary SPL mints / Token-2022 is UNCONFIRMED.
See ``PATCH_PROPOSAL`` / ``patch_proposal()`` for the truthful holo-gw and
aichat wiring notes (proposed, not applied).

What this module implements, with money kept in integer atomic units:

SPEC §18.7 — x402 rail
  * ``build_accepts()`` lists HOLOIO beside USDC (and SOL where offered).
    USDC is ALWAYS present and is the launch-day rail; HOLOIO is gated off
    until the coin exists, PayAI support is confirmed, and outside verifiers
    bond (SPEC_PLAN §15/§18.6-18.8 note: "x402 launch in USDC only").
  * ``build_quote()`` computes
        price_holoio = price_usd * (1 - d) / TWAP_usd(HOLOIO)
    per anchor window; d defaults to 20% and clamps to [0, 40%].
  * Manipulation guard: when |1h spot - 7d TWAP| / 7d TWAP > 15%, d shrinks
    linearly to 0 as deviation reaches 30% (never negative, never > 40%).
    The conversion always divides by the 7d TWAP, never the spot, so a pumped
    spot cannot buy calls cheaply. Every quote is stamped with its finalized
    anchor slot; ``accept_payment()`` refuses a stale slot.
  * Destination split: HOLOIO paid for calls is split 50% work vault / 50%
    burned (exact integer conservation). Experts are still owed their routed-
    weight share in USDC terms, converted at the 7d TWAP and paid from the
    vault (never valued at spot).
  * Demand signal only: payment (in any asset) is demand. It is never
    verification and never trust; ``ReceiptLedger`` keeps the three fields
    (payment / verification / slot) separate.

SPEC §18.8 — other uses, none sells routing or trust
  * Expert bounties (``ExpertBountyBook``): escrowed HOLOIO releases for the
    first expert that becomes canonical in a named domain at a named eval bar.
    Non-canonical / wrong-domain / below-bar / repeat claims never release.
  * Agent wallets (``AgentVoucherBook``): signed vouchers between agents with
    lock/redeem accounting, replay and expiry guards, no USDC hop.
  * Eval-set bonds (``EvalBondBook``): contributors bond HOLOIO behind
    held-out eval sets; a valid retract+leak proof slashes the bond, burning
    (1-beta) and paying beta (default 50%) to the prover. Invalid proofs do
    not slash.
  * Challenge book (``ChallengeBook``): challenger posts a bond; if upheld
    the bond is returned plus beta of the slashed stake as bounty (rest
    burned); if frivolous the challenger's bond is burned.
  * Priority lane (``priority_lane_order``): HOLOIO payers get queue priority
    at equal price only. Routing stays a pure function of (slot, prompt,
    seed, manifest), identical for every payment asset.
  * Forbidden on purpose: buying routing weight, trust, canonical status or
    audit exemption. ``evaluate_use`` / ``assert_use_allowed`` /
    ``purchase_use`` reject them with reasons tied to SPEC §0 / §13 / §18.8.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from collections import Counter, defaultdict
from typing import Any, Iterable, Mapping, Sequence

# --------------------------------------------------------------------------- #
# schema names
# --------------------------------------------------------------------------- #
SCHEMA_QUOTE = "holoio/x402/quote/1"
SCHEMA_ACCEPTS = "holoio/x402/accepts/1"
SCHEMA_SETTLEMENT = "holoio/x402/settlement/1"
SCHEMA_VOUCHER = "holoio/agent/voucher/1"
SCHEMA_LEAK_PROOF = "holoio/eval/leak_proof/1"
SCHEMA_BOUNTY = "holoio/bounty/1"
SCHEMA_CHALLENGE = "holoio/challenge/1"
SCHEMA_RECEIPT = "holoio/receipt/1"

# Placeholders only: no HOLOIO mint exists as of 2026-12-17.
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"  # Solana USDC (mainnet)
HOLOIO_MINT_UNMINTED = "UNMINTED_HOLOIO_MINT_PLACEHOLDER"
HOLOIO_MINT_DEVNET_TEST = "DEVNET_TEST_HOLOIO_MINT_NOT_LAUNCHED"

# --------------------------------------------------------------------------- #
# parameters (SPEC §18 defaults)
# --------------------------------------------------------------------------- #
DEFAULT_DISCOUNT = 0.20          # d, 20%
DISCOUNT_MIN = 0.0               # clamp lower
DISCOUNT_MAX = 0.40              # clamp upper
DEVIATION_THRESHOLD = 0.15       # 1h spot vs 7d TWAP guard
DEVIATION_ZERO_DISCOUNT = 0.30   # at +15pp beyond threshold, d shrinks to 0
VAULT_SHARE = 0.50               # 50% to work vault
BURN_SHARE = 0.50                # 50% burned
BETA = 0.50                      # challenger / prover bounty share of a slash
PHI = 0.20                       # verified-work share of USDC fee (§18.2)
TWAP_DAYS = 7
DEV_HOURS = 1
USDC_DECIMALS = 6
HOLOIO_DECIMALS = 6

BPS = 10_000
SLOTS_PER_WINDOW_DEFAULT = 1  # quote pins the window's finalized slot


@dataclass(frozen=True)
class CoinParams:
    """Economic parameters for the HOLOIO rail."""

    discount: float = DEFAULT_DISCOUNT
    discount_min: float = DISCOUNT_MIN
    discount_max: float = DISCOUNT_MAX
    deviation_threshold: float = DEVIATION_THRESHOLD
    deviation_zero: float = DEVIATION_ZERO_DISCOUNT
    vault_share: float = VAULT_SHARE
    burn_share: float = BURN_SHARE
    beta: float = BETA
    phi: float = PHI
    twap_days: int = TWAP_DAYS
    dev_hours: int = DEV_HOURS
    usdc_decimals: int = USDC_DECIMALS
    holoio_decimals: int = HOLOIO_DECIMALS

    def __post_init__(self) -> None:
        if self.discount_min < 0.0 or self.discount_max > 1.0:
            raise ValueError("discount clamp must stay inside [0, 1]")
        if self.discount_min > self.discount_max:
            raise ValueError("discount_min > discount_max")
        if not (0.0 <= self.beta <= 1.0):
            raise ValueError("beta must be in [0, 1]")
        if not (0.0 <= self.phi <= 1.0):
            raise ValueError("phi must be in [0, 1]")
        if abs((self.vault_share + self.burn_share) - 1.0) > 1e-9:
            raise ValueError("vault_share + burn_share must equal 1")
        if self.deviation_zero <= self.deviation_threshold:
            raise ValueError("deviation_zero must exceed deviation_threshold")


DEFAULT_PARAMS = CoinParams()


# --------------------------------------------------------------------------- #
# small deterministic helpers
# --------------------------------------------------------------------------- #
def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _r(x: float, nd: int = 12) -> float:
    return round(float(x), nd)


# --------------------------------------------------------------------------- #
# price quote + manipulation guard
# --------------------------------------------------------------------------- #
def compute_discount(
    base_discount: float,
    spot_usd: float,
    twap_usd: float,
    params: CoinParams = DEFAULT_PARAMS,
) -> dict:
    """Apply the clamp and the >15% spot-vs-TWAP discount shrink.

    d_base is clamped to [discount_min, discount_max]. Deviation is
    ``abs(spot - twap) / twap``. When deviation > threshold, the discount is
    shrunk linearly: at deviation >= deviation_zero (default 30%), d = 0.
    """
    if twap_usd <= 0:
        raise ValueError("twap_usd must be positive")
    if spot_usd < 0:
        raise ValueError("spot_usd must be non-negative")
    d_clamped = _clamp(float(base_discount), params.discount_min, params.discount_max)
    deviation = abs(spot_usd - twap_usd) / twap_usd
    guard_engaged = deviation > params.deviation_threshold
    if guard_engaged:
        span = params.deviation_zero - params.deviation_threshold
        penalty = _clamp((deviation - params.deviation_threshold) / span, 0.0, 1.0)
        d_eff = d_clamped * (1.0 - penalty)
    else:
        penalty = 0.0
        d_eff = d_clamped
    d_eff = _clamp(d_eff, params.discount_min, params.discount_max)
    return {
        "base_discount": _r(d_clamped, 8),
        "discount": _r(d_eff, 8),
        "deviation": _r(deviation, 8),
        "guard_engaged": bool(guard_engaged),
        "guard_penalty": _r(penalty, 8),
        "deviation_threshold": params.deviation_threshold,
        "deviation_zero": params.deviation_zero,
    }


def build_quote(
    price_usd: float,
    *,
    slot: int,
    twap_usd: float,
    spot_usd: float,
    discount: float = DEFAULT_DISCOUNT,
    params: CoinParams = DEFAULT_PARAMS,
    window_slots: int = SLOTS_PER_WINDOW_DEFAULT,
) -> dict:
    """Recompute the HOLOIO quote for one anchor window (SPEC §18.7).

    price_holoio = price_usd * (1 - d) / TWAP_usd(HOLOIO)

    The quote is stamped with ``slot`` (the finalized anchor slot/window) so
    that a stale quote is refused at acceptance time. Conversion uses the 7d
    TWAP, never the 1h spot.
    """
    if price_usd < 0:
        raise ValueError("price_usd must be non-negative")
    if twap_usd <= 0:
        raise ValueError("twap_usd must be positive")
    if slot < 0:
        raise ValueError("slot must be non-negative")
    disc = compute_discount(discount, spot_usd, twap_usd, params)
    d = disc["discount"]
    discounted_usd = price_usd * (1.0 - d)
    price_holoio = discounted_usd / twap_usd
    scale = 10 ** params.holoio_decimals
    amount_atomic = int(round(price_holoio * scale))
    price_usd_micro = int(round(price_usd * (10 ** params.usdc_decimals)))
    discounted_usd_micro = int(round(discounted_usd * (10 ** params.usdc_decimals)))
    quote = {
        "schema": SCHEMA_QUOTE,
        "slot": int(slot),
        "window_slot": int(slot),
        "window_slots": int(window_slots),
        "twap_days": params.twap_days,
        "dev_hours": params.dev_hours,
        "price_usd": _r(price_usd, 8),
        "price_usd_micro": price_usd_micro,
        "discounted_usd": _r(discounted_usd, 8),
        "discounted_usd_micro": discounted_usd_micro,
        "twap_usd": _r(twap_usd, 10),
        "spot_usd": _r(spot_usd, 10),
        **disc,
        "price_holoio_usd": _r(discounted_usd, 8),
        "price_holoio": _r(price_holoio, 12),
        "holoio_decimals": params.holoio_decimals,
        "amount_holoio_units": int(amount_atomic),
        "amount_holoio": _r(amount_atomic / scale, 12),
        "conversion_basis": "twap_7d",
        "stale_after_slot": int(slot),
        "stablecoin_fallback": "USDC",
    }
    return quote


def quote_is_fresh(quote: Mapping[str, Any], current_slot: int) -> bool:
    """A quote is fresh only for the exact window slot it was stamped with."""
    if not isinstance(quote, Mapping):
        return False
    required = ("schema", "slot", "twap_usd", "amount_holoio_units", "discount")
    if any(k not in quote for k in required):
        return False
    if quote.get("schema") != SCHEMA_QUOTE:
        return False
    try:
        return int(quote["slot"]) == int(current_slot)
    except (TypeError, ValueError):
        return False


# --------------------------------------------------------------------------- #
# accepts[] builder
# --------------------------------------------------------------------------- #
def build_accepts(
    price_usd: float,
    *,
    slot: int,
    twap_usd: float,
    spot_usd: float,
    resource: str = "",
    pay_to: str = "",
    discount: float = DEFAULT_DISCOUNT,
    params: CoinParams = DEFAULT_PARAMS,
    include_sol: bool = True,
    include_holoio: bool = True,
    include_usdc: bool = True,
    sol_price_usd: float | None = None,
    sol_mint: str | None = None,
    usdc_mint: str = USDC_MINT,
    holoio_mint: str = HOLOIO_MINT_UNMINTED,
    holoio_mint_status: str = "unminted_placeholder",
    network: str = "solana",
    scheme: str = "exact",
    max_timeout_seconds: int = 60,
) -> dict:
    """Build an x402 accepts[] payload with HOLOIO beside USDC (and SOL).

    USDC is ALWAYS present; passing ``include_usdc=False`` raises.
    HOLOIO appears only when ``include_holoio=True`` (launch-day gate: USDC
    only until the coin exists and PayAI support is confirmed).
    """
    if not include_usdc:
        raise ValueError("USDC must always remain in accepts[] (SPEC §18.7: never required to pay in HOLOIO)")
    if price_usd < 0:
        raise ValueError("price_usd must be non-negative")
    if slot < 0:
        raise ValueError("slot must be non-negative")
    usdc_micro = int(round(price_usd * (10 ** params.usdc_decimals)))
    accepts: list[dict] = []

    usdc_entry = {
        "scheme": scheme,
        "network": network,
        "asset": usdc_mint,
        "maxAmountRequired": str(usdc_micro),
        "amountAtomic": usdc_micro,
        "resource": resource,
        "description": f"Payment for {resource}" if resource else "Payment",
        "mimeType": "application/json",
        "payTo": pay_to,
        "maxTimeoutSeconds": max_timeout_seconds,
        "extra": {"name": "USDC", "decimals": params.usdc_decimals},
        "required": True,
        "discount": 0.0,
        "settlement": {"via": "payai", "scheme": scheme, "confirmed": True},
    }
    accepts.append(usdc_entry)

    quote = None
    if include_holoio:
        quote = build_quote(
            price_usd,
            slot=slot,
            twap_usd=twap_usd,
            spot_usd=spot_usd,
            discount=discount,
            params=params,
        )
        holoio_entry = {
            "scheme": scheme,
            "network": network,
            "asset": holoio_mint,
            "maxAmountRequired": str(quote["amount_holoio_units"]),
            "amountAtomic": quote["amount_holoio_units"],
            "resource": resource,
            "description": f"Payment for {resource} in HOLOIO (discount {quote['discount']:.2%})"
            if resource
            else "Payment in HOLOIO",
            "mimeType": "application/json",
            "payTo": pay_to,
            "maxTimeoutSeconds": max_timeout_seconds,
            "extra": {
                "name": "HOLOIO",
                "decimals": params.holoio_decimals,
                "mintStatus": holoio_mint_status,
                "twapUsd": quote["twap_usd"],
                "quoteSlot": quote["slot"],
            },
            "required": False,
            "quoteSlot": quote["slot"],
            "discount": quote["discount"],
            "baseDiscount": quote["base_discount"],
            "guardEngaged": quote["guard_engaged"],
            "twapUsd": quote["twap_usd"],
            "spotUsd": quote["spot_usd"],
            "deviation": quote["deviation"],
            "priceHoloioUsd": quote["price_holoio_usd"],
            "split": {"vault": params.vault_share, "burn": params.burn_share},
            "expertValuation": "twap_7d",
            "demandOnly": True,
            "settlement": {
                "via": "payai",
                "scheme": scheme,
                "confirmed": False,
                "mustConfirm": ["arbitrary_spl_mint", "token_2022_or_self_settle"],
                "fallback": "holo-gw self-settles exact scheme against the same receipt",
            },
        }
        accepts.append(holoio_entry)

    if include_sol and sol_price_usd is not None:
        if sol_price_usd <= 0:
            raise ValueError("sol_price_usd must be positive when SOL is offered")
        lamports = int(round((price_usd / sol_price_usd) * 1_000_000_000))
        accepts.append(
            {
                "scheme": scheme,
                "network": network,
                "asset": sol_mint or "SOL",
                "maxAmountRequired": str(lamports),
                "amountAtomic": lamports,
                "resource": resource,
                "description": f"Payment for {resource} in SOL" if resource else "Payment in SOL",
                "mimeType": "application/json",
                "payTo": pay_to,
                "maxTimeoutSeconds": max_timeout_seconds,
                "extra": {"name": "SOL", "decimals": 9},
                "required": False,
                "discount": 0.0,
                "settlement": {"via": "payai", "scheme": scheme, "confirmed": True},
            }
        )

    payload = {
        "schema": SCHEMA_ACCEPTS,
        "x402Version": 1,
        "resource": resource,
        "accepts": accepts,
        "assets": [e["extra"]["name"] for e in accepts],
        "usdcAlwaysPresent": True,
        "usdcFirst": accepts[0]["extra"]["name"] == "USDC",
        "generatedAtSlot": int(slot),
        "quote": quote,
        "demandSignalOnly": True,
        "neverRequired": "USDC always remains in accepts[]; HOLOIO is optional",
    }
    return payload


def get_accept(accepts_payload: Mapping[str, Any], asset: str) -> dict | None:
    """Return the accepts[] entry for ``asset`` (USDC, HOLOIO, or SOL)."""
    want = asset.upper()
    for entry in accepts_payload.get("accepts", []):
        name = entry.get("extra", {}).get("name", "")
        sym = entry.get("asset", "")
        if name.upper() == want or sym.upper() == want:
            return entry
    return None


def accept_payment(
    accepts_payload: Mapping[str, Any],
    asset: str,
    *,
    current_slot: int,
    quote: Mapping[str, Any] | None = None,
) -> dict:
    """Validate that an offered asset may be accepted at ``current_slot``.

    - USDC/SOL: accepted (USDC always present).
    - HOLOIO: entry must carry a quoteSlot equal to the current finalized
      slot; a stale quote slot is refused. If ``quote`` is passed it must also
      be fresh and agree with the entry amount.
    """
    want = asset.upper()
    entry = get_accept(accepts_payload, want)
    if entry is None:
        return {"accepted": False, "asset": want, "reason": "asset_not_in_accepts"}
    if want != "HOLOIO":
        return {
            "accepted": True,
            "asset": want,
            "reason": "ok",
            "entry": entry,
            "slot": int(current_slot),
            "price_usd": _r(float(entry["amountAtomic"]) / (10 ** USDC_DECIMALS), 8)
            if want == "USDC"
            else None,
        }
    entry_slot = entry.get("quoteSlot")
    if entry_slot is None or int(entry_slot) != int(current_slot):
        return {
            "accepted": False,
            "asset": want,
            "reason": "stale_quote_slot",
            "entrySlot": entry_slot,
            "currentSlot": int(current_slot),
        }
    if quote is not None:
        if not quote_is_fresh(quote, current_slot):
            return {
                "accepted": False,
                "asset": want,
                "reason": "stale_quote_slot",
                "quoteSlot": quote.get("slot") if isinstance(quote, Mapping) else None,
                "currentSlot": int(current_slot),
            }
        if int(quote["amount_holoio_units"]) != int(entry["amountAtomic"]):
            return {"accepted": False, "asset": want, "reason": "quote_amount_mismatch"}
    return {
        "accepted": True,
        "asset": want,
        "reason": "ok",
        "entry": entry,
        "slot": int(current_slot),
        "amountAtomic": int(entry["amountAtomic"]),
    }


# --------------------------------------------------------------------------- #
# settlement: 50% vault / 50% burn, experts paid at TWAP
# --------------------------------------------------------------------------- #
@dataclass
class VaultLedger:
    """Work-vault accounting for HOLOIO paid calls and expert obligations.

    ``holoio_atomic`` is the vault's HOLOIO balance. ``burned_atomic`` counts
    coins burned by the 50% payment share (plus slashes elsewhere).
    """

    holoio_atomic: int = 0
    usdc_micro: int = 0
    burned_atomic: int = 0
    vault_credits_atomic: int = 0
    expert_payouts_atomic: int = 0
    expert_payouts_usd: float = 0.0

    def credit(self, amount_atomic: int, *, source: str = "internal") -> None:
        if amount_atomic < 0:
            raise ValueError("credit must be non-negative")
        self.holoio_atomic += amount_atomic
        self.vault_credits_atomic += amount_atomic

    def credit_usdc(self, amount_micro: int) -> None:
        if amount_micro < 0:
            raise ValueError("usdc credit must be non-negative")
        self.usdc_micro += amount_micro

    def burn(self, amount_atomic: int) -> None:
        if amount_atomic < 0:
            raise ValueError("burn must be non-negative")
        self.burned_atomic += amount_atomic


def _split_amount(amount_atomic: int, params: CoinParams) -> tuple[int, int]:
    """Split an atomic amount into (vault, burn) with exact conservation."""
    if amount_atomic < 0:
        raise ValueError("amount_atomic must be non-negative")
    vault = int(amount_atomic * params.vault_share + 1e-9)
    vault = min(max(vault, 0), amount_atomic)
    burn = amount_atomic - vault
    return vault, burn


def settle_payment(
    accepts_payload: Mapping[str, Any],
    asset: str,
    *,
    current_slot: int,
    quote: Mapping[str, Any] | None = None,
    amount_atomic: int | None = None,
    routed_weights: Mapping[str, float] | None = None,
    params: CoinParams = DEFAULT_PARAMS,
    vault: VaultLedger | None = None,
    pay_experts: bool = False,
) -> dict:
    """Settle an accepted x402 payment.

    For HOLOIO:
      * amount paid splits 50% to the work vault, 50% burned (integer exact).
      * ``amount_usd_equiv = paid_holoio * TWAP_usd`` (never spot).
      * experts are owed ``(1 - phi) * amount_usd_equiv`` in USDC terms,
        converted to HOLOIO at the 7d TWAP (``expert_holoio_at_twap``), paid
        from the vault when ``pay_experts=True`` and the vault can cover it.
      * payment is demand only: no verification, no trust, no training.

    For USDC: full USDC to fee pot; experts owed ``(1 - phi) * price_usd`` in
    USDC terms; demand only.
    """
    check = accept_payment(accepts_payload, asset, current_slot=current_slot, quote=quote)
    if not check["accepted"]:
        return {
            "schema": SCHEMA_SETTLEMENT,
            "settled": False,
            "asset": asset.upper(),
            "reason": check["reason"],
            "slot": int(current_slot),
            "demandOnly": True,
            "verification": False,
            "trustDelta": 0.0,
        }
    entry = check["entry"]
    required = int(entry["amountAtomic"])
    paid = required if amount_atomic is None else int(amount_atomic)
    if paid < required:
        return {
            "schema": SCHEMA_SETTLEMENT,
            "settled": False,
            "asset": asset.upper(),
            "reason": "underpayment",
            "requiredAtomic": required,
            "paidAtomic": paid,
            "slot": int(current_slot),
            "demandOnly": True,
            "verification": False,
            "trustDelta": 0.0,
        }
    want = asset.upper()
    scale = 10 ** params.holoio_decimals

    if want == "USDC":
        price_usd = required / (10 ** params.usdc_decimals)
        expert_usd = price_usd * (1.0 - params.phi)
        verified_work_usd = price_usd * params.phi
        if vault is not None:
            vault.credit_usdc(paid)
        record = {
            "schema": SCHEMA_SETTLEMENT,
            "settled": True,
            "asset": "USDC",
            "slot": int(current_slot),
            "amountAtomic": paid,
            "amountUsd": _r(price_usd, 8),
            "vaultAtomic": 0,
            "burnAtomic": 0,
            "burned": False,
            "vaultShare": 0.0,
            "burnShare": 0.0,
            "vaultHoloioAtomic": 0,
            "burnHoloioAtomic": 0,
            "twapUsd": None,
            "spotUsd": None,
            "expertObligationUsd": _r(expert_usd, 8),
            "verifiedWorkUsd": _r(verified_work_usd, 8),
            "expertHoloioAtTwapAtomic": 0,
            "expertPayouts": {},
            "demandOnly": True,
            "verification": False,
            "trustDelta": 0.0,
        }
        return record

    # HOLOIO
    twap = float(entry["twapUsd"])
    spot = float(entry.get("spotUsd", twap))
    amount_holoio = paid / scale
    amount_usd_equiv = amount_holoio * twap
    vault_atomic, burn_atomic = _split_amount(paid, params)
    expert_obligation_usd = amount_usd_equiv * (1.0 - params.phi)
    verified_work_usd = amount_usd_equiv * params.phi
    expert_holoio_at_twap_atomic = int(round((expert_obligation_usd / twap) * scale))

    if vault is not None:
        vault.credit(vault_atomic, source="x402_holoio_call")
        vault.burn(burn_atomic)

    payouts: dict[str, dict] = {}
    paid_out_total = 0
    shortfall = 0
    weights = dict(routed_weights or {})
    if weights:
        total_w = sum(float(v) for v in weights.values())
        if total_w <= 0:
            weights = {}
    if pay_experts:
        if vault is None:
            raise ValueError("pay_experts=True requires a VaultLedger")
        if vault.holoio_atomic < expert_holoio_at_twap_atomic:
            shortfall = expert_holoio_at_twap_atomic - vault.holoio_atomic
        else:
            vault.holoio_atomic -= expert_holoio_at_twap_atomic
            paid_out_total = expert_holoio_at_twap_atomic
            vault.expert_payouts_atomic += paid_out_total
            vault.expert_payouts_usd += expert_obligation_usd
            if weights:
                total_w = sum(float(v) for v in weights.values())
                remaining = paid_out_total
                keys = sorted(weights)
                for i, k in enumerate(keys):
                    if i == len(keys) - 1:
                        amt = remaining
                    else:
                        amt = int(round(paid_out_total * (float(weights[k]) / total_w)))
                        remaining -= amt
                    payouts[k] = {
                        "holoioAtomic": amt,
                        "usdAtTwap": _r((amt / scale) * twap, 8),
                        "weight": _r(float(weights[k]) / total_w, 8),
                    }

    record = {
        "schema": SCHEMA_SETTLEMENT,
        "settled": True,
        "asset": "HOLOIO",
        "slot": int(current_slot),
        "amountAtomic": paid,
        "requiredAtomic": required,
        "amountHoloio": _r(amount_holoio, 12),
        "discount": float(entry["discount"]),
        "guardEngaged": bool(entry.get("guardEngaged", False)),
        "twapUsd": _r(twap, 10),
        "spotUsd": _r(spot, 10),
        "amountUsdEquivAtTwap": _r(amount_usd_equiv, 8),
        "vaultAtomic": vault_atomic,
        "burnAtomic": burn_atomic,
        "vaultHoloioAtomic": vault_atomic,
        "burnHoloioAtomic": burn_atomic,
        "burned": True,
        "vaultShare": params.vault_share,
        "burnShare": params.burn_share,
        "splitConserved": vault_atomic + burn_atomic == paid,
        "expertObligationUsd": _r(expert_obligation_usd, 8),
        "verifiedWorkUsd": _r(verified_work_usd, 8),
        "expertHoloioAtTwapAtomic": expert_holoio_at_twap_atomic,
        "expertValuationBasis": "twap_7d",
        "expertPayouts": payouts,
        "expertPaidFromVault": paid_out_total,
        "expertPayoutShortfallAtomic": shortfall,
        "demandOnly": True,
        "verification": False,
        "trustDelta": 0.0,
        "trainingEligible": False,
    }
    return record


# --------------------------------------------------------------------------- #
# demand signal separation (SPEC §0)
# --------------------------------------------------------------------------- #
@dataclass
class ReceiptLedger:
    """Keeps payment, verification and slot separate (SPEC §0).

    Payment is demand: counted per asset, never fed to trust or training.
    Only a verified result moves trust; only verified + opted-in examples are
    trainable.
    """

    demand_count: int = 0
    demand_by_asset: Counter = field(default_factory=Counter)
    verified_count: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    paid_but_unverified: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    trust: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    trainable: list[dict] = field(default_factory=list)
    receipts: list[dict] = field(default_factory=list)
    _ema_alpha: float = 0.25

    def record(
        self,
        *,
        expert: str,
        asset: str,
        slot: int,
        verified: bool,
        score: float | None = None,
        opted_in: bool = False,
        example: Any = None,
        payment_ref: str | None = None,
    ) -> dict:
        """Record one call receipt with the three fields kept separate."""
        asset_u = asset.upper()
        self.demand_count += 1
        self.demand_by_asset[asset_u] += 1
        trust_before = self.trust[expert]
        if verified:
            if score is None:
                raise ValueError("verified result requires a score")
            self.verified_count[expert] += 1
            # EMA over verified-correct results only; asset never participates.
            self.trust[expert] = (
                score if self.verified_count[expert] == 1
                else (1 - self._ema_alpha) * trust_before + self._ema_alpha * score
            )
            if opted_in and example is not None:
                self.trainable.append(
                    {
                        "expert": expert,
                        "slot": int(slot),
                        "asset": asset_u,
                        "example": example,
                        "verified": True,
                    }
                )
        else:
            self.paid_but_unverified[expert] += 1
        receipt = {
            "schema": SCHEMA_RECEIPT,
            "expert": expert,
            "slot": int(slot),
            "payment": {
                "asset": asset_u,
                "ref": payment_ref,
                "demand_signal": True,
                "truth_label": False,
                "router_trust": False,
            },
            "verification": {
                "verified": bool(verified),
                "score": score if verified else None,
                "asset_used": None,
            },
            "trust_before": _r(trust_before, 8),
            "trust_after": _r(self.trust[expert], 8),
            "trust_delta": _r(self.trust[expert] - trust_before, 8),
            "demand_only": not verified,
        }
        self.receipts.append(receipt)
        return receipt

    def summary(self) -> dict:
        return {
            "demand_count": self.demand_count,
            "demand_by_asset": dict(self.demand_by_asset),
            "verified_count": dict(self.verified_count),
            "paid_but_unverified": dict(self.paid_but_unverified),
            "trust": {k: _r(v, 8) for k, v in self.trust.items()},
            "trainable_count": len(self.trainable),
        }


# --------------------------------------------------------------------------- #
# challenge + bounty accounting
# --------------------------------------------------------------------------- #
class ChallengeBook:
    """Challenge bonds with β bounty split and burn of the remainder.

    §18.1: a challenge posts a bond, returned plus bounty β if upheld, burned
    if frivolous. Every slash burns (1-β) of the slashed stake and pays β to
    the challenger.
    """

    def __init__(self, beta: float = BETA):
        if not (0.0 <= beta <= 1.0):
            raise ValueError("beta must be in [0, 1]")
        self.beta = float(beta)
        self.escrow_atomic = 0
        self.burned_atomic = 0
        self.bounty_paid_atomic = 0
        self.returned_atomic = 0
        self.challenges: dict[str, dict] = {}
        self._seq = 0

    def post(self, challenger: str, bond_atomic: int, target: str, slot: int) -> dict:
        if bond_atomic <= 0:
            raise ValueError("bond_atomic must be positive")
        self._seq += 1
        cid = "ch_" + sha256_hex(f"{challenger}|{target}|{slot}|{self._seq}")[:16]
        rec = {
            "schema": SCHEMA_CHALLENGE,
            "id": cid,
            "challenger": challenger,
            "bond_atomic": int(bond_atomic),
            "target": target,
            "slot": int(slot),
            "status": "open",
        }
        self.challenges[cid] = rec
        self.escrow_atomic += int(bond_atomic)
        return rec

    def resolve(self, cid: str, *, upheld: bool, slash_atomic: int = 0, slot: int | None = None) -> dict:
        rec = self.challenges.get(cid)
        if rec is None:
            return {"resolved": False, "reason": "unknown_challenge"}
        if rec["status"] != "open":
            return {"resolved": False, "reason": "already_resolved", "id": cid}
        bond = rec["bond_atomic"]
        self.escrow_atomic -= bond
        if upheld:
            if slash_atomic < 0:
                raise ValueError("slash_atomic must be non-negative")
            bounty = int(slash_atomic * self.beta + 1e-9)
            burned_slash = int(slash_atomic) - bounty
            challenger_credit = bond + bounty
            self.bounty_paid_atomic += bounty
            self.burned_atomic += burned_slash
            self.returned_atomic += bond
            rec.update(
                {
                    "status": "upheld",
                    "upheld": True,
                    "slash_atomic": int(slash_atomic),
                    "bond_returned_atomic": bond,
                    "bounty_atomic": bounty,
                    "burned_atomic": burned_slash,
                    "challenger_credit_atomic": challenger_credit,
                    "resolved_slot": slot,
                }
            )
        else:
            # Frivolous: the challenger's bond is burned.
            self.burned_atomic += bond
            rec.update(
                {
                    "status": "frivolous",
                    "upheld": False,
                    "slash_atomic": 0,
                    "bond_returned_atomic": 0,
                    "bounty_atomic": 0,
                    "burned_atomic": bond,
                    "challenger_credit_atomic": 0,
                    "resolved_slot": slot,
                }
            )
        return {"resolved": True, "id": cid, **{k: v for k, v in rec.items() if k != "schema"}}

    def summary(self) -> dict:
        return {
            "escrow_atomic": self.escrow_atomic,
            "burned_atomic": self.burned_atomic,
            "bounty_paid_atomic": self.bounty_paid_atomic,
            "returned_atomic": self.returned_atomic,
            "open": sum(1 for c in self.challenges.values() if c["status"] == "open"),
            "resolved": sum(1 for c in self.challenges.values() if c["status"] != "open"),
        }


class ExpertBountyBook:
    """HOLOIO escrow released only when an expert becomes canonical.

    §18.8.1: anyone posts a task cairn with HOLOIO escrowed for the first
    expert that becomes canonical in a named domain at a named eval bar.
    Pricing never buys canonical status — it pays supply where demand exists.
    """

    def __init__(self):
        self.escrow_atomic = 0
        self.released_atomic = 0
        self.bounties: dict[str, dict] = {}
        self._seq = 0

    def post(
        self,
        poster: str,
        *,
        domain: str,
        eval_bar: float,
        amount_atomic: int,
        slot: int,
        task_cairn: str = "",
    ) -> dict:
        if amount_atomic <= 0:
            raise ValueError("amount_atomic must be positive")
        if not domain:
            raise ValueError("domain is required")
        self._seq += 1
        bid = "bb_" + sha256_hex(f"{poster}|{domain}|{task_cairn}|{slot}|{self._seq}")[:16]
        rec = {
            "schema": SCHEMA_BOUNTY,
            "id": bid,
            "poster": poster,
            "domain": domain,
            "evalBar": float(eval_bar),
            "amount_atomic": int(amount_atomic),
            "slot": int(slot),
            "taskCairn": task_cairn,
            "status": "escrowed",
            "releasedTo": None,
        }
        self.bounties[bid] = rec
        self.escrow_atomic += int(amount_atomic)
        return rec

    def release(
        self,
        bounty_id: str,
        *,
        expert: str,
        is_canonical: bool,
        domain: str,
        eval_score: float,
        slot: int | None = None,
    ) -> dict:
        rec = self.bounties.get(bounty_id)
        if rec is None:
            return {"released": False, "reason": "unknown_bounty"}
        if rec["status"] != "escrowed":
            return {"released": False, "reason": "already_released" if rec["status"] == "released" else rec["status"]}
        if not is_canonical:
            return {
                "released": False,
                "reason": "expert_not_canonical",
                "escrow_atomic": rec["amount_atomic"],
                "status": rec["status"],
            }
        if domain != rec["domain"]:
            return {"released": False, "reason": "domain_mismatch", "status": rec["status"]}
        if float(eval_score) < float(rec["evalBar"]):
            return {
                "released": False,
                "reason": "eval_below_bar",
                "evalScore": float(eval_score),
                "evalBar": rec["evalBar"],
                "status": rec["status"],
            }
        amount = rec["amount_atomic"]
        self.escrow_atomic -= amount
        self.released_atomic += amount
        rec.update(
            {
                "status": "released",
                "releasedTo": expert,
                "releasedSlot": slot,
                "evalScore": float(eval_score),
            }
        )
        return {
            "released": True,
            "reason": "ok",
            "id": bounty_id,
            "expert": expert,
            "amount_atomic": amount,
            "domain": domain,
            "evalScore": float(eval_score),
        }

    def summary(self) -> dict:
        return {
            "escrow_atomic": self.escrow_atomic,
            "released_atomic": self.released_atomic,
            "posted": len(self.bounties),
            "released_count": sum(1 for b in self.bounties.values() if b["status"] == "released"),
        }


# --------------------------------------------------------------------------- #
# agent wallets + voucher accounting
# --------------------------------------------------------------------------- #
BURN_ADDRESS = "holoio:burn"
VAULT_ADDRESS = "holoio:work_vault"


class AgentVoucherBook:
    """Agent-to-agent HOLOIO settlement without USDC hops (§18.8.2).

    A voucher locks the issuer's HOLOIO; redemption transfers it once to the
    payee. Nonces prevent replay, expiry blocks stale vouchers, and total
    balances are conserved (available + locked across wallets, minus explicit
    burns sent to ``holoio:burn``).
    """

    def __init__(self, holoio_decimals: int = HOLOIO_DECIMALS):
        self.decimals = holoio_decimals
        self.balances: dict[str, int] = defaultdict(int)       # available atomic
        self.locked: dict[str, int] = defaultdict(int)         # voucher-locked atomic
        self.vouchers: dict[str, dict] = {}
        self.redeemed_nonces: set[tuple[str, str]] = set()
        self.transfers: list[dict] = []
        self.burned_atomic: int = 0
        self._nonces: Counter = Counter()

    def fund(self, address: str, amount_atomic: int) -> int:
        if amount_atomic <= 0:
            raise ValueError("funding must be positive")
        self.balances[address] += int(amount_atomic)
        return self.balances[address]

    def issue_voucher(
        self,
        from_addr: str,
        to_addr: str,
        amount_atomic: int,
        *,
        slot: int,
        nonce: str | None = None,
        expiry_slot: int | None = None,
        memo: str = "agent_x402_call",
    ) -> dict:
        if amount_atomic <= 0:
            raise ValueError("voucher amount must be positive")
        if from_addr == to_addr:
            raise ValueError("self voucher is a no-op")
        if self.balances[from_addr] < amount_atomic:
            return {"issued": False, "reason": "insufficient_balance", "balance": self.balances[from_addr]}
        if nonce is None:
            self._nonces[from_addr] += 1
            nonce = f"{from_addr}:{slot}:{self._nonces[from_addr]}"
        if nonce in self.redeemed_nonces or any(
            v["from"] == from_addr and v["nonce"] == nonce for v in self.vouchers.values()
        ):
            return {"issued": False, "reason": "nonce_reused"}
        self.balances[from_addr] -= amount_atomic
        self.locked[from_addr] += amount_atomic
        body = {
            "schema": SCHEMA_VOUCHER,
            "from": from_addr,
            "to": to_addr,
            "amountAtomic": int(amount_atomic),
            "slot": int(slot),
            "nonce": nonce,
            "expirySlot": int(expiry_slot) if expiry_slot is not None else None,
            "memo": memo,
        }
        vid = "v_" + sha256_hex(canonical_json(body))[:24]
        voucher = {**body, "id": vid, "status": "issued"}
        self.vouchers[vid] = voucher
        return {"issued": True, "voucher": voucher}

    def redeem(self, voucher: Mapping[str, Any], *, current_slot: int) -> dict:
        vid = voucher.get("id") if isinstance(voucher, Mapping) else None
        rec = self.vouchers.get(vid) if vid else None
        if rec is None:
            return {"redeemed": False, "reason": "unknown_voucher"}
        if rec["status"] == "redeemed":
            return {"redeemed": False, "reason": "voucher_already_redeemed"}
        if rec["status"] == "cancelled":
            return {"redeemed": False, "reason": "voucher_cancelled"}
        if rec["expirySlot"] is not None and int(current_slot) > int(rec["expirySlot"]):
            return {"redeemed": False, "reason": "voucher_expired"}
        key = (rec["from"], rec["nonce"])
        if key in self.redeemed_nonces:
            return {"redeemed": False, "reason": "nonce_replayed"}
        amount = rec["amountAtomic"]
        if self.locked[rec["from"]] < amount:
            return {"redeemed": False, "reason": "lock_invariant_broken"}
        self.locked[rec["from"]] -= amount
        burned = rec["to"] == BURN_ADDRESS
        if burned:
            self.burned_atomic += amount
        else:
            self.balances[rec["to"]] += amount
        rec["status"] = "redeemed"
        rec["redeemedSlot"] = int(current_slot)
        rec["burned"] = burned
        self.redeemed_nonces.add(key)
        self.transfers.append(
            {
                "voucherId": vid,
                "from": rec["from"],
                "to": rec["to"],
                "amountAtomic": amount,
                "slot": int(current_slot),
                "asset": "HOLOIO",
                "usdcHop": False,
                "burned": burned,
            }
        )
        return {
            "redeemed": True,
            "reason": "ok",
            "voucherId": vid,
            "from": rec["from"],
            "to": rec["to"],
            "amountAtomic": amount,
            "usdcHop": False,
            "burned": burned,
        }

    def cancel(self, voucher_id: str) -> dict:
        rec = self.vouchers.get(voucher_id)
        if rec is None:
            return {"cancelled": False, "reason": "unknown_voucher"}
        if rec["status"] != "issued":
            return {"cancelled": False, "reason": rec["status"]}
        amount = rec["amountAtomic"]
        self.locked[rec["from"]] -= amount
        self.balances[rec["from"]] += amount
        rec["status"] = "cancelled"
        return {"cancelled": True, "refundedAtomic": amount}

    def total_supply(self) -> int:
        return sum(self.balances.values()) + sum(self.locked.values())

    def summary(self) -> dict:
        return {
            "balances": dict(self.balances),
            "locked": {k: v for k, v in self.locked.items() if v},
            "total_supply_atomic": self.total_supply(),
            "burned_atomic": self.burned_atomic,
            "transfers": len(self.transfers),
            "redeemed_nonces": len(self.redeemed_nonces),
        }


def agent_pay_x402(
    book: AgentVoucherBook,
    payer: str,
    accepts_payload: Mapping[str, Any],
    *,
    current_slot: int,
    params: CoinParams = DEFAULT_PARAMS,
    quote: Mapping[str, Any] | None = None,
    peer_pay_to: str | None = None,
) -> dict:
    """An agent pays an x402 call in HOLOIO at the discount via vouchers.

    Default (``peer_pay_to=None``): the discounted HOLOIO amount is split
    50% to the work vault and 50% burned, paid with two vouchers
    (``holoio:work_vault`` and ``holoio:burn``), exactly matching the §18.7
    destination split with no USDC hop. Experts are owed their routed-weight
    share in USDC terms from the vault at TWAP (recorded by the settlement).

    Peer transfer (``peer_pay_to=agent_addr``): a single voucher pays the
    peer agent directly (agent-to-agent call settlement); the vault/burn
    split is not applied on this pure peer leg and ``splitApplied`` is false.
    """
    check = accept_payment(accepts_payload, "HOLOIO", current_slot=current_slot, quote=quote)
    if not check["accepted"]:
        return {"paid": False, "reason": check["reason"]}
    required = int(check["amountAtomic"])
    vault_atomic, burn_atomic = _split_amount(required, params)
    voucher_ids: list[str] = []
    legs: list[dict] = []
    if peer_pay_to is None:
        legs = [
            (VAULT_ADDRESS, vault_atomic, "agent_x402_vault_share"),
            (BURN_ADDRESS, burn_atomic, "agent_x402_burn_share"),
        ]
        split_applied = True
    else:
        legs = [(peer_pay_to, required, "agent_x402_peer_payment")]
        split_applied = False
    issued_vouchers = []
    for to_addr, amt, memo in legs:
        if amt == 0:
            continue
        issued = book.issue_voucher(payer, to_addr, amt, slot=current_slot, memo=memo)
        if not issued.get("issued"):
            for v in issued_vouchers:
                book.cancel(v["id"])
            return {"paid": False, "reason": issued.get("reason", "voucher_issue_failed")}
        issued_vouchers.append(issued["voucher"])
    redeemed_ok = []
    for v in issued_vouchers:
        r = book.redeem(v, current_slot=current_slot)
        if not r.get("redeemed"):
            for prev in redeemed_ok:
                pass  # issued vouchers are unique; cannot un-redeem a settled leg
            for pending in issued_vouchers:
                if pending["status"] == "issued":
                    book.cancel(pending["id"])
            return {"paid": False, "reason": r.get("reason", "voucher_redeem_failed")}
        redeemed_ok.append(v)
        voucher_ids.append(v["id"])
    settlement = settle_payment(
        accepts_payload,
        "HOLOIO",
        current_slot=current_slot,
        quote=quote,
        amount_atomic=required,
        params=params,
        vault=None,
    )
    return {
        "paid": True,
        "reason": "ok",
        "voucherIds": voucher_ids,
        "payer": payer,
        "payTo": peer_pay_to if peer_pay_to is not None else VAULT_ADDRESS,
        "amountAtomic": required,
        "vaultAtomic": vault_atomic,
        "burnAtomic": burn_atomic,
        "splitApplied": split_applied,
        "usdcHop": False,
        "settlement": settlement,
    }


# --------------------------------------------------------------------------- #
# eval-set bonds + slash-on-leak proof
# --------------------------------------------------------------------------- #
def training_corpus_root(items: Iterable[str]) -> str:
    """Commitment over a training corpus (sorted sha256 of each item)."""
    hashes = sorted({sha256_hex(item) for item in items})
    return sha256_hex("holoio/training_corpus/1|" + ",".join(hashes))


class EvalBondBook:
    """HOLOIO bonds behind held-out eval sets, slashed on a leak proof.

    §18.8.3: contributors bond HOLOIO behind held-out eval sets; slashed if
    the set is shown to be leaked into training data (retract with proof).
    Slash split follows §18.1: beta to the prover, (1-beta) burned.
    """

    def __init__(self, beta: float = BETA):
        self.beta = float(beta)
        self.escrow_atomic = 0
        self.burned_atomic = 0
        self.bounty_paid_atomic = 0
        self.bonds: dict[str, dict] = {}
        self.corpus_roots: dict[str, set[str]] = {}
        self._seq = 0

    def register_training_corpus(self, items: Iterable[str]) -> str:
        items = list(items)
        root = training_corpus_root(items)
        self.corpus_roots[root] = {sha256_hex(x) for x in items}
        return root

    def post_bond(
        self,
        contributor: str,
        *,
        eval_set_hash: str,
        eval_examples: Sequence[str],
        amount_atomic: int,
        slot: int,
    ) -> dict:
        if amount_atomic <= 0:
            raise ValueError("bond_amount must be positive")
        if not eval_set_hash:
            raise ValueError("eval_set_hash is required")
        if not eval_examples:
            raise ValueError("eval_examples must be non-empty")
        example_hashes = sorted({sha256_hex(x) for x in eval_examples})
        self._seq += 1
        bid = "evb_" + sha256_hex(f"{contributor}|{eval_set_hash}|{slot}|{self._seq}")[:16]
        rec = {
            "schema": "holoio/eval_bond/1",
            "id": bid,
            "contributor": contributor,
            "evalSetHash": eval_set_hash,
            "exampleHashes": example_hashes,
            "amount_atomic": int(amount_atomic),
            "slot": int(slot),
            "status": "bonded",
        }
        self.bonds[bid] = rec
        self.escrow_atomic += int(amount_atomic)
        return rec

    def submit_leak_proof(self, bond_id: str, proof: Mapping[str, Any], *, prover: str = "") -> dict:
        rec = self.bonds.get(bond_id)
        if rec is None:
            return {"slashed": False, "reason": "unknown_bond"}
        if rec["status"] != "bonded":
            return {"slashed": False, "reason": f"bond_{rec['status']}"}
        check = self._validate_leak_proof(rec, proof)
        if not check["valid"]:
            return {"slashed": False, "reason": check["reason"], "id": bond_id}
        amount = rec["amount_atomic"]
        bounty = int(amount * self.beta + 1e-9)
        burned = amount - bounty
        self.escrow_atomic -= amount
        self.burned_atomic += burned
        self.bounty_paid_atomic += bounty
        rec.update(
            {
                "status": "slashed",
                "slashedAtSlot": proof["retractCairn"].get("slot") if isinstance(proof, Mapping) else None,
                "prover": prover,
                "burnedAtomic": burned,
                "bountyAtomic": bounty,
                "leakedExamples": list(check["leaked"]),
            }
        )
        return {
            "slashed": True,
            "reason": "leak_proof_valid",
            "id": bond_id,
            "bond_atomic": amount,
            "burned_atomic": burned,
            "bounty_atomic": bounty,
            "prover": prover,
            "leakedExamples": list(check["leaked"]),
        }

    def _validate_leak_proof(self, bond: Mapping[str, Any], proof: Any) -> dict:
        if not isinstance(proof, Mapping):
            return {"valid": False, "reason": "proof_not_object"}
        if proof.get("schema") not in (SCHEMA_LEAK_PROOF, None):
            return {"valid": False, "reason": "proof_schema_invalid"}
        if proof.get("evalSetHash") != bond["evalSetHash"]:
            return {"valid": False, "reason": "eval_set_hash_mismatch"}
        retract = proof.get("retractCairn")
        if not isinstance(retract, Mapping):
            return {"valid": False, "reason": "missing_retract_cairn"}
        if retract.get("kind") != "retract":
            return {"valid": False, "reason": "retract_cairn_kind_invalid"}
        if not retract.get("body"):
            return {"valid": False, "reason": "retract_missing_payload_hash"}
        if not retract.get("task"):
            return {"valid": False, "reason": "retract_missing_task"}
        root = proof.get("trainingCorpusRoot")
        if root not in self.corpus_roots:
            return {"valid": False, "reason": "unknown_training_corpus_root"}
        items = proof.get("corpusItems")
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)) or not items:
            return {"valid": False, "reason": "missing_corpus_items"}
        if training_corpus_root(items) != root:
            return {"valid": False, "reason": "corpus_commitment_mismatch"}
        leaked = proof.get("leakedExamples")
        if not isinstance(leaked, Sequence) or isinstance(leaked, (str, bytes)) or not leaked:
            return {"valid": False, "reason": "missing_leaked_examples"}
        bond_hashes = set(bond["exampleHashes"])
        corpus_hashes = {sha256_hex(x) for x in items}
        leaked_hashes: list[str] = []
        for entry in leaked:
            if not isinstance(entry, str) or not entry:
                return {"valid": False, "reason": "leaked_example_invalid"}
            is_hash = len(entry) == 64 and all(c in "0123456789abcdef" for c in entry.lower())
            h = entry.lower() if is_hash else sha256_hex(entry)
            if h not in bond_hashes:
                return {"valid": False, "reason": "leaked_hash_not_in_eval_set"}
            if is_hash:
                # A bare hash can only be matched against an exact corpus item.
                if h not in corpus_hashes:
                    return {"valid": False, "reason": "leaked_example_not_in_training_corpus"}
            else:
                # Raw leaked text must appear verbatim inside a committed corpus item.
                if not any(entry in item for item in items):
                    return {"valid": False, "reason": "leaked_example_not_in_training_corpus"}
            leaked_hashes.append(h)
        return {"valid": True, "leaked": leaked_hashes}

    def summary(self) -> dict:
        return {
            "escrow_atomic": self.escrow_atomic,
            "burned_atomic": self.burned_atomic,
            "bounty_paid_atomic": self.bounty_paid_atomic,
            "bonds": len(self.bonds),
            "slashed": sum(1 for b in self.bonds.values() if b["status"] == "slashed"),
            "registered_corpora": len(self.corpus_roots),
        }


def make_leak_proof(
    *,
    eval_set_hash: str,
    leaked_examples: Sequence[str],
    corpus_items: Sequence[str],
    training_corpus_root_hex: str,
    task: str = "task_eval",
    prev: str = "claim",
    body: str = "payload_hash",
    slot: int = 0,
) -> dict:
    """Construct a retract-cairn leak proof for ``EvalBondBook.submit_leak_proof``."""
    return {
        "schema": SCHEMA_LEAK_PROOF,
        "evalSetHash": eval_set_hash,
        "trainingCorpusRoot": training_corpus_root_hex,
        "corpusItems": list(corpus_items),
        "leakedExamples": list(leaked_examples),
        "retractCairn": {
            "schema": "qwg/cairn/1",
            "kind": "retract",
            "task": task,
            "prev": prev,
            "body": body,
            "slot": int(slot),
        },
    }


# --------------------------------------------------------------------------- #
# priority lane: queue order only, never route change
# --------------------------------------------------------------------------- #
def deterministic_route(slot: int, prompt: str, seed: Any, manifest: Sequence[str]) -> dict:
    """Pure route function: depends only on (slot, prompt, seed, manifest).

    Payment asset, wallet, price and lane NEVER enter this function.
    """
    if not manifest:
        raise ValueError("manifest must be non-empty")
    payload = {"slot": int(slot), "prompt": prompt, "seed": seed, "manifest": list(manifest)}
    digest = sha256_hex(canonical_json(payload))
    idx = int(digest[:8], 16) % len(manifest)
    return {
        "expert": manifest[idx],
        "routeHash": digest,
        "order": list(manifest),
        "slot": int(slot),
    }


class RouteLockError(ValueError):
    """Raised when a caller tries to buy or override a route."""


def priority_lane_order(calls: Sequence[Mapping[str, Any]]) -> dict:
    """Order a queue with HOLOIO payers first; routes stay byte-identical.

    Each call must carry: id, slot, prompt, seed, manifest, asset.
    Optional: priceUsd (priority only compared within equal price; we apply a
    simple stable priority at equal price by grouping on priceUsd).

    Any attempt to pass route/expert overrides or a forbidden use is rejected.
    """
    for c in calls:
        for bad_key in ("routeOverride", "expertOverride", "forceExpert", "route"):
            if bad_key in c:
                raise RouteLockError(f"route override rejected: {bad_key} is not for sale")
        use = c.get("use", "call_payment")
        assert_use_allowed(use)

    routes = {}
    baseline = {}
    for c in calls:
        cid = c["id"]
        route = deterministic_route(c["slot"], c["prompt"], c["seed"], c["manifest"])
        routes[cid] = route
    # Baseline arrival order (no lane).
    baseline["order"] = [c["id"] for c in calls]
    baseline["routes"] = {c["id"]: routes[c["id"]] for c in calls}

    # Priority lane: HOLOIO-paid callers first, stable by arrival within each
    # lane and price band. Route objects are untouched.
    indexed = list(enumerate(calls))
    indexed.sort(
        key=lambda ic: (
            float(ic[1].get("priceUsd", 0.0)),
            0 if str(ic[1].get("asset", "")).upper() == "HOLOIO" else 1,
            ic[0],
        )
    )
    order = [c["id"] for _, c in indexed]
    lane_by_id = {
        c["id"]: ("priority" if str(c.get("asset", "")).upper() == "HOLOIO" else "standard") for c in calls
    }
    route_unchanged = all(routes[cid] == baseline["routes"][cid] for cid in routes)
    return {
        "order": order,
        "baselineOrder": baseline["order"],
        "routes": routes,
        "baselineRoutes": baseline["routes"],
        "routeUnchanged": bool(route_unchanged),
        "lane": lane_by_id,
        "note": "priority lane changes queue position only, never route/expert",
    }


# --------------------------------------------------------------------------- #
# forbidden uses: no buying routing weight, trust, canonical, audit exemption
# --------------------------------------------------------------------------- #
class ForbiddenUseError(ValueError):
    """Raised when someone attempts to buy routing, trust, canonical status or an audit exemption."""


FORBIDDEN_USES: dict[str, str] = {
    "buy_routing_weight": (
        "Routing weight is a pure function of (slot, prompt, seed, manifest) and verified work; "
        "payment is demand only and never buys routing weight (SPEC §0, §2.9, §18.8)."
    ),
    "buy_trust": (
        "Trust is the EMA of verified-correct results only; dollars/payment never raise trust (SPEC §0, §6)."
    ),
    "buy_canonical_status": (
        "Canonical status requires result + k staked verifies + challenge window + availability; "
        "it is never for sale (SPEC §13, §18.8)."
    ),
    "buy_audit_exemption": (
        "Audits are VRF-assigned to bonded verifiers; no payment can buy an audit exemption (SPEC §2.9.3, §18.8)."
    ),
}

_FORBIDDEN_ALIASES: dict[str, str] = {
    "routing_weight": "buy_routing_weight",
    "buy_route": "buy_routing_weight",
    "buy_routing": "buy_routing_weight",
    "route_weight": "buy_routing_weight",
    "trust": "buy_trust",
    "buy_verified_trust": "buy_trust",
    "canonical": "buy_canonical_status",
    "canonical_status": "buy_canonical_status",
    "buy_canonical": "buy_canonical_status",
    "audit_exemption": "buy_audit_exemption",
    "buy_audit_skip": "buy_audit_exemption",
    "buy_audit_waiver": "buy_audit_exemption",
}

ALLOWED_USES: dict[str, str] = {
    "call_payment": "Pay for a routed call in USDC or HOLOIO at the discount; demand signal only.",
    "bounty_escrow": "Escrow HOLOIO for the first expert that becomes canonical in a domain at an eval bar.",
    "agent_x402": "Agent wallets pay each other's x402 calls in HOLOIO at the discount without USDC hops.",
    "eval_bond": "Bond HOLOIO behind a held-out eval set; slashed on a valid leak proof.",
    "personal_training": "Pay for personal-lane training jobs in HOLOIO at the discount.",
    "priority_lane": "Queue priority for HOLOIO payers at equal price; never a different route or expert.",
    "relayer_pay": "Pay anchor relayers and manifest checkpoint publishers per window from the vault.",
}


def _canonical_use(purpose: str) -> str:
    key = str(purpose).strip().lower().replace("-", "_").replace(" ", "_")
    return _FORBIDDEN_ALIASES.get(key, key)


def evaluate_use(purpose: str) -> dict:
    key = _canonical_use(purpose)
    if key in FORBIDDEN_USES:
        return {
            "allowed": False,
            "rejected": True,
            "purpose": key,
            "category": "forbidden_excluded_use",
            "reason": FORBIDDEN_USES[key],
        }
    if key in ALLOWED_USES:
        return {
            "allowed": True,
            "rejected": False,
            "purpose": key,
            "category": "allowed_use",
            "reason": ALLOWED_USES[key],
        }
    return {
        "allowed": False,
        "rejected": True,
        "purpose": key,
        "category": "unknown_use",
        "reason": "unknown use; not in the §18.8 allowed list",
    }


def assert_use_allowed(purpose: str) -> dict:
    res = evaluate_use(purpose)
    if not res["allowed"]:
        raise ForbiddenUseError(f"{res['purpose']}: {res['reason']}")
    return res


def purchase_use(purpose: str, amount_atomic: int = 0) -> dict:
    """Explicitly reject forbidden purchases; never mints access for payment."""
    res = evaluate_use(purpose)
    if not res["allowed"]:
        return {
            "purchased": False,
            "spent_atomic": 0,
            "refund_atomic": int(amount_atomic),
            "purpose": res["purpose"],
            "rejected": True,
            "category": res["category"],
            "reason": res["reason"],
        }
    return {
        "purchased": False,
        "reason": "no purchase path: allowed uses are paid per call/escrow/bond/job, not bought as privileges",
        "purpose": res["purpose"],
        "allowed_use": True,
    }


# --------------------------------------------------------------------------- #
# truthful patch proposal (offline; not applied to remote gateways)
# --------------------------------------------------------------------------- #
PATCH_PROPOSAL = {
    "status": "PROPOSED_NOT_APPLIED",
    "date": "2026-12-17",
    "honesty": {
        "coin_minted": False,
        "gate1": "HEADER_ONLY (both public gateways send a stub X-Holo-Receipt; not replayable)",
        "payai_arbitrary_spl_mint": "UNCONFIRMED",
        "payai_token_2022": "UNCONFIRMED",
        "launch_rail": "x402 launch in USDC only (SPEC_PLAN §15/§18.6-18.8 note); HOLOIO entry gated off until coin exists, PayAI support confirmed, outside verifiers bond",
        "remote_modified": False,
    },
    "targets": [
        {
            "service": "holo-gw (rpc.holosol.xyz, lt-1/chi-1)",
            "file_hint": "402 response builder in holo-gw (accepts[] construction)",
            "change": [
                "Replace hardcoded single USDC accept with call to shared accepts builder.",
                "Keep USDC entry first and always present; keep SOL if already offered.",
                "Add HOLOIO accept only when env HOLOIO_X402_ENABLED=1 AND HOLOIO_MINT is set (both unset by default).",
                "Stamp quoteSlot with the finalized anchor slot for the current window; reject acceptance when current_slot != quoteSlot.",
                "Add settlement branch: if PayAI exact settles the HOLOIO mint (incl. Token-2022) use PayAI; otherwise self-settle the exact scheme against the same X-Holo-Receipt.",
                "Record 50% vault / 50% burn split and value experts at the 7d TWAP from the vault.",
                "Never alter routing, trust, canonical selection or audit assignment from payment asset.",
            ],
            "env": {
                "HOLOIO_X402_ENABLED": "0 (default off)",
                "HOLOIO_MINT": "(unset until minted; devnet test mint only on devnet)",
                "HOLOIO_TWAP_USD": "fed per anchor window by the TWAP feed; stale slot refused",
            },
        },
        {
            "service": "aichat.fyi edge compat (Cloudflare Worker)",
            "file_hint": "402 JSON body for /v1/models and paid routes",
            "change": [
                "Emit the same accepts[] from the shared builder; USDC remains present and default.",
                "Do not gate /v1/models on payment asset; receipt still carries payment/verification/slot/f fields separately.",
                "HOLOIO entry disabled at launch (USDC only) until the coin is minted and PayAI is confirmed.",
                "Surface the quote slot and stale refusal in the 402 payload; never route differently for HOLOIO payers.",
                "Priority lane (if enabled later) affects queue order only at equal price.",
            ],
            "env": {
                "HOLOIO_X402_ENABLED": "0 (default off)",
                "HOLOIO_MINT": "(unset until minted)",
            },
        },
    ],
    "pre_ship_confirmation": [
        "Confirm PayAI x402 'exact' scheme settles an arbitrary SPL mint (HOLOIO), not just USDC/USDC-like mints.",
        "Confirm whether the pump.fun mint is Token-2022; if so confirm PayAI Token-2022 settlement; else holo-gw settles the scheme itself against the same receipt.",
        "Devnet rehearsal on test mint: quote, stale-slot refusal, guard shrink, 50/50 split, vault expert payout at TWAP, USDC fallback.",
        "Coin must be minted and Gate 1 needs signed/replayable receipts before HOLOIO appears in any public accepts[].",
    ],
    "non_goals": [
        "No remote gateway or live service was modified by this worker.",
        "No token is minted, deployed, or claimed to exist.",
        "No routing/trust/canonical/audit effect is wired to payment asset.",
    ],
}


def patch_proposal() -> dict:
    return json.loads(json.dumps(PATCH_PROPOSAL))


__all__ = [
    "SCHEMA_QUOTE",
    "SCHEMA_ACCEPTS",
    "SCHEMA_SETTLEMENT",
    "SCHEMA_VOUCHER",
    "SCHEMA_LEAK_PROOF",
    "SCHEMA_BOUNTY",
    "SCHEMA_CHALLENGE",
    "SCHEMA_RECEIPT",
    "USDC_MINT",
    "HOLOIO_MINT_UNMINTED",
    "HOLOIO_MINT_DEVNET_TEST",
    "DEFAULT_DISCOUNT",
    "DISCOUNT_MIN",
    "DISCOUNT_MAX",
    "DEVIATION_THRESHOLD",
    "VAULT_SHARE",
    "BURN_SHARE",
    "BETA",
    "PHI",
    "CoinParams",
    "DEFAULT_PARAMS",
    "canonical_json",
    "sha256_hex",
    "compute_discount",
    "build_quote",
    "quote_is_fresh",
    "build_accepts",
    "get_accept",
    "accept_payment",
    "VaultLedger",
    "settle_payment",
    "ReceiptLedger",
    "ChallengeBook",
    "ExpertBountyBook",
    "AgentVoucherBook",
    "agent_pay_x402",
    "training_corpus_root",
    "EvalBondBook",
    "make_leak_proof",
    "deterministic_route",
    "priority_lane_order",
    "RouteLockError",
    "ForbiddenUseError",
    "FORBIDDEN_USES",
    "ALLOWED_USES",
    "evaluate_use",
    "assert_use_allowed",
    "purchase_use",
    "PATCH_PROPOSAL",
    "patch_proposal",
]
