"""Tests for SPEC v0.16 §18 HOLOIO coin rules (w38_coin_spec).

Run:
  /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_coin_spec -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm import coin_spec as cs  # noqa: E402


class TestLaunchAndHonesty(unittest.TestCase):
    def test_fixed_supply_zero_insiders_revoked_no_freeze(self):
        cfg = cs.validate_launch_config()
        self.assertEqual(cfg["total_supply"], 1_000_000_000)
        self.assertEqual(cfg["total_supply_raw"], 1_000_000_000 * 10**6)
        self.assertTrue(cfg["fixed_supply"])
        self.assertEqual(cfg["mint_authority"], "revoked")
        self.assertEqual(cfg["freeze_authority"], "none")
        self.assertTrue(cfg["no_freeze"])
        self.assertEqual(cfg["dev_buy"], 0.0)
        self.assertEqual(cfg["team_allocation"], 0.0)
        self.assertEqual(cfg["presale_allocation"], 0.0)
        self.assertEqual(cfg["vault_initial_holoio"], 0.0)
        self.assertTrue(cfg["vault_starts_empty"])

    def test_validate_rejects_unsafe_mutations(self):
        mutations = {
            "total_supply": 1_000_000_001,
            "fixed_supply": False,
            "mint_authority": "active",
            "freeze_authority": "vault",
            "dev_buy": 1.0,
            "team_allocation": 0.01,
            "presale_allocation": 1.0,
            "vault_initial_holoio": 1.0,
            "zero_dev_buy": False,
            "vault_starts_empty": False,
        }
        for key, bad_value in mutations.items():
            cfg = cs.launch_config()
            cfg[key] = bad_value
            with self.subTest(key=key):
                with self.assertRaises(cs.CoinSpecError):
                    cs.validate_launch_config(cfg)

    def test_honest_status_never_claims_minted_or_ca(self):
        st = cs.honest_status()
        self.assertFalse(st["coin_minted"])
        self.assertFalse(st["coin_launched"])
        self.assertFalse(st["token_exists"])
        self.assertIsNone(st["mint_address"])
        self.assertIsNone(st["contract_address"])
        self.assertIsNone(st["ca"])
        self.assertFalse(st["live_token_or_ca_claimed"])
        self.assertEqual(st["status"], "NOT_MINTED_NOT_LAUNCHED")
        self.assertFalse(st["devnet_test_executed"])
        self.assertEqual(st["launch_order_status"], "PLANNED_NOT_EXECUTED")
        joined = " ".join(st["notes"]).lower()
        self.assertIn("not minted", joined)
        self.assertIn("not launched", joined)

    def test_devnet_test_plan_and_launch_order_gating(self):
        plan = cs.devnet_test_plan()
        self.assertEqual(plan["status"], "PLANNED_NOT_EXECUTED")
        self.assertEqual(plan["network"], "devnet")
        self.assertIn("test mint only", plan["mint"])
        orders = [s["order"] for s in plan["steps"]]
        self.assertEqual(orders, list(range(1, len(orders) + 1)))
        names = [s["name"] for s in plan["steps"]]
        self.assertEqual(names[0], "test_mint_and_supply")
        for need in ("bonds_and_twap_p", "slash_burn_bounty", "vault_payouts",
                     "cold_start_usdc_phi", "x402_holoio_accepts",
                     "exclusions_and_honesty"):
            self.assertIn(need, names)

        launch = cs.launch_order_plan()
        self.assertEqual(launch["status"], "PLANNED_NOT_EXECUTED")
        stages = [s["stage"] for s in launch["steps"]]
        self.assertEqual(stages, [
            "devnet_first_test",
            "gate_1_live_receipts",
            "pump_fun_launch",
            "bonding_opens_immediately",
        ])
        self.assertEqual(launch["steps"][0]["status"], "PLANNED_NOT_EXECUTED")
        self.assertEqual(launch["steps"][2]["status"], "NOT_STARTED")
        self.assertIn("zero dev buy", launch["steps"][2]["requirement"])
        self.assertIn("outside verifiers bond",
                      " ".join(launch["steps"][3]["day_one_caveats"]))


class TestVault(unittest.TestCase):
    def test_crank_cap_exactly_one_percent_of_window_pool_depth(self):
        r = cs.convert_creator_fees_sol(
            sol_amount=100.0,
            sol_price_usd=200.0,
            holoio_price_usd=0.01,
            window_pool_depth_holoio=50_000_000.0,
        )
        self.assertAlmostEqual(r["sol_usd"], 20_000.0)
        self.assertAlmostEqual(r["unconstrained_holoio"], 2_000_000.0)
        self.assertAlmostEqual(r["cap_holoio"], 500_000.0)
        self.assertAlmostEqual(r["purchased_holoio"], 500_000.0)
        self.assertAlmostEqual(r["spent_usd"], 5_000.0)
        self.assertAlmostEqual(r["unspent_sol_usd"], 15_000.0)
        self.assertTrue(r["capped"])
        self.assertAlmostEqual(r["purchased_holoio"], 0.01 * 50_000_000.0)

    def test_crank_under_cap_not_capped(self):
        r = cs.convert_creator_fees_sol(1.0, 200.0, 0.01, 50_000_000.0)
        self.assertAlmostEqual(r["purchased_holoio"], 20_000.0)
        self.assertAlmostEqual(r["unspent_sol_usd"], 0.0)
        self.assertFalse(r["capped"])

    def test_crank_zero_pool_depth_buys_nothing(self):
        r = cs.convert_creator_fees_sol(10.0, 200.0, 0.01, 0.0)
        self.assertEqual(r["purchased_holoio"], 0.0)
        self.assertAlmostEqual(r["unspent_sol_usd"], 2_000.0)
        self.assertTrue(r["capped"])

    def test_crank_invalid_inputs(self):
        with self.assertRaises(cs.CoinSpecError):
            cs.convert_creator_fees_sol(-1.0, 200.0, 0.01, 1_000.0)
        with self.assertRaises(cs.CoinSpecError):
            cs.convert_creator_fees_sol(1.0, 200.0, 0.0, 1_000.0)
        with self.assertRaises(cs.CoinSpecError):
            cs.convert_creator_fees_sol(1.0, 200.0, 0.01, 1_000.0, cap=1.5)

    def test_vault_payout_is_balance_over_210240(self):
        self.assertEqual(cs.VAULT_WINDOWS, 210_240)
        self.assertAlmostEqual(cs.vault_window_payout(210_240.0), 1.0)
        self.assertAlmostEqual(cs.vault_window_payout(500_000.0),
                               500_000.0 / 210_240.0)
        self.assertEqual(cs.vault_window_payout(0.0), 0.0)
        with self.assertRaises(cs.CoinSpecError):
            cs.vault_window_payout(-1.0)
        with self.assertRaises(cs.CoinSpecError):
            cs.vault_window_payout(1.0, windows=0)

    def test_distribution_only_eligible_categories_and_exploration_10pct(self):
        items = [
            {"recipient": "e1", "kind": "verified_routed_work", "weight": 70},
            {"recipient": "e2", "kind": "verified_routed_work", "weight": 20},
            {"recipient": "v1", "kind": "upheld_audit", "weight": 5},
            {"recipient": "c1", "kind": "upheld_challenge", "weight": 5},
            {"recipient": "p1", "kind": "pow", "weight": 9999},
            {"recipient": "h1", "kind": "holder", "weight": 9999},
            {"recipient": "u1", "kind": "unverified_paid_call", "weight": 9999},
        ]
        d = cs.distribute_vault_window(500_000.0, items)
        total = 500_000.0 / 210_240.0
        self.assertAlmostEqual(d["total_payout_holoio"], total)
        self.assertAlmostEqual(d["exploration_holoio"], total * 0.10)
        self.assertAlmostEqual(d["work_share_holoio"], total * 0.90)
        self.assertAlmostEqual(
            d["work_paid_holoio"] + d["exploration_holoio"], total
        )
        self.assertAlmostEqual(d["vault_after_holoio"] if "vault_after_holoio" in d else
                               d["remaining_vault_holoio"], 500_000.0 - total)
        by_kind = {r["kind"]: r["payout_holoio"] for r in d["items"]}
        self.assertGreater(by_kind["verified_routed_work"], 0)
        self.assertGreater(by_kind["upheld_audit"], 0)
        self.assertGreater(by_kind["upheld_challenge"], 0)
        self.assertEqual(by_kind["pow"], 0.0)
        self.assertEqual(by_kind["holder"], 0.0)
        self.assertEqual(by_kind["unverified_paid_call"], 0.0)
        self.assertEqual(len(d["zero_earners"]), 3)

    def test_distribution_excludes_unverified_or_not_upheld_flags(self):
        items = [
            {"recipient": "bad_work", "kind": "verified_routed_work",
             "weight": 100, "verified": False},
            {"recipient": "bad_audit", "kind": "upheld_audit",
             "weight": 100, "upheld": False},
            {"recipient": "bad_challenge", "kind": "upheld_challenge",
             "weight": 100, "upheld": False},
            {"recipient": "good", "kind": "verified_routed_work", "weight": 1},
        ]
        d = cs.distribute_vault_window(210_240.0, items)
        by_recipient = {r["recipient"]: r["payout_holoio"] for r in d["items"]}
        self.assertEqual(by_recipient["bad_work"], 0.0)
        self.assertEqual(by_recipient["bad_audit"], 0.0)
        self.assertEqual(by_recipient["bad_challenge"], 0.0)
        self.assertAlmostEqual(by_recipient["good"], 0.90)
        self.assertAlmostEqual(d["exploration_holoio"], 0.10)

    def test_distribution_no_eligible_work_leaves_work_share_unallocated(self):
        d = cs.distribute_vault_window(210_240.0, [
            {"recipient": "p", "kind": "pow", "weight": 100},
            {"recipient": "h", "kind": "holder", "weight": 100},
        ])
        self.assertEqual(d["work_paid_holoio"], 0.0)
        self.assertAlmostEqual(d["unallocated_holoio"], 0.90)
        self.assertAlmostEqual(d["exploration_holoio"], 0.10)
        self.assertAlmostEqual(d["paid_total_holoio"], 0.10)
        self.assertAlmostEqual(d["remaining_vault_holoio"], 210_240.0 - 0.10)

    def test_earning_eligibility_matrix(self):
        self.assertTrue(cs.vault_earning_eligible("verified_routed_work"))
        self.assertTrue(cs.vault_earning_eligible("upheld_audit"))
        self.assertTrue(cs.vault_earning_eligible("upheld_challenge"))
        self.assertFalse(cs.vault_earning_eligible("pow"))
        self.assertFalse(cs.vault_earning_eligible("holder"))
        self.assertFalse(cs.vault_earning_eligible("unverified_paid_call"))
        self.assertFalse(cs.vault_earning_eligible("unverified_work"))
        self.assertFalse(cs.vault_earning_eligible("verified_routed_work",
                                                   verified=False))
        self.assertFalse(cs.vault_earning_eligible("upheld_audit", upheld=False))

    def test_process_vault_window_inflow_then_payout(self):
        w = cs.process_vault_window(
            vault_balance_holoio=210_240.0,
            creator_fees_sol=1.0,
            sol_price_usd=200.0,
            holoio_price_usd=0.01,
            window_pool_depth_holoio=50_000_000.0,
            work_items=[
                {"recipient": "e", "kind": "verified_routed_work", "weight": 1},
            ],
        )
        self.assertAlmostEqual(w["crank"]["purchased_holoio"], 20_000.0)
        self.assertAlmostEqual(w["vault_after_crank_holoio"], 230_240.0)
        expected_total = 230_240.0 / 210_240.0
        self.assertAlmostEqual(
            w["distribution"]["total_payout_holoio"], expected_total
        )
        self.assertAlmostEqual(w["vault_after_holoio"],
                               230_240.0 - expected_total)


class TestSlashAndChallenge(unittest.TestCase):
    def test_slash_burns_one_minus_beta_beta_50pct_bounty(self):
        s = cs.slash_bond(1000.0)
        self.assertEqual(s["beta"], 0.50)
        self.assertAlmostEqual(s["challenger_bounty_holoio"], 500.0)
        self.assertAlmostEqual(s["burned_holoio"], 500.0)
        self.assertAlmostEqual(s["burn_fraction"], 0.50)
        self.assertAlmostEqual(s["total_slashed_holoio"], 1000.0)
        self.assertTrue(s["conserved"])

    def test_slash_custom_beta_and_invalid(self):
        s = cs.slash_bond(1000.0, beta=0.25)
        self.assertAlmostEqual(s["challenger_bounty_holoio"], 250.0)
        self.assertAlmostEqual(s["burned_holoio"], 750.0)
        with self.assertRaises(cs.CoinSpecError):
            cs.slash_bond(1000.0, beta=1.5)
        with self.assertRaises(cs.CoinSpecError):
            cs.slash_bond(-1.0)

    def test_challenge_upheld_returns_bond_plus_bounty_and_burns_rest(self):
        r = cs.resolve_challenge(100.0, 1000.0, upheld=True)
        self.assertTrue(r["upheld"])
        self.assertAlmostEqual(r["challenge_bond_returned_holoio"], 100.0)
        self.assertAlmostEqual(r["challenger_bounty_holoio"], 500.0)
        self.assertAlmostEqual(r["challenger_receives_holoio"], 600.0)
        self.assertAlmostEqual(r["burned_holoio"], 500.0)
        self.assertAlmostEqual(r["accused_bond_slashed_holoio"], 1000.0)
        self.assertTrue(r["bounty_seized"])
        self.assertFalse(r["receipt_marked_failed"])

    def test_challenge_frivolous_burns_challenge_bond_only(self):
        r = cs.resolve_challenge(100.0, 1000.0, upheld=False)
        self.assertFalse(r["upheld"])
        self.assertAlmostEqual(r["challenge_bond_burned_holoio"], 100.0)
        self.assertAlmostEqual(r["burned_holoio"], 100.0)
        self.assertAlmostEqual(r["challenge_bond_returned_holoio"], 0.0)
        self.assertAlmostEqual(r["challenger_bounty_holoio"], 0.0)
        self.assertAlmostEqual(r["accused_bond_slashed_holoio"], 0.0)
        self.assertTrue(r["accused_bond_untouched"])

    def test_challenge_against_unbonded_accused_seizes_nothing(self):
        r = cs.resolve_challenge(100.0, 0.0, upheld=True)
        self.assertTrue(r["upheld"])
        self.assertAlmostEqual(r["challenger_bounty_holoio"], 0.0)
        self.assertAlmostEqual(r["burned_holoio"], 0.0)
        self.assertAlmostEqual(r["challenge_bond_returned_holoio"], 100.0)
        self.assertAlmostEqual(r["accused_bond_slashed_holoio"], 0.0)
        self.assertFalse(r["bounty_seized"])
        self.assertTrue(r["receipt_marked_failed"])
        self.assertIn("unbonded", r["note"])

    def test_challenge_invalid_upheld_flag(self):
        with self.assertRaises(cs.CoinSpecError):
            cs.resolve_challenge(100.0, 1000.0, upheld=1)  # type: ignore[arg-type]


class TestColdStart(unittest.TestCase):
    def test_empty_vault_is_cold_start_and_pays_usdc_phi(self):
        r = cs.route_usdc_phi_share(
            usdc_fee_usd=1000.0,
            vault_holoio=0.0,
            holoio_price_usd=0.01,
            daily_obligation_usd=100.0,
        )
        self.assertAlmostEqual(r["phi_share_usd"], 200.0)
        self.assertAlmostEqual(r["paid_to_verifiers_challengers_usdc"], 200.0)
        self.assertAlmostEqual(r["paid_to_bonded_verified_work_usdc"], 0.0)
        self.assertAlmostEqual(r["holoio_payout"], 0.0)
        self.assertTrue(r["no_unbought_coin_payout"])
        self.assertEqual(r["destination"], "cold_start_verifiers_challengers_usdc")
        self.assertTrue(r["cold_start"]["cold_start_active"])
        self.assertAlmostEqual(r["cold_start"]["target_runway_usd"], 3000.0)

    def test_cold_start_until_exactly_30d_runway_then_bonded_work(self):
        below = cs.cold_start_state(299_999.0, 0.01, 100.0)  # $2,999.99
        at = cs.cold_start_state(300_000.0, 0.01, 100.0)     # $3,000.00
        above = cs.cold_start_state(400_000.0, 0.01, 100.0)  # $4,000.00
        self.assertTrue(below["cold_start_active"])
        self.assertFalse(at["cold_start_active"])
        self.assertFalse(above["cold_start_active"])
        self.assertAlmostEqual(at["runway_days_held"], 30.0)
        self.assertAlmostEqual(below["shortfall_usd"], 0.01)

    def test_after_runway_phi_goes_to_bonded_verified_work(self):
        r = cs.route_usdc_phi_share(
            usdc_fee_usd=1000.0,
            vault_holoio=300_000.0,
            holoio_price_usd=0.01,
            daily_obligation_usd=100.0,
        )
        self.assertFalse(r["cold_start"]["cold_start_active"])
        self.assertAlmostEqual(r["paid_to_verifiers_challengers_usdc"], 0.0)
        self.assertAlmostEqual(r["paid_to_bonded_verified_work_usdc"], 200.0)
        self.assertAlmostEqual(r["phi_share_usd"], 200.0)
        self.assertAlmostEqual(r["holoio_payout"], 0.0)
        self.assertEqual(
            r["destination"],
            "bonded_verified_work_usdc_pro_rata_verified_work",
        )

    def test_zero_daily_obligation_means_no_cold_start_needed(self):
        st = cs.cold_start_state(0.0, 0.01, 0.0)
        self.assertFalse(st["cold_start_active"])
        self.assertIsNone(st["runway_days_held"])

    def test_invalid_cold_start_inputs(self):
        with self.assertRaises(cs.CoinSpecError):
            cs.cold_start_state(-1.0, 0.01, 100.0)
        with self.assertRaises(cs.CoinSpecError):
            cs.route_usdc_phi_share(-1.0, 0.0, 0.01, 100.0)


class TestX402(unittest.TestCase):
    def test_discount_default_20_and_clamp_0_40(self):
        self.assertAlmostEqual(cs.effective_discount(1.0, 1.0), 0.20)
        self.assertAlmostEqual(cs.effective_discount(1.0, 1.0, 0.90), 0.40)
        self.assertAlmostEqual(cs.effective_discount(1.0, 1.0, 0.10), 0.10)
        self.assertAlmostEqual(cs.effective_discount(1.0, 1.0, -1.0), 0.0)
        self.assertAlmostEqual(cs.effective_discount(1.0, 1.0, 0.40), 0.40)

    def test_manipulation_guard_shrinks_only_above_15pct_deviation(self):
        base = cs.effective_discount(1.0, 1.0)
        at_guard = cs.effective_discount(1.15, 1.0)
        below = cs.effective_discount(1.14, 1.0)
        above = cs.effective_discount(1.30, 1.0)
        low = cs.effective_discount(0.70, 1.0)
        self.assertAlmostEqual(at_guard, base)
        self.assertAlmostEqual(below, base)
        self.assertLess(above, base)
        self.assertGreater(above, 0.0)
        self.assertAlmostEqual(above, base * (1.0 - (0.30 - 0.15) / 0.85))
        self.assertLess(low, base)
        self.assertGreater(low, 0.0)
        # extreme deviation shrinks to zero, never negative
        self.assertEqual(cs.effective_discount(3.0, 1.0), 0.0)
        info = cs.discount_info(1.30, 1.0)
        self.assertTrue(info["manipulation_guard_triggered"])
        self.assertLess(info["shrink_factor"], 1.0)

    def test_discount_invalid_prices(self):
        with self.assertRaises(cs.CoinSpecError):
            cs.discount_info(0.0, 1.0)
        with self.assertRaises(cs.CoinSpecError):
            cs.discount_info(1.0, 0.0)
        with self.assertRaises(cs.CoinSpecError):
            cs.price_holoio(1.0, twap_usd=0.0)

    def test_price_formula_exact(self):
        self.assertAlmostEqual(cs.price_holoio(1.0, 0.01, 0.20), 80.0)
        self.assertAlmostEqual(cs.price_holoio(2.5, 0.02, 0.20),
                               2.5 * 0.80 / 0.02)
        # discount is clamped even in the direct price helper
        self.assertAlmostEqual(cs.price_holoio(1.0, 0.01, 0.90),
                               1.0 * 0.60 / 0.01)
        self.assertAlmostEqual(cs.price_holoio(1.0, 0.01, -0.10), 100.0)

    def test_quote_slot_tied_and_stale_refused(self):
        q = cs.quote_x402(1.0, 0.01, 0.01, slot=12345)
        self.assertEqual(q["slot"], 12345)
        self.assertIsNone(q["holoio_mint"])
        self.assertEqual(q["holoio_mint_status"], "not_minted")
        self.assertTrue(cs.validate_quote_slot(q, 12345))
        with self.assertRaises(cs.StaleQuoteError):
            cs.validate_quote_slot(q, 12346)
        with self.assertRaises(cs.StaleQuoteError):
            cs.validate_quote_slot(q, 12344)
        qttl = cs.quote_x402(1.0, 0.01, 0.01, slot=12345, quote_ttl_slots=2)
        self.assertEqual(qttl["expires_slot"], 12347)
        self.assertTrue(cs.validate_quote_slot(qttl, 12347))
        with self.assertRaises(cs.StaleQuoteError):
            cs.validate_quote_slot(qttl, 12348)
        q2 = cs.quote_x402(1.0, 0.01, 0.01, slot=12346)
        self.assertNotEqual(q["quote_hash"], q2["quote_hash"])

    def test_accepts_always_contains_usdc_and_holoio_priced(self):
        acc = cs.x402_accepts(1.0, 0.01, 0.01, slot=777)
        self.assertTrue(acc["usdc_always_present"])
        self.assertEqual(acc["slot"], 777)
        assets = [a["asset"] for a in acc["accepts"]]
        self.assertEqual(assets[0], "USDC")
        self.assertIn("HOLOIO", assets)
        usdc = acc["accepts"][0]
        holo = next(a for a in acc["accepts"] if a["asset"] == "HOLOIO")
        self.assertTrue(usdc["always_present"])
        self.assertEqual(usdc["mint"], cs.USDC_MINT)
        self.assertAlmostEqual(usdc["amount"], 1.0)
        self.assertFalse(holo["always_present"])
        self.assertIsNone(holo["mint"])
        self.assertEqual(holo["mint_status"], "not_minted")
        self.assertAlmostEqual(holo["amount"], 80.0)
        self.assertAlmostEqual(holo["discount"], 0.20)
        self.assertEqual(holo["slot"], 777)
        self.assertFalse(acc["holoio_rail_enabled_at_launch"])
        # even a zero price call keeps USDC in accepts[]
        zero = cs.x402_accepts(0.0, 0.01, 0.01, slot=778)
        self.assertEqual(zero["accepts"][0]["asset"], "USDC")
        self.assertIn("HOLOIO", [a["asset"] for a in zero["accepts"]])

    def test_settlement_splits_50_50_and_pays_experts_from_vault_at_twap(self):
        q = cs.quote_x402(1.0, 0.01, 0.01, slot=42)
        s = cs.settle_holoio_x402(q, experts_usd=0.40)
        self.assertAlmostEqual(s["holoio_paid"], 80.0)
        self.assertAlmostEqual(s["vault_holoio"], 40.0)
        self.assertAlmostEqual(s["burned_holoio"], 40.0)
        self.assertAlmostEqual(s["vault_share"], 0.50)
        self.assertAlmostEqual(s["burn_share"], 0.50)
        self.assertTrue(s["split_conserved"])
        self.assertAlmostEqual(s["experts_paid_from_vault_holoio"], 40.0)
        self.assertAlmostEqual(s["vault_after_experts_holoio"], 0.0)
        self.assertEqual(s["experts_payment_price"], "TWAP")
        self.assertTrue(s["demand_signal_unchanged"])
        self.assertEqual(s["verification_effect"], "none")
        self.assertFalse(s["payment_is_verification"])
        # experts larger than vault half is reported as shortfall, not hidden
        s2 = cs.settle_holoio_x402(q, experts_usd=1.0)
        self.assertAlmostEqual(s2["vault_shortfall_holoio"], 60.0)

    def test_settlement_invalid_quote(self):
        with self.assertRaises(cs.CoinSpecError):
            cs.settle_holoio_x402({"price_holoio": 10.0, "twap_usd": 0.0})
        with self.assertRaises(cs.CoinSpecError):
            cs.settle_holoio_x402({"price_holoio": -1.0, "twap_usd": 0.01})


class TestTwapAndSecurityP(unittest.TestCase):
    DAY = 86_400.0

    def test_twap_7d_constant_and_linear(self):
        now = 7.0 * self.DAY
        obs = [(float(i) * self.DAY, 0.01) for i in range(8)]
        self.assertAlmostEqual(cs.compute_twap(obs, now), 0.01)
        # linear ramp from 0.01 to 0.02 over the 7 days averages 0.015
        ramp = [(float(i) * self.DAY, 0.01 + 0.01 * i / 7.0) for i in range(8)]
        self.assertAlmostEqual(cs.compute_twap(ramp, now), 0.015)
        # mapping form works too
        obs_map = [{"t": t, "price_usd": p} for t, p in obs]
        self.assertAlmostEqual(cs.compute_twap(obs_map, now), 0.01)

    def test_twap_warmup_returns_none_and_status_never_spot_fallback(self):
        now = 7.0 * self.DAY
        short = [(now - 3.0 * self.DAY, 0.05), (now, 0.05)]
        self.assertIsNone(cs.compute_twap(short, now))
        st = cs.twap_7d_status(short, now)
        self.assertFalse(st["ready"])
        self.assertIsNone(st["twap_usd"])
        self.assertFalse(st["fallback_to_spot"])
        self.assertIn("warm_up", st["reason"])
        self.assertIsNone(cs.compute_twap([], now))
        with self.assertRaises(cs.CoinSpecError):
            cs.compute_twap([(0, 0.01)], now, window_seconds=0)

    def test_twap_weights_by_time_not_by_sample_count(self):
        now = 7.0 * self.DAY
        # linear interpolation: 0.01 flat for 6 days then ramps to 0.08 on day 7
        obs = [
            (0.0, 0.01),
            (6.0 * self.DAY, 0.01),
            (7.0 * self.DAY, 0.08),
        ]
        expected = (6.0 / 7.0) * 0.01 + (1.0 / 7.0) * ((0.01 + 0.08) / 2.0)
        self.assertAlmostEqual(cs.compute_twap(obs, now), expected)
        # a dense sample set on the same ramp gives the same time-weighted mean
        dense = [(float(t) * 3600.0, 0.01) for t in range(6 * 24 + 1)]
        dense += [(6.0 * self.DAY + float(h) * 3600.0,
                   0.01 + 0.07 * float(h) / 24.0) for h in range(1, 25)]
        self.assertAlmostEqual(cs.compute_twap(dense, now), expected, places=9)

    def test_bond_value_uses_7d_twap(self):
        self.assertEqual(cs.bond_value_usd(10_000.0, 0.01), 100.0)
        self.assertIsNone(cs.bond_value_usd(10_000.0, None))
        with self.assertRaises(cs.CoinSpecError):
            cs.bond_value_usd(-1.0, 0.01)

    def test_p_formula_and_clamps_1_to_10_percent(self):
        mid = cs.audit_rate_p(2.0, 100.0)
        self.assertAlmostEqual(mid["raw_p"], 0.02)
        self.assertAlmostEqual(mid["p"], 0.02)
        self.assertFalse(mid["p_exceeds_pmax"])
        self.assertTrue(mid["new_expert_listing_allowed"])
        low = cs.audit_rate_p(0.5, 100.0)
        self.assertAlmostEqual(low["raw_p"], 0.005)
        self.assertAlmostEqual(low["p"], 0.01)
        self.assertTrue(low["clamped_low"])
        high = cs.audit_rate_p(50.0, 100.0)
        self.assertAlmostEqual(high["raw_p"], 0.50)
        self.assertAlmostEqual(high["p"], 0.10)
        self.assertTrue(high["p_exceeds_pmax"])
        self.assertFalse(high["new_expert_listing_allowed"])
        self.assertTrue(high["challenge_path_open"])

    def test_p_over_pmax_stops_new_listings_until_bonds_catch_up(self):
        high = cs.domain_security_policy(50.0, 10_000.0, 0.01)
        self.assertFalse(high["new_expert_listing_allowed"])
        self.assertTrue(high["stop_listing_new_experts"])
        self.assertTrue(high["p_exceeds_pmax"])
        self.assertTrue(high["challenge_path_open"])
        self.assertAlmostEqual(high["bond_needed_for_pmax_usd"], 500.0)
        self.assertAlmostEqual(high["bond_shortfall_usd"], 400.0)
        # same kickback cap, bond catches up to $500 value (50k HOLOIO @ 0.01)
        at_max = cs.domain_security_policy(50.0, 50_000.0, 0.01)
        self.assertAlmostEqual(at_max["raw_p"], 0.10)
        self.assertFalse(at_max["p_exceeds_pmax"])
        self.assertTrue(at_max["new_expert_listing_allowed"])
        self.assertTrue(at_max["challenge_path_open"])
        above = cs.domain_security_policy(50.0, 60_000.0, 0.01)
        self.assertTrue(above["new_expert_listing_allowed"])
        self.assertTrue(above["challenge_path_open"])

    def test_p_undefined_during_twap_warmup_never_uses_spot(self):
        pol = cs.domain_security_policy(50.0, 10_000.0, None)
        self.assertFalse(pol["twap_ready"])
        self.assertIsNone(pol["p"])
        self.assertIsNone(pol["bond_value_usd"])
        self.assertFalse(pol["new_expert_listing_allowed"])
        self.assertTrue(pol["stop_listing_new_experts"])
        self.assertTrue(pol["challenge_path_open"])
        self.assertIn("never_fallback_to_spot", pol["reason"])

    def test_p_zero_bond_value_stops_listing_keeps_challenge_open(self):
        r = cs.audit_rate_p(10.0, 0.0)
        self.assertIsNone(r["raw_p"])
        self.assertAlmostEqual(r["p"], 0.10)
        self.assertTrue(r["p_exceeds_pmax"])
        self.assertFalse(r["new_expert_listing_allowed"])
        self.assertTrue(r["challenge_path_open"])
        self.assertEqual(r["reason"], "zero_bond_value")

    def test_p_invalid_bounds(self):
        with self.assertRaises(cs.CoinSpecError):
            cs.audit_rate_p(1.0, 100.0, p_min=0.2, p_max=0.1)
        with self.assertRaises(cs.CoinSpecError):
            cs.audit_rate_p(-1.0, 100.0)


class TestExclusions(unittest.TestCase):
    def test_explicit_exclusions_raise(self):
        for use_id in ("buy_routing_weight", "buy_trust",
                       "buy_canonical_status", "buy_audit_exemption"):
            with self.subTest(use_id=use_id):
                with self.assertRaises(cs.CoinSpecError):
                    cs.validate_coin_use(use_id)
        with self.assertRaises(cs.CoinSpecError):
            cs.validate_coin_use("unknown_use")
        with self.assertRaises(cs.CoinSpecError):
            cs.validate_coin_use("")

    def test_allowed_uses_and_priority_lane_never_changes_routing(self):
        for use_id in ("expert_bounties", "agent_wallets", "eval_set_bonds",
                       "personal_lane_training", "priority_lane",
                       "relayer_checkpoint_pay"):
            with self.subTest(use_id=use_id):
                use = cs.validate_coin_use(use_id)
                self.assertEqual(use["id"], use_id)
                self.assertFalse(use["sells_routing_or_trust"])
        priority = cs.validate_coin_use("priority_lane")
        self.assertFalse(priority["changes_routing"])
        self.assertFalse(priority["changes_expert"])

    def test_exclusions_report_flags(self):
        rep = cs.exclusions_report()
        self.assertFalse(rep["sells_routing_weight"])
        self.assertFalse(rep["sells_trust"])
        self.assertFalse(rep["sells_canonical_status"])
        self.assertFalse(rep["sells_audit_exemption"])
        self.assertFalse(rep["priority_lane_changes_routing"])
        self.assertEqual(
            set(rep["excluded_ids"]),
            {"buy_routing_weight", "buy_trust",
             "buy_canonical_status", "buy_audit_exemption"},
        )
        self.assertIn("pure function", rep["routing_is_pure_function"])


class TestSimulation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / "scripts" / "coin_sim.py"
        spec = importlib.util.spec_from_file_location("coin_sim", path)
        cls.mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(cls.mod)

    def test_simulation_all_checks_true_and_json_serializable(self):
        result = self.mod.run_simulation()
        failed = [k for k, v in result["checks"].items() if not v]
        self.assertEqual(failed, [])
        self.assertTrue(result["all_checks"])
        self.assertGreaterEqual(result["check_count"], 20)
        encoded = json.dumps(result)
        self.assertIn('"all_checks": true', encoded.replace("True", "true"))
        decoded = json.loads(encoded)
        self.assertTrue(decoded["all_checks"])

    def test_simulation_honest_status_no_token_or_ca(self):
        result = self.mod.run_simulation()
        st = result["honest_status"]
        self.assertFalse(st["coin_minted"])
        self.assertFalse(st["coin_launched"])
        self.assertFalse(st["token_exists"])
        self.assertIsNone(st["mint_address"])
        self.assertIsNone(st["ca"])
        self.assertEqual(st["status"], "NOT_MINTED_NOT_LAUNCHED")
        # no live mint address anywhere in the serialized simulation
        self.assertIsNone(result["launch_config"].get("mint_address"))
        self.assertIsNone(
            result["x402_simulation"]["accepts"]["accepts"][1]["mint"]
        )

    def test_results_json_file_matches_all_checks_true(self):
        out = ROOT / "results" / "coin_sim.json"
        if not out.exists():
            self.skipTest("run scripts/coin_sim.py first")
        data = json.loads(out.read_text())
        self.assertTrue(data["all_checks"])
        self.assertEqual(data["checks_passed"], data["check_count"])
        self.assertFalse(data["honest_status"]["coin_minted"])
        self.assertFalse(data["honest_status"]["coin_launched"])
        self.assertIsNone(data["honest_status"]["ca"])


if __name__ == "__main__":
    unittest.main()
