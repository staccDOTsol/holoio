"""Tests for signed X-Holo-Receipt on aichat chat/specialist responses."""
from __future__ import annotations

import pathlib
import unittest

from scripts.verify_chat_receipt import validate_chat_receipt
from swarm.real_receipt import ReceiptSigner, make_receipt_for_bytes

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKER = ROOT / "worker_patches" / "aichat_edge_compat_holoio_chat.js"
KEY = bytes.fromhex("46d603aabbccddeeff00112233445566778899aabbccddeeff0011223344556677")


class TestChatReceiptProbe(unittest.TestCase):
    def test_valid_receipt_replay(self):
        body = b'{"id":"chatcmpl-test","object":"chat.completion","choices":[{"message":{"content":"255"}}]}'
        receipt = make_receipt_for_bytes("inference", "id-1", 482543162, body)
        header = ReceiptSigner(KEY, "aichat-edge").encode(receipt)
        v = validate_chat_receipt(header, body, {"aichat-edge": KEY})
        self.assertTrue(v["ok"], v)
        self.assertTrue(v["receipt_body_matches_response"])
        self.assertEqual(v["receipt"]["kind"], "inference")
        self.assertEqual(v["receipt"]["slot"], 482543162)

    def test_tampered_body_fails_replay(self):
        body = b'{"choices":[{"message":{"content":"255"}}]}'
        receipt = make_receipt_for_bytes("inference", "id-2", 42, body)
        header = ReceiptSigner(KEY, "aichat-edge").encode(receipt)
        v = validate_chat_receipt(header, body + b" ", {"aichat-edge": KEY})
        self.assertFalse(v["ok"])
        self.assertFalse(v["replay"]["checks"]["body_hash_matches"])
        self.assertFalse(v["receipt_body_matches_response"])

    def test_wrong_key_or_missing_header_fails(self):
        body = b'{"ok":true}'
        receipt = make_receipt_for_bytes("inference", "id-3", 42, body)
        header = ReceiptSigner(KEY, "aichat-edge").encode(receipt)
        v = validate_chat_receipt(header, body, {"aichat-edge": b"0" * 32})
        self.assertFalse(v["ok"])
        self.assertFalse(v["replay"]["checks"]["mac_valid"])
        v2 = validate_chat_receipt(None, body, {"aichat-edge": KEY})
        self.assertFalse(v2["ok"])
        self.assertFalse(v2["header_present"])

    def test_worker_signs_graph_and_specialist_responses(self):
        src = WORKER.read_text()
        for needle in (
            "async function __holoReceiptHeader(buf, env)",
            "async function __holoSignResponse(resp, env)",
            '__gCharged.set("content-type", "application/json; charset=utf-8")',
            '__sCharged.set("content-type", "application/json; charset=utf-8")',
            "return await __holoSignResponse(new Response(JSON.stringify({ id: __gId",
            "return await __holoSignResponse(new Response(JSON.stringify({ id: __sId",
        ):
            self.assertIn(needle, src)


if __name__ == "__main__":
    unittest.main()
