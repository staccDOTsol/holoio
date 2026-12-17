"""HoloIO revised payment economics (v0.51 draft): all rails, all plans.

Every payment collected on every rail and every plan carries a mandatory
buy-and-burn slice of the network token (pump.fun curve / PumpSwap). This module is pure
billing math and catalog metadata (no network calls, no fabricated live status).

Split of actually collected USD (`paid_usd`):
  20% buy-and-burn the network token
  20% verified-work vault (bonded nodes/verifiers, pro-rata to verified work)
  60% serving experts + lineage royalties
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Any

SCHEMA = "holoio/payment_economics/1"
VERSION = "v0.51-draft"

DEFAULT_SPLIT_BPS = {
    "buy_and_burn": 2000,
    "verified_work": 1500,
    "experts_lineage": 5000,
    "operator_treasury": 1500,
}
DEFAULT_HOLOIO_DISCOUNT_BPS = 2000  # 20%
BURN_ASSET = "TOKEN"
BURN_VENUE = "pump.fun curve -> PumpSwap"
BURN_RULE = "every payment on every rail buys and burns the network token; direct network-token payment burns directly"

# Every rail is normalized to USD, then settled into the same split + burn proof.
RAILS: list[dict[str, Any]] = [
    {
        "id": "x402_exact", "label": "x402 exact", "kind": "crypto",
        "settlement": "x402", "metered": False, "provider_policy": "any healthy keyless facilitator; redundant multi-settler index, not locked to PayAI",
        "burn_timing": "per_call_settlement",
    },
    {
        "id": "x402_upto", "label": "x402 upto (metered)", "kind": "crypto",
        "settlement": "x402", "metered": True, "provider_policy": "any healthy keyless facilitator; authorize max, settle actual",
        "burn_timing": "on_actual_usage_settlement",
    },
    {
        "id": "prepay_credits", "label": "Prepaid credits", "kind": "prepaid",
        "settlement": "internal_credit_ledger", "metered": True, "provider_policy": "funded by any accepted rail",
        "burn_timing": "at_topup_collection",
    },
    {
        "id": "stripe_card", "label": "Card (Stripe)", "kind": "fiat",
        "settlement": "stripe", "metered": False, "provider_policy": "Stripe hosted checkout / payment element; fiat on-ramp only, not trust or routing",
        "burn_timing": "at_payment_collection",
    },
    {
        "id": "stripe_crypto", "label": "Stripe crypto", "kind": "crypto",
        "settlement": "stripe", "metered": False, "provider_policy": "Stripe crypto payments in the same payment index; normalized to USD",
        "burn_timing": "at_payment_collection",
    },
    {
        "id": "wallet_adapter", "label": "Wallet adapter", "kind": "crypto",
        "settlement": "wallet", "metered": False, "provider_policy": "any connected wallet/chain adapter; route via best settler, Relay.link or deBridge where needed",
        "burn_timing": "at_payment_collection",
    },
    {
        "id": "issuer_stable", "label": "Issuer stablecoin", "kind": "stable",
        "settlement": "stablecoin_issuer", "metered": False, "provider_policy": "any issuer stable with working settlement; price in USD until settlement",
        "burn_timing": "at_payment_collection",
    },
]

# Settlement/bridge/facilitator adapters are an open redundant index, not one per chain.
SETTLEMENT_ADAPTERS: list[dict[str, Any]] = [
    {"id": "any_x402_facilitator", "kind": "x402", "policy": "discover all keyless facilitators per chain; health/cost/latency route; fallback; parity across providers", "exclusive": False},
    {"id": "payai", "kind": "x402", "policy": "optional facilitator, not exclusive", "exclusive": False},
    {"id": "ultravioletadao", "kind": "x402", "policy": "optional facilitator for EVM rails", "exclusive": False},
    {"id": "holosol_native", "kind": "native", "policy": "native settlement fallback when socket/asset supported", "exclusive": False},
    {"id": "relay_link", "kind": "bridge_swap", "policy": "automatic cross-chain swap/bridge when payment asset is not on Solana or not USDC/SOL", "exclusive": False},
    {"id": "debridge", "kind": "bridge_swap", "policy": "alternate automatic cross-chain settlement/bridge", "exclusive": False},
    {"id": "stripe", "kind": "fiat_and_crypto", "policy": "card + Stripe crypto payments; on-ramp/prepaid credits only, never trust/routing", "exclusive": False},
]

# Plans cover PAYG, prepay, MRR and ARR. Prices are operator/gateway config; the
# catalog defines billing mechanics and UI defaults, not live price claims.
PLANS: list[dict[str, Any]] = [
    {
        "id": "payg", "label": "Pay as you go", "billing": "per_call", "interval": None,
        "mrr": False, "arr": False, "prepay": False,
        "default_when": "usage unknown or low",
        "burn_timing": "every call settlement",
    },
    {
        "id": "prepay", "label": "Prepay credits", "billing": "prepaid_pack", "interval": None,
        "mrr": False, "arr": False, "prepay": True,
        "default_when": "wants a cap with no recurring charge",
        "burn_timing": "at top-up collection",
    },
    {
        "id": "pro_monthly", "label": "Pro", "billing": "subscription", "interval": "month",
        "mrr": True, "arr": False, "prepay": False,
        "default_when": "regular steady monthly usage",
        "burn_timing": "each monthly invoice collection",
    },
    {
        "id": "annual", "label": "Annual", "billing": "subscription", "interval": "year",
        "mrr": False, "arr": True, "prepay": False,
        "default_when": "heavy usage or annual budget; counts toward ARR",
        "burn_timing": "each annual invoice collection",
    },
    {
        "id": "enterprise", "label": "Enterprise", "billing": "contract", "interval": "year",
        "mrr": False, "arr": True, "prepay": False,
        "default_when": "invoice/PO, committed usage, support",
        "burn_timing": "each invoiced payment collection",
    },
]

@dataclass(frozen=True)
class Split:
    amount_usd: float
    paid_usd: float
    discount_usd: float
    burn_usd: float
    verified_usd: float
    experts_usd: float
    operator_usd: float
    burn_bps: int
    verified_bps: int
    experts_bps: int
    operator_bps: int
    burn_obligation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _round(x: float) -> float:
    return round(float(x) + 0.0, 8)


def compute_split(amount_usd: float, *, pay_with_holoio: bool = False,
                  discount_bps: int = DEFAULT_HOLOIO_DISCOUNT_BPS,
                  split_bps: dict[str, int] | None = None) -> Split:
    """Split a payment into mandatory buy-and-burn, verified work, experts/lineage.

    `amount_usd` is the list USD price. Paying in the network token applies the configured
    discount; the levy is computed on the actually collected USD (`paid_usd`).
    """
    if amount_usd < 0:
        raise ValueError("amount_usd must be >= 0")
    if discount_bps < 0 or discount_bps > 10000:
        raise ValueError("discount_bps must be in [0, 10000]")
    bps = dict(split_bps or DEFAULT_SPLIT_BPS)
    if sum(bps.values()) != 10000 or any(v < 0 for v in bps.values()):
        raise ValueError("split_bps must be non-negative and sum to 10000")
    discount = amount_usd * (discount_bps / 10000.0) if pay_with_holoio else 0.0
    paid = amount_usd - discount
    burn = paid * bps["buy_and_burn"] / 10000.0
    verified = paid * bps["verified_work"] / 10000.0
    experts = paid * bps["experts_lineage"] / 10000.0
    operator = paid * bps.get("operator_treasury", 0) / 10000.0
    return Split(
        amount_usd=_round(amount_usd),
        paid_usd=_round(paid),
        discount_usd=_round(discount),
        burn_usd=_round(burn),
        verified_usd=_round(verified),
        experts_usd=_round(experts),
        operator_usd=_round(operator),
        burn_bps=bps["buy_and_burn"],
        verified_bps=bps["verified_work"],
        experts_bps=bps["experts_lineage"],
        operator_bps=bps.get("operator_treasury", 0),
        burn_obligation=f"buy {BURN_ASSET} on {BURN_VENUE} and burn" if not pay_with_holoio else f"burn {BURN_ASSET} directly",
    )


def quote(plan_id: str, rail_id: str, amount_usd: float, *,
          pay_with_holoio: bool = False, discount_bps: int = DEFAULT_HOLOIO_DISCOUNT_BPS) -> dict[str, Any]:
    plans = {p["id"]: p for p in PLANS}
    rails = {r["id"]: r for r in RAILS}
    if plan_id not in plans:
        raise ValueError(f"unknown plan {plan_id!r}")
    if rail_id not in rails:
        raise ValueError(f"unknown rail {rail_id!r}")
    sp = compute_split(amount_usd, pay_with_holoio=pay_with_holoio, discount_bps=discount_bps)
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "plan": plans[plan_id],
        "rail": rails[rail_id],
        "split": sp.to_dict(),
        "burn_asset": BURN_ASSET,
        "burn_venue": BURN_VENUE,
        "token": {
            "mint": "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump",
            "name": "HoloWire",
            "symbol": "WIRE",
            "chain": "solana",
            "pump_url": "https://pump.fun/coin/CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump",
            "decimals": 6,
            "supply_base_units": "1000000000000000",
            "mint_authority": None,
            "freeze_authority": None,
            "status": "live",
        },
        "burn_rule": BURN_RULE,
        "verification_effect": "none; payment never equals trust, routing weight or canonical status",
    }


def settle_x402_upto(authorized_usd: float, actual_usd: float, *, pay_with_holoio: bool = False) -> dict[str, Any]:
    if actual_usd < 0 or authorized_usd < 0 or actual_usd > authorized_usd + 1e-9:
        raise ValueError("actual_usd must be within [0, authorized_usd]")
    q = quote("payg", "x402_upto", actual_usd, pay_with_holoio=pay_with_holoio)
    q["authorized_usd"] = _round(authorized_usd)
    q["released_usd"] = _round(max(0.0, authorized_usd - actual_usd))
    q["burn_basis"] = "actual_usage"
    return q


def subscription_invoice(plan_id: str, amount_usd: float, rail_id: str, *,
                         pay_with_holoio: bool = False) -> dict[str, Any]:
    plans = {p["id"]: p for p in PLANS}
    plan = plans.get(plan_id)
    if plan is None or not (plan["mrr"] or plan["arr"]):
        raise ValueError("plan_id must be an MRR/ARR plan")
    q = quote(plan_id, rail_id, amount_usd, pay_with_holoio=pay_with_holoio)
    q["mrr_usd"] = _round(amount_usd) if plan["mrr"] else 0.0
    q["arr_usd"] = _round(amount_usd * 12) if plan["interval"] == "month" else _round(amount_usd)
    return q


def catalog() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "unit": "USD",
        "split_bps": DEFAULT_SPLIT_BPS,
        "holoio_discount_bps": DEFAULT_HOLOIO_DISCOUNT_BPS,
        "burn_asset": BURN_ASSET,
        "burn_venue": BURN_VENUE,
        "token": {
            "mint": "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump",
            "name": "HoloWire",
            "symbol": "WIRE",
            "chain": "solana",
            "pump_url": "https://pump.fun/coin/CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump",
            "decimals": 6,
            "supply_base_units": "1000000000000000",
            "mint_authority": None,
            "freeze_authority": None,
            "status": "live",
        },
        "burn_rule": BURN_RULE,
        "burn_cap_window_pct_pool_depth": 1.0,
        "creator_fee_split": {"vault_bps": 9000, "operator_bps": 1000, "vault_address": "iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD"},
        "rails": RAILS,
        "settlement_adapters": SETTLEMENT_ADAPTERS,
        "plans": PLANS,
        "live_status": "token live on pump.fun; Stripe live on holosol (reused via https://holosol.xyz/api/stripe/checkout); buy-and-burn crank live on Solana via Jupiter -> Pump.fun Amm/PumpSwap + Token-2022 burn; HoloIO-specific checkout, paid traffic and x402 settlement are not live yet; ledger is real SQLite",
        "checkout": {
            "stripe_endpoint": "https://holosol.xyz/api/stripe/checkout",
            "stripe_claim_endpoint": "https://holosol.xyz/api/stripe/claim",
            "stripe_packs": ["micro", "try", "starter", "pro", "scale"],
            "note": "reuses live holosol Stripe checkout and claim; no separate HoloIO Stripe keys",
        },
        "burn_crank": {
            "status": "live",
            "venue": BURN_VENUE,
            "route": "Jupiter quote/swap -> Pump.fun Amm (PumpSwap) -> Token-2022 burn",
            "key_location": "local vault key only; never on payment server",
            "script": "swarm/burn_crank.py",
        },
    }


__all__ = [
    "SCHEMA", "VERSION", "DEFAULT_SPLIT_BPS", "DEFAULT_HOLOIO_DISCOUNT_BPS",
    "BURN_ASSET", "BURN_VENUE", "BURN_RULE", "RAILS", "SETTLEMENT_ADAPTERS",
    "PLANS", "Split", "compute_split", "quote", "settle_x402_upto",
    "subscription_invoice", "catalog",
]
