"""Tests for the real signed hr1 X-Holo-Receipt codec (w41_real_receipt)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import unittest

from swarm.real_receipt import (
    F_VERSION,
    HEADER_NAME,
    MAX_HEADER_BYTES,
    OPTIONAL_FIELDS,
    RECEIPT_VERSION,
    MockRealIssuer,
    ReceiptError,
    ReceiptSigner,
    ReplayError,
    TrustLedger,
    attach_verification,
    canonical_bytes,
    canonical_json,
    decode_receipt,
    encode_receipt,
    inspect_header,
    looks_like_temp_header,
    make_receipt,
    make_receipt_for_bytes,
    parse_header,
    replay_check,
    replay_receipt,
    sha256_hex,
    training_eligible,
    validate_receipt,
    verification_is_valid,
    verify_header_mac,
)

KEY = bytes.fromhex("00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff")
KEY_ID = "holo-gw"
SIGNER = ReceiptSigner(KEY, KEY_ID)
SLOT = 350_000_123
FINALIZED_SLOT = 350_000_456
BODY_BYTES = b'{"jsonrpc":"2.0","id":1,"result":350000123}'
BODY_SHA = hashlib.sha256(BODY_BYTES).hexdigest()


def base_receipt(**overrides):
    fields = dict(
        kind="inference",
        receipt_id="call-0001",
        slot=SLOT,
        body=BODY_SHA,
        f=F_VERSION,
        payment=None,
        verification={"status": "unverified", "ref": None},
    )
    fields.update(overrides)
    return make_receipt(**fields)


def unsigned_header(receipt: dict, key: bytes = KEY, key_id: str = KEY_ID, sort_keys: bool = False) -> str:
    payload = json.dumps(receipt, sort_keys=sort_keys, separators=(",", ":")).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    signing_input = f"hr1.{key_id}.{payload_b64}"
    mac = hmac.new(key, signing_input.encode("ascii"), hashlib.sha256).digest()
    mac_b64 = base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")
    return f"{signing_input}.{mac_b64}"


class SchemaAndCodecTests(unittest.TestCase):
    def test_canonical_json_matches_w20(self):
        a = {"b": 1, "a": {"z": [3, 2, 1], "y": "é"}}
        b = {"a": {"y": "é", "z": [3, 2, 1]}, "b": 1}
        self.assertEqual(canonical_json(a), canonical_json(b))
        self.assertEqual(canonical_json(a), '{"a":{"y":"é","z":[3,2,1]},"b":1}')
        self.assertEqual(canonical_bytes(a), canonical_json(a).encode("utf-8"))

    def test_w20_schema_exact_and_optional_extensions(self):
        inf = base_receipt(kind="inference")
        rpc = base_receipt(kind="rpc", receipt_id="rpc-0001")
        required = {"v", "kind", "id", "slot", "f", "body", "payment", "verification"}
        self.assertEqual(set(inf), required)
        self.assertEqual(set(rpc), required)
        for receipt in (inf, rpc):
            validate_receipt(receipt)
            validate_receipt(receipt, strict_w20=True)
            header = SIGNER.encode(receipt)
            self.assertEqual(header.count("."), 3)
            self.assertTrue(header.startswith(f"hr1.{KEY_ID}."))
            self.assertTrue(header.isascii())
            self.assertLessEqual(len(header.encode("ascii")), MAX_HEADER_BYTES)
            self.assertEqual(SIGNER.decode(header), receipt)
            self.assertEqual(decode_receipt(header, KEY), receipt)
            self.assertEqual(decode_receipt(header, {KEY_ID: KEY}), receipt)
            self.assertEqual(encode_receipt(receipt, KEY, KEY_ID), header)
            self.assertEqual(parse_header(header), receipt)

        optional = base_receipt(
            manifest="sha256:" + "ab" * 32,
            manifest_sha256="cd" * 32,
            manifest_hash="ef" * 32,
            seed="0000000000000000000000000000000000000000000000000000000000000001",
            trace_root="12" * 32,
        )
        self.assertTrue(set(OPTIONAL_FIELDS) <= set(optional))
        validate_receipt(optional)
        with self.assertRaises(ReceiptError):
            validate_receipt(optional, strict_w20=True)
        header = SIGNER.encode(optional)
        self.assertLessEqual(len(header.encode("ascii")), MAX_HEADER_BYTES)
        self.assertEqual(SIGNER.decode(header), optional)

    def test_payment_shapes_free_micro_pow_x402_and_null(self):
        pow_payment = {"method": "micro_pow", "challenge": "ab" * 32, "nonce": 42, "bits": 8}
        x402_payment = {
            "method": "x402",
            "tx": "mocktx-0001",
            "payer": "0xpayer",
            "amount": "1000",
            "resource": "/rpc",
        }
        for payment in (None, {"method": "free"}, pow_payment, x402_payment):
            receipt = base_receipt(payment=payment)
            self.assertEqual(receipt["payment"], payment)
            self.assertEqual(SIGNER.decode(SIGNER.encode(receipt))["payment"], payment)
            self.assertEqual(receipt["verification"], {"status": "unverified", "ref": None})

    def test_schema_rejects_bad_fields_payment_verification_and_unknown_extra(self):
        good = base_receipt()
        bad_cases = [
            {**good, "v": "holo/receipt/2"},
            {**good, "kind": "other"},
            {**good, "slot": -1},
            {**good, "slot": True},
            {**good, "slot": "1"},
            {**good, "f": "v1"},
            {**good, "f": "holo-f/x"},
            {**good, "body": "zz" * 32},
            {**good, "body": "ab" * 31},
            {**good, "id": ""},
            {**good, "payment": {"method": "cash"}},
            {**good, "payment": {"method": "free", "extra": 1}},
            {**good, "payment": {"method": "free", "truth": "verified"}},
            {**good, "payment": {"method": "micro_pow", "challenge": "zz" * 32, "nonce": 1, "bits": 8}},
            {**good, "payment": {"method": "micro_pow", "challenge": "ab" * 32, "nonce": -1, "bits": 8}},
            {**good, "payment": {"method": "x402", "tx": "t", "payer": "p", "amount": "ten", "resource": "/rpc"}},
            {**good, "payment": {"method": "x402", "tx": "t", "payer": "p", "amount": "10"}},
            {**good, "verification": {"status": "verified", "ref": None}},
            {**good, "verification": {"status": "unverified", "ref": "x"}},
            {**good, "verification": {"status": "bogus", "ref": None}},
            {**good, "verification": {"status": "pending"}},
            {k: v for k, v in good.items() if k != "payment"},
            {**good, "extra": 1},
            {**good, "manifest_sha256": "nothex"},
            {**good, "trace_root": "AB" * 32},
            {**good, "seed": True},
            {**good, "manifest": []},
        ]
        for bad in bad_cases:
            with self.assertRaises(ReceiptError, msg=repr(bad)):
                validate_receipt(bad)

    def test_tamper_wrong_key_noncanonical_and_temp_header_rejected(self):
        receipt = base_receipt()
        header = SIGNER.encode(receipt)
        prefix, kid, payload_b64, mac_b64 = header.split(".")

        other = base_receipt(receipt_id="call-9999")
        other_b64 = base64.urlsafe_b64encode(canonical_bytes(other)).rstrip(b"=").decode()
        with self.assertRaises(ReceiptError):
            SIGNER.decode(f"{prefix}.{kid}.{other_b64}.{mac_b64}")

        bad_mac = ("A" if mac_b64[0] != "A" else "B") + mac_b64[1:]
        with self.assertRaises(ReceiptError):
            SIGNER.decode(f"{prefix}.{kid}.{payload_b64}.{bad_mac}")

        with self.assertRaises(ReceiptError):
            decode_receipt(header, b"another-key-0123456789")
        with self.assertRaises(ReceiptError):
            decode_receipt(header, {"other-node": KEY})
        self.assertEqual(decode_receipt(header, KEY), receipt)

        # malicious / malformed envelopes
        for bad in [
            "holoio.v1.1797470536267.090037fd",
            "holoio.v1.1797470536267.1.aa",
            "hr2.node-w20.aa.bb",
            "hr1.node-w20.only-three",
            "hr1.node-w20.!!!.bb",
            header + "\n",
            " " + header,
            "hr1.bad child.aa.bb",
            header + ".extra",
        ]:
            with self.assertRaises(ReceiptError, msg=bad):
                SIGNER.decode(bad)
        self.assertTrue(looks_like_temp_header("holoio.v1.1797470536267.090037fd"))
        self.assertFalse(looks_like_temp_header(header))

        # correctly-MACed but non-canonical JSON must be rejected
        raw_bad_order = {k: receipt[k] for k in reversed(list(receipt))}
        with self.assertRaises(ReceiptError):
            SIGNER.decode(unsigned_header(raw_bad_order))
        # unknown schema version even if MAC covers it
        with self.assertRaises(ReceiptError):
            SIGNER.decode(unsigned_header({**receipt, "v": "holo/receipt/9"}, sort_keys=True))
        # unknown extra even if MAC covers it
        with self.assertRaises(ReceiptError):
            SIGNER.decode(unsigned_header({**receipt, "extra": 1}, sort_keys=True))

    def test_inspect_and_verify_mac_helpers(self):
        receipt = base_receipt(payment={"method": "free"})
        header = SIGNER.encode(receipt)
        info = inspect_header(header)
        self.assertEqual(info["key_id"], KEY_ID)
        self.assertEqual(info["receipt"], receipt)
        self.assertTrue(info["canonical"])
        self.assertEqual(info["mac_len"], 32)
        self.assertLessEqual(info["header_bytes"], MAX_HEADER_BYTES)
        ok, kid, err = verify_header_mac(header, KEY)
        self.assertTrue(ok)
        self.assertEqual(kid, KEY_ID)
        self.assertIsNone(err)
        ok2, _, err2 = verify_header_mac(header, b"wrong-key-0123456789")
        self.assertFalse(ok2)
        self.assertIn("MAC", err2 or "")
        ok3, _, _ = verify_header_mac("holoio.v1.1.2.ab", KEY)
        self.assertFalse(ok3)

    def test_signer_key_validation(self):
        with self.assertRaises(ReceiptError):
            ReceiptSigner(b"short", "node")
        with self.assertRaises(ReceiptError):
            ReceiptSigner(KEY, "bad key id")
        with self.assertRaises(ReceiptError):
            ReceiptSigner(KEY, "node.1")

    def test_header_size_le_1024_for_realistic_payloads(self):
        cases = [
            base_receipt(),
            base_receipt(payment={"method": "free"}),
            base_receipt(
                payment={"method": "micro_pow", "challenge": "ab" * 32, "nonce": 123456, "bits": 16}
            ),
            base_receipt(
                payment={
                    "method": "x402",
                    "tx": "a" * 64,
                    "payer": "b" * 44,
                    "amount": "999999999999",
                    "resource": "/holoio/v1/run",
                },
                verification={"status": "verified", "ref": "verify:" + "c" * 64},
            ),
            base_receipt(
                manifest_sha256="ab" * 32,
                seed="cd" * 32,
                trace_root="ef" * 32,
            ),
        ]
        for receipt in cases:
            header = SIGNER.encode(receipt)
            self.assertLessEqual(len(header.encode("ascii")), MAX_HEADER_BYTES)
            self.assertEqual(SIGNER.decode(header), receipt)


class ReplayTests(unittest.TestCase):
    def test_replay_ok_checks_body_fields_slot_f_and_mac(self):
        receipt = make_receipt_for_bytes(
            kind="rpc",
            receipt_id="rpc-0001",
            slot=SLOT,
            response_bytes=BODY_BYTES,
            payment={"method": "free"},
        )
        header = SIGNER.encode(receipt)
        result = replay_check(
            header, KEY, BODY_BYTES, expected_kind="rpc", expected_slot=SLOT, expected_f=F_VERSION
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["recomputed_body"], BODY_SHA)
        self.assertTrue(all(result["checks"].values()))
        self.assertEqual(replay_receipt(header, KEY, BODY_BYTES, expected_kind="rpc"), receipt)

    def test_replay_rejects_mismatched_body_slot_f_kind_and_tamper(self):
        receipt = make_receipt_for_bytes(kind="inference", receipt_id="call-1", slot=SLOT, response_bytes=BODY_BYTES)
        header = SIGNER.encode(receipt)

        mismatches = [
            (dict(response_bytes=b"different response bytes"), "body_hash_matches"),
            (dict(expected_slot=SLOT + 1), "slot_ok"),
            (dict(expected_f="holo-f/2"), "f_ok"),
            (dict(expected_kind="rpc"), "kind_ok"),
        ]
        for kwargs, failed_check in mismatches:
            args = dict(
                header_value=header,
                keys=KEY,
                response_bytes=kwargs.pop("response_bytes", BODY_BYTES),
            )
            result = replay_check(**args, **kwargs)
            self.assertFalse(result["ok"], (kwargs, result))
            self.assertFalse(result["checks"][failed_check], (kwargs, result))
            with self.assertRaises(ReplayError):
                replay_receipt(**args, **kwargs)

        # tampered header (change first MAC char so decoded MAC bytes differ) fails decode/MAC
        prefix, kid, payload_b64, mac_b64 = header.split(".")
        bad_mac = ("A" if mac_b64[0] != "A" else "B") + mac_b64[1:]
        bad = ".".join([prefix, kid, payload_b64, bad_mac])
        res = replay_check(bad, KEY, BODY_BYTES)
        self.assertFalse(res["ok"])
        self.assertFalse(res["checks"]["header_decodes"])

        # timestamp+random stub fails decode as NOT a receipt
        stub = replay_check("holoio.v1.1797470536267.090037fd", KEY, BODY_BYTES)
        self.assertFalse(stub["ok"])
        self.assertIn("NOT a receipt", stub["error"] or "")

        # slot max bound / min bound
        self.assertFalse(replay_check(header, KEY, BODY_BYTES, max_slot=SLOT - 1)["ok"])
        self.assertFalse(replay_check(header, KEY, BODY_BYTES, min_slot=SLOT + 1)["ok"])
        self.assertTrue(replay_check(header, KEY, BODY_BYTES, min_slot=SLOT, max_slot=SLOT)["ok"])


class MockIssuerAndTrustTests(unittest.TestCase):
    def test_mock_aichat_and_holo_gw_issue_real_receipts(self):
        aichat = MockRealIssuer(SIGNER, lambda: SLOT, kind="inference")
        models = aichat.models({"holoio": {"slot": SLOT}})
        self.assertEqual(models.status, 200)
        self.assertEqual(models.header_value.count("."), 3)
        self.assertLessEqual(len(models.header_value.encode()), MAX_HEADER_BYTES)
        self.assertEqual(models.receipt["body"], sha256_hex(models.body))
        self.assertTrue(
            replay_check(
                models.header_value,
                KEY,
                models.body,
                expected_kind="inference",
                expected_slot=SLOT,
                expected_f=F_VERSION,
            )["ok"]
        )

        gw = MockRealIssuer(SIGNER, SLOT, kind="rpc")
        rpc = gw.rpc(SLOT, payment={"method": "free"})
        self.assertEqual(rpc.receipt["kind"], "rpc")
        self.assertEqual(rpc.receipt["body"], rpc.body_sha256)
        self.assertEqual(rpc.receipt["payment"], {"method": "free"})
        self.assertTrue(
            replay_check(rpc.header_value, {KEY_ID: KEY}, rpc.body, expected_kind="rpc", expected_slot=SLOT)[
                "ok"
            ]
        )

    def test_payment_never_affects_verification_or_trust(self):
        issuer = MockRealIssuer(SIGNER, SLOT, kind="inference")
        free = issuer.emit(BODY_BYTES, payment={"method": "free"}).receipt
        x402 = issuer.emit(
            BODY_BYTES,
            payment={
                "method": "x402",
                "tx": "tx-1",
                "payer": "payer-1",
                "amount": "999999",
                "resource": "/v1/models",
            },
        ).receipt
        pow_paid = issuer.emit(
            BODY_BYTES,
            payment={"method": "micro_pow", "challenge": "ab" * 32, "nonce": 7, "bits": 8},
        ).receipt
        self.assertEqual(free["verification"], x402["verification"])
        self.assertEqual(free["verification"], pow_paid["verification"])
        self.assertEqual(free["body"], x402["body"])
        self.assertEqual(free["slot"], x402["slot"])

        # unverified paid or free -> 0 delta, never training
        ledger_free = TrustLedger(alpha=0.5)
        ledger_paid = TrustLedger(alpha=0.5)
        self.assertEqual(ledger_free.observe(free, expert="e"), 0.0)
        self.assertEqual(ledger_paid.observe(x402, expert="e"), 0.0)
        self.assertEqual(ledger_free.training, [])
        self.assertEqual(ledger_paid.training, [])

        # identical independent verification -> identical trust delta/training
        ref = f"verify:ftl-sim:slot:{SLOT}"
        free_v = attach_verification(free, "verified", ref)
        paid_v = attach_verification(x402, "verified", ref)
        self.assertEqual(free_v["payment"], {"method": "free"})
        self.assertEqual(paid_v["payment"]["method"], "x402")
        d_free = ledger_free.observe(free_v, expert="e")
        d_paid = ledger_paid.observe(paid_v, expert="e")
        self.assertAlmostEqual(d_free, d_paid, places=15)
        self.assertAlmostEqual(ledger_free.current("e"), ledger_paid.current("e"), places=15)
        self.assertEqual(len(ledger_free.training), len(ledger_paid.training))
        self.assertTrue(training_eligible(free_v))
        self.assertTrue(training_eligible(paid_v))
        self.assertTrue(verification_is_valid(paid_v))

        # paid-but-wrong lowers trust / rejected, never training
        wrong_ledger = TrustLedger(alpha=0.5, initial=0.8)
        paid_wrong = attach_verification(x402, "failed", "verify:ftl-sim:mismatch")
        delta = wrong_ledger.observe(paid_wrong, expert="e")
        self.assertLess(delta, 0.0)
        self.assertEqual(wrong_ledger.training, [])
        self.assertEqual(wrong_ledger.rejected[-1]["reason"], "paid_but_wrong")
        self.assertFalse(training_eligible(paid_wrong))

    def test_header_size_check_rejects_oversized_header(self):
        # id max 128 + manifest <=512 may exceed 1024 when encoded; encode must reject
        receipt = base_receipt(
            receipt_id="x" * 128,
            payment={
                "method": "x402",
                "tx": "t" * 100,
                "payer": "p" * 100,
                "amount": "9" * 18,
                "resource": "/" + "r" * 100,
            },
            manifest={"note": "y" * 400},
        )
        with self.assertRaises(ReceiptError):
            SIGNER.encode(receipt)


class ProbeTests(unittest.TestCase):
    def test_probe_endpoint_accepts_real_receipt_and_rejects_temp_and_mismatch(self):
        import hashlib
        from unittest import mock
        from scripts import verify_real_receipt as probe

        body = b'{"object":"list","data":[]}'
        receipt = make_receipt_for_bytes(
            kind="inference", receipt_id="models-1", slot=FINALIZED_SLOT, response_bytes=body
        )
        header = SIGNER.encode(receipt)
        good_fetch = {
            "url": "https://aichat.fyi/v1/models",
            "reachable": True,
            "http": 200,
            "headers": {"x-holo-receipt": header},
            "body": body,
            "body_sha256": hashlib.sha256(body).hexdigest(),
            "error": None,
        }
        with mock.patch.object(probe, "_fetch", return_value=good_fetch):
            rec = probe._probe_endpoint(
                "https://aichat.fyi/v1/models", "inference", {KEY_ID: KEY}, None, None
            )
        self.assertTrue(rec["ok"], rec)
        self.assertTrue(rec["mac_verified"])
        self.assertTrue(rec["replay"]["matches_receipt_body"])

        # replay mismatch (body changes on second fetch, e.g. dynamic created field)
        bad_replay = dict(good_fetch)
        bad_replay["body_sha256"] = hashlib.sha256(b"changed").hexdigest()
        with mock.patch.object(probe, "_fetch", side_effect=[good_fetch, bad_replay]):
            rec2 = probe._probe_endpoint(
                "https://aichat.fyi/v1/models", "inference", {KEY_ID: KEY}, None, None
            )
        self.assertFalse(rec2["ok"])
        self.assertFalse(rec2["replay"]["matches_receipt_body"])

        # temporary timestamp+random header is explicitly failed
        temp_fetch = dict(good_fetch)
        temp_fetch["headers"] = {"x-holo-receipt": "holoio.v1.1797470536267.090037fd"}
        with mock.patch.object(probe, "_fetch", return_value=temp_fetch):
            rec3 = probe._probe_endpoint(
                "https://aichat.fyi/v1/models", "inference", {KEY_ID: KEY}, None, None
            )
        self.assertFalse(rec3["ok"])
        self.assertTrue(rec3["temp_timestamp_random_header"])
        self.assertIn("NOT a receipt", rec3["error"] or "")


if __name__ == "__main__":
    unittest.main()
