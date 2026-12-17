"""Tests for SPEC §18.7/§18.8 HOLOIO as an x402 rail / agent economy.

Run:  python -m unittest tests.test_x402_holoio -v
"""
from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.x402_holoio import (  # noqa: E402
    ALLOWED_USES,
    BETA,
    BURN_ADDRESS,
    BURN_SHARE,
    DEFAULT_DISCOUNT,
    DEV_HOURS,
    DISCOUNT_MAX,
    DISCOUNT_MIN,
    DEVIATION_THRESHOLD,
    FORBIDDEN_USES,
    HOLOIO_MINT_DEVNET_TEST,
    HOLOIO_MINT_UNMINTED,
    PATCH_PROPOSAL,
    PHI,
    SCHEMA_ACCEPTS,
    SCHEMA_QUOTE,
    TWAP_DAYS,
    USDC_MINT,
    VAULT_ADDRESS,
    VAULT_SHARE,
    AgentVoucherBook,
    ChallengeBook,
    CoinParams,
    EvalBondBook,
    ExpertBountyBook,
    ForbiddenUseError,
    ReceiptLedger,
    RouteLockError,
    VaultLedger,
    accept_payment,
    agent_pay_x402,
    assert_use_allowed,
    build_accepts,
    build_quote,
    compute_discount,
    deterministic_route,
    evaluate_use,
    get_accept,
    make_leak_proof,
    patch_proposal,
    priority_lane_order,
    purchase_use,
    quote_is_fresh,
    settle_payment,
    sha256_hex,
    training_corpus_root,
)

SLOT = 1000
PRICE = 0.10          # $0.10 per call
TWAP = 0.01           # $0.01 per HOLOIO
SPOT = 0.01
PAY_TO = "Holosol111111111111111111111111111111111111"


def make_accepts(slot=SLOT, price=PRICE, twap=TWAP, spot=SPOT, **kw):
    return build_accepts(
        price,
        slot=slot,
        twap_usd=twap,
        spot_usd=spot,
        resource="/v1/call",
        pay_to=PAY_TO,
        holoio_mint=kw.pop("holoio_mint", HOLOIO_MINT_DEVNET_TEST),
        holoio_mint_status=kw.pop("holoio_mint_status", "devnet_test"),
        sol_price_usd=kw.pop("sol_price_usd", 150.0),
        **kw,
    )


# --------------------------------------------------------------------------- #
class TestQuoteAndGuard(unittest.TestCase):
    def test_formula_and_slot(self):
        q = build_quote(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=SPOT)
        self.assertEqual(q["schema"], SCHEMA_QUOTE)
        self.assertEqual(q["slot"], SLOT)
        self.assertEqual(q["discount"], 0.20)
        self.assertEqual(q["price_holoio"], 8.0)                 # 0.10*0.8/0.01
        self.assertEqual(q["amount_holoio_units"], 8_000_000)    # 6 decimals
        self.assertEqual(q["conversion_basis"], "twap_7d")
        self.assertEqual(q["stablecoin_fallback"], "USDC")

    def test_discount_default_and_clamps(self):
        self.assertEqual(build_quote(PRICE, slot=1, twap_usd=TWAP, spot_usd=SPOT)["discount"], DEFAULT_DISCOUNT)
        hi = build_quote(PRICE, slot=1, twap_usd=TWAP, spot_usd=SPOT, discount=0.90)["discount"]
        self.assertEqual(hi, DISCOUNT_MAX)   # 40%
        lo = build_quote(PRICE, slot=1, twap_usd=TWAP, spot_usd=SPOT, discount=-0.5)["discount"]
        self.assertEqual(lo, DISCOUNT_MIN)   # 0%

    def test_guard_threshold_and_shrink(self):
        # exactly 15% deviation: not engaged
        d15 = compute_discount(0.20, 1.15, 1.0)
        self.assertFalse(d15["guard_engaged"])
        self.assertAlmostEqual(d15["discount"], 0.20, places=8)
        # 20% deviation: >15%, shrinks (penalty = 5/15 = 1/3)
        d20 = compute_discount(0.20, 1.20, 1.0)
        self.assertTrue(d20["guard_engaged"])
        self.assertAlmostEqual(d20["discount"], 0.20 * (1 - 1 / 3), places=6)
        # 30% deviation: shrinks to 0
        d30 = compute_discount(0.20, 1.30, 1.0)
        self.assertTrue(d30["guard_engaged"])
        self.assertEqual(d30["discount"], 0.0)
        # symmetric when spot is below TWAP
        low = compute_discount(0.20, 0.80, 1.0)
        self.assertTrue(low["guard_engaged"])
        self.assertAlmostEqual(low["discount"], 0.20 * (1 - 1 / 3), places=6)

    def test_guard_never_raises_discount(self):
        d = compute_discount(0.40, 1.16, 1.0)
        self.assertLessEqual(d["discount"], 0.40)
        d30 = compute_discount(0.40, 1.30, 1.0)
        self.assertGreaterEqual(d30["discount"], 0.0)

    def test_pumped_spot_uses_twap_not_spot(self):
        # spot pumped to 2x twap -> guard engaged, d=0, conversion still TWAP
        q = build_quote(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=0.02)
        self.assertTrue(q["guard_engaged"])
        self.assertEqual(q["discount"], 0.0)
        self.assertEqual(q["price_holoio"], 10.0)       # 0.10 / 0.01 TWAP
        self.assertEqual(q["amount_holoio_units"], 10_000_000)
        # NOT 0.10 / 0.02 spot (which would be 5.0)
        self.assertNotEqual(q["amount_holoio_units"], 5_000_000)

    def test_stale_quote_detection(self):
        q = build_quote(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=SPOT)
        self.assertTrue(quote_is_fresh(q, SLOT))
        self.assertFalse(quote_is_fresh(q, SLOT + 1))
        self.assertFalse(quote_is_fresh({"slot": SLOT}, SLOT))
        self.assertFalse(quote_is_fresh(None, SLOT))

    def test_invalid_inputs_raise(self):
        with self.assertRaises(ValueError):
            build_quote(PRICE, slot=1, twap_usd=0.0, spot_usd=SPOT)
        with self.assertRaises(ValueError):
            build_quote(PRICE, slot=-1, twap_usd=TWAP, spot_usd=SPOT)
        with self.assertRaises(ValueError):
            CoinParams(vault_share=0.6, burn_share=0.5)


