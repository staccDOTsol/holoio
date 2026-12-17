"""HOLOIO coin specification math (SPEC v0.16 §18).

Pure, deterministic model of the HOLOIO bond/work token rules.  No network
calls, no wallet keys, no chain transactions, and no claim that the token has
been minted or launched.  Everything here is accounting and policy math used by
the local simulation (``scripts/coin_sim.py``) and tests.

Covered rules:
  * Fixed 1B supply, zero dev buy / team / presale, mint revoked, no freeze.
  * Work vault PDA accounting: creator-fee SOL inflow, public crank conversion
    capped at 1% of window pool depth, payout = balance / 210,240 windows,
    eligible only for verified routed work, upheld audits/challenges and the
    exploration budget rho=10%.  PoW, holders and unverified paid calls earn 0.
  * Slashes burn (1-beta), beta=50% challenger bounty; a challenge bond is
    returned plus bounty if upheld and burned if frivolous.
  * Cold start pays verifiers/challengers from the USDC phi share until the
    vault holds 30 days of runway.
  * x402 HOLOIO accepts[] pricing:
        price_holoio = price_usd * (1 - d) / TWAP_usd(HOLOIO)
    with default d=20% clamped to [0,40%], shrinking when the 1h spot deviates
    more than 15% from the 7d TWAP; quotes are tied to a slot; HOLOIO paid
    splits 50% work vault / 50% burn; experts are paid from the vault at TWAP;
    USDC always remains in accepts[].
  * 7-day TWAP values bonds; p = kickback_cap / bond_value clamped [1%,10%];
    p > p_max stops listing new experts until bonds catch up while the
    challenge path stays open.
  * Explicit exclusions: coin never sells routing weight, trust, canonical
    status or audit exemption.
  * Honest launch status: HOLOIO is NOT minted and NOT launched; no live mint
    address or CA exists here.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------
SCHEMA = "holoio/coin_spec/1"
SPEC_SECTION = "SPEC v0.16 §18"
SPEC_PLAN_SECTION = "SPEC_PLAN §15"
COIN_NAME = "HOLOIO"
COIN_SYMBOL = "$HOLOIO"
CHAIN = "Solana"
LAUNCH_RAIL = "pump.fun -> PumpSwap"

TOTAL_SUPPLY = 1_000_000_000  # 1B fixed, no minting after launch
TOKEN_DECIMALS = 6
TOTAL_SUPPLY_RAW = TOTAL_SUPPLY * 10**TOKEN_DECIMALS

VAULT_WINDOWS = 210_240  # ~146 days at 1-min anchor windows
PHI = 0.20  # share of USDC fees for verified work / cold start
BETA = 0.50  # challenger bounty share of a slash
RHO = 0.10  # exploration budget share of a vault window payout
POOL_DEPTH_CRANK_CAP = 0.01  # crank buys <= 1% of window pool depth
COLD_START_RUNWAY_DAYS = 30
ANCHOR_WINDOW_SECONDS = 60
WINDOWS_PER_DAY = 24 * 60  # 1,440 one-minute windows
TWAP_WINDOW_DAYS = 7
TWAP_WINDOW_SECONDS = TWAP_WINDOW_DAYS * 24 * 60 * 60
P_MIN = 0.01
P_MAX = 0.10

DEFAULT_DISCOUNT = 0.20
DISCOUNT_MIN = 0.0
DISCOUNT_MAX = 0.40
DEVIATION_GUARD = 0.15  # 1h spot vs 7d TWAP manipulation guard

HOLOIO_VAULT_SHARE = 0.50
HOLOIO_BURN_SHARE = 0.50
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

EARNING_WORK_KINDS = (
    "verified_routed_work",
    "upheld_audit",
    "upheld_challenge",
)
NON_EARNING_KINDS = (
    "pow",
    "holder",
    "unverified_paid_call",
    "unverified_work",
)


class CoinSpecError(ValueError):
    """Invalid input to a coin rule."""


class StaleQuoteError(CoinSpecError):
    """An x402 HOLOIO quote is not valid for the requested slot."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _num(value: Any, name: str, *, min_value: float | None = None,
         max_value: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CoinSpecError(f"{name}: expected number, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise CoinSpecError(f"{name}: must be finite, got {value}")
    if min_value is not None and out < min_value:
        raise CoinSpecError(f"{name}: expected >= {min_value}, got {out}")
    if max_value is not None and out > max_value:
        raise CoinSpecError(f"{name}: expected <= {max_value}, got {out}")
    return out


def _int(value: Any, name: str, *, min_value: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CoinSpecError(f"{name}: expected integer, got {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise CoinSpecError(f"{name}: expected >= {min_value}, got {value}")
    return int(value)


def clamp(value: float, low: float, high: float) -> float:
    if low > high:
        raise CoinSpecError("clamp bounds inverted")
    return min(max(value, low), high)


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def hash_obj(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# launch config + honest status
# ---------------------------------------------------------------------------
def launch_config() -> dict[str, Any]:
    """Static issuance facts for the pump.fun launch rail."""
    return {
        "schema": SCHEMA,
        "spec": SPEC_SECTION,
        "name": COIN_NAME,
        "symbol": COIN_SYMBOL,
        "chain": CHAIN,
        "launch_rail": LAUNCH_RAIL,
        "total_supply": TOTAL_SUPPLY,
        "total_supply_raw": TOTAL_SUPPLY_RAW,
        "decimals": TOKEN_DECIMALS,
        "fixed_supply": True,
        "minting": "disabled",
        "mint_authority": "revoked",
        "freeze_authority": "none",
        "no_freeze": True,
        "dev_buy": 0.0,
        "zero_dev_buy": True,
        "team_allocation": 0.0,
        "presale_allocation": 0.0,
        "vault_starts_empty": True,
        "vault_initial_holoio": 0.0,
        "work_vault_pda_status": "not_deployed_until_launch",
        "creator_fee_route": (
            "work vault PDA if pump.fun permits; otherwise public crank "
            "forwards creator fees to the vault every window and gaps are visible on-chain"
        ),
        "burn_rule": "slashes burn (1-beta); HOLOIO x402 payments burn 50%",
    }


def validate_launch_config(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Raise CoinSpecError unless the fixed-supply/zero-insider rules hold."""
    cfg = dict(launch_config() if config is None else config)
    if cfg.get("total_supply") != TOTAL_SUPPLY:
        raise CoinSpecError(f"total_supply must equal fixed {TOTAL_SUPPLY}")
    if cfg.get("fixed_supply") is not True:
        raise CoinSpecError("fixed_supply must be true")
    if cfg.get("mint_authority") != "revoked":
        raise CoinSpecError("mint_authority must be revoked")
    if cfg.get("freeze_authority") != "none":
        raise CoinSpecError("freeze_authority must be none")
    for key in ("dev_buy", "team_allocation", "presale_allocation",
                "vault_initial_holoio"):
        if cfg.get(key, 0) != 0:
            raise CoinSpecError(f"{key} must be zero")
    if cfg.get("zero_dev_buy") is not True:
        raise CoinSpecError("zero_dev_buy must be true")
    if cfg.get("vault_starts_empty") is not True:
        raise CoinSpecError("vault_starts_empty must be true")
    cfg["valid"] = True
    return cfg


def honest_status() -> dict[str, Any]:
    """Honest current status: the coin is specified, not minted or launched."""
    return {
        "coin": f"{COIN_NAME} ({COIN_SYMBOL})",
        "coin_minted": False,
        "coin_launched": False,
        "token_exists": False,
        "mint_address": None,
        "contract_address": None,
        "ca": None,
        "live_token_or_ca_claimed": False,
        "status": "NOT_MINTED_NOT_LAUNCHED",
        "devnet_test_executed": False,
        "launch_order_status": "PLANNED_NOT_EXECUTED",
        "gate_1_launch_gate": (
            "not satisfied by this module; launch requires a signed replayable "
            "X-Holo-Receipt on the public gateway"
        ),
        "notes": [
            "HOLOIO is specified in SPEC v0.16 §18 but is NOT minted and NOT launched.",
            "No live mint address or contract address (CA) exists; do not publish one.",
            "Work vault PDA is not deployed; vault accounting here is a local simulation.",
            "Devnet first test is planned, not executed.",
            "Cold-start payouts use the USDC phi share until the vault holds 30 days of runway.",
            "x402 launch is USDC only; HOLOIO discount/priority are off at launch until outside verifiers bond.",
            "Day one: with no outside verifier and no 7-day TWAP, p is undefined, no domain lists, and a bond does nothing yet.",
        ],
    }


def devnet_test_plan() -> dict[str, Any]:
    """First-devnet-test checklist in the order required by §18.5."""
    return {
        "status": "PLANNED_NOT_EXECUTED",
        "network": "devnet",
        "mint": "test mint only (not the live HOLOIO coin)",
        "steps": [
            {
                "order": 1,
                "name": "test_mint_and_supply",
                "checks": [
                    "fixed supply 1,000,000,000 on the test mint",
                    "mint authority revoked after create",
                    "freeze authority absent/none",
                    "create tx has zero dev buy, zero team allocation, zero presale",
                ],
            },
            {
                "order": 2,
                "name": "bonds_and_twap_p",
                "checks": [
                    "serve/verify/challenge bonds post in HOLOIO",
                    "bond value uses 7-day TWAP of HOLOIO/USDC pool",
                    "p = kickback_cap / bond_value clamped [1%,10%]",
                    "p > p_max stops new expert listings; challenge path stays open",
                ],
            },
            {
                "order": 3,
                "name": "slash_burn_bounty",
                "checks": [
                    "upheld slash burns (1-beta) and pays beta=50% challenger bounty",
                    "upheld challenge bond is returned plus bounty",
                    "frivolous challenge bond is burned",
                    "accused bond untouched on frivolous challenge",
                ],
            },
            {
                "order": 4,
                "name": "vault_payouts",
                "checks": [
                    "creator fees arrive in SOL and crank converts SOL -> HOLOIO",
                    "crank conversion capped at 1% of window pool depth",
                    "vault window payout = vault balance / 210,240 windows",
                    "payout goes only to verified routed work, upheld audits, upheld challenges, exploration rho=10%",
                    "PoW hashes, holders and unverified paid calls receive zero",
                ],
            },
            {
                "order": 5,
                "name": "cold_start_usdc_phi",
                "checks": [
                    "empty vault pays no HOLOIO (coins were never bought)",
                    "USDC phi share pays verifiers/challengers until vault holds 30 days runway",
                    "challenge bounty comes from slashed bond; unbonded accused seizes nothing",
                ],
            },
            {
                "order": 6,
                "name": "x402_holoio_accepts",
                "checks": [
                    "price_holoio = price_usd * (1-d) / TWAP_usd(HOLOIO)",
                    "d default 20%, clamped [0,40%], shrinks when 1h spot deviates >15% from 7d TWAP",
                    "quote tied to slot; stale quote refused",
                    "HOLOIO payment splits 50% vault / 50% burn",
                    "experts paid from vault at TWAP; USDC always present in accepts[]",
                ],
            },
            {
                "order": 7,
                "name": "exclusions_and_honesty",
                "checks": [
                    "no coin sale of routing weight, trust, canonical status or audit exemption",
                    "receipt stays segregated payment/verification/slot; HOLOIO payment never raises trust",
                    "no live token/CA claim until launch",
                ],
            },
        ],
    }


def launch_order_plan() -> dict[str, Any]:
    """§18.5 launch order, explicitly gated and not executed."""
    return {
        "status": "PLANNED_NOT_EXECUTED",
        "steps": [
            {
                "order": 1,
                "stage": "devnet_first_test",
                "requirement": "devnet test mint exercises bond, slash, burn, bounty and vault payouts",
                "status": "PLANNED_NOT_EXECUTED",
            },
            {
                "order": 2,
                "stage": "gate_1_live_receipts",
                "requirement": "signed replayable X-Holo-Receipt on the public gateway",
                "status": "NOT_VERIFIED_BY_THIS_MODULE",
            },
            {
                "order": 3,
                "stage": "pump_fun_launch",
                "requirement": "only after step 1 and step 2 pass; create with zero dev buy",
                "publish_at_launch": ["work vault PDA", "f version", "receipt endpoint"],
                "creator_fee_route": (
                    "work vault PDA if permitted, otherwise public crank every window"
                ),
                "status": "NOT_STARTED",
            },
            {
                "order": 4,
                "stage": "bonding_opens_immediately",
                "requirement": "nodes/verifiers buy from curve to bond",
                "day_one_caveats": [
                    "no 7-day TWAP -> p undefined, no domain lists, never fall back to spot",
                    "no outside verifier -> audits not assigned; bond does nothing yet",
                    "x402 launches in USDC only; HOLOIO discount and priority lane stay off until outside verifiers bond",
                ],
                "status": "NOT_STARTED",
            },
        ],
    }


# ---------------------------------------------------------------------------
# work vault accounting
# ---------------------------------------------------------------------------
def convert_creator_fees_sol(
    sol_amount: float,
    sol_price_usd: float,
    holoio_price_usd: float,
    window_pool_depth_holoio: float,
    cap: float = POOL_DEPTH_CRANK_CAP,
) -> dict[str, Any]:
    """Public crank: convert SOL creator fees to HOLOIO capped by pool depth.

    The cap is ``cap * window_pool_depth_holoio`` (1% of the window's pool
    depth).  Any USD that would exceed the cap stays in the vault's SOL balance
    for later windows; it is not spent.
    """
    sol = _num(sol_amount, "sol_amount", min_value=0.0)
    sol_px = _num(sol_price_usd, "sol_price_usd", min_value=0.0)
    holo_px = _num(holoio_price_usd, "holoio_price_usd", min_value=0.0)
    if holo_px <= 0:
        raise CoinSpecError("holoio_price_usd must be > 0 to convert creator fees")
    depth = _num(window_pool_depth_holoio, "window_pool_depth_holoio", min_value=0.0)
    cap_f = _num(cap, "cap", min_value=0.0, max_value=1.0)

    sol_usd = sol * sol_px
    unconstrained = sol_usd / holo_px
    cap_holoio = cap_f * depth
    purchased = min(unconstrained, cap_holoio)
    spent_usd = purchased * holo_px
    return {
        "sol_in": sol,
        "sol_price_usd": sol_px,
        "holoio_price_usd": holo_px,
        "sol_usd": sol_usd,
        "unconstrained_holoio": unconstrained,
        "cap_fraction": cap_f,
        "pool_depth_holoio": depth,
        "cap_holoio": cap_holoio,
        "purchased_holoio": purchased,
        "spent_usd": spent_usd,
        "unspent_sol_usd": sol_usd - spent_usd,
        "capped": unconstrained > cap_holoio + 1e-12,
    }


def vault_window_payout(vault_balance_holoio: float,
                        windows: int = VAULT_WINDOWS) -> float:
    """Payout for one anchor window = vault balance / 210,240 windows."""
    bal = _num(vault_balance_holoio, "vault_balance_holoio", min_value=0.0)
    win = _int(windows, "windows", min_value=1)
    return bal / win


def vault_earning_eligible(kind: str, *, verified: bool | None = None,
                           upheld: bool | None = None) -> bool:
    """True only for the four vault purposes that can earn.

    PoW hashes, holders and unverified paid calls never earn, regardless of
    weight or payment.
    """
    if not isinstance(kind, str):
        return False
    if kind == "verified_routed_work":
        return True if verified is None else bool(verified)
    if kind in ("upheld_audit", "upheld_challenge"):
        return True if upheld is None else bool(upheld)
    if kind in ("exploration", "exploration_budget"):
        return True
    return False


def distribute_vault_window(
    vault_balance_holoio: float,
    work_items: Iterable[Mapping[str, Any]] = (),
    *,
    rho: float = RHO,
    windows: int = VAULT_WINDOWS,
) -> dict[str, Any]:
    """Split one window payout across eligible work + exploration budget.

    ``work_items`` entries use ``kind`` in verified routed work / upheld audit
    / upheld challenge plus ``weight`` and optional ``recipient``.  Everything
    else (PoW, holder, unverified_paid_call, unverified_work, ...) is recorded
    with zero payout and excluded from the weight denominator.
    """
    bal = _num(vault_balance_holoio, "vault_balance_holoio", min_value=0.0)
    rho_f = _num(rho, "rho", min_value=0.0, max_value=1.0)
    total = vault_window_payout(bal, windows)
    exploration = total * rho_f
    work_share = total - exploration

    items_payload = list(work_items)
    eligible: list[dict[str, Any]] = []
    ineligible: list[dict[str, Any]] = []
    for idx, raw in enumerate(items_payload):
        if not isinstance(raw, Mapping):
            raise CoinSpecError(f"work_items[{idx}] must be a mapping")
        kind = str(raw.get("kind", ""))
        weight = _num(raw.get("weight", 0.0), f"work_items[{idx}].weight",
                      min_value=0.0)
        recipient = raw.get("recipient") or f"item_{idx}"
        verified = raw.get("verified")
        upheld = raw.get("upheld")
        rec = {
            "index": idx,
            "recipient": str(recipient),
            "kind": kind,
            "weight": weight,
            "eligible": vault_earning_eligible(
                kind,
                verified=verified if isinstance(verified, bool) else None,
                upheld=upheld if isinstance(upheld, bool) else None,
            ),
            "payout_holoio": 0.0,
        }
        if kind == "verified_routed_work" and verified is False:
            rec["eligible"] = False
        if kind == "upheld_audit" and upheld is False:
            rec["eligible"] = False
        if kind == "upheld_challenge" and upheld is False:
            rec["eligible"] = False
        if rec["eligible"] and weight > 0:
            eligible.append(rec)
        else:
            rec["payout_holoio"] = 0.0
            ineligible.append(rec)

    total_weight = sum(r["weight"] for r in eligible)
    work_paid = 0.0
    if total_weight > 0:
        for rec in eligible:
            rec["payout_holoio"] = work_share * rec["weight"] / total_weight
            work_paid += rec["payout_holoio"]
    else:
        work_paid = 0.0

    by_category: dict[str, float] = {}
    for rec in eligible + ineligible:
        by_category.setdefault(rec["kind"], 0.0)
        by_category[rec["kind"]] += rec["payout_holoio"]
    by_category["exploration"] = exploration

    paid_total = work_paid + exploration
    unallocated = work_share - work_paid
    return {
        "vault_balance_holoio": bal,
        "windows": int(windows),
        "total_payout_holoio": total,
        "exploration_rho": rho_f,
        "exploration_holoio": exploration,
        "work_share_holoio": work_share,
        "eligible_total_weight": total_weight,
        "work_paid_holoio": work_paid,
        "paid_total_holoio": paid_total,
        "unallocated_holoio": unallocated,
        "remaining_vault_holoio": bal - paid_total,
        "items": eligible + ineligible,
        "by_category": by_category,
        "zero_earners": [
            {"recipient": r["recipient"], "kind": r["kind"]}
            for r in ineligible
        ],
    }


def process_vault_window(
    vault_balance_holoio: float,
    creator_fees_sol: float,
    sol_price_usd: float,
    holoio_price_usd: float,
    window_pool_depth_holoio: float,
    work_items: Iterable[Mapping[str, Any]] = (),
    *,
    cap: float = POOL_DEPTH_CRANK_CAP,
    rho: float = RHO,
    windows: int = VAULT_WINDOWS,
) -> dict[str, Any]:
    """One anchor window: creator-fee crank inflow, then vault payout."""
    pre = _num(vault_balance_holoio, "vault_balance_holoio", min_value=0.0)
    crank = convert_creator_fees_sol(
        creator_fees_sol,
        sol_price_usd,
        holoio_price_usd,
        window_pool_depth_holoio,
        cap=cap,
    )
    after_inflow = pre + crank["purchased_holoio"]
    distribution = distribute_vault_window(
        after_inflow, work_items, rho=rho, windows=windows
    )
    return {
        "vault_before_holoio": pre,
        "crank": crank,
        "vault_after_crank_holoio": after_inflow,
        "distribution": distribution,
        "vault_after_holoio": distribution["remaining_vault_holoio"],
    }


# ---------------------------------------------------------------------------
# slashes and challenges
# ---------------------------------------------------------------------------
def slash_bond(bond_holoio: float, beta: float = BETA) -> dict[str, Any]:
    """Slash a bond: beta goes to the challenger, (1-beta) is burned."""
    bond = _num(bond_holoio, "bond_holoio", min_value=0.0)
    b = _num(beta, "beta", min_value=0.0, max_value=1.0)
    bounty = bond * b
    burned = bond * (1.0 - b)
    return {
        "bond_holoio": bond,
        "beta": b,
        "challenger_bounty_holoio": bounty,
        "burned_holoio": burned,
        "burn_fraction": 1.0 - b,
        "total_slashed_holoio": bounty + burned,
        "conserved": abs((bounty + burned) - bond) <= 1e-9,
    }


def resolve_challenge(
    challenge_bond_holoio: float,
    accused_bond_holoio: float,
    upheld: bool,
    beta: float = BETA,
) -> dict[str, Any]:
    """Resolve a challenge bond.

    Upheld: challenge bond is returned to the challenger plus beta of the
    accused bond as bounty; (1-beta) of the accused bond is burned.  Frivolous:
    the challenge bond itself is burned and the accused bond is untouched.
    An unbonded accused (bond=0) yields no bounty: nothing is seized and the
    receipt is only marked failed.
    """
    c_bond = _num(challenge_bond_holoio, "challenge_bond_holoio", min_value=0.0)
    a_bond = _num(accused_bond_holoio, "accused_bond_holoio", min_value=0.0)
    if not isinstance(upheld, bool):
        raise CoinSpecError("upheld must be a bool")
    b = _num(beta, "beta", min_value=0.0, max_value=1.0)

    if upheld:
        bounty = a_bond * b
        burn = a_bond * (1.0 - b)
        challenge_returned = c_bond
        challenger_receives = challenge_returned + bounty
        accused_slashed = a_bond
        seized = a_bond > 0
        note = (
            "upheld: challenge bond returned + challenger bounty from slashed accused bond"
            if seized
            else "upheld against unbonded accused: nothing seized, no bounty, receipt marked failed"
        )
        return {
            "upheld": True,
            "challenge_bond_holoio": c_bond,
            "accused_bond_holoio": a_bond,
            "beta": b,
            "challenge_bond_returned_holoio": challenge_returned,
            "challenger_bounty_holoio": bounty,
            "challenger_receives_holoio": challenger_receives,
            "accused_bond_slashed_holoio": accused_slashed,
            "burned_holoio": burn,
            "challenge_bond_burned_holoio": 0.0,
            "accused_bond_untouched": False if seized else True,
            "bounty_seized": seized,
            "receipt_marked_failed": not seized,
            "note": note,
        }

    # frivolous challenge
    return {
        "upheld": False,
        "challenge_bond_holoio": c_bond,
        "accused_bond_holoio": a_bond,
        "beta": b,
        "challenge_bond_returned_holoio": 0.0,
        "challenger_bounty_holoio": 0.0,
        "challenger_receives_holoio": 0.0,
        "accused_bond_slashed_holoio": 0.0,
        "burned_holoio": c_bond,
        "challenge_bond_burned_holoio": c_bond,
        "accused_bond_untouched": True,
        "bounty_seized": False,
        "receipt_marked_failed": False,
        "note": "frivolous challenge: challenge bond burned; accused bond untouched",
    }


# ---------------------------------------------------------------------------
# cold start and USDC phi share
# ---------------------------------------------------------------------------
def cold_start_state(
    vault_holoio: float,
    holoio_price_usd: float,
    daily_obligation_usd: float,
    *,
    runway_days: int = COLD_START_RUNWAY_DAYS,
) -> dict[str, Any]:
    """Cold start is active while vault value < 30 days of runway."""
    vault = _num(vault_holoio, "vault_holoio", min_value=0.0)
    px = _num(holoio_price_usd, "holoio_price_usd", min_value=0.0)
    daily = _num(daily_obligation_usd, "daily_obligation_usd", min_value=0.0)
    days = _int(runway_days, "runway_days", min_value=1)
    vault_usd = vault * px
    target_usd = daily * days
    active = vault_usd < target_usd - 1e-12
    runway = (vault_usd / daily) if daily > 0 else None
    return {
        "vault_holoio": vault,
        "holoio_price_usd": px,
        "vault_value_usd": vault_usd,
        "daily_obligation_usd": daily,
        "runway_days_required": days,
        "target_runway_usd": target_usd,
        "runway_days_held": runway,
        "cold_start_active": active,
        "shortfall_usd": max(0.0, target_usd - vault_usd),
        "holoio_payout_from_unbought_coins": 0.0,
    }


def route_usdc_phi_share(
    usdc_fee_usd: float,
    vault_holoio: float,
    holoio_price_usd: float,
    daily_obligation_usd: float,
    *,
    phi: float = PHI,
    runway_days: int = COLD_START_RUNWAY_DAYS,
) -> dict[str, Any]:
    """Route the phi share of a USDC fee.

    Cold start (vault below 30-day runway): phi is paid in USDC to verifiers
    and challengers (never from coins that were never bought).  After the
    vault holds 30 days of runway: phi is paid in USDC to bonded verified work
    pro rata verified work (not stake size).
    """
    fee = _num(usdc_fee_usd, "usdc_fee_usd", min_value=0.0)
    phi_f = _num(phi, "phi", min_value=0.0, max_value=1.0)
    phi_share = fee * phi_f
    cs = cold_start_state(vault_holoio, holoio_price_usd,
                          daily_obligation_usd, runway_days=runway_days)
    if cs["cold_start_active"]:
        return {
            "usdc_fee_usd": fee,
            "phi": phi_f,
            "phi_share_usd": phi_share,
            "destination": "cold_start_verifiers_challengers_usdc",
            "paid_to_verifiers_challengers_usdc": phi_share,
            "paid_to_bonded_verified_work_usdc": 0.0,
            "holoio_payout": 0.0,
            "no_unbought_coin_payout": True,
            "cold_start": cs,
        }
    return {
        "usdc_fee_usd": fee,
        "phi": phi_f,
        "phi_share_usd": phi_share,
        "destination": "bonded_verified_work_usdc_pro_rata_verified_work",
        "paid_to_verifiers_challengers_usdc": 0.0,
        "paid_to_bonded_verified_work_usdc": phi_share,
        "holoio_payout": 0.0,
        "no_unbought_coin_payout": True,
        "cold_start": cs,
    }


# ---------------------------------------------------------------------------
# 7-day TWAP and security parameter p
# ---------------------------------------------------------------------------
def _normalize_observations(
    observations: Sequence[Any],
) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for idx, obs in enumerate(observations):
        if isinstance(obs, Mapping):
            t = obs.get("t", obs.get("timestamp", obs.get("ts")))
            p = obs.get("price_usd", obs.get("price", obs.get("p")))
        elif isinstance(obs, (tuple, list)) and len(obs) >= 2:
            t, p = obs[0], obs[1]
        else:
            raise CoinSpecError(f"observation[{idx}] must be (t, price) or mapping")
        tf = _num(t, f"observation[{idx}].t")
        pf = _num(p, f"observation[{idx}].price_usd", min_value=0.0)
        if pf <= 0:
            raise CoinSpecError(f"observation[{idx}].price_usd must be > 0")
        out.append((tf, pf))
    out.sort(key=lambda x: x[0])
    merged: list[tuple[float, float]] = []
    for t, p in out:
        if merged and abs(t - merged[-1][0]) <= 1e-9:
            merged[-1] = (merged[-1][0], (merged[-1][1] + p) / 2.0)
        else:
            merged.append((t, p))
    return merged


def _price_at(obs: Sequence[tuple[float, float]], t: float) -> float:
    times = [o[0] for o in obs]
    i = bisect.bisect_left(times, t)
    if i == 0:
        return obs[0][1]
    if i >= len(obs):
        return obs[-1][1]
    t0, p0 = obs[i - 1]
    t1, p1 = obs[i]
    if t1 == t0:
        return p1
    return p0 + (p1 - p0) * (t - t0) / (t1 - t0)


def compute_twap(
    observations: Sequence[Any],
    now: float,
    window_seconds: float = TWAP_WINDOW_SECONDS,
) -> float | None:
    """Time-weighted average price over [now-window, now].

    Returns None during warm-up (history does not cover the full window).
    Callers must never fall back to spot.
    """
    obs = _normalize_observations(observations)
    now_f = _num(now, "now")
    win = _num(window_seconds, "window_seconds", min_value=0.0)
    if win <= 0:
        raise CoinSpecError("window_seconds must be > 0")
    usable = [(t, p) for t, p in obs if t <= now_f + 1e-9]
    if not usable:
        return None
    start = now_f - win
    if usable[0][0] > start + 1e-9:
        return None  # not 7 days of history yet: warm-up, never spot
    points = {start, now_f}
    for t, _ in usable:
        if start < t < now_f:
            points.add(t)
    pts = sorted(points)
    area = 0.0
    for a, b in zip(pts, pts[1:]):
        if b <= a:
            continue
        pa = _price_at(usable, a)
        pb = _price_at(usable, b)
        area += 0.5 * (pa + pb) * (b - a)
    return area / win


def twap_7d_status(
    observations: Sequence[Any],
    now: float,
    window_seconds: float = TWAP_WINDOW_SECONDS,
) -> dict[str, Any]:
    """7-day TWAP with an explicit warm-up status (no spot fallback)."""
    twap = compute_twap(observations, now, window_seconds=window_seconds)
    if twap is None:
        return {
            "ready": False,
            "twap_usd": None,
            "window_seconds": float(window_seconds),
            "reason": "warm_up_insufficient_7d_history",
            "fallback_to_spot": False,
        }
    return {
        "ready": True,
        "twap_usd": twap,
        "window_seconds": float(window_seconds),
        "reason": None,
        "fallback_to_spot": False,
    }


def bond_value_usd(bond_holoio: float, twap_usd: float | None) -> float | None:
    """Value a HOLOIO bond at the 7-day TWAP; None during warm-up."""
    bond = _num(bond_holoio, "bond_holoio", min_value=0.0)
    if twap_usd is None:
        return None
    px = _num(twap_usd, "twap_usd", min_value=0.0)
    if px <= 0:
        raise CoinSpecError("twap_usd must be > 0")
    return bond * px


def audit_rate_p(
    kickback_cap_usd: float,
    bond_value_usd_: float,
    *,
    p_min: float = P_MIN,
    p_max: float = P_MAX,
) -> dict[str, Any]:
    """p = kickback_cap / bond_value, clamped to [1%, 10%].

    If the raw rate would exceed p_max, p is clamped at p_max and new expert
    listings stop until bonds catch up.  The challenge path stays open.
    """
    cap = _num(kickback_cap_usd, "kickback_cap_usd", min_value=0.0)
    bv = _num(bond_value_usd_, "bond_value_usd", min_value=0.0)
    lo = _num(p_min, "p_min", min_value=0.0, max_value=1.0)
    hi = _num(p_max, "p_max", min_value=0.0, max_value=1.0)
    if lo > hi:
        raise CoinSpecError("p_min must be <= p_max")

    if bv <= 0:
        return {
            "kickback_cap_usd": cap,
            "bond_value_usd": bv,
            "raw_p": None,
            "p": hi,
            "p_min": lo,
            "p_max": hi,
            "clamped_low": False,
            "clamped_high": True,
            "p_exceeds_pmax": True,
            "stop_listing_new_experts": True,
            "new_expert_listing_allowed": False,
            "bond_needed_for_pmax_usd": (cap / hi) if hi > 0 else None,
            "bond_shortfall_usd": None,
            "challenge_path_open": True,
            "reason": "zero_bond_value",
        }

    raw = cap / bv
    over = raw > hi
    under = raw < lo
    p = clamp(raw, lo, hi)
    bond_needed = (cap / hi) if hi > 0 else None
    shortfall = max(0.0, bond_needed - bv) if (over and bond_needed is not None) else 0.0
    return {
        "kickback_cap_usd": cap,
        "bond_value_usd": bv,
        "raw_p": raw,
        "p": p,
        "p_min": lo,
        "p_max": hi,
        "clamped_low": under,
        "clamped_high": over,
        "p_exceeds_pmax": over,
        "stop_listing_new_experts": over,
        "new_expert_listing_allowed": not over,
        "bond_needed_for_pmax_usd": bond_needed,
        "bond_shortfall_usd": shortfall,
        "challenge_path_open": True,
        "reason": "raw_p_above_pmax" if over else ("raw_p_below_pmin" if under else None),
    }


def domain_security_policy(
    kickback_cap_usd: float,
    bond_holoio: float,
    twap_usd: float | None,
    *,
    p_min: float = P_MIN,
    p_max: float = P_MAX,
) -> dict[str, Any]:
    """Per-domain listing and audit policy from the 7-day TWAP bond value."""
    if twap_usd is None:
        return {
            "twap_ready": False,
            "twap_usd": None,
            "bond_holoio": _num(bond_holoio, "bond_holoio", min_value=0.0),
            "bond_value_usd": None,
            "raw_p": None,
            "p": None,
            "p_min": p_min,
            "p_max": p_max,
            "p_exceeds_pmax": None,
            "stop_listing_new_experts": True,
            "new_expert_listing_allowed": False,
            "challenge_path_open": True,
            "reason": "twap_warm_up_p_undefined_never_fallback_to_spot",
        }
    bv = bond_value_usd(bond_holoio, twap_usd)
    out = audit_rate_p(kickback_cap_usd, bv, p_min=p_min, p_max=p_max)
    out.update({
        "twap_ready": True,
        "twap_usd": float(twap_usd),
        "bond_holoio": float(bond_holoio),
    })
    return out


# ---------------------------------------------------------------------------
# x402 HOLOIO accepts[] rail
# ---------------------------------------------------------------------------
def discount_info(
    spot_1h_usd: float,
    twap_7d_usd: float,
    base_discount: float = DEFAULT_DISCOUNT,
) -> dict[str, Any]:
    """Compute the effective discount d.

    Base default is 20%, clamped to [0, 40%].  When abs(1h spot - 7d TWAP) /
    TWAP > 15%, d shrinks linearly toward 0 as the deviation grows to 100%.
    """
    spot = _num(spot_1h_usd, "spot_1h_usd", min_value=0.0)
    twap = _num(twap_7d_usd, "twap_7d_usd", min_value=0.0)
    if spot <= 0:
        raise CoinSpecError("spot_1h_usd must be > 0")
    if twap <= 0:
        raise CoinSpecError("twap_7d_usd must be > 0")
    base_raw = _num(base_discount, "base_discount")
    base = clamp(base_raw, DISCOUNT_MIN, DISCOUNT_MAX)
    deviation = abs(spot - twap) / twap
    triggered = deviation > DEVIATION_GUARD
    if triggered:
        span = 1.0 - DEVIATION_GUARD
        shrink = max(0.0, 1.0 - (deviation - DEVIATION_GUARD) / span)
        d = base * shrink
    else:
        shrink = 1.0
        d = base
    d = clamp(d, DISCOUNT_MIN, DISCOUNT_MAX)
    return {
        "spot_1h_usd": spot,
        "twap_7d_usd": twap,
        "base_discount_raw": base_raw,
        "base_discount_clamped": base,
        "deviation": deviation,
        "deviation_guard": DEVIATION_GUARD,
        "manipulation_guard_triggered": triggered,
        "shrink_factor": shrink,
        "discount": d,
        "discount_min": DISCOUNT_MIN,
        "discount_max": DISCOUNT_MAX,
        "clamped_low": base_raw < DISCOUNT_MIN,
        "clamped_high": base_raw > DISCOUNT_MAX,
    }


def effective_discount(
    spot_1h_usd: float,
    twap_7d_usd: float,
    base_discount: float = DEFAULT_DISCOUNT,
) -> float:
    """Convenience wrapper returning only d."""
    return discount_info(spot_1h_usd, twap_7d_usd, base_discount)["discount"]


def price_holoio(
    price_usd: float,
    twap_usd: float,
    discount: float = DEFAULT_DISCOUNT,
) -> float:
    """price_holoio = price_usd * (1 - d) / TWAP_usd(HOLOIO)."""
    usd = _num(price_usd, "price_usd", min_value=0.0)
    twap = _num(twap_usd, "twap_usd", min_value=0.0)
    if twap <= 0:
        raise CoinSpecError("twap_usd must be > 0")
    d = clamp(_num(discount, "discount"), DISCOUNT_MIN, DISCOUNT_MAX)
    return usd * (1.0 - d) / twap


def quote_x402(
    price_usd: float,
    twap_usd: float,
    spot_1h_usd: float,
    slot: int,
    *,
    base_discount: float = DEFAULT_DISCOUNT,
    quote_ttl_slots: int = 0,
) -> dict[str, Any]:
    """Slot-tied x402 HOLOIO quote."""
    usd = _num(price_usd, "price_usd", min_value=0.0)
    slot_i = _int(slot, "slot", min_value=0)
    ttl = _int(quote_ttl_slots, "quote_ttl_slots", min_value=0)
    info = discount_info(spot_1h_usd, twap_usd, base_discount)
    d = info["discount"]
    amount = price_holoio(usd, twap_usd, d)
    payload = {
        "schema": "x402/holoio-quote/1",
        "slot": slot_i,
        "expires_slot": slot_i + ttl,
        "price_usd": usd,
        "twap_usd": info["twap_7d_usd"],
        "spot_1h_usd": info["spot_1h_usd"],
        "deviation_1h_vs_7d": info["deviation"],
        "manipulation_guard_triggered": info["manipulation_guard_triggered"],
        "discount": d,
        "discount_min": DISCOUNT_MIN,
        "discount_max": DISCOUNT_MAX,
        "base_discount_clamped": info["base_discount_clamped"],
        "shrink_factor": info["shrink_factor"],
        "price_holoio": amount,
        "price_usd_after_discount": usd * (1.0 - d),
        "formula": "price_holoio = price_usd * (1 - d) / TWAP_usd(HOLOIO)",
        "holoio_mint": None,
        "holoio_mint_status": "not_minted",
    }
    payload["quote_hash"] = hash_obj(payload)
    return payload


def validate_quote_slot(quote: Mapping[str, Any], current_slot: int) -> bool:
    """Refuse a stale/mismatched quote (quotes are tied to the window slot)."""
    if not isinstance(quote, Mapping):
        raise CoinSpecError("quote must be a mapping")
    cur = _int(current_slot, "current_slot", min_value=0)
    slot = _int(quote.get("slot"), "quote.slot", min_value=0)
    expires = quote.get("expires_slot", slot)
    expires_i = _int(expires, "quote.expires_slot", min_value=slot)
    if not (slot <= cur <= expires_i):
        raise StaleQuoteError(
            f"stale x402 quote: quoted slot {slot} (expires {expires_i}) != current slot {cur}"
        )
    return True


def x402_accepts(
    price_usd: float,
    twap_usd: float,
    spot_1h_usd: float,
    slot: int,
    *,
    base_discount: float = DEFAULT_DISCOUNT,
    quote_ttl_slots: int = 0,
) -> dict[str, Any]:
    """402 accepts[] with USDC always present and HOLOIO priced below USDC."""
    quote = quote_x402(
        price_usd, twap_usd, spot_1h_usd, slot,
        base_discount=base_discount, quote_ttl_slots=quote_ttl_slots,
    )
    usdc_entry = {
        "scheme": "exact",
        "network": "solana",
        "asset": "USDC",
        "mint": USDC_MINT,
        "amount": quote["price_usd"],
        "price_usd": quote["price_usd"],
        "slot": slot,
        "always_present": True,
    }
    holoio_entry = {
        "scheme": "exact",
        "network": "solana",
        "asset": COIN_NAME,
        "symbol": COIN_SYMBOL,
        "mint": None,
        "mint_status": "not_minted",
        "amount": quote["price_holoio"],
        "price_usd_equiv": quote["price_usd_after_discount"],
        "discount": quote["discount"],
        "slot": slot,
        "expires_slot": quote["expires_slot"],
        "quote_hash": quote["quote_hash"],
        "always_present": False,
        "requires_launch": True,
        "rail_status": "off_at_launch_until_outside_verifiers_bond",
    }
    return {
        "x402_version": 1,
        "slot": slot,
        "accepts": [usdc_entry, holoio_entry],
        "usdc_always_present": True,
        "holoio_rail_enabled_at_launch": False,
        "holoio_rail_status": "spec_priced_off_at_launch_until_outside_verifiers_bond",
        "quote": quote,
    }


def settle_holoio_x402(
    quote: Mapping[str, Any],
    experts_usd: float = 0.0,
) -> dict[str, Any]:
    """Settle a HOLOIO x402 payment: 50% vault, 50% burn; experts from vault.

    Experts still receive their routed-weight share in USDC terms, paid out of
    the vault in HOLOIO at the 7-day TWAP.  Payment remains demand, never
    verification or trust.
    """
    if not isinstance(quote, Mapping):
        raise CoinSpecError("quote must be a mapping")
    amount = _num(quote.get("price_holoio"), "quote.price_holoio", min_value=0.0)
    twap = _num(quote.get("twap_usd"), "quote.twap_usd", min_value=0.0)
    if twap <= 0:
        raise CoinSpecError("quote.twap_usd must be > 0")
    exp_usd = _num(experts_usd, "experts_usd", min_value=0.0)
    vault = amount * HOLOIO_VAULT_SHARE
    burned = amount * HOLOIO_BURN_SHARE
    experts_holoio = exp_usd / twap
    return {
        "quote_hash": quote.get("quote_hash"),
        "slot": quote.get("slot"),
        "holoio_paid": amount,
        "vault_holoio": vault,
        "burned_holoio": burned,
        "vault_share": HOLOIO_VAULT_SHARE,
        "burn_share": HOLOIO_BURN_SHARE,
        "split_conserved": abs((vault + burned) - amount) <= 1e-9,
        "experts_usd_equiv": exp_usd,
        "experts_paid_from_vault_holoio": experts_holoio,
        "experts_payment_price": "TWAP",
        "experts_twap_usd": twap,
        "vault_after_experts_holoio": vault - experts_holoio,
        "vault_shortfall_holoio": max(0.0, experts_holoio - vault),
        "demand_signal_unchanged": True,
        "verification_effect": "none",
        "payment_is_verification": False,
    }


# ---------------------------------------------------------------------------
# explicit exclusions and allowed uses
# ---------------------------------------------------------------------------
ALLOWED_COIN_USES = (
    {
        "id": "expert_bounties",
        "description": (
            "anyone posts a task cairn with HOLOIO escrowed for the first "
            "canonical expert in a named domain at a named eval bar"
        ),
        "sells_routing_or_trust": False,
    },
    {
        "id": "agent_wallets",
        "description": "agent-to-agent x402 calls paid in HOLOIO at the discount",
        "sells_routing_or_trust": False,
    },
    {
        "id": "eval_set_bonds",
        "description": (
            "contributors bond HOLOIO behind held-out eval sets; slashed if "
            "the set is shown leaked into training data"
        ),
        "sells_routing_or_trust": False,
    },
    {
        "id": "personal_lane_training",
        "description": "browser or node personal-lane training priced in HOLOIO at the discount",
        "sells_routing_or_trust": False,
    },
    {
        "id": "priority_lane",
        "description": (
            "callers paying in HOLOIO get queue priority at equal price, never "
            "a different route or expert; routing stays a pure function of "
            "(slot, prompt, seed, manifest)"
        ),
        "sells_routing_or_trust": False,
        "changes_routing": False,
        "changes_expert": False,
    },
    {
        "id": "relayer_checkpoint_pay",
        "description": "anchor relayers and manifest-checkpoint publishers paid per window from the vault",
        "sells_routing_or_trust": False,
    },
)

EXCLUDED_COIN_USES = (
    {
        "id": "buy_routing_weight",
        "description": "buying routing weight",
        "excluded": True,
    },
    {
        "id": "buy_trust",
        "description": "buying trust",
        "excluded": True,
    },
    {
        "id": "buy_canonical_status",
        "description": "buying canonical status",
        "excluded": True,
    },
    {
        "id": "buy_audit_exemption",
        "description": "buying audit exemption",
        "excluded": True,
    },
)


def validate_coin_use(use_id: str) -> dict[str, Any]:
    """Return the allowed use or raise if it sells routing/trust/canonical/audit."""
    if not isinstance(use_id, str) or not use_id:
        raise CoinSpecError("use_id must be a non-empty string")
    excluded_ids = {u["id"] for u in EXCLUDED_COIN_USES}
    if use_id in excluded_ids:
        raise CoinSpecError(f"excluded coin use: {use_id} (never sells routing, trust, canonical status or audit exemption)")
    for use in ALLOWED_COIN_USES:
        if use["id"] == use_id:
            return dict(use)
    raise CoinSpecError(f"unknown coin use: {use_id}")


def exclusions_report() -> dict[str, Any]:
    """Catalog of allowed coin uses and explicit non-sellable exclusions."""
    return {
        "allowed_uses": [dict(u) for u in ALLOWED_COIN_USES],
        "excluded_uses": [dict(u) for u in EXCLUDED_COIN_USES],
        "excluded_ids": [u["id"] for u in EXCLUDED_COIN_USES],
        "never_sold": {
            "routing_weight": "buy_routing_weight" in {u["id"] for u in EXCLUDED_COIN_USES},
            "trust": "buy_trust" in {u["id"] for u in EXCLUDED_COIN_USES},
            "canonical_status": "buy_canonical_status" in {u["id"] for u in EXCLUDED_COIN_USES},
            "audit_exemption": "buy_audit_exemption" in {u["id"] for u in EXCLUDED_COIN_USES},
        },
        "sells_routing_weight": False,
        "sells_trust": False,
        "sells_canonical_status": False,
        "sells_audit_exemption": False,
        "priority_lane_changes_routing": False,
        "routing_is_pure_function": "pure function of (slot, prompt, seed, manifest)",
    }
