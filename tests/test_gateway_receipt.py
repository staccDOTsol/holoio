"""Tests for X-Holo-Receipt headers, manifest gateways and trust separation."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import unittest

from swarm.gateway_receipt import (
    F_VERSION,
    HEADER_NAME,
    MAX_HEADER_BYTES,
    RECEIPT_VERSION,
    ManifestError,
    MockAichatGateway,
    MockHoloGw,
    MockX402,
    PaymentError,
    ReceiptError,
    ReceiptSigner,
    TrustLedger,
    arrow_route_stub,
    attach_verification,
    canonical_bytes,
    canonical_experts,
    canonical_json,
    decode_receipt,
    encode_receipt,
    make_receipt,
    manifest_digest,
    micro_pow_challenge,
    sha256_hex,
    solve_micro_pow,
    training_eligible,
    validate_receipt,
    verification_is_valid,
)

KEY = b"w20-test-signing-key-0123456789"
SIGNER = ReceiptSigner(KEY, "node-w20")
SLOT = 350_000_123


def make_manifest(slot: int = SLOT, f: str = F_VERSION) -> dict:
    return {
        "slot": slot,
        "f": f,
        "experts": [
            {
                "id": "qwen-solana-v1",
                "adapter_hash": "sha256:" + "a1" * 32,
                "base_hash": "sha256:" + "b0" * 32,
                "parent": None,
                "domain": "solana-idl",
                "trust": 0.82,
                "canonical": True,
            },
            {
                "id": "qwen-solana-v2",
                "adapter_hash": "sha256:" + "a2" * 32,
                "base_hash": "sha256:" + "b0" * 32,
                "parent": "qwen-solana-v1",
                "domain": "solana-idl",
                "trust": 0.64,
                "canonical": True,
            },
            {
                "id": "qwen-ftl-v1",
                "adapter_hash": "sha256:" + "a3" * 32,
                "base_hash": "sha256:" + "b0" * 32,
                "parent": None,
                "domain": "ftl-dex",
                "trust": 0.75,
                "canonical": True,
            },
            {
                "id": "qwen-draft-v3",
                "adapter_hash": "sha256:" + "a4" * 32,
                "base_hash": "sha256:" + "b0" * 32,
                "parent": "qwen-solana-v2",
                "domain": "solana-idl",
                "trust": 0.99,
                "canonical": False,
            },
            {
                "id": "qwen-missing-hash",
                "adapter_hash": "",
                "base_hash": "sha256:" + "b0" * 32,
                "parent": None,
                "domain": "solana-idl",
                "trust": 0.50,
                "canonical": True,
            },
        ],
    }


def unsigned_header(receipt: dict, key: bytes = KEY, key_id: str = "node-w20") -> str:
    """Craft a header manually (used to test non-canonical/tamper rejection)."""
    payload_b64 = base64.urlsafe_b64encode(
        json.dumps(receipt, sort_keys=False, separators=(",", ":")).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    signing_input = f"hr1.{key_id}.{payload_b64}"
    mac = hmac.new(key, signing_input.encode("ascii"), hashlib.sha256).digest()
    mac_b64 = base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")
    return f"{signing_input}.{mac_b64}"


def base_receipt(**overrides) -> dict:
    fields = dict(
        kind="inference",
        receipt_id="call-0001",
        slot=SLOT,
        body=sha256_hex({"ok": True}),
        f=F_VERSION,
        payment=None,
        verification={"status": "unverified", "ref": None},
    )
    fields.update(overrides)
    return make_receipt(**fields)


class ReceiptSchemaCodecTests(unittest.TestCase):
    def test_canonical_encoding_is_deterministic_and_key_sorted(self):
        a = {"b": 1, "a": {"z": [3, 2, 1], "y": "é"}}
        b = {"a": {"y": "é", "z": [3, 2, 1]}, "b": 1}
        self.assertEqual(canonical_json(a), canonical_json(b))
        self.assertEqual(canonical_json(a), '{"a":{"y":"é","z":[3,2,1]},"b":1}')
        self.assertEqual(canonical_bytes(a), canonical_json(a).encode("utf-8"))
        self.assertEqual(len(sha256_hex(a)), 64)

    def test_one_schema_same_header_for_inference_and_rpc(self):
        inf = base_receipt(kind="inference", receipt_id="inference-0001")
        rpc = base_receipt(kind="rpc", receipt_id="rpc-0001")
        self.assertEqual(set(inf), set(rpc))
        self.assertEqual(
            set(inf),
            {"v", "kind", "id", "slot", "f", "body", "payment", "verification"},
        )
        for receipt in (inf, rpc):
            validate_receipt(receipt)
            header = SIGNER.encode(receipt)
            self.assertEqual(header.count("."), 3)
            self.assertTrue(header.startswith("hr1.node-w20."))
            self.assertTrue(header.isascii())
            self.assertNotIn("\n", header)
            self.assertNotIn(" ", header)
            self.assertLessEqual(len(header.encode("ascii")), MAX_HEADER_BYTES)
            decoded = SIGNER.decode(header)
            self.assertEqual(decoded, receipt)
            self.assertEqual(decoded["v"], RECEIPT_VERSION)
            self.assertEqual(decoded["slot"], SLOT)
            self.assertEqual(decoded["f"], F_VERSION)
            # module-level helpers agree
            self.assertEqual(decode_receipt(header, KEY), receipt)
            self.assertEqual(decode_receipt(header, {"node-w20": KEY}), receipt)
            self.assertEqual(encode_receipt(receipt, KEY, "node-w20"), header)

    def test_payment_and_verification_are_separate_fields(self):
        pow_payment = {
            "method": "micro_pow",
            "challenge": "ab" * 32,
            "nonce": 42,
            "bits": 8,
        }
        x402_payment = {
            "method": "x402",
            "tx": "mocktx-0001",
            "payer": "0xpayer",
            "amount": "1000",
            "resource": "/rpc",
        }
        verified = {"status": "verified", "ref": "verify:ftl-sim:slot:" + str(SLOT)}
        receipt = base_receipt(payment=x402_payment, verification=verified)
        roundtrip = SIGNER.decode(SIGNER.encode(receipt))
        self.assertEqual(roundtrip["payment"], x402_payment)
        self.assertEqual(roundtrip["verification"], verified)

        pow_receipt = base_receipt(payment=pow_payment)
        self.assertIsNone(SIGNER.decode(SIGNER.encode(pow_receipt))["verification"]["ref"])

        # attach verification keeps payment and body untouched, still valid schema
        attached = attach_verification(receipt, "failed", "verify:ftl-sim:failed")
        self.assertEqual(attached["payment"], x402_payment)
        self.assertEqual(attached["body"], receipt["body"])
        self.assertEqual(attached["verification"]["status"], "failed")
        self.assertEqual(SIGNER.decode(SIGNER.encode(attached)), attached)

    def test_schema_rejects_bad_fields(self):
        good = base_receipt()
        bad_cases = [
            {**good, "v": "holo/receipt/2"},
            {**good, "kind": "other"},
            {**good, "slot": -1},
            {**good, "slot": True},
            {**good, "f": "v1"},
            {**good, "f": "holo-f/x"},
            {**good, "body": "zz" * 32},
            {**good, "id": ""},
            {**good, "payment": {"method": "cash"}},
            {
                **good,
                "payment": {
                    "method": "x402",
                    "tx": "t",
                    "payer": "p",
                    "amount": "ten",
                    "resource": "/rpc",
                },
            },
            {
                **good,
                "payment": {
                    "method": "x402",
                    "tx": "t",
                    "payer": "p",
                    "amount": "10",
                },
            },
            {**good, "verification": {"status": "verified", "ref": None}},
            {**good, "verification": {"status": "unverified", "ref": "x"}},
            {**good, "verification": {"status": "bogus", "ref": None}},
            {**good, "verification": {"status": "pending"}},
            {k: v for k, v in good.items() if k != "payment"},
            {**good, "extra": 1},
        ]
        for bad in bad_cases:
            with self.assertRaises(ReceiptError, msg=repr(bad)):
                validate_receipt(bad)

    def test_tamper_wrong_key_and_noncanonical_rejected(self):
        receipt = base_receipt()
        header = SIGNER.encode(receipt)
        prefix, kid, payload_b64, mac_b64 = header.split(".")

        # tampered payload (valid structure, kept old MAC)
        other = base_receipt(receipt_id="call-9999")
        other_b64 = base64.urlsafe_b64encode(canonical_bytes(other)).rstrip(b"=").decode()
        with self.assertRaises(ReceiptError):
            SIGNER.decode(f"{prefix}.{kid}.{other_b64}.{mac_b64}")

        # tampered MAC
        bad_mac = ("A" if mac_b64[0] != "A" else "B") + mac_b64[1:]
        with self.assertRaises(ReceiptError):
            SIGNER.decode(f"{prefix}.{kid}.{payload_b64}.{bad_mac}")

        # wrong key / wrong key id
        with self.assertRaises(ReceiptError):
            decode_receipt(header, b"another-key-0123456789")
        with self.assertRaises(ReceiptError):
            decode_receipt(header, {"other-node": KEY})
        self.assertEqual(decode_receipt(header, KEY), receipt)

        # malformed envelopes
        for bad in [
            "hr2.node-w20.aa.bb",
            "hr1.node-w20.only-three",
            "hr1.node-w20.!!!.bb",
            header + "\n",
            " " + header,
            "hr1.node-w20." + payload_b64 + "." + mac_b64 + ".extra",
        ]:
            with self.assertRaises(ReceiptError):
                SIGNER.decode(bad)

        # correctly MACed but non-canonical JSON payload must be rejected
        raw_bad_order = dict(receipt)
        raw_bad_order = {k: raw_bad_order[k] for k in reversed(list(raw_bad_order))}
        noncanon = unsigned_header(raw_bad_order)
        with self.assertRaises(ReceiptError):
            SIGNER.decode(noncanon)

        # unknown schema version even if MAC covers it
        with self.assertRaises(ReceiptError):
            SIGNER.decode(unsigned_header({**receipt, "v": "holo/receipt/9"}))

    def test_signer_key_validation(self):
        with self.assertRaises(ReceiptError):
            ReceiptSigner(b"short", "node")
        with self.assertRaises(ReceiptError):
            ReceiptSigner(KEY, "bad key id")
        with self.assertRaises(ReceiptError):
            ReceiptSigner(KEY, "node.1")


class ManifestAndModelsTests(unittest.TestCase):
    def test_canonical_experts_gate_and_ordering(self):
        manifest = make_manifest()
        experts = canonical_experts(manifest)
        ids = [e["id"] for e in experts]
        self.assertEqual(ids, ["qwen-ftl-v1", "qwen-solana-v1", "qwen-solana-v2"])
        self.assertNotIn("qwen-draft-v3", ids)
        self.assertNotIn("qwen-missing-hash", ids)
        # deterministic projection hash
        self.assertEqual(manifest_digest(manifest), manifest_digest(copy.deepcopy(manifest)))
        changed = make_manifest(slot=SLOT + 1)
        self.assertNotEqual(manifest_digest(manifest), manifest_digest(changed))

    def test_get_models_returns_only_canonical_manifest(self):
        manifest = make_manifest()
        gw = MockAichatGateway(manifest, SIGNER)
        resp = gw.get_models()
        self.assertEqual(resp.status, 200)
        ids = [m["id"] for m in resp.body["data"]]
        self.assertEqual(ids, ["qwen-ftl-v1", "qwen-solana-v1", "qwen-solana-v2"])
        self.assertNotIn("qwen-draft-v3", ids)
        self.assertNotIn("qwen-missing-hash", ids)
        self.assertEqual(resp.body["manifest_slot"], SLOT)
        self.assertEqual(resp.body["f"], F_VERSION)
        self.assertEqual(resp.body["manifest_digest"], manifest_digest(manifest))
        self.assertEqual(resp.header("X-Holo-Manifest-Slot"), str(SLOT))
        self.assertEqual(resp.header("X-Holo-F"), F_VERSION)
        self.assertIsNone(resp.receipt_header)
        # every listed model carries truthful hashes/trust
        for item in resp.body["data"]:
            self.assertEqual(item["object"], "model")
            self.assertTrue(item["adapter_hash"].startswith("sha256:"))
            self.assertTrue(item["base_hash"].startswith("sha256:"))
            self.assertGreater(item["trust"], 0.0)

    def test_manifest_validation_failures(self):
        with self.assertRaises(ManifestError):
            canonical_experts({"slot": -1, "experts": []})
        with self.assertRaises(ManifestError):
            canonical_experts({"slot": 1, "f": "bad", "experts": []})
        with self.assertRaises(ManifestError):
            canonical_experts({"slot": 1, "experts": "nope"})
        with self.assertRaises(ManifestError):
            canonical_experts(
                {"slot": 1, "experts": [{"id": "a", "canonical": True}, {"id": "a"}]}
            )


class GatewayInferenceTests(unittest.TestCase):
    def setUp(self):
        self.manifest = make_manifest()
        self.gw = MockAichatGateway(self.manifest, SIGNER, micro_pow_bits=8)

    def test_unpaid_inference_emits_valid_receipt_and_route(self):
        body = {"prompt": "send 1 USDC on Solana and build the IDL instruction"}
        resp = self.gw.post_inference(body)
        self.assertEqual(resp.status, 200)
        header = resp.receipt_header
        self.assertIsNotNone(header)
        self.assertLessEqual(len(header.encode()), MAX_HEADER_BYTES)
        receipt = resp.receipt(SIGNER)
        self.assertEqual(receipt["kind"], "inference")
        self.assertEqual(receipt["slot"], SLOT)
        self.assertEqual(receipt["f"], F_VERSION)
        self.assertIsNone(receipt["payment"])
        self.assertEqual(receipt["verification"], {"status": "unverified", "ref": None})
        self.assertEqual(receipt["id"], resp.body["id"])
        self.assertEqual(receipt["body"], sha256_hex(resp.body))

        route = resp.body["route"]
        canonical_ids = [e["id"] for e in canonical_experts(self.manifest)]
        self.assertIn(resp.body["model"], canonical_ids)
        self.assertEqual(route["expert"], resp.body["model"])
        self.assertEqual(set(route["weights"]), set(route["candidates"]) & set(route["weights"]))
        self.assertAlmostEqual(sum(route["weights"].values()), 1.0, places=12)
        self.assertNotIn("qwen-draft-v3", route["candidates"])
        self.assertNotIn("qwen-draft-v3", route["weights"])
        self.assertNotIn("qwen-missing-hash", route["candidates"])
        self.assertEqual(route["gated_out"], ["qwen-draft-v3", "qwen-missing-hash"])
        self.assertEqual(resp.header("X-Holo-Manifest-Slot"), str(SLOT))

    def test_route_is_canonical_only_and_deterministic(self):
        seen = set()
        for i in range(40):
            prompt = f"task-{i}: build transaction for pool {i % 7}"
            r1 = arrow_route_stub(prompt, self.manifest)
            r2 = arrow_route_stub(prompt, self.manifest)
            self.assertEqual(r1, r2)
            self.assertAlmostEqual(sum(r1["weights"].values()), 1.0, places=12)
            self.assertIn(r1["expert"], r1["candidates"])
            self.assertNotIn("qwen-draft-v3", r1["candidates"])
            self.assertNotIn("qwen-draft-v3", r1["scores"])
            seen.add(r1["expert"])
        # routing should not be a constant function across different prompts
        self.assertGreaterEqual(len(seen), 2)

    def test_pinned_canonical_model_and_rejections(self):
        ok = self.gw.post_inference(
            {"prompt": "hello", "model": "qwen-solana-v2"}
        )
        self.assertEqual(ok.status, 200)
        self.assertEqual(ok.body["model"], "qwen-solana-v2")
        self.assertEqual(ok.body["route"]["method"], "pinned_manifest_expert")
        receipt = ok.receipt(SIGNER)
        self.assertEqual(receipt["payment"], None)
        self.assertEqual(receipt["body"], sha256_hex(ok.body))

        for bad_model in ("qwen-draft-v3", "qwen-missing-hash", "not-a-model"):
            resp = self.gw.post_inference({"prompt": "hello", "model": bad_model})
            self.assertEqual(resp.status, 404, bad_model)
            self.assertEqual(resp.body["error"], "model_not_in_manifest")
            self.assertIsNone(resp.receipt_header)

        self.assertEqual(self.gw.post_inference({}).status, 400)
        self.assertEqual(self.gw.post_inference({"prompt": ""}).status, 400)
        self.assertEqual(self.gw.request("GET", "/v1/inference").status, 405)
        self.assertEqual(self.gw.request("GET", "/nope").status, 404)
        self.assertEqual(self.gw.request("POST", "/v1/models", {}).status, 405)

    def test_micro_pow_fills_payment_only(self):
        body = {"prompt": "price a swap route on FTL"}
        challenge = micro_pow_challenge("POST", "/v1/inference", body)
        nonce = solve_micro_pow(challenge, bits=8)
        paid = self.gw.post_inference(
            body, headers={"X-Holo-MicroPoW": f"{nonce}:8"}
        )
        self.assertEqual(paid.status, 200)
        receipt = paid.receipt(SIGNER)
        self.assertEqual(
            receipt["payment"],
            {"method": "micro_pow", "challenge": challenge, "nonce": nonce, "bits": 8},
        )
        # verification stays independent and unverified
        self.assertEqual(receipt["verification"], {"status": "unverified", "ref": None})
        self.assertFalse(verification_is_valid(receipt))
        self.assertEqual(receipt["body"], sha256_hex(paid.body))

        # same proof replayed on another call (no idempotency key) -> 402
        replay = self.gw.post_inference(body, headers={"X-Holo-MicroPoW": f"{nonce}:8"})
        self.assertEqual(replay.status, 402)
        self.assertIsNone(replay.receipt_header)

        # insufficient work / malformed header / below required bits -> 402
        wrong_nonce = nonce + 1
        for header in (
            f"{wrong_nonce}:8",
            "not-a-proof",
            f"{nonce}:4",
            f"{nonce}:8:extra",
        ):
            resp = self.gw.post_inference(body, headers={"X-Holo-MicroPoW": header})
            self.assertEqual(resp.status, 402, header)
            self.assertIsNone(resp.receipt_header)

    def test_x402_fills_payment_only_and_does_not_change_verification(self):
        body = {"prompt": "verify this FTL transaction at slot"}
        unpaid = self.gw.post_inference(body)
        self.assertEqual(unpaid.status, 200)
        unpaid_receipt = unpaid.receipt(SIGNER)

        token = self.gw.x402.pay("/v1/inference", payer="0xalice", amount="2500")
        paid = self.gw.post_inference(body, headers={"X-Holo-X402": token})
        self.assertEqual(paid.status, 200)
        paid_receipt = paid.receipt(SIGNER)
        self.assertEqual(paid_receipt["payment"]["method"], "x402")
        self.assertEqual(paid_receipt["payment"]["payer"], "0xalice")
        self.assertEqual(paid_receipt["payment"]["amount"], "2500")
        self.assertEqual(paid_receipt["payment"]["resource"], "/v1/inference")
        self.assertEqual(paid_receipt["slot"], unpaid_receipt["slot"])
        self.assertEqual(paid_receipt["f"], unpaid_receipt["f"])
        self.assertEqual(paid_receipt["verification"], unpaid_receipt["verification"])
        self.assertFalse(verification_is_valid(paid_receipt))
        self.assertEqual(paid_receipt["body"], sha256_hex(paid.body))
        self.assertEqual(len(self.gw.x402.charges), 1)

        # replay same x402 proof on a new call -> 402 and no extra charge
        replay = self.gw.post_inference(
            {"prompt": "different prompt"}, headers={"X-Holo-X402": token}
        )
        self.assertEqual(replay.status, 402)
        self.assertEqual(len(self.gw.x402.charges), 1)

        # unknown proof, wrong resource, or two payment methods -> 402
        wrong_resource = self.gw.x402.pay("/rpc")
        both = self.gw.post_inference(
            body,
            headers={
                "X-Holo-X402": self.gw.x402.pay("/v1/inference"),
                "X-Holo-MicroPoW": "1:8",
            },
        )
        for headers in (
            {"X-Holo-X402": "x402.bogus"},
            {"X-Holo-X402": wrong_resource},
        ):
            resp = self.gw.post_inference(body, headers=headers)
            self.assertEqual(resp.status, 402)
            self.assertIsNone(resp.receipt_header)
        self.assertEqual(both.status, 402)

    def test_inference_idempotency_replays_same_receipt_without_recharge(self):
        body = {"prompt": "idempotent inference call"}
        token = self.gw.x402.pay("/v1/inference")
        headers = {"Idempotency-Key": "infer-key-1", "X-Holo-X402": token}
        first = self.gw.post_inference(body, headers=headers)
        second = self.gw.post_inference(body, headers=headers)
        self.assertEqual(first.status, 200)
        self.assertEqual(second.status, 200)
        self.assertEqual(first.receipt_header, second.receipt_header)
        self.assertEqual(first.body, second.body)
        self.assertEqual(second.header("X-Holo-Idempotent-Replay"), "true")
        self.assertEqual(len(self.gw.x402.charges), 1)

        conflict = self.gw.post_inference(
            {"prompt": "changed"}, headers={"Idempotency-Key": "infer-key-1"}
        )
        self.assertEqual(conflict.status, 409)
        self.assertIsNone(conflict.receipt_header)

    def test_no_canonical_experts_returns_503(self):
        manifest = {
            "slot": SLOT,
            "f": F_VERSION,
            "experts": [
                {
                    "id": "draft-only",
                    "adapter_hash": "sha256:" + "aa" * 32,
                    "base_hash": "sha256:" + "bb" * 32,
                    "canonical": False,
                }
            ],
        }
        gw = MockAichatGateway(manifest, SIGNER)
        self.assertEqual(gw.get_models().body["data"], [])
        resp = gw.post_inference({"prompt": "hello"})
        self.assertEqual(resp.status, 503)
        self.assertEqual(resp.body["error"], "no_canonical_experts")
        self.assertIsNone(resp.receipt_header)


class HoloGwTests(unittest.TestCase):
    def setUp(self):
        self.manifest = make_manifest()
        self.x402 = MockX402()
        self.gw = MockHoloGw(self.manifest, SIGNER, x402=self.x402)

    def test_rpc_emits_identical_receipt_schema(self):
        token = self.x402.pay("/rpc", payer="0xbob", amount="500")
        resp = self.gw.rpc(
            {"method": "getSlot", "params": [], "id": 7},
            headers={"X-Holo-X402": token},
        )
        self.assertEqual(resp.status, 200)
        receipt = resp.receipt(SIGNER)
        self.assertEqual(
            set(receipt),
            {"v", "kind", "id", "slot", "f", "body", "payment", "verification"},
        )
        self.assertEqual(receipt["kind"], "rpc")
        self.assertEqual(receipt["slot"], SLOT)
        self.assertEqual(receipt["f"], F_VERSION)
        self.assertEqual(receipt["payment"]["method"], "x402")
        self.assertEqual(receipt["payment"]["payer"], "0xbob")
        self.assertEqual(receipt["verification"], {"status": "unverified", "ref": None})
        self.assertEqual(receipt["body"], sha256_hex(resp.body))
        self.assertEqual(resp.body["result"], SLOT)
        self.assertEqual(resp.body["id"], 7)
        self.assertEqual(resp.body["manifest_slot"], SLOT)
        self.assertEqual(len(self.x402.charges), 1)
        self.assertLessEqual(len(resp.receipt_header.encode()), MAX_HEADER_BYTES)

        # RPC and inference receipts are both decoded by the same signer/schema
        inf_gw = MockAichatGateway(self.manifest, SIGNER)
        inf_resp = inf_gw.post_inference({"prompt": "same schema check"})
        inf_receipt = inf_resp.receipt(SIGNER)
        self.assertEqual(set(inf_receipt), set(receipt))
        self.assertEqual(inf_receipt["v"], receipt["v"])

    def test_rpc_requires_valid_x402_and_rejects_replay(self):
        body = {"method": "getManifestDigest", "params": []}
        missing = self.gw.rpc(body)
        self.assertEqual(missing.status, 402)
        self.assertIsNone(missing.receipt_header)
        unknown = self.gw.rpc(body, headers={"X-Holo-X402": "x402.unknown"})
        self.assertEqual(unknown.status, 402)
        wrong_resource = self.x402.pay("/v1/inference")
        wrong = self.gw.rpc(body, headers={"X-Holo-X402": wrong_resource})
        self.assertEqual(wrong.status, 402)
        self.assertEqual(len(self.x402.charges), 0)

        token = self.x402.pay("/rpc")
        first = self.gw.rpc(body, headers={"X-Holo-X402": token})
        self.assertEqual(first.status, 200)
        self.assertEqual(first.body["result"], manifest_digest(self.manifest))
        self.assertEqual(len(self.x402.charges), 1)

        replay = self.gw.rpc(body, headers={"X-Holo-X402": token})
        self.assertEqual(replay.status, 402)
        self.assertIsNone(replay.receipt_header)
        self.assertEqual(len(self.x402.charges), 1)

    def test_rpc_idempotency_replay_no_double_charge(self):
        token = self.x402.pay("/rpc")
        body = {"method": "getBalance", "params": ["addr"], "id": 11}
        headers = {"Idempotency-Key": "rpc-key-1", "X-Holo-X402": token}
        first = self.gw.rpc(body, headers=headers)
        second = self.gw.rpc(body, headers=headers)
        self.assertEqual(first.status, 200)
        self.assertEqual(second.status, 200)
        self.assertEqual(first.receipt_header, second.receipt_header)
        self.assertEqual(first.body, second.body)
        self.assertEqual(second.header("X-Holo-Idempotent-Replay"), "true")
        self.assertEqual(len(self.x402.charges), 1)
        self.assertEqual(self.gw._seq, 1)

        conflict = self.gw.rpc(
            {"method": "getBalance", "params": ["other"]},
            headers={"Idempotency-Key": "rpc-key-1", "X-Holo-X402": token},
        )
        self.assertEqual(conflict.status, 409)
        self.assertIsNone(conflict.receipt_header)
        self.assertEqual(len(self.x402.charges), 1)

    def test_rpc_validation(self):
        token = self.x402.pay("/rpc")
        self.assertEqual(self.gw.rpc({}, headers={"X-Holo-X402": token}).status, 400)
        self.assertEqual(
            self.gw.rpc({"method": "getSlot", "params": "x"}, headers={"X-Holo-X402": token}).status,
            400,
        )
        self.assertEqual(self.gw.request("GET", "/rpc").status, 405)
        self.assertEqual(self.gw.request("POST", "/other", {}).status, 404)


class TrustSeparationTests(unittest.TestCase):
    def test_payment_never_affects_trust_or_verification(self):
        manifest = make_manifest()
        unpaid_gw = MockAichatGateway(manifest, SIGNER)
        paid_gw = MockAichatGateway(manifest, SIGNER)

        unpaid_resp = unpaid_gw.post_inference({"prompt": "same prompt"})
        paid_resp = paid_gw.post_inference(
            {"prompt": "same prompt"},
            headers={"X-Holo-X402": paid_gw.x402.pay("/v1/inference", amount="999999")},
        )
        unpaid = unpaid_resp.receipt(SIGNER)
        paid = paid_resp.receipt(SIGNER)
        self.assertIsNone(unpaid["payment"])
        self.assertEqual(paid["payment"]["method"], "x402")
        self.assertEqual(paid["payment"]["amount"], "999999")
        self.assertEqual(unpaid["verification"], paid["verification"])

        ledger = TrustLedger()
        delta_unpaid = ledger.observe(unpaid, expert="qwen-solana-v1")
        delta_paid = ledger.observe(paid, expert="qwen-solana-v1")
        self.assertEqual(delta_unpaid, 0.0)
        self.assertEqual(delta_paid, 0.0)
        self.assertEqual(ledger.current("qwen-solana-v1"), 0.0)
        self.assertEqual(ledger.training, [])
        self.assertEqual(
            [entry["reason"] for entry in ledger.rejected],
            ["verification_unverified", "verification_unverified"],
        )
        # payment presence is only logged, never used
        self.assertEqual([e["paid"] for e in ledger.history], [False, True])
        self.assertEqual(
            [(e["before"], e["after"]) for e in ledger.history],
            [(0.0, 0.0), (0.0, 0.0)],
        )

        # Now attach identical independent verification to each; paths must match.
        ref = "verify:ftl-sim:slot:" + str(SLOT)
        unpaid_verified = attach_verification(unpaid, "verified", ref)
        paid_verified = attach_verification(paid, "verified", ref)
        ledger_unpaid = TrustLedger()
        ledger_paid = TrustLedger()
        lv_unpaid = ledger_unpaid.observe(unpaid_verified, expert="e")
        lv_paid = ledger_paid.observe(paid_verified, expert="e")
        self.assertAlmostEqual(lv_unpaid, lv_paid, places=15)
        self.assertAlmostEqual(
            ledger_unpaid.current("e"), ledger_paid.current("e"), places=15
        )
        self.assertEqual(len(ledger_unpaid.training), 1)
        self.assertEqual(len(ledger_paid.training), 1)
        self.assertIsNone(ledger_unpaid.training[0]["payment"])
        self.assertEqual(ledger_paid.training[0]["payment"]["method"], "x402")
        self.assertTrue(verification_is_valid(paid_verified))
        self.assertTrue(training_eligible(paid_verified))
        self.assertTrue(training_eligible(unpaid_verified))
        self.assertFalse(training_eligible(unpaid))
        self.assertFalse(training_eligible(paid))

    def test_paid_but_wrong_is_rejected_from_training_and_trust(self):
        ledger = TrustLedger(alpha=0.5, initial=0.8)
        rpc_gw = MockHoloGw(make_manifest(), SIGNER)
        token = rpc_gw.x402.pay("/rpc")
        resp = rpc_gw.rpc(
            {"method": "getSlot"},
            headers={"X-Holo-X402": token, "Idempotency-Key": "paid-wrong"},
        )
        paid_receipt = resp.receipt(SIGNER)
        failed = attach_verification(
            paid_receipt, "failed", "verify:ftl-sim:mismatch"
        )
        # re-sign roundtrip preserves payment and failed verification
        failed = SIGNER.decode(SIGNER.encode(failed))
        self.assertEqual(failed["payment"]["method"], "x402")
        self.assertEqual(failed["verification"]["status"], "failed")
        self.assertFalse(verification_is_valid(failed))
        self.assertFalse(training_eligible(failed))

        delta = ledger.observe(failed, expert="e")
        self.assertLess(delta, 0.0)  # verified-wrong lowers trust
        self.assertAlmostEqual(ledger.current("e"), 0.4, places=12)
        self.assertEqual(ledger.training, [])
        self.assertEqual(ledger.rejected[-1]["reason"], "paid_but_wrong")
        self.assertTrue(ledger.rejected[-1]["paid"])

        # Paid receipt falsely marked verified but known wrong: still excluded.
        falsely_verified = attach_verification(
            paid_receipt, "verified", "verify:bad-verifier"
        )
        self.assertTrue(verification_is_valid(falsely_verified))
        self.assertFalse(training_eligible(falsely_verified, verified_correct=False))
        before = ledger.current("e")
        delta2 = ledger.observe(
            falsely_verified, expert="e", verified_correct=False
        )
        self.assertLess(delta2, 0.0)
        self.assertLess(ledger.current("e"), before)
        self.assertEqual(ledger.training, [])

        # Unpaid verified-correct does train; proof payment is not the signal.
        unpaid_resp = MockAichatGateway(make_manifest(), SIGNER).post_inference(
            {"prompt": "correct call"}
        )
        good = attach_verification(
            unpaid_resp.receipt(SIGNER), "verified", "verify:ftl-sim:ok"
        )
        self.assertTrue(training_eligible(good))
        before = ledger.current("e")
        delta3 = ledger.observe(good, expert="e")
        self.assertGreater(delta3, 0.0)
        self.assertEqual(len(ledger.training), 1)
        self.assertEqual(ledger.training[0]["id"], good["id"])

    def test_verification_roundtrip_both_gateways(self):
        manifest = make_manifest()
        gw = MockAichatGateway(manifest, SIGNER)
        receipt = gw.post_inference({"prompt": "verify me"}).receipt(SIGNER)
        verified = attach_verification(receipt, "verified", "verify:ref:1")
        header = SIGNER.encode(verified)
        decoded = decode_receipt(header, {"node-w20": KEY})
        self.assertEqual(decoded["verification"], {"status": "verified", "ref": "verify:ref:1"})
        self.assertEqual(decoded["payment"], receipt["payment"])
        self.assertEqual(decoded["body"], receipt["body"])
        self.assertEqual(decoded["slot"], SLOT)
        self.assertEqual(decoded["f"], F_VERSION)


if __name__ == "__main__":
    unittest.main()
