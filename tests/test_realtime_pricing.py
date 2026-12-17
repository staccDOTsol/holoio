import unittest
from swarm.realtime_pricing import (
    BPS, PriceCurve, RateScope, ScopedPricingProfile, add_use, best_value_choice,
    decay_factor_q32, decayed_bump_micro_usd, decayed_bump_bps, effective_price_micro_usd,
    price_micro_usd, pricing_trace, scope_surge_bps, scoped_use,
)

class TestPriceCurve(unittest.TestCase):
    def setUp(self):
        self.c = PriceCurve(floor_micro_usd=1000, base_micro_usd=2000, ceiling_micro_usd=10000,
                            bump_micro_usd=500, half_life_seconds=60)

    def test_base_bump_and_clamp(self):
        self.assertEqual(price_micro_usd(self.c, [], 0), 2000)
        ev = add_use((), 0)
        self.assertEqual(price_micro_usd(self.c, ev, 0), 2500)
        self.assertEqual(decayed_bump_micro_usd(self.c, ev, 0), 500)
        # lots of uses clamp at ceiling
        many = ()
        for i in range(100):
            many = add_use(many, 0)
        self.assertEqual(price_micro_usd(self.c, many, 0), 10000)

    def test_floor_clamp_for_low_operator_quote(self):
        c = PriceCurve(floor_micro_usd=3000, base_micro_usd=1500, ceiling_micro_usd=10000,
                       bump_micro_usd=100, half_life_seconds=60)
        self.assertEqual(price_micro_usd(c, [], 0), 3000)
        self.assertEqual(price_micro_usd(c, add_use((), 0), 0), 3000)

    def test_smooth_exponential_half_life(self):
        ev = add_use((), 0, units=2)
        self.assertEqual(price_micro_usd(self.c, ev, 0), 3000)
        # Half-life: bump halved after 60s, quartered after 120s
        p60 = price_micro_usd(self.c, ev, 60)
        p120 = price_micro_usd(self.c, ev, 120)
        self.assertAlmostEqual(p60, 2500, delta=2)
        self.assertAlmostEqual(p120, 2250, delta=2)
        # monotone smooth reduction, never below base
        vals = [price_micro_usd(self.c, ev, t) for t in (0, 15, 30, 60, 120, 300, 3600)]
        self.assertTrue(all(vals[i] >= vals[i+1] for i in range(len(vals)-1)))
        self.assertEqual(vals[-1], 2000)

    def test_deterministic_and_validated(self):
        ev = add_use(add_use((), 5), 10)
        self.assertEqual(price_micro_usd(self.c, ev, 20), price_micro_usd(self.c, tuple(reversed(ev)), 20))
        with self.assertRaises(ValueError):
            price_micro_usd(self.c, [(100, 1)], 50)
        with self.assertRaises(ValueError):
            PriceCurve(100, 50, 200, 10, 0)
        with self.assertRaises(ValueError):
            PriceCurve(100, 300, 200, 10, 60)
        with self.assertRaises(ValueError):
            add_use((), -1)