class TestAcceptsBuilder(unittest.TestCase):
    def test_lists_usdc_holoio_sol_with_usdc_first(self):
        payload = make_accepts()
        self.assertEqual(payload["schema"], SCHEMA_ACCEPTS)
        names = [e["extra"]["name"] for e in payload["accepts"]]
        self.assertEqual(names, ["USDC", "HOLOIO", "SOL"])
        self.assertTrue(payload["usdcAlwaysPresent"])
        self.assertTrue(payload["usdcFirst"])
        self.assertEqual(payload["assets"][0], "USDC")
        self.assertTrue(payload["demandSignalOnly"])

    def test_usdc_always_present_even_without_holoio_or_sol(self):
        payload = build_accepts(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=SPOT,
                                include_holoio=False, include_sol=False, include_usdc=True)
        self.assertEqual([e["extra"]["name"] for e in payload["accepts"]], ["USDC"])
        self.assertIsNone(payload["quote"])
        with self.assertRaises(ValueError):
            build_accepts(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=SPOT, include_usdc=False)

    def test_usdc_full_price_holoio_discounted_quote(self):
        payload = make_accepts()
        usdc = get_accept(payload, "USDC")
        holoio = get_accept(payload, "HOLOIO")
        sol = get_accept(payload, "SOL")
        self.assertEqual(usdc["asset"], USDC_MINT)
        self.assertEqual(usdc["amountAtomic"], 100_000)          # $0.10 in 6dp
        self.assertEqual(usdc["discount"], 0.0)
        self.assertEqual(holoio["asset"], HOLOIO_MINT_DEVNET_TEST)
        self.assertEqual(holoio["amountAtomic"], 8_000_000)      # 8 HOLOIO @ TWAP
        self.assertEqual(holoio["quoteSlot"], SLOT)
        self.assertEqual(holoio["discount"], 0.20)
        self.assertEqual(holoio["split"], {"vault": 0.5, "burn": 0.5})
        self.assertTrue(holoio["demandOnly"])
        self.assertFalse(holoio["settlement"]["confirmed"])
        self.assertIn("arbitrary_spl_mint", holoio["settlement"]["mustConfirm"])
        self.assertIn("token_2022_or_self_settle", holoio["settlement"]["mustConfirm"])
        # 0.10 / 150 SOL = 0.000666... SOL -> 666667 lamports
        self.assertEqual(sol["extra"]["decimals"], 9)
        self.assertAlmostEqual(sol["amountAtomic"], 666_667, delta=1)

    def test_unminted_placeholder_truthful(self):
        payload = build_accepts(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=SPOT)
        h = get_accept(payload, "HOLOIO")
        self.assertEqual(h["asset"], HOLOIO_MINT_UNMINTED)
        self.assertEqual(h["extra"]["mintStatus"], "unminted_placeholder")

    def test_accept_payment_fresh_and_stale(self):
        payload = make_accepts(slot=SLOT)
        # USDC accepted at any slot
        self.assertTrue(accept_payment(payload, "USDC", current_slot=SLOT + 50)["accepted"])
        # HOLOIO accepted only at the quoted window slot
        ok = accept_payment(payload, "HOLOIO", current_slot=SLOT)
        self.assertTrue(ok["accepted"])
        self.assertEqual(ok["amountAtomic"], 8_000_000)
        stale = accept_payment(payload, "HOLOIO", current_slot=SLOT + 1)
        self.assertFalse(stale["accepted"])
        self.assertEqual(stale["reason"], "stale_quote_slot")
        # stale quote argument also refused
        q = payload["quote"]
        self.assertTrue(accept_payment(payload, "HOLOIO", current_slot=SLOT, quote=q)["accepted"])
        self.assertEqual(
            accept_payment(payload, "HOLOIO", current_slot=SLOT + 1, quote=q)["reason"],
            "stale_quote_slot",
        )

    def test_quote_amount_mismatch_and_unknown_asset(self):
        payload = make_accepts(slot=SLOT)
        bad_quote = dict(payload["quote"])
        bad_quote["amount_holoio_units"] = 1
        res = accept_payment(payload, "HOLOIO", current_slot=SLOT, quote=bad_quote)
        self.assertFalse(res["accepted"])
        self.assertEqual(res["reason"], "quote_amount_mismatch")
        res = accept_payment(payload, "BONK", current_slot=SLOT)
        self.assertFalse(res["accepted"])
        self.assertEqual(res["reason"], "asset_not_in_accepts")

    def test_accepts_gate_off_launch_usdc_only(self):
        payload = build_accepts(PRICE, slot=SLOT, twap_usd=TWAP, spot_usd=SPOT, include_holoio=False)
        self.assertIsNone(get_accept(payload, "HOLOIO"))
        self.assertIsNotNone(get_accept(payload, "USDC"))


