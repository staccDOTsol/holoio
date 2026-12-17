import base64, hashlib, json, unittest
from scripts.rebuild_gates import decode_hr1_receipt

def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")

class TestRealReceiptValidation(unittest.TestCase):
    def test_rejects_temporary_timestamp_random_header(self):
        obj, err = decode_hr1_receipt("holoio.v1.1797470536267.090037fd")
        self.assertIsNone(obj)
        self.assertIn("not hr1", err)

    def test_accepts_canonical_hr1_with_three_fields(self):
        receipt = {
            "v": "holo/receipt/1", "kind": "inference", "id": "a" * 64,
            "slot": 350000123, "f": "holo-f/1", "body": "b" * 64,
            "payment": {"method": "free"},
            "verification": {"status": "unverified", "ref": None},
        }
        payload = json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
        hdr = "hr1.node1." + b64(payload) + "." + b64(b"m" * 32)
        obj, err = decode_hr1_receipt(hdr)
        self.assertIsNone(err)
        self.assertEqual(obj["slot"], 350000123)
        self.assertEqual(obj["verification"]["status"], "unverified")

    def test_rejects_noncanonical_json(self):
        receipt = {"v": "holo/receipt/1", "kind": "rpc", "id": "a" * 64, "slot": 1,
                   "f": "holo-f/1", "body": "c" * 64, "payment": None,
                   "verification": {"status": "unverified", "ref": None}}
        payload = json.dumps(receipt, sort_keys=False, indent=1).encode()
        hdr = "hr1.node1." + b64(payload) + "." + b64(b"m" * 32)
        obj, err = decode_hr1_receipt(hdr)
        self.assertIsNone(obj)
        self.assertIn("canonical", err)

    def test_rejects_missing_fields_or_bad_slot(self):
        receipt = {"v": "holo/receipt/1", "kind": "rpc", "id": "a" * 64,
                   "f": "holo-f/1", "body": "c" * 64, "payment": None,
                   "verification": {"status": "unverified", "ref": None}}
        payload = json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
        obj, err = decode_hr1_receipt("hr1.node1." + b64(payload) + "." + b64(b"m" * 32))
        self.assertIsNone(obj)
        self.assertIn("missing receipt fields", err)

if __name__ == "__main__":
    unittest.main()
