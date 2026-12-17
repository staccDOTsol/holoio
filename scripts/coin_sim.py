#!/usr/bin/env python3
"""Local deterministic simulation of SPEC v0.16 §18 HOLOIO coin rules.

Produces results/coin_sim.json with ``all_checks: true`` when every rule in
the worker task holds.  This is an offline accounting simulation: it does not
mint a token, does not touch Solana, and does not claim a live mint/CA exists.

Run:
  /Users/stacc/holoio/.venv/bin/python scripts/coin_sim.py
"""
from __future__ import annotations

import json
import math
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm import coin_spec as cs  # noqa: E402

OUT = ROOT / "results" / "coin_sim.json"
TOL = 1e-9


def _almost(a: float, b: float, tol: float = TOL) -> bool:
    return abs(float(a) - float(b)) <= tol


def run_simulation() -> dict[str, Any]:
    checks: dict[str, bool] = {}

    # ------------------------------------------------------------------
    # 1. Launch config + honest status
    # ------------------------------------------------------------------
    cfg = cs.validate_launch_config()
    status = cs.honest_status()
    checks["fixed_supply_1b"] = (
        cfg["total_supply"] == 1_000_000_000
        and cfg["fixed_supply"] is True
        and cfg["minting"] == "disabled"
    )
    checks["zero_dev_buy_team_presale"] = (
        cfg["dev_buy"] == 0.0
        and cfg["team_allocation"] == 0.0
        and cfg["presale_allocation"] == 0.0
        and cfg["vault_initial_holoio"] == 0.0
        and cfg["vault_starts_empty"] is True
    )
    checks["mint_authority_revoked_no_freeze"] = (
        cfg["mint_authority"] == "revoked"
        and cfg["freeze_authority"] == "none"
        and cfg["no_freeze"] is True
    )
    checks["honest_status_not_minted_not_launched_no_ca"] = (
        status["coin_minted"] is False
        and status["coin_launched"] is False
        and status["token_exists"] is False
        and status["mint_address"] is None
        and status["contract_address"] is None
        and status["ca"] is None
        and status["live_token_or_ca_claimed"] is False
        and status["status"] == "NOT_MINTED_NOT_LAUNCHED"
        and status["devnet_test_executed"] is False
    )

    # ------------------------------------------------------------------
    # 2. Work vault accounting: creator fees, crank cap, payout, eligibility
    # ------------------------------------------------------------------
    vault_balance = 0.0
    creator_fees_sol = 100.0
    sol_price_usd = 200.0
    holoio_price_usd = 0.01
    pool_depth = 50_000_000.0

    work_items = [
        {"recipient": "expert_a", "kind": "verified_routed_work", "weight": 70.0},
        {"recipient": "expert_b", "kind": "verified_routed_work", "weight": 20.0},
        {"recipient": "verifier_1", "kind": "upheld_audit", "weight": 5.0},
        {"recipient": "challenger_1", "kind": "upheld_challenge", "weight": 5.0},
        {"recipient": "miner_1", "kind": "pow", "weight": 1000.0},
        {"recipient": "holder_1", "kind": "holder", "weight": 1000.0},
        {"recipient": "unverified_1", "kind": "unverified_paid_call", "weight": 1000.0},
    ]
    window = cs.process_vault_window(
        vault_balance,
        creator_fees_sol,
        sol_price_usd,
        holoio_price_usd,
        pool_depth,
        work_items,
    )
    crank = window["crank"]
    dist = window["distribution"]

    # 100 SOL * $200 = $20,000 -> 2,000,000 HOLOIO unconstrained.
    # 1% of 50,000,000 pool depth = 500,000 HOLOIO cap.
    checks["vault_creator_fee_crank_capped_1pct_pool_depth"] = (
        _almost(crank["sol_usd"], 20_000.0)
        and _almost(crank["unconstrained_holoio"], 2_000_000.0)
        and _almost(crank["cap_holoio"], 500_000.0)
        and _almost(crank["purchased_holoio"], 500_000.0)
        and _almost(crank["unspent_sol_usd"], 15_000.0)
        and crank["capped"] is True
        and _almost(crank["purchased_holoio"], 0.01 * pool_depth)
    )
    checks["vault_payout_balance_div_210240"] = (
        dist["windows"] == 210_240
        and _almost(dist["total_payout_holoio"], 500_000.0 / 210_240.0)
        and _almost(dist["vault_balance_holoio"], 500_000.0)
        and _almost(dist["remaining_vault_holoio"],
                    500_000.0 - 500_000.0 / 210_240.0)
    )
    by_cat = dist["by_category"]
    eligible_kinds_paid = all(
        by_cat.get(k, 0.0) > 0.0
        for k in ("verified_routed_work", "upheld_audit", "upheld_challenge")
    )
    exploration_ok = (
        by_cat.get("exploration", 0.0) > 0.0
        and _almost(dist["exploration_holoio"],
                    0.10 * dist["total_payout_holoio"])
        and _almost(dist["exploration_rho"], 0.10)
    )
    checks["vault_verified_work_audits_challenges_exploration_rho_10pct_only"] = (
        eligible_kinds_paid
        and exploration_ok
        and _almost(dist["work_paid_holoio"], dist["work_share_holoio"])
        and _almost(
            dist["work_paid_holoio"] + dist["exploration_holoio"],
            dist["total_payout_holoio"],
        )
    )
    zero_rows = {r["kind"]: r["payout_holoio"] for r in dist["items"]
                 if r["kind"] in ("pow", "holder", "unverified_paid_call")}
    checks["pow_holders_unverified_earn_zero"] = (
        set(zero_rows) == {"pow", "holder", "unverified_paid_call"}
        and all(v == 0.0 for v in zero_rows.values())
        and len(dist["zero_earners"]) == 3
    )

    # Small creator fee under the cap is not capped.
    small_crank = cs.convert_creator_fees_sol(
        sol_amount=1.0,
        sol_price_usd=200.0,
        holoio_price_usd=0.01,
        window_pool_depth_holoio=pool_depth,
    )
    checks["vault_crank_under_cap_not_capped"] = (
        _almost(small_crank["purchased_holoio"], 20_000.0)
        and small_crank["capped"] is False
        and _almost(small_crank["unspent_sol_usd"], 0.0)
    )

    # ------------------------------------------------------------------
    # 3. Slashes and challenge resolution
    # ------------------------------------------------------------------
    slash = cs.slash_bond(1000.0, beta=cs.BETA)
    checks["slash_burns_1_minus_beta_beta_50pct_bounty"] = (
        _almost(slash["beta"], 0.50)
        and _almost(slash["challenger_bounty_holoio"], 500.0)
        and _almost(slash["burned_holoio"], 500.0)
        and _almost(slash["burn_fraction"], 0.50)
        and slash["conserved"] is True
    )

    upheld = cs.resolve_challenge(
        challenge_bond_holoio=100.0,
        accused_bond_holoio=1000.0,
        upheld=True,
        beta=cs.BETA,
    )
    checks["challenge_bond_returned_plus_bounty_if_upheld"] = (
        upheld["upheld"] is True
        and _almost(upheld["challenge_bond_returned_holoio"], 100.0)
        and _almost(upheld["challenger_bounty_holoio"], 500.0)
        and _almost(upheld["challenger_receives_holoio"], 600.0)
        and _almost(upheld["burned_holoio"], 500.0)
        and _almost(upheld["accused_bond_slashed_holoio"], 1000.0)
        and upheld["bounty_seized"] is True
    )

    frivolous = cs.resolve_challenge(
        challenge_bond_holoio=100.0,
        accused_bond_holoio=1000.0,
        upheld=False,
        beta=cs.BETA,
    )
    checks["frivolous_challenge_bond_burned_accused_untouched"] = (
        frivolous["upheld"] is False
        and _almost(frivolous["challenge_bond_burned_holoio"], 100.0)
        and _almost(frivolous["burned_holoio"], 100.0)
        and _almost(frivolous["challenger_bounty_holoio"], 0.0)
        and _almost(frivolous["accused_bond_slashed_holoio"], 0.0)
        and _almost(frivolous["challenge_bond_returned_holoio"], 0.0)
        and frivolous["accused_bond_untouched"] is True
    )

    unbonded = cs.resolve_challenge(100.0, 0.0, True, beta=cs.BETA)
    checks["unbonded_accused_seizes_nothing_no_bounty"] = (
        unbonded["upheld"] is True
        and _almost(unbonded["challenger_bounty_holoio"], 0.0)
        and _almost(unbonded["burned_holoio"], 0.0)
        and _almost(unbonded["challenge_bond_returned_holoio"], 100.0)
        and unbonded["bounty_seized"] is False
        and unbonded["receipt_marked_failed"] is True
    )

    # ------------------------------------------------------------------
    # 4. Cold start: USDC phi share until 30d runway
    # ------------------------------------------------------------------
    daily_obligation = 100.0  # 30d runway = $3,000
    cold_empty = cs.route_usdc_phi_share(
        usdc_fee_usd=1000.0,
        vault_holoio=0.0,
        holoio_price_usd=0.01,
        daily_obligation_usd=daily_obligation,
    )
    cold_partial = cs.route_usdc_phi_share(
        usdc_fee_usd=1000.0,
        vault_holoio=200_000.0,  # $2,000 < $3,000 target
        holoio_price_usd=0.01,
        daily_obligation_usd=daily_obligation,
    )
    warm_enough = cs.route_usdc_phi_share(
        usdc_fee_usd=1000.0,
        vault_holoio=300_000.0,  # $3,000 == 30 days runway
        holoio_price_usd=0.01,
        daily_obligation_usd=daily_obligation,
    )
    checks["cold_start_usdc_phi_until_30d_runway"] = (
        cold_empty["phi_share_usd"] > 0
        and _almost(cold_empty["phi_share_usd"], 200.0)
        and _almost(cold_empty["paid_to_verifiers_challengers_usdc"], 200.0)
        and _almost(cold_empty["holoio_payout"], 0.0)
        and cold_empty["no_unbought_coin_payout"] is True
        and cold_empty["cold_start"]["cold_start_active"] is True
        and cold_partial["cold_start"]["cold_start_active"] is True
        and _almost(cold_partial["paid_to_verifiers_challengers_usdc"], 200.0)
        and warm_enough["cold_start"]["cold_start_active"] is False
        and _almost(warm_enough["paid_to_verifiers_challengers_usdc"], 0.0)
        and _almost(warm_enough["paid_to_bonded_verified_work_usdc"], 200.0)
        and _almost(warm_enough["cold_start"]["target_runway_usd"], 3000.0)
    )

    # ------------------------------------------------------------------
    # 5. x402 HOLOIO accepts[] pricing/quote/settlement
    # ------------------------------------------------------------------
    slot = 325_000_123
    price_usd = 1.0
    twap = 0.01
    spot = 0.01
    q = cs.quote_x402(price_usd, twap, spot, slot)
    expected_discount = 0.20
    expected_holoio = price_usd * (1.0 - expected_discount) / twap  # 80 HOLOIO
    checks["x402_formula_price_holoio_uses_discount_and_twap"] = (
        _almost(q["discount"], expected_discount)
        and _almost(q["price_holoio"], expected_holoio)
        and _almost(q["price_holoio"], 80.0)
        and q["formula"] == "price_holoio = price_usd * (1 - d) / TWAP_usd(HOLOIO)"
    )

    q_high = cs.quote_x402(price_usd, twap, spot, slot, base_discount=0.90)
    q_neg = cs.quote_x402(price_usd, twap, spot, slot, base_discount=-0.25)
    checks["x402_discount_default_20pct_clamped_0_to_40pct"] = (
        _almost(q_high["discount"], 0.40)
        and _almost(q_neg["discount"], 0.00)
        and _almost(cs.effective_discount(spot, twap, 0.90), 0.40)
        and _almost(cs.effective_discount(spot, twap, -0.25), 0.00)
    )

    # 1h spot 30% above 7d TWAP -> guard triggers and d shrinks below 20%.
    spot_pumped = 0.013
    q_guard = cs.quote_x402(price_usd, twap, spot_pumped, slot)
    expected_dev = abs(spot_pumped - twap) / twap
    expected_shrink = max(0.0, 1.0 - (expected_dev - 0.15) / 0.85)
    expected_d_guard = 0.20 * expected_shrink
    # exactly 15% deviation -> guard not triggered
    q_at_guard = cs.quote_x402(price_usd, twap, twap * 1.15, slot)
    checks["x402_manipulation_guard_shrinks_discount_over_15pct_deviation"] = (
        q_guard["manipulation_guard_triggered"] is True
        and _almost(q_guard["discount"], expected_d_guard)
        and q_guard["discount"] < 0.20
        and q_guard["discount"] > 0.0
        and _almost(q_guard["price_holoio"], price_usd * (1.0 - expected_d_guard) / twap)
        and q_at_guard["manipulation_guard_triggered"] is False
        and _almost(q_at_guard["discount"], 0.20)
    )

    accepted_slot = cs.validate_quote_slot(q, slot)
    stale_raised = False
    try:
        cs.validate_quote_slot(q, slot + 1)
    except cs.StaleQuoteError:
        stale_raised = True
    ttl_q = cs.quote_x402(price_usd, twap, spot, slot, quote_ttl_slots=2)
    ttl_ok = cs.validate_quote_slot(ttl_q, slot + 2)
    ttl_stale_raised = False
    try:
        cs.validate_quote_slot(ttl_q, slot + 3)
    except cs.StaleQuoteError:
        ttl_stale_raised = True
    checks["x402_quote_tied_to_slot_stale_refused"] = (
        q["slot"] == slot
        and accepted_slot is True
        and stale_raised is True
        and ttl_ok is True
        and ttl_stale_raised is True
    )

    accepts = cs.x402_accepts(price_usd, twap, spot, slot)
    assets = [a["asset"] for a in accepts["accepts"]]
    usdc_entry = next(a for a in accepts["accepts"] if a["asset"] == "USDC")
    holoio_entry = next(a for a in accepts["accepts"] if a["asset"] == "HOLOIO")
    checks["x402_usdc_always_present_and_holoio_beside_it"] = (
        accepts["usdc_always_present"] is True
        and "USDC" in assets
        and "HOLOIO" in assets
        and usdc_entry["always_present"] is True
        and _almost(usdc_entry["amount"], price_usd)
        and holoio_entry["always_present"] is False
        and _almost(holoio_entry["amount"], expected_holoio)
        and holoio_entry["mint"] is None
        and holoio_entry["mint_status"] == "not_minted"
        and accepts["holoio_rail_enabled_at_launch"] is False
    )

    settlement = cs.settle_holoio_x402(q, experts_usd=0.40)
    checks["x402_holoio_splits_50_vault_50_burn"] = (
        _almost(settlement["vault_share"], 0.50)
        and _almost(settlement["burn_share"], 0.50)
        and _almost(settlement["vault_holoio"], 40.0)
        and _almost(settlement["burned_holoio"], 40.0)
        and settlement["split_conserved"] is True
    )
    checks["x402_experts_paid_from_vault_at_twap"] = (
        _almost(settlement["experts_usd_equiv"], 0.40)
        and _almost(settlement["experts_paid_from_vault_holoio"], 0.40 / 0.01)
        and _almost(settlement["experts_paid_from_vault_holoio"], 40.0)
        and settlement["experts_payment_price"] == "TWAP"
        and settlement["demand_signal_unchanged"] is True
        and settlement["verification_effect"] == "none"
    )

    # ------------------------------------------------------------------
    # 6. 7-day TWAP bond value and p clamp / listing gate
    # ------------------------------------------------------------------
    day = 86_400.0
    now = 7.0 * day
    obs_7d = [(float(i) * day, 0.01) for i in range(8)]
    twap_status = cs.twap_7d_status(obs_7d, now)
    warm_obs = [(now - 3.0 * day, 0.01), (now, 0.01)]
    warm_status = cs.twap_7d_status(warm_obs, now)
    bond_10k_value = cs.bond_value_usd(10_000.0, twap_status["twap_usd"])
    checks["twap_7d_values_bond_warmup_never_falls_back_to_spot"] = (
        twap_status["ready"] is True
        and _almost(twap_status["twap_usd"], 0.01)
        and twap_status["fallback_to_spot"] is False
        and warm_status["ready"] is False
        and warm_status["twap_usd"] is None
        and warm_status["fallback_to_spot"] is False
        and _almost(bond_10k_value, 100.0)
        and cs.bond_value_usd(10_000.0, None) is None
    )

    # p = kickback_cap / bond_value, clamped [1%, 10%]
    p_mid = cs.audit_rate_p(kickback_cap_usd=2.0, bond_value_usd_=bond_10k_value)
    p_low = cs.audit_rate_p(kickback_cap_usd=0.5, bond_value_usd_=bond_10k_value)
    p_high = cs.audit_rate_p(kickback_cap_usd=50.0, bond_value_usd_=bond_10k_value)
    checks["p_equals_kickback_cap_over_bond_value_clamped_1pct_10pct"] = (
        _almost(p_mid["raw_p"], 0.02)
        and _almost(p_mid["p"], 0.02)
        and p_mid["clamped_low"] is False
        and p_mid["clamped_high"] is False
        and _almost(p_low["raw_p"], 0.005)
        and _almost(p_low["p"], 0.01)
        and p_low["clamped_low"] is True
        and _almost(p_high["raw_p"], 0.50)
        and _almost(p_high["p"], 0.10)
        and p_high["clamped_high"] is True
    )

    policy_high = cs.domain_security_policy(
        kickback_cap_usd=50.0, bond_holoio=10_000.0,
        twap_usd=twap_status["twap_usd"],
    )
    policy_caught_up = cs.domain_security_policy(
        kickback_cap_usd=50.0, bond_holoio=50_000.0,
        twap_usd=twap_status["twap_usd"],
    )
    policy_warm = cs.domain_security_policy(
        kickback_cap_usd=50.0, bond_holoio=10_000.0, twap_usd=None,
    )
    checks["p_over_pmax_stops_new_expert_listings_until_bonds_catch_up_challenge_open"] = (
        policy_high["p_exceeds_pmax"] is True
        and _almost(policy_high["p"], 0.10)
        and policy_high["stop_listing_new_experts"] is True
        and policy_high["new_expert_listing_allowed"] is False
        and policy_high["challenge_path_open"] is True
        and _almost(policy_high["bond_needed_for_pmax_usd"], 500.0)
        and _almost(policy_high["bond_shortfall_usd"], 400.0)
        and policy_caught_up["p_exceeds_pmax"] is False
        and policy_caught_up["new_expert_listing_allowed"] is True
        and policy_caught_up["challenge_path_open"] is True
        and policy_warm["twap_ready"] is False
        and policy_warm["p"] is None
        and policy_warm["new_expert_listing_allowed"] is False
        and policy_warm["challenge_path_open"] is True
        and policy_warm["reason"] == "twap_warm_up_p_undefined_never_fallback_to_spot"
    )

    # ------------------------------------------------------------------
    # 7. Explicit exclusions
    # ------------------------------------------------------------------
    excl = cs.exclusions_report()
    excluded_all_raise = True
    for use_id in ("buy_routing_weight", "buy_trust",
                   "buy_canonical_status", "buy_audit_exemption"):
        try:
            cs.validate_coin_use(use_id)
            excluded_all_raise = False
        except cs.CoinSpecError:
            pass
    allowed_ids = {u["id"] for u in excl["allowed_uses"]}
    expected_allowed = {
        "expert_bounties", "agent_wallets", "eval_set_bonds",
        "personal_lane_training", "priority_lane", "relayer_checkpoint_pay",
    }
    checks["exclusions_never_sell_routing_trust_canonical_audit_exemption"] = (
        excluded_all_raise
        and expected_allowed.issubset(allowed_ids)
        and set(excl["excluded_ids"]) == {
            "buy_routing_weight", "buy_trust",
            "buy_canonical_status", "buy_audit_exemption",
        }
        and excl["sells_routing_weight"] is False
        and excl["sells_trust"] is False
        and excl["sells_canonical_status"] is False
        and excl["sells_audit_exemption"] is False
        and excl["priority_lane_changes_routing"] is False
        and cs.validate_coin_use("priority_lane")["changes_routing"] is False
    )

    # ------------------------------------------------------------------
    # 8. Devnet test order plan and launch order
    # ------------------------------------------------------------------
    devnet = cs.devnet_test_plan()
    order = cs.launch_order_plan()
    stage_names = [s["stage"] for s in order["steps"]]
    step_names = [s["name"] for s in devnet["steps"]]
    checks["devnet_test_order_plan_and_launch_gating"] = (
        devnet["status"] == "PLANNED_NOT_EXECUTED"
        and devnet["network"] == "devnet"
        and devnet["mint"].startswith("test mint only")
        and step_names[0] == "test_mint_and_supply"
        and "slash_burn_bounty" in step_names
        and "vault_payouts" in step_names
        and "x402_holoio_accepts" in step_names
        and order["status"] == "PLANNED_NOT_EXECUTED"
        and stage_names == [
            "devnet_first_test",
            "gate_1_live_receipts",
            "pump_fun_launch",
            "bonding_opens_immediately",
        ]
        and order["steps"][0]["status"] == "PLANNED_NOT_EXECUTED"
        and order["steps"][2]["status"] == "NOT_STARTED"
        and "zero dev buy" in order["steps"][2]["requirement"]
    )

    all_checks = bool(checks) and all(checks.values())

    result = {
        "schema": "holoio/coin_sim/1",
        "spec": cs.SPEC_SECTION,
        "spec_plan": cs.SPEC_PLAN_SECTION,
        "all_checks": all_checks,
        "check_count": len(checks),
        "checks_passed": sum(1 for v in checks.values() if v),
        "checks": checks,
        "honest_status": status,
        "launch_config": cfg,
        "vault_simulation": {
            "inputs": {
                "vault_before_holoio": vault_balance,
                "creator_fees_sol": creator_fees_sol,
                "sol_price_usd": sol_price_usd,
                "holoio_price_usd": holoio_price_usd,
                "window_pool_depth_holoio": pool_depth,
                "crank_cap_fraction": cs.POOL_DEPTH_CRANK_CAP,
                "windows": cs.VAULT_WINDOWS,
                "rho": cs.RHO,
            },
            "crank": crank,
            "distribution": dist,
            "vault_after_holoio": window["vault_after_holoio"],
            "under_cap_crank": small_crank,
        },
        "slash_simulation": {
            "slash_bond_1000": slash,
            "upheld_challenge": upheld,
            "frivolous_challenge": frivolous,
            "unbonded_accused": unbonded,
        },
        "cold_start_simulation": {
            "daily_obligation_usd": daily_obligation,
            "runway_days_required": cs.COLD_START_RUNWAY_DAYS,
            "empty_vault": cold_empty,
            "below_runway_2000usd": cold_partial,
            "at_runway_3000usd": warm_enough,
        },
        "x402_simulation": {
            "normal_quote": q,
            "accepts": accepts,
            "settlement_with_experts_usd_0_40": settlement,
            "pumped_spot_quote": q_guard,
            "at_15pct_deviation_quote": q_at_guard,
            "clamp_high_quote": q_high,
            "clamp_low_quote": q_neg,
            "slot": slot,
            "stale_slot_rejected": stale_raised,
            "ttl_quote_expires_slot": ttl_q["expires_slot"],
            "ttl_stale_slot_rejected": ttl_stale_raised,
        },
        "security_twap_p_simulation": {
            "twap_7d": twap_status,
            "twap_warmup_3d": warm_status,
            "bond_10000_holoio_value_usd": bond_10k_value,
            "p_mid_kickback_2usd": p_mid,
            "p_low_kickback_0_5usd": p_low,
            "p_high_kickback_50usd": p_high,
            "domain_policy_p_above_pmax": policy_high,
            "domain_policy_bonds_caught_up": policy_caught_up,
            "domain_policy_twap_warmup": policy_warm,
        },
        "exclusions": excl,
        "devnet_test_plan": devnet,
        "launch_order_plan": order,
        "honesty_notes": status["notes"],
    }
    return result


def main() -> int:
    result = run_simulation()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n")
    passed = result["checks_passed"]
    total = result["check_count"]
    print(f"wrote {OUT} ({passed}/{total} checks passed; all_checks={result['all_checks']})")
    if not result["all_checks"]:
        failed = [k for k, v in result["checks"].items() if not v]
        print("FAILED:", failed)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