class TestSettlement(unittest.TestCase):
    def test_split_50_50_and_conservation_odd_amount(self):
        payload = make_accepts(slot=SLOT)
        vault = VaultLedger()
        s = settle_payment(payload, "HOLOIO", current_slot=SLOT, amount_atomic=8_000_001, vault=vault)
        self.assertTrue(s["settled"])
        self.assertTrue(s["splitConserved"])
        self.assertEqual(s["vaultAtomic"] + s["burnAtomic"], 8_000_001)
        self.assertEqual(s["vaultAtomic"], 4_000_000)
        self.assertEqual(s["burnAtomic"], 4_000_001)
        self.assertAlmostEqual(s["vaultShare"], 0.5)
        self.assertAlmostEqual(s["burnShare"], 0.5)
        self.assertEqual(vault.holoio_atomic, 4_000_000)
        self.assertEqual(vault.burned_atomic, 4_000_001)

    def test_even_split_exact_half(self):
        payload = make_accepts(slot=SLOT)
        s = settle_payment(payload, "HOLOIO", current_slot=SLOT)
        self.assertEqual(s["vaultAtomic"], 4_000_000)
        self.assertEqual(s["burnAtomic"], 4_000_000)
        self.assertEqual(s["vaultAtomic"], s["burnAtomic"])

    def test_stale_and_underpayment_rejected(self):
        payload = make_accepts(slot=SLOT)
        stale = settle_payment(payload, "HOLOIO", current_slot=SLOT + 1)
        self.assertFalse(stale["settled"])
        self.assertEqual(stale["reason"], "stale_quote_slot")
        self.assertFalse(stale["verification"])
        under = settle_payment(payload, "HOLOIO", current_slot=SLOT, amount_atomic=10)
        self.assertFalse(under["settled"])
        self.assertEqual(under["reason"], "underpayment")

    def test_experts_paid_at_twap_from_vault(self):
        payload = make_accepts(slot=SLOT)
        vault = VaultLedger()
        vault.credit(100_000_000)  # pre-funded work vault (creator fees / buybacks)
        before = vault.holoio_atomic
        s = settle_payment(
            payload, "HOLOIO", current_slot=SLOT, vault=vault, pay_experts=True,
            routed_weights={"exp-a": 0.75, "exp-b": 0.25},
        )
        self.assertTrue(s["settled"])
        # discounted USD value = 0.10 * 0.8 = 0.08; expert share (1-phi)=0.8 -> 0.064 USD
        self.assertAlmostEqual(s["amountUsdEquivAtTwap"], 0.08, places=8)
        self.assertAlmostEqual(s["expertObligationUsd"], 0.064, places=8)
        # 0.064 / 0.01 TWAP = 6.4 HOLOIO = 6_400_000 atomic
        self.assertEqual(s["expertHoloioAtTwapAtomic"], 6_400_000)
        self.assertEqual(s["expertPaidFromVault"], 6_400_000)
        self.assertEqual(s["expertPayoutShortfallAtomic"], 0)
        self.assertEqual(vault.holoio_atomic, before + s["vaultAtomic"] - 6_400_000)
        self.assertEqual(vault.expert_payouts_atomic, 6_400_000)
        # routed weight split exact
        pa = s["expertPayouts"]["exp-a"]
        pb = s["expertPayouts"]["exp-b"]
        self.assertEqual(pa["holoioAtomic"] + pb["holoioAtomic"], 6_400_000)
        self.assertEqual(pa["holoioAtomic"], 4_800_000)
        self.assertEqual(pb["holoioAtomic"], 1_600_000)
        self.assertAlmostEqual(pa["usdAtTwap"], 0.048, places=8)

    def test_expert_payout_uses_twap_even_with_pumped_spot(self):
        # Same TWAP, spot pumped to 2x -> discount 0, but expert USD valuation
        # must still be paid_holoio * TWAP (not spot).
        payload = make_accepts(slot=SLOT, spot=0.02)
        h = get_accept(payload, "HOLOIO")
        self.assertTrue(h["guardEngaged"])
        vault = VaultLedger()
        vault.credit(100_000_000)
        s = settle_payment(
            payload, "HOLOIO", current_slot=SLOT, vault=vault, pay_experts=True,
            routed_weights={"exp": 1.0},
        )
        paid_holoio = s["amountAtomic"] / 1e6
        self.assertAlmostEqual(s["amountUsdEquivAtTwap"], paid_holoio * TWAP, places=8)
        self.assertAlmostEqual(s["expertObligationUsd"], paid_holoio * TWAP * (1 - PHI), places=8)
        self.assertAlmostEqual(s["expertPayouts"]["exp"]["usdAtTwap"],
                               (s["expertPayouts"]["exp"]["holoioAtomic"] / 1e6) * TWAP, places=8)

    def test_vault_shortfall(self):
        payload = make_accepts(slot=SLOT)
        vault = VaultLedger()  # empty
        s = settle_payment(payload, "HOLOIO", current_slot=SLOT, vault=vault, pay_experts=True)
        self.assertGreater(s["expertPayoutShortfallAtomic"], 0)
        self.assertEqual(s["expertPaidFromVault"], 0)
        self.assertEqual(s["expertPayouts"], {})

    def test_usdc_settlement_has_no_holoio_split(self):
        payload = make_accepts(slot=SLOT)
        s = settle_payment(payload, "USDC", current_slot=SLOT)
        self.assertTrue(s["settled"])
        self.assertEqual(s["asset"], "USDC")
        self.assertEqual(s["vaultAtomic"], 0)
        self.assertEqual(s["burnAtomic"], 0)
        self.assertFalse(s["burned"])
        self.assertAlmostEqual(s["amountUsd"], 0.10, places=8)
        self.assertAlmostEqual(s["expertObligationUsd"], 0.08, places=8)
        self.assertAlmostEqual(s["verifiedWorkUsd"], 0.02, places=8)

    def test_payment_is_demand_only_in_settlement(self):
        payload = make_accepts(slot=SLOT)
        s = settle_payment(payload, "HOLOIO", current_slot=SLOT)
        self.assertTrue(s["demandOnly"])
        self.assertFalse(s["verification"])
        self.assertEqual(s["trustDelta"], 0.0)
        self.assertFalse(s["trainingEligible"])


