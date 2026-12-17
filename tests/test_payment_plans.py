import unittest
from swarm import payment_plans as pp


class PaymentPlansTest(unittest.TestCase):
    def test_split_20_20_60(self):
        s = pp.compute_split(1.0)
        self.assertEqual((s.paid_usd, s.burn_usd, s.verified_usd, s.experts_usd, s.operator_usd), (1.0, 0.2, 0.15, 0.5, 0.15))
        self.assertEqual(s.burn_bps, 2000)

    def test_holoio_discount_scales_collected_split(self):
        s = pp.compute_split(1.0, pay_with_holoio=True)
        self.assertEqual((s.paid_usd, s.discount_usd), (0.8, 0.2))
        self.assertAlmostEqual(s.burn_usd, 0.16)
        self.assertAlmostEqual(s.verified_usd, 0.12)
        self.assertAlmostEqual(s.experts_usd, 0.4)
        self.assertAlmostEqual(s.operator_usd, 0.12)

    def test_every_plan_and_rail_triggers_burn(self):
        for plan in pp.PLANS:
            for rail in pp.RAILS:
                q = pp.quote(plan["id"], rail["id"], 0.01)
                self.assertEqual(q["split"]["burn_usd"], 0.002)
                self.assertEqual(q["split"]["verified_usd"], 0.0015)
                self.assertEqual(q["split"]["experts_usd"], 0.005)
                self.assertEqual(q["split"]["operator_usd"], 0.0015)
                self.assertIn(pp.BURN_ASSET, q["burn_asset"])
                self.assertIn("never equals trust", q["verification_effect"])

    def test_x402_upto_burns_on_actual_not_max(self):
        q = pp.settle_x402_upto(0.10, 0.02)
        self.assertEqual(q["authorized_usd"], 0.10)
        self.assertEqual(q["released_usd"], 0.08)
        self.assertAlmostEqual(q["split"]["burn_usd"], 0.004)
        self.assertEqual(q["burn_basis"], "actual_usage")
        with self.assertRaises(ValueError):
            pp.settle_x402_upto(0.10, 0.11)

    def test_mrr_arr_invoice_burn(self):
        m = pp.subscription_invoice("pro_monthly", 49.0, "stripe_card")
        self.assertEqual(m["mrr_usd"], 49.0)
        self.assertEqual(m["arr_usd"], 588.0)
        self.assertAlmostEqual(m["split"]["burn_usd"], 9.8)
        a = pp.subscription_invoice("annual", 490.0, "stripe_crypto")
        self.assertEqual(a["arr_usd"], 490.0)
        self.assertAlmostEqual(a["split"]["burn_usd"], 98.0)
        with self.assertRaises(ValueError):
            pp.subscription_invoice("payg", 10.0, "stripe_card")

    def test_index_includes_all_required_rails_and_adapters(self):
        c = pp.catalog()
        rails = {r["id"] for r in c["rails"]}
        for need in ("x402_exact", "x402_upto", "prepay_credits", "stripe_card", "stripe_crypto", "wallet_adapter", "issuer_stable"):
            self.assertIn(need, rails)
        plans = {p["id"] for p in c["plans"]}
        for need in ("payg", "prepay", "pro_monthly", "annual", "enterprise"):
            self.assertIn(need, plans)
        self.assertEqual(c["token"]["mint"], "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump")
        self.assertEqual(c["token"]["name"], "HoloWire")
        self.assertEqual(c["token"]["symbol"], "WIRE")
        self.assertEqual(c["creator_fee_split"]["vault_bps"], 9000)
        self.assertEqual(c["creator_fee_split"]["operator_bps"], 1000)
        self.assertEqual(c["creator_fee_split"]["vault_address"], "iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD")
        adapters = {a["id"] for a in c["settlement_adapters"]}
        for need in ("payai", "relay_link", "debridge", "stripe"):
            self.assertIn(need, adapters)


if __name__ == "__main__":
    unittest.main()