class TestScopedPricing(unittest.TestCase):
    def setUp(self):
        self.profile = ScopedPricingProfile(
            floor_micro_usd=100, base_micro_usd=1000, ceiling_micro_usd=50000,
            scopes={
                "global": RateScope(bump_bps=50, half_life_seconds=180, ceiling_bps=15000),
                "base": RateScope(bump_bps=100, half_life_seconds=120, ceiling_bps=20000),
                "variant": RateScope(bump_bps=300, half_life_seconds=60, ceiling_bps=30000),
                "node": RateScope(bump_bps=700, half_life_seconds=30, ceiling_bps=50000),
            },
        )

    def test_distinct_rates_per_scope(self):
        ev = scoped_use({}, ["global", "base", "variant", "node"], 0)
        tr = pricing_trace(self.profile, 1000, ev, 0)
        self.assertEqual(tr["scopes"]["global"]["surge_bps"], 10050)
        self.assertEqual(tr["scopes"]["base"]["surge_bps"], 10100)
        self.assertEqual(tr["scopes"]["variant"]["surge_bps"], 10300)
        self.assertEqual(tr["scopes"]["node"]["surge_bps"], 10700)
        # multiplicative raw: 1000 * 1.005 * 1.01 * 1.03 * 1.07
        expected = round(1000 * 1.005 * 1.01 * 1.03 * 1.07)
        self.assertAlmostEqual(tr["price_micro_usd"], expected, delta=2)
        self.assertTrue(tr["clamped_ceiling"] is False)

    def test_each_scope_decays_at_its_own_rate(self):
        ev = scoped_use({}, ["global", "base", "variant", "node"], 0)
        t30 = pricing_trace(self.profile, 1000, ev, 30)
        node30 = t30["scopes"]["node"]["decayed_bump_bps"]
        var30 = t30["scopes"]["variant"]["decayed_bump_bps"]
        base30 = t30["scopes"]["base"]["decayed_bump_bps"]
        self.assertAlmostEqual(node30, 350, delta=2)   # 30s half-life
        self.assertAlmostEqual(var30, 212, delta=2)    # 60s half-life
        self.assertAlmostEqual(base30, 84, delta=2)     # 120s half-life
        # global decays as a smaller fraction of its bump than base (slower half-life)
        t60 = pricing_trace(self.profile, 1000, ev, 60)
        g = t60["scopes"]["global"]; b = t60["scopes"]["base"]
        self.assertGreater(g["decayed_bump_bps"] / g["bump_bps"], b["decayed_bump_bps"] / b["bump_bps"])

    def test_clamps_and_trace(self):
        ev = {}
        for i in range(500):
            ev = scoped_use(ev, ["global", "variant", "node"], 0, units=1)
        tr = pricing_trace(self.profile, 5000, ev, 0)
        self.assertEqual(tr["price_micro_usd"], 50000)
        self.assertTrue(tr["clamped_ceiling"])
        low = pricing_trace(self.profile, 50, {}, 0)  # below floor 100
        self.assertEqual(low["price_micro_usd"], 100)
        self.assertTrue(low["clamped_floor"])

    def test_on_use_bump_multiplies_and_compounds(self):
        from swarm.realtime_pricing import scope_surge_bps, RateScope
        sc = RateScope(bump_bps=500, half_life_seconds=60, ceiling_bps=50000)
        ev = scoped_use(scoped_use({}, ["node"], 0), ["node"], 0)
        # two uses at same time: 1.05^2 = 1.1025 -> 11025 bps (compounding, not 11000)
        self.assertEqual(scope_surge_bps(sc, ev["node"], 0), 11025)
        ev3 = scoped_use(ev, ["node"], 0)
        # three uses: 1.05^3 = 1.157625 -> 11576 bps
        self.assertEqual(scope_surge_bps(sc, ev3["node"], 0), 11576)
        # after one half-life the excess above 1.0 halves: 1 + 0.1025/2 = 1.05125
        self.assertAlmostEqual(scope_surge_bps(sc, ev["node"], 60), 10513, delta=1)

    def test_different_base_variant_node_rates_and_monotone_decay(self):
        ev = scoped_use(scoped_use(scoped_use({}, ["global"], 0), ["base"], 5), ["node"], 10)
        p0 = effective_price_micro_usd(self.profile, 1000, ev, 10)
        p30 = effective_price_micro_usd(self.profile, 1000, ev, 30)
        p120 = effective_price_micro_usd(self.profile, 1000, ev, 120)
        p1000 = effective_price_micro_usd(self.profile, 1000, ev, 1000)
        self.assertGreater(p0, p30)
        self.assertGreater(p30, p120)
        self.assertEqual(p1000, 1000)

class TestBestValue(unittest.TestCase):
    def test_best_value_and_tiebreak(self):
        cands = [
            {"id": "a", "arrow_score": 0.8, "trust": 1.0, "price_micro_usd": 2000},
            {"id": "b", "arrow_score": 0.8, "trust": 1.0, "price_micro_usd": 1000},
            {"id": "c", "arrow_score": 0.99, "trust": 1.0, "price_micro_usd": 3000},
            {"id": "d", "arrow_score": 0.5, "trust": 1.0, "price_micro_usd": 500},
        ]
        self.assertEqual(best_value_choice(cands)["id"], "d")
        tie = [dict(cands[0], id="z"), dict(cands[0], id="a")]
        self.assertEqual(best_value_choice(tie)["id"], "a")
        with self.assertRaises(ValueError):
            best_value_choice([{"id": "x", "arrow_score": 1, "trust": 1, "price_micro_usd": 0}])

class TestSubCreditBilling(unittest.TestCase):
    def test_credit_micro_usd_conversion(self):
        from swarm.realtime_pricing import MICRO_USD_PER_CREDIT, credits_to_micro_usd, micro_usd_to_credits_str
        self.assertEqual(MICRO_USD_PER_CREDIT, 50)
        self.assertEqual(credits_to_micro_usd(20000), 1_000_000)
        self.assertEqual(micro_usd_to_credits_str(50), "1")
        self.assertEqual(micro_usd_to_credits_str(12), "0.24")
        self.assertEqual(micro_usd_to_credits_str(1), "0.02")
        self.assertEqual(micro_usd_to_credits_str(0), "0")
        self.assertEqual(micro_usd_to_credits_str(1234), "24.68")

    def test_exact_sub_credit_debit_no_round_up(self):
        from swarm.realtime_pricing import charge_quote_micro_usd, debit_micro_usd, micro_usd_to_credits_str
        # 12 micro-USD = 0.24 credits; no forced 1-credit rounding
        charge = charge_quote_micro_usd(1000, 12)
        self.assertEqual(charge, 12)
        self.assertEqual(micro_usd_to_credits_str(charge), "0.24")
        r = debit_micro_usd(1000, charge)
        self.assertTrue(r["ok"]); self.assertEqual(r["balance_after_micro_usd"], 988)
        self.assertEqual(r["charge_credits"], "0.24")
        # insufficient balance leaves balance unchanged
        r2 = debit_micro_usd(5, 12)
        self.assertFalse(r2["ok"]); self.assertEqual(r2["balance_after_micro_usd"], 5)
        # optional min/max charge bounds
        self.assertEqual(charge_quote_micro_usd(1000, 12, min_charge_micro_usd=50), 50)
        self.assertEqual(charge_quote_micro_usd(1000, 5000, max_charge_micro_usd=1000), 1000)
        with self.assertRaises(ValueError):
            debit_micro_usd(-1, 0)

if __name__ == "__main__":
    unittest.main()