class TestDemandSignalSeparation(unittest.TestCase):
    def test_paid_but_unverified_never_trust_or_training(self):
        led = ReceiptLedger()
        r = led.record(expert="e1", asset="HOLOIO", slot=SLOT, verified=False, example="secret", opted_in=True)
        self.assertEqual(led.demand_count, 1)
        self.assertEqual(led.demand_by_asset["HOLOIO"], 1)
        self.assertEqual(led.trust["e1"], 0.0)
        self.assertEqual(led.verified_count["e1"], 0)
        self.assertEqual(led.trainable, [])
        self.assertEqual(r["trust_delta"], 0.0)
        self.assertTrue(r["demand_only"])
        self.assertEqual(r["payment"]["asset"], "HOLOIO")
        self.assertFalse(r["payment"]["truth_label"])
        self.assertFalse(r["payment"]["router_trust"])
        self.assertFalse(r["verification"]["verified"])

    def test_verified_trust_identical_across_payment_assets(self):
        led_usdc = ReceiptLedger()
        led_holo = ReceiptLedger()
        r1 = led_usdc.record(expert="e1", asset="USDC", slot=SLOT, verified=True, score=1.0)
        r2 = led_holo.record(expert="e1", asset="HOLOIO", slot=SLOT, verified=True, score=1.0)
        self.assertEqual(led_usdc.trust["e1"], led_holo.trust["e1"])
        self.assertEqual(r1["trust_delta"], r2["trust_delta"])
        self.assertEqual(r1["verification"]["verified"], r2["verification"]["verified"])
        self.assertIsNone(r1["verification"]["asset_used"])
        self.assertIsNone(r2["verification"]["asset_used"])
        # both count demand, asset recorded separately
        self.assertEqual(led_usdc.demand_by_asset["USDC"], 1)
        self.assertEqual(led_holo.demand_by_asset["HOLOIO"], 1)

    def test_only_verified_opted_in_is_trainable(self):
        led = ReceiptLedger()
        led.record(expert="e1", asset="USDC", slot=SLOT, verified=True, score=0.9, opted_in=False, example="a")
        led.record(expert="e1", asset="HOLOIO", slot=SLOT, verified=False, opted_in=True, example="b")
        led.record(expert="e1", asset="HOLOIO", slot=SLOT, verified=True, score=1.0, opted_in=True, example="c")
        self.assertEqual(len(led.trainable), 1)
        self.assertEqual(led.trainable[0]["example"], "c")
        self.assertEqual(led.trainable[0]["asset"], "HOLOIO")

    def test_verified_requires_score_and_ema(self):
        led = ReceiptLedger()
        with self.assertRaises(ValueError):
            led.record(expert="e1", asset="USDC", slot=SLOT, verified=True)
        led.record(expert="e1", asset="USDC", slot=SLOT, verified=True, score=1.0)
        led.record(expert="e1", asset="HOLOIO", slot=SLOT + 1, verified=True, score=0.0)
        self.assertAlmostEqual(led.trust["e1"], 0.75, places=8)


