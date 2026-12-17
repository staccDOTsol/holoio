"""Tests for the HOLOIO Vulkan/GGUF router backend and X-Holo-Receipt emission.

Run with:
    /Users/stacc/holoio/.venv/bin/python -m unittest tests.test_vulkan_backend -v
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from holoio.vocab import BOS, EOS, SEP, T_ECHO
from holoio.vulkan_backend import (
    F_VERSION,
    HEADER_NAME,
    MANIFEST_F_HEADER,
    MANIFEST_SHA_HEADER,
    MANIFEST_SLOT_HEADER,
    RECEIPT_VERSION,
    HoloVulkanBackend,
    ReceiptError,
    ReceiptSigner,
    attach_verification,
    b64u_decode,
    cairn_hash,
    b64u_encode,
    build_prompt_tokens,
    canonical_json_bytes,
    decode_receipt,
    load_manifest,
    main as backend_cli,
    make_cairn,
    make_manifest,
    make_server,
    manifest_sha256,
    sha256_hex,
    verify_receipt,
)

SEED = "w7-vulkan-test-key"
KEY_ID = "w7-vulkan-test"
MODEL_SHA = "4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f"
GGUF_SHA = "4dbd3080a9eca7a40769dc7d9c08e03a02a63712d7e4ade4bf393fe12e8ffad9"
SLOT = 482428532


# ---------------------------------------------------------------------------
# Mock llama-server /completion upstream
# ---------------------------------------------------------------------------
class MockLlamaHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        req = json.loads(self.rfile.read(n))
        prompt = req["prompt"]
        n_predict = int(req.get("n_predict", 8))
        # Echo the payload bytes (between task token and SEP) then EOS.
        if len(prompt) >= 4 and prompt[0] == BOS and prompt[-1] == SEP:
            payload = prompt[2:-1]
        else:
            payload = prompt[: max(0, n_predict - 1)]
        toks = list(payload[: max(0, n_predict - 1)]) + [EOS]
        body = json.dumps({
            "index": 0,
            "content": "mock",
            "tokens": toks,
            "tokens_predicted": len(toks),
            "tokens_evaluated": len(prompt),
            "stop": True,
            "stop_type": "eos",
            "model": "mock-holoio-1.gguf",
            "timings": {
                "prompt_n": len(prompt),
                "predicted_n": len(toks),
                "prompt_per_second": 1000.0,
                "predicted_per_second": 500.0,
                "prompt_ms": 1.0,
                "predicted_ms": 2.0,
            },
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_mock_llama():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockLlamaHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/completion"


def post_json(url, obj, headers=None):
    req = urllib.request.Request(
        url,
        data=json.dumps(obj).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, {k: v for k, v in r.headers.items()}, r.read()


class TestEncodingAndReceipts(unittest.TestCase):
    def test_canonical_json_and_b64(self):
        obj = {"b": [1, 2], "a": "é"}
        raw = canonical_json_bytes(obj)
        self.assertEqual(raw, b'{"a":"\xc3\xa9","b":[1,2]}')
        self.assertEqual(b64u_decode(b64u_encode(raw)), raw)

    def test_signer_ed25519_preferred_and_roundtrip(self):
        signer = ReceiptSigner.from_seed(SEED, key_id=KEY_ID, alg="ed25519")
        self.assertEqual(signer.alg, "ed25519")
        self.assertEqual(len(signer.public_key_hex), 64)
        manifest = make_manifest(SLOT, MODEL_SHA, GGUF_SHA)
        body = canonical_json_bytes({"output_hex": "6869"})
        backend = HoloVulkanBackend(
            "http://127.0.0.1:1/completion", manifest=manifest, signer=signer,
            model_sha=MODEL_SHA, gguf_sha256=GGUF_SHA,
        )
        rec, header, headers = backend.receipt_for_bytes(
            body, kind="inference", input_bytes=b"hi", output_bytes=b"hi"
        )
        self.assertTrue(header.startswith(f"hr1.{KEY_ID}."))
        self.assertEqual(len(header.split(".")), 4)
        self.assertEqual(headers[HEADER_NAME], header)
        self.assertEqual(headers[MANIFEST_SLOT_HEADER], str(SLOT))
        self.assertEqual(headers[MANIFEST_SHA_HEADER], manifest_sha256(manifest))
        self.assertEqual(headers[MANIFEST_F_HEADER], F_VERSION)
        got, err = verify_receipt(header, public_key_hex=signer.public_key_hex)
        self.assertIsNone(err)
        self.assertEqual(got["v"], RECEIPT_VERSION)
        self.assertEqual(got["slot"], SLOT)
        self.assertEqual(got["f"], "holo-f/1")
        self.assertEqual(got["body"], sha256_hex(body))
        self.assertEqual(got["output_sha"], sha256_hex(b"hi"))
        self.assertEqual(got["input_sha"], sha256_hex(b"hi"))
        self.assertIsNone(got["payment"])
        self.assertEqual(got["verification"], {"status": "unverified", "ref": None})
        self.assertEqual(got["manifest"]["slot"], SLOT)
        self.assertEqual(got["manifest"]["sha256"], manifest_sha256(manifest))
        self.assertEqual(got["manifest"]["f"], "holo-f/1")
        self.assertEqual(got["model_sha"], MODEL_SHA)
        self.assertEqual(got["gguf_sha256"], GGUF_SHA)
        self.assertEqual(got["sig_alg"], "ed25519")
        # compatible with the main gate's generic hr1 decoder
        from scripts.rebuild_gates import decode_hr1_receipt
        obj, gate_err = decode_hr1_receipt(header)
        self.assertIsNone(gate_err)
        self.assertEqual(obj["slot"], SLOT)

    def test_tamper_and_noncanonical_rejected(self):
        signer = ReceiptSigner.from_seed(SEED, key_id=KEY_ID, alg="ed25519")
        manifest = make_manifest(SLOT, MODEL_SHA)
        backend = HoloVulkanBackend(
            "http://127.0.0.1:1/completion", manifest=manifest, signer=signer,
            model_sha=MODEL_SHA,
        )
        _, header, _ = backend.receipt_for_bytes(
            b"{}", kind="inference", input_bytes=b"", output_bytes=b""
        )
        # tampered signature part fails verification
        bad_sig = header[:-2] + ("AA" if header[-2:] != "AA" else "BB")
        got_sig, err_sig = verify_receipt(bad_sig, public_key_hex=signer.public_key_hex)
        self.assertIsNone(got_sig)
        self.assertIn("InvalidSignature", err_sig)
        # tampered payload part fails canonical decode
        parts = header.split(".")
        parts[2] = b64u_encode(b'{"tampered":true}')
        with self.assertRaises(ReceiptError):
            decode_receipt(".".join(parts))
        # wrong public key must fail signature
        other = ReceiptSigner.from_seed("other-key", key_id=KEY_ID, alg="ed25519")
        got, err = verify_receipt(header, public_key_hex=other.public_key_hex)
        self.assertIsNone(got)
        self.assertIn("InvalidSignature", err)
        # noncanonical JSON payload rejected
        payload = canonical_json_bytes(decode_receipt(header))
        rec = json.loads(payload)
        noncanon = json.dumps(rec, indent=1, sort_keys=True).encode()
        bad = "hr1.%s.%s.%s" % (KEY_ID, b64u_encode(noncanon), b64u_encode(b"0" * 64))
        with self.assertRaises(ReceiptError):
            decode_receipt(bad)

    def test_hmac_fallback_signer(self):
        signer = ReceiptSigner.from_seed(SEED, key_id="w7-hmac", alg="hmac-sha256")
        self.assertEqual(signer.alg, "hmac-sha256")
        self.assertIsNone(signer.public_key_hex)
        manifest = make_manifest(SLOT, MODEL_SHA)
        backend = HoloVulkanBackend(
            "http://127.0.0.1:1/completion", manifest=manifest, signer=signer,
            model_sha=MODEL_SHA,
        )
        _, header, _ = backend.receipt_for_bytes(
            b"body", kind="inference", input_bytes=b"in", output_bytes=b"out"
        )
        got, err = verify_receipt(header, hmac_key=SEED.encode())
        self.assertIsNone(err)
        self.assertEqual(got["sig_alg"], "hmac-sha256")
        got_bad, err_bad = verify_receipt(header, hmac_key=b"wrong")
        self.assertIsNone(got_bad)
        self.assertIn("HMAC mismatch", err_bad)

    def test_missing_fields_and_bad_slot_rejected(self):
        base = {
            "v": RECEIPT_VERSION, "kind": "inference", "id": "a" * 64,
            "slot": SLOT, "f": F_VERSION, "body": "b" * 64,
            "payment": None, "verification": {"status": "unverified", "ref": None},
        }
        bad_headers = []
        for mod in (
            {k: v for k, v in base.items() if k != "slot"},
            {**base, "slot": -1},
            {**base, "f": "bad"},
            {**base, "verification": {"status": "unverified", "ref": "x"}},
            {**base, "verification": {"status": "verified"}},
        ):
            payload = b64u_encode(canonical_json_bytes(mod))
            bad_headers.append(f"hr1.k.{payload}.{b64u_encode(b'0' * 32)}")
        for h in bad_headers:
            with self.assertRaises(ReceiptError):
                decode_receipt(h)

    def test_attach_verification_is_independent_of_payment(self):
        signer = ReceiptSigner.from_seed(SEED, key_id=KEY_ID, alg="ed25519")
        manifest = make_manifest(SLOT, MODEL_SHA)
        backend = HoloVulkanBackend(
            "http://127.0.0.1:1/completion", manifest=manifest, signer=signer,
            model_sha=MODEL_SHA,
        )
        receipt, _, _ = backend.receipt_for_bytes(
            b"body", kind="inference", input_bytes=b"in", output_bytes=b"out",
            payment={"method": "x402", "amount": 100},
        )
        verified = attach_verification(receipt, passed=True, ref="exact-bytes:sha256:" + "c" * 64)
        self.assertEqual(verified["payment"], {"method": "x402", "amount": 100})
        self.assertEqual(verified["verification"]["status"], "verified")
        self.assertEqual(receipt["verification"]["status"], "unverified")  # original untouched
        failed = attach_verification(receipt, passed=False, ref="exact-bytes:sha256:" + "d" * 64)
        self.assertEqual(failed["verification"]["status"], "failed")
        self.assertEqual(failed["payment"], receipt["payment"])

    def test_manifest_canonical_hash_and_validation(self):
        m = make_manifest(SLOT, MODEL_SHA, GGUF_SHA)
        self.assertEqual(m["slot"], SLOT)
        self.assertEqual(m["f"], "holo-f/1")
        self.assertEqual(m["experts"][0]["id"], "holoio-1")
        self.assertEqual(m["experts"][0]["model_sha"], MODEL_SHA)
        self.assertTrue(m["experts"][0]["listed"])
        self.assertFalse(m["experts"][0]["canonical"])
        h1 = manifest_sha256(m)
        h2 = hashlib.sha256(
            json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        self.assertEqual(h1, h2)
        with self.assertRaises(ValueError):
            make_manifest(-1, MODEL_SHA)

    def test_prompt_tokens_v1_tasks(self):
        p = build_prompt_tokens("echo", b"hi")
        self.assertEqual(p, [BOS, T_ECHO, 104, 105, SEP])

    def test_qwg_cairn_1_markers(self):
        h = "a" * 64
        b = "b" * 64
        esh = "c" * 64
        claim = make_cairn("claim", task=h, prev=h, slot=10, body=b, lease=5)
        self.assertEqual(claim["schema"], "qwg/cairn/1")
        self.assertEqual(claim["kind"], "claim")
        self.assertEqual(set(claim), {"schema", "kind", "task", "prev", "slot", "body", "lease"})
        result = make_cairn(
            "result", task=h, prev=cairn_hash(claim), slot=12, body=b,
            score={"value": 1.0, "eval_set": esh},
        )
        verify = make_cairn(
            "verify", task=h, prev=cairn_hash(result), slot=13, body=b,
            score={"value": 1.0, "eval_set": esh},
        )
        self.assertEqual(result["score"], {"value": 1.0, "eval_set": esh})
        self.assertEqual(verify["kind"], "verify")
        self.assertEqual(verify["prev"], cairn_hash(result))
        with self.assertRaises(ValueError):
            make_cairn("claim", task=h, prev=h, slot=1, body=b)
        with self.assertRaises(ValueError):
            make_cairn("verify", task=h, prev=h, slot=1, body=b)
        with self.assertRaises(ValueError):
            make_cairn("verify", task=h, prev=h, slot=1, body=b, score={"value": 1})
        with self.assertRaises(ValueError):
            make_cairn("handoff", task=h, prev=h, slot=1, body=b, lease=2)


class TestProxyAndBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.llama_srv, cls.llama_url = start_mock_llama()
        cls.signer = ReceiptSigner.from_seed(SEED, key_id=KEY_ID, alg="ed25519")
        cls.manifest = make_manifest(SLOT, MODEL_SHA, GGUF_SHA)
        cls.backend = HoloVulkanBackend(
            cls.llama_url, manifest=cls.manifest, signer=cls.signer,
            model_sha=MODEL_SHA, gguf_sha256=GGUF_SHA,
        )
        cls.proxy = make_server(cls.backend, "127.0.0.1", 0)
        cls.proxy_thread = threading.Thread(target=cls.proxy.serve_forever, daemon=True)
        cls.proxy_thread.start()
        cls.proxy_url = f"http://127.0.0.1:{cls.proxy.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.proxy.shutdown()
        cls.proxy.server_close()
        cls.llama_srv.shutdown()
        cls.llama_srv.server_close()

    def test_backend_run_task_emits_verified_receipt(self):
        res = self.backend.run_task("echo", b"hello")
        self.assertEqual(res["output_bytes"], b"hello")
        self.assertEqual(res["tokens"], list(b"hello"))
        self.assertEqual(res["receipt"]["verification"], {"status": "unverified", "ref": None})
        got, err = verify_receipt(res["receipt_header"], public_key_hex=self.signer.public_key_hex)
        self.assertIsNone(err)
        self.assertEqual(got["body"], sha256_hex(res["response_body"]))
        self.assertEqual(got["output_sha"], sha256_hex(b"hello"))
        self.assertEqual(got["slot"], SLOT)
        self.assertEqual(got["manifest"]["slot"], SLOT)
        self.assertEqual(got["manifest"]["sha256"], manifest_sha256(self.manifest))

    def test_proxy_run_emits_header_and_manifest(self):
        st, hdrs, body = post_json(
            self.proxy_url + "/run",
            {"task": "echo", "src_hex": "6869"},
        )
        self.assertEqual(st, 200)
        header = hdrs.get(HEADER_NAME)
        self.assertIsNotNone(header)
        self.assertEqual(hdrs.get(MANIFEST_SLOT_HEADER), str(SLOT))
        self.assertEqual(hdrs.get(MANIFEST_SHA_HEADER), manifest_sha256(self.manifest))
        self.assertEqual(hdrs.get(MANIFEST_F_HEADER), "holo-f/1")
        rec, err = verify_receipt(header, public_key_hex=self.signer.public_key_hex)
        self.assertIsNone(err)
        payload = json.loads(body)
        self.assertEqual(payload["output_hex"], "6869")
        self.assertEqual(payload["v"], "holo/gguf-run/1")
        self.assertEqual(payload["task"], "echo")
        self.assertEqual(payload["manifest"]["slot"], SLOT)
        self.assertEqual(payload["f"], "holo-f/1")
        self.assertEqual(payload["verification"], {"status": "unverified", "ref": None})
        self.assertEqual(rec["body"], sha256_hex(body))
        self.assertEqual(rec["output_sha"], payload["output_sha"])
        self.assertEqual(rec["model_sha"], MODEL_SHA)

    def test_proxy_completion_raw_prompt_and_payment_separation(self):
        prompt = [BOS, T_ECHO, 97, 98, SEP]
        st, hdrs, body = post_json(
            self.proxy_url + "/completion",
            {"prompt": prompt, "n_predict": 8},
            headers={"X-Holo-Payment": "micro-pow:8:deadbeef"},
        )
        self.assertEqual(st, 200)
        rec, err = verify_receipt(hdrs[HEADER_NAME], public_key_hex=self.signer.public_key_hex)
        self.assertIsNone(err)
        upstream = json.loads(body)
        self.assertEqual(upstream["tokens"], [97, 98, EOS])
        self.assertEqual(rec["body"], sha256_hex(body))
        self.assertEqual(rec["output_sha"], sha256_hex(b"ab"))
        self.assertEqual(rec["payment"], {"method": "header", "value": "micro-pow:8:deadbeef"})
        self.assertEqual(rec["verification"], {"status": "unverified", "ref": None})

    def test_proxy_health_emits_manifest_and_receipt(self):
        with urllib.request.urlopen(self.proxy_url + "/health", timeout=10) as r:
            body = r.read()
            hdrs = {k: v for k, v in r.headers.items()}
        self.assertEqual(hdrs.get(MANIFEST_SLOT_HEADER), str(SLOT))
        rec, err = verify_receipt(hdrs[HEADER_NAME], public_key_hex=self.signer.public_key_hex)
        self.assertIsNone(err)
        self.assertEqual(rec["kind"], "rpc")
        self.assertEqual(rec["body"], sha256_hex(body))

    def test_verify_result_bytes_attach_status(self):
        res = self.backend.run_task("echo", b"abc")
        ok = self.backend.verify_result_bytes(res, b"abc")
        self.assertTrue(ok["passed"])
        self.assertEqual(ok["receipt"]["verification"]["status"], "verified")
        self.assertIn("exact-bytes:sha256:", ok["receipt"]["verification"]["ref"])
        bad = self.backend.verify_result_bytes(res, b"abd")
        self.assertFalse(bad["passed"])
        self.assertEqual(bad["receipt"]["verification"]["status"], "failed")

    def test_cli_manifest_and_complete(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = backend_cli([
                "manifest", "--manifest-slot", str(SLOT),
                "--model-sha", MODEL_SHA, "--gguf-sha256", GGUF_SHA,
            ])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["manifest"]["slot"], SLOT)
        self.assertEqual(out["manifest_sha256"], manifest_sha256(out["manifest"]))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = backend_cli([
                "complete", "--llama-url", self.llama_url, "--task", "echo",
                "--src-hex", "6869", "--manifest-slot", str(SLOT),
                "--model-sha", MODEL_SHA, "--gguf-sha256", GGUF_SHA,
                "--key-seed", SEED, "--key-id", KEY_ID, "--sig-alg", "ed25519",
                "--expected-hex", "6869",
            ])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["ok"])
        self.assertEqual(out["output_hex"], "6869")
        self.assertEqual(out["verify"]["passed"], True)
        self.assertTrue(out["receipt_header"].startswith(f"hr1.{KEY_ID}."))
        rec, err = verify_receipt(out["receipt_header"], public_key_hex=out["public_key_hex"])
        self.assertIsNone(err)
        self.assertEqual(rec["verification"]["status"], "verified")


if __name__ == "__main__":
    unittest.main()
