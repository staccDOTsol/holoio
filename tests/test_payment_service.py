import importlib, os, tempfile, unittest
from pathlib import Path


class PaymentServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["HOLOIO_PAYMENTS_DB"] = str(Path(self.tmp.name) / "p.db")
        os.environ["HOLOIO_BURN_RPC"] = ""
        import scripts.payment_service as ps
        self.ps = importlib.reload(ps)

    def tearDown(self):
        self.tmp.cleanup()

    def test_obligation_split_and_states(self):
        o = self.ps.create_obligation({"plan_id": "pro_monthly", "rail_id": "stripe_card", "amount_usd": 49, "rail_ref": "pi_test"})
        self.assertEqual(o["settlement_state"], "pending_burn")
        self.assertAlmostEqual(o["burn_usd"], 9.8)
        self.assertEqual(o["vault_address"], self.ps.VAULT_ADDRESS)
        self.assertEqual(o["burn_verified"], False)
        st, paid = self.ps.mark_paid(o["id"], "pi_test")
        self.assertEqual(st, 200)
        self.assertEqual(paid["settlement_state"], "paid_pending_burn")
        st, bad = self.ps.record_burn_proof(o["id"], "not-a-sig")
        self.assertEqual(st, 400)
        sig = "5" * 88
        st, proof = self.ps.record_burn_proof(o["id"], sig)
        self.assertEqual(st, 200)
        self.assertEqual(proof["settlement_state"], "burn_proof_recorded")
        self.assertFalse(proof["burn_verified"])

    def test_burn_proof_requires_paid_and_valid_obligation(self):
        o = self.ps.create_obligation({"plan_id": "payg", "rail_id": "x402_upto", "amount_usd": 0.02})
        st, err = self.ps.record_burn_proof(o["id"], "5" * 88)
        self.assertEqual(st, 409)
        st, err = self.ps.record_burn_proof("obl_missing", "5" * 88)
        self.assertEqual(st, 404)

    def test_index_lists_rails_plans_and_ledger(self):
        idx = self.ps.index_payload()
        self.assertEqual(idx["service"], "holoio-payments/1")
        self.assertIn("stripe_card", {r["id"] for r in idx["rails"]})
        self.assertIn("annual", {p["id"] for p in idx["plans"]})
        self.assertEqual(idx["vault"]["address"], self.ps.VAULT_ADDRESS)
        self.assertFalse(idx["vault"]["private_key_here"])


if __name__ == "__main__":
    unittest.main()