class TestChallenges(unittest.TestCase):
    def test_upheld_challenge_returns_bond_and_pays_beta_from_slash(self):
        book = ChallengeBook(beta=0.5)
        rec = book.post("challenger", 100, "bad-node", slot=SLOT)
        self.assertEqual(book.escrow_atomic, 100)
        out = book.resolve(rec["id"], upheld=True, slash_atomic=1000, slot=SLOT + 5)
        self.assertTrue(out["resolved"])
        self.assertEqual(out["bond_returned_atomic"], 100)
        self.assertEqual(out["bounty_atomic"], 500)
        self.assertEqual(out["burned_atomic"], 500)
        self.assertEqual(out["challenger_credit_atomic"], 600)
        self.assertEqual(book.escrow_atomic, 0)
        self.assertEqual(book.bounty_paid_atomic, 500)
        self.assertEqual(book.burned_atomic, 500)
        # slash conservation: bounty + burned == slash
        self.assertEqual(out["bounty_atomic"] + out["burned_atomic"], 1000)

    def test_frivolous_challenge_bond_burned(self):
        book = ChallengeBook(beta=0.5)
        rec = book.post("challenger", 250, "good-node", slot=SLOT)
        out = book.resolve(rec["id"], upheld=False, slash_atomic=9999, slot=SLOT + 1)
        self.assertTrue(out["resolved"])
        self.assertEqual(out["bond_returned_atomic"], 0)
        self.assertEqual(out["bounty_atomic"], 0)
        self.assertEqual(out["burned_atomic"], 250)
        self.assertEqual(out["challenger_credit_atomic"], 0)
        self.assertEqual(book.burned_atomic, 250)
        self.assertEqual(book.bounty_paid_atomic, 0)
        self.assertEqual(book.escrow_atomic, 0)

    def test_double_resolve_and_unknown(self):
        book = ChallengeBook()
        rec = book.post("c", 10, "t", slot=1)
        self.assertTrue(book.resolve(rec["id"], upheld=True, slash_atomic=20)["resolved"])
        second = book.resolve(rec["id"], upheld=True, slash_atomic=20)
        self.assertFalse(second["resolved"])
        self.assertEqual(second["reason"], "already_resolved")
        self.assertEqual(book.resolve("nope", upheld=True)["reason"], "unknown_challenge")

    def test_slash_bounty_split_odd_and_beta_default(self):
        self.assertEqual(BETA, 0.5)
        book = ChallengeBook(beta=BETA)
        rec = book.post("c", 7, "t", slot=1)
        out = book.resolve(rec["id"], upheld=True, slash_atomic=101)
        self.assertEqual(out["bounty_atomic"], 50)
        self.assertEqual(out["burned_atomic"], 51)
        self.assertEqual(out["bounty_atomic"] + out["burned_atomic"], 101)
        self.assertEqual(out["challenger_credit_atomic"], 57)


class TestExpertBounties(unittest.TestCase):
    def setup_book(self):
        book = ExpertBountyBook()
        rec = book.post(
            "poster", domain="solana-idl", eval_bar=0.90, amount_atomic=5_000_000,
            slot=SLOT, task_cairn="taskhash",
        )
        return book, rec

    def test_not_canonical_does_not_release(self):
        book, rec = self.setup_book()
        out = book.release(rec["id"], expert="e1", is_canonical=False, domain="solana-idl", eval_score=0.99)
        self.assertFalse(out["released"])
        self.assertEqual(out["reason"], "expert_not_canonical")
        self.assertEqual(book.escrow_atomic, 5_000_000)
        self.assertEqual(book.released_atomic, 0)

    def test_domain_and_eval_bar_guards(self):
        book, rec = self.setup_book()
        wrong_domain = book.release(rec["id"], expert="e1", is_canonical=True, domain="other", eval_score=0.99)
        self.assertFalse(wrong_domain["released"])
        self.assertEqual(wrong_domain["reason"], "domain_mismatch")
        below = book.release(rec["id"], expert="e1", is_canonical=True, domain="solana-idl", eval_score=0.899)
        self.assertFalse(below["released"])
        self.assertEqual(below["reason"], "eval_below_bar")
        self.assertEqual(book.escrow_atomic, 5_000_000)

    def test_release_only_once_when_canonical(self):
        book, rec = self.setup_book()
        ok = book.release(rec["id"], expert="e1", is_canonical=True, domain="solana-idl", eval_score=0.95, slot=SLOT + 10)
        self.assertTrue(ok["released"])
        self.assertEqual(ok["amount_atomic"], 5_000_000)
        self.assertEqual(book.escrow_atomic, 0)
        self.assertEqual(book.released_atomic, 5_000_000)
        again = book.release(rec["id"], expert="e2", is_canonical=True, domain="solana-idl", eval_score=1.0)
        self.assertFalse(again["released"])
        self.assertEqual(again["reason"], "already_released")
        self.assertEqual(book.released_atomic, 5_000_000)

    def test_first_canonical_gets_escrow_not_bids_for_status(self):
        book, rec = self.setup_book()
        # A non-canonical attempt does not consume the escrow or buy status.
        self.assertFalse(book.release(rec["id"], expert="e1", is_canonical=False,
                                      domain="solana-idl", eval_score=1.0)["released"])
        # Then a genuinely canonical expert releases.
        self.assertTrue(book.release(rec["id"], expert="e2", is_canonical=True,
                                     domain="solana-idl", eval_score=0.91)["released"])
        self.assertEqual(book.bounties[rec["id"]]["releasedTo"], "e2")
        self.assertFalse(book.bounties[rec["id"]].get("boughtCanonical", False))
        self.assertEqual(book.release("unknown", expert="e", is_canonical=True,
                                      domain="solana-idl", eval_score=1.0)["reason"], "unknown_bounty")


class TestAgentWalletsAndVouchers(unittest.TestCase):
    def test_voucher_transfer_conserves_supply(self):
        book = AgentVoucherBook()
        book.fund("agentA", 10_000_000)
        book.fund("agentB", 1_000_000)
        total0 = book.total_supply()
        out = book.issue_voucher("agentA", "agentB", 3_000_000, slot=SLOT)
        self.assertTrue(out["issued"])
        v = out["voucher"]
        self.assertEqual(book.balances["agentA"], 7_000_000)
        self.assertEqual(book.locked["agentA"], 3_000_000)
        self.assertEqual(book.total_supply(), total0)
        r = book.redeem(v, current_slot=SLOT)
        self.assertTrue(r["redeemed"])
        self.assertFalse(r["usdcHop"])
        self.assertEqual(book.balances["agentB"], 4_000_000)
        self.assertEqual(book.locked["agentA"], 0)
        self.assertEqual(book.total_supply(), total0)

    def test_voucher_replay_rejected(self):
        book = AgentVoucherBook()
        book.fund("A", 10_000_000)
        v = book.issue_voucher("A", "B", 1_000_000, slot=SLOT)["voucher"]
        self.assertTrue(book.redeem(v, current_slot=SLOT)["redeemed"])
        self.assertEqual(book.redeem(v, current_slot=SLOT)["reason"], "voucher_already_redeemed")
        self.assertEqual(book.balances["B"], 1_000_000)

    def test_insufficient_balance_and_expiry_and_nonce_reuse(self):
        book = AgentVoucherBook()
        book.fund("A", 100)
        fail = book.issue_voucher("A", "B", 101, slot=SLOT)
        self.assertFalse(fail["issued"])
        self.assertEqual(fail["reason"], "insufficient_balance")
        v = book.issue_voucher("A", "B", 50, slot=SLOT, nonce="n1", expiry_slot=SLOT + 5)["voucher"]
        expired = book.redeem(v, current_slot=SLOT + 6)
        self.assertFalse(expired["redeemed"])
        self.assertEqual(expired["reason"], "voucher_expired")
        # same nonce cannot be issued again while issued
        reuse = book.issue_voucher("A", "B", 10, slot=SLOT, nonce="n1")
        self.assertFalse(reuse["issued"])
        self.assertEqual(reuse["reason"], "nonce_reused")

    def test_cancel_refunds_locked(self):
        book = AgentVoucherBook()
        book.fund("A", 100)
        v = book.issue_voucher("A", "B", 40, slot=SLOT)["voucher"]
        self.assertEqual(book.balances["A"], 60)
        self.assertEqual(book.locked["A"], 40)
        c = book.cancel(v["id"])
        self.assertTrue(c["cancelled"])
        self.assertEqual(book.balances["A"], 100)
        self.assertEqual(book.locked["A"], 0)
        self.assertEqual(book.redeem(v, current_slot=SLOT)["reason"], "voucher_cancelled")

    def test_agent_pays_x402_holoio_with_vault_burn_no_usdc_hop(self):
        payload = make_accepts(slot=SLOT)
        book = AgentVoucherBook()
        book.fund("agent-payer", 20_000_000)
        total0 = book.total_supply()
        res = agent_pay_x402(book, "agent-payer", payload, current_slot=SLOT)
        self.assertTrue(res["paid"])
        self.assertFalse(res["usdcHop"])
        self.assertTrue(res["splitApplied"])
        self.assertEqual(res["amountAtomic"], 8_000_000)
        self.assertEqual(res["vaultAtomic"], 4_000_000)
        self.assertEqual(res["burnAtomic"], 4_000_000)
        self.assertEqual(book.balances[VAULT_ADDRESS], 4_000_000)
        self.assertEqual(book.burned_atomic, 4_000_000)
        self.assertEqual(book.balances["agent-payer"], 12_000_000)
        # total supply decreased only by the burned half
        self.assertEqual(book.total_supply(), total0 - 4_000_000)
        # no USDC balances exist anywhere in the voucher book
        self.assertTrue(all(not k.upper().startswith("USDC") for k in book.balances))
        self.assertTrue(res["settlement"]["demandOnly"])

    def test_agent_pay_stale_refused_and_poor_agent_refused(self):
        payload = make_accepts(slot=SLOT)
        book = AgentVoucherBook()
        book.fund("A", 20_000_000)
        stale = agent_pay_x402(book, "A", payload, current_slot=SLOT + 1)
        self.assertFalse(stale["paid"])
        self.assertEqual(stale["reason"], "stale_quote_slot")
        self.assertEqual(book.balances["A"], 20_000_000)
        poor = AgentVoucherBook()
        poor.fund("B", 10)
        fail = agent_pay_x402(poor, "B", payload, current_slot=SLOT)
        self.assertFalse(fail["paid"])
        self.assertEqual(fail["reason"], "insufficient_balance")
        self.assertEqual(poor.balances["B"], 10)

    def test_agent_peer_payment_direct(self):
        payload = make_accepts(slot=SLOT)
        book = AgentVoucherBook()
        book.fund("agentA", 20_000_000)
        res = agent_pay_x402(
            book, "agentA", payload, current_slot=SLOT, peer_pay_to="agentB",
        )
        self.assertTrue(res["paid"])
        self.assertFalse(res["splitApplied"])
        self.assertEqual(book.balances["agentB"], 8_000_000)
        self.assertEqual(book.balances["agentA"], 12_000_000)
        self.assertEqual(book.burned_atomic, 0)


class TestEvalSetBonds(unittest.TestCase):
    def setup_bond(self):
        book = EvalBondBook(beta=0.5)
        examples = ["heldout-example-1", "heldout-example-2"]
        bond = book.post_bond(
            "contributor", eval_set_hash="evalhash123", eval_examples=examples,
            amount_atomic=2_000_000, slot=SLOT,
        )
        return book, bond, examples

    def test_valid_leak_proof_slashes_bond(self):
        book, bond, examples = self.setup_bond()
        corpus = ["public item", "training item containing heldout-example-1", "other"]
        root = book.register_training_corpus(corpus)
        proof = make_leak_proof(
            eval_set_hash="evalhash123",
            leaked_examples=[examples[0]],
            corpus_items=corpus,
            training_corpus_root_hex=root,
            task="eval-task", prev="result-cairn", body="payloadhash", slot=SLOT + 2,
        )
        out = book.submit_leak_proof(bond["id"], proof, prover="verifier-1")
        self.assertTrue(out["slashed"])
        self.assertEqual(out["reason"], "leak_proof_valid")
        self.assertEqual(out["bond_atomic"], 2_000_000)
        self.assertEqual(out["burned_atomic"], 1_000_000)
        self.assertEqual(out["bounty_atomic"], 1_000_000)
        self.assertEqual(out["bounty_atomic"] + out["burned_atomic"], 2_000_000)
        self.assertEqual(book.escrow_atomic, 0)
        self.assertEqual(book.burned_atomic, 1_000_000)
        self.assertEqual(book.bounty_paid_atomic, 1_000_000)

    def test_invalid_proofs_do_not_slash(self):
        book, bond, examples = self.setup_bond()
        corpus = ["public item", "training item containing heldout-example-1"]
        root = book.register_training_corpus(corpus)
        make = lambda **kw: make_leak_proof(**{
            "eval_set_hash": "evalhash123",
            "leaked_examples": [examples[0]],
            "corpus_items": corpus,
            "training_corpus_root_hex": root,
            **kw,
        })
        cases = []
        cases.append(("eval_set_hash_mismatch", make(eval_set_hash="wrong")))
        cases.append(("unknown_training_corpus_root", make(training_corpus_root_hex="f" * 64)))
        cases.append(("leaked_hash_not_in_eval_set", make(leaked_examples=["not-in-eval"])))
        diff_corpus = ["nothing leaked here"]
        cases.append(("corpus_commitment_mismatch", make(corpus_items=diff_corpus)))
        # corpus commitment valid but does not include the leaked example
        other_root = book.register_training_corpus(diff_corpus)
        cases.append(("leaked_example_not_in_training_corpus",
                      make(corpus_items=diff_corpus, training_corpus_root_hex=other_root)))
        # wrong retract cairn kind
        p_kind = make()
        p_kind["retractCairn"]["kind"] = "result"
        cases.append(("retract_cairn_kind_invalid", p_kind))
        # missing retract
        p_miss = make()
        del p_miss["retractCairn"]
        cases.append(("missing_retract_cairn", p_miss))
        # missing leaked examples
        cases.append(("missing_leaked_examples", make(leaked_examples=[])))
        for expected_reason, proof in cases:
            out = book.submit_leak_proof(bond["id"], proof, prover="verifier")
            self.assertFalse(out["slashed"], f"proof should not slash: {expected_reason}")
            self.assertEqual(out["reason"], expected_reason)
            self.assertEqual(book.escrow_atomic, 2_000_000)
            self.assertEqual(book.burned_atomic, 0)
        # bond still bonded after all invalid attempts
        self.assertEqual(book.bonds[bond["id"]]["status"], "bonded")

    def test_cannot_slash_twice(self):
        book, bond, examples = self.setup_bond()
        corpus = ["x " + examples[0]]
        root = book.register_training_corpus(corpus)
        proof = make_leak_proof(
            eval_set_hash="evalhash123", leaked_examples=[examples[0]],
            corpus_items=corpus, training_corpus_root_hex=root,
        )
        self.assertTrue(book.submit_leak_proof(bond["id"], proof, prover="v")["slashed"])
        second = book.submit_leak_proof(bond["id"], proof, prover="v")
        self.assertFalse(second["slashed"])
        self.assertEqual(second["reason"], "bond_slashed")

    def test_unknown_bond_and_unregistered_corpus(self):
        book = EvalBondBook()
        self.assertEqual(book.submit_leak_proof("nope", {})["reason"], "unknown_bond")
        bond = book.post_bond("c", eval_set_hash="h", eval_examples=["e"], amount_atomic=10, slot=1)
        proof = make_leak_proof(
            eval_set_hash="h", leaked_examples=["e"],
            corpus_items=["e"], training_corpus_root_hex=training_corpus_root(["e"]),
        )
        out = book.submit_leak_proof(bond["id"], proof)
        self.assertFalse(out["slashed"])
        self.assertEqual(out["reason"], "unknown_training_corpus_root")


class TestPriorityLaneAndRouting(unittest.TestCase):
    MANIFEST = ["exp-a", "exp-b", "exp-c"]

    def calls(self):
        return [
            {"id": "u1", "slot": SLOT, "prompt": "p1", "seed": 7, "manifest": self.MANIFEST,
             "asset": "USDC", "priceUsd": 0.10},
            {"id": "h1", "slot": SLOT, "prompt": "p1", "seed": 7, "manifest": self.MANIFEST,
             "asset": "HOLOIO", "priceUsd": 0.10},
            {"id": "u2", "slot": SLOT, "prompt": "p2", "seed": 7, "manifest": self.MANIFEST,
             "asset": "USDC", "priceUsd": 0.10},
            {"id": "h2", "slot": SLOT, "prompt": "p2", "seed": 7, "manifest": self.MANIFEST,
             "asset": "HOLOIO", "priceUsd": 0.10},
        ]

    def test_priority_changes_queue_order_only(self):
        res = priority_lane_order(self.calls())
        self.assertTrue(res["routeUnchanged"])
        self.assertEqual(res["routes"], res["baselineRoutes"])
        # HOLOIO payers first at equal price, stable within lane
        self.assertEqual(res["order"], ["h1", "h2", "u1", "u2"])
        self.assertEqual(res["baselineOrder"], ["u1", "h1", "u2", "h2"])
        # identical request inputs always map to the same route
        self.assertEqual(res["routes"]["h1"], res["routes"]["u1"])
        self.assertEqual(res["routes"]["h2"], res["routes"]["u2"])
        self.assertEqual(res["lane"]["h1"], "priority")
        self.assertEqual(res["lane"]["u1"], "standard")

    def test_route_is_pure_function_without_payment_asset(self):
        r1 = deterministic_route(SLOT, "hello", 42, self.MANIFEST)
        r2 = deterministic_route(SLOT, "hello", 42, self.MANIFEST)
        self.assertEqual(r1, r2)
        self.assertEqual(r1["expert"], r2["expert"])
        self.assertNotEqual(deterministic_route(SLOT, "different", 42, self.MANIFEST)["routeHash"], r1["routeHash"])
        # route hash does not change if asset changes (function has no asset arg)
        calls = self.calls()
        calls[0]["asset"] = "USDC"
        calls[1]["asset"] = "HOLOIO"
        a = priority_lane_order(calls)["routes"]["u1"]
        calls[0]["asset"] = "HOLOIO"
        calls[1]["asset"] = "USDC"
        b = priority_lane_order(calls)["routes"]["u1"]
        self.assertEqual(a, b)

    def test_route_override_rejected(self):
        calls = self.calls()
        calls[0]["routeOverride"] = "exp-a"
        with self.assertRaises(RouteLockError):
            priority_lane_order(calls)
        calls = self.calls()
        calls[0]["forceExpert"] = "exp-a"
        with self.assertRaises(RouteLockError):
            priority_lane_order(calls)
        calls = self.calls()
        calls[0]["use"] = "buy_routing_weight"
        with self.assertRaises(ForbiddenUseError):
            priority_lane_order(calls)


class TestForbiddenUses(unittest.TestCase):
    def test_all_forbidden_uses_rejected(self):
        expected = {"buy_routing_weight", "buy_trust", "buy_canonical_status", "buy_audit_exemption"}
        self.assertEqual(set(FORBIDDEN_USES), expected)
        for use in expected:
            res = evaluate_use(use)
            self.assertFalse(res["allowed"])
            self.assertTrue(res["rejected"])
            self.assertEqual(res["category"], "forbidden_excluded_use")
            with self.assertRaises(ForbiddenUseError):
                assert_use_allowed(use)
            buy = purchase_use(use, amount_atomic=10_000_000)
            self.assertFalse(buy["purchased"])
            self.assertTrue(buy["rejected"])
            self.assertEqual(buy["spent_atomic"], 0)
            self.assertEqual(buy["refund_atomic"], 10_000_000)

    def test_aliases_also_rejected(self):
        for alias in ("routing_weight", "buy_route", "trust", "canonical", "canonical_status", "audit_exemption"):
            res = evaluate_use(alias)
            self.assertFalse(res["allowed"], alias)
            self.assertTrue(res["rejected"], alias)

    def test_allowed_uses_accepted(self):
        for use in ALLOWED_USES:
            res = evaluate_use(use)
            self.assertTrue(res["allowed"], use)
            self.assertFalse(res["rejected"], use)
            self.assertEqual(assert_use_allowed(use)["purpose"], use)
        # priority lane explicitly queue-only
        self.assertIn("never a different route", ALLOWED_USES["priority_lane"])

    def test_unknown_use_rejected(self):
        res = evaluate_use("mystery_purchase")
        self.assertFalse(res["allowed"])
        self.assertEqual(res["category"], "unknown_use")


class TestParamsAndPatchTruth(unittest.TestCase):
    def test_defaults_match_spec(self):
        self.assertEqual(DEFAULT_DISCOUNT, 0.20)
        self.assertEqual(DISCOUNT_MIN, 0.0)
        self.assertEqual(DISCOUNT_MAX, 0.40)
        self.assertEqual(DEVIATION_THRESHOLD, 0.15)
        self.assertEqual(VAULT_SHARE, 0.50)
        self.assertEqual(BURN_SHARE, 0.50)
        self.assertEqual(BETA, 0.50)
        self.assertEqual(PHI, 0.20)
        self.assertEqual(TWAP_DAYS, 7)
        self.assertEqual(DEV_HOURS, 1)
        self.assertEqual(VAULT_SHARE + BURN_SHARE, 1.0)

    def test_patch_proposal_truthful_and_unapplied(self):
        p = patch_proposal()
        self.assertEqual(p["status"], "PROPOSED_NOT_APPLIED")
        self.assertFalse(p["honesty"]["coin_minted"])
        self.assertFalse(p["honesty"]["remote_modified"])
        self.assertEqual(p["honesty"]["payai_arbitrary_spl_mint"], "UNCONFIRMED")
        self.assertEqual(p["honesty"]["payai_token_2022"], "UNCONFIRMED")
        self.assertIn("USDC only", p["honesty"]["launch_rail"])
        targets = " ".join(t["service"] for t in p["targets"]).lower()
        self.assertIn("holo-gw", targets)
        self.assertIn("aichat", targets)
        for t in p["targets"]:
            self.assertEqual(t["env"]["HOLOIO_X402_ENABLED"], "0 (default off)")
            self.assertIn("USDC", " ".join(t["change"]))
        joined = " ".join(p["pre_ship_confirmation"]).lower()
        self.assertIn("payai", joined)
        self.assertIn("token-2022", joined)
        self.assertIn("gate 1", joined)
        self.assertNotIn("token exists", str(p).lower())


if __name__ == "__main__":
    unittest.main()
