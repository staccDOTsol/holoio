#!/usr/bin/env python3
"""HoloIO ONNX serving endpoint (holoio-onnx.service, 127.0.0.1:17460).

Loads HoloIO-1 exported ONNX (ops 18, dynamic sequence T) with onnxruntime and
serves:
  GET  /holoio/v1/onnx/health    -> service/model/runtime status
  GET  /holoio/v1/onnx/manifest  -> export manifest (sha256, parity, shapes)
  POST /holoio/v1/onnx/run       -> {"ids":[int,...]} (1..128) -> logits summary
Every 200 response carries X-Holo-Receipt hr1 Ed25519 over exact body bytes.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import onnxruntime as ort

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import holoio_openai_adapter as adapter  # noqa: E402

HOST = "127.0.0.1"
PORT = int(os.environ.get("HOLOIO_ONNX_PORT", "17460"))
BASE_DIR = pathlib.Path(os.environ.get("HOLOIO_ONNX_DIR", "/opt/holoio-onnx"))
if not (BASE_DIR / "holoio1.onnx").exists() and (HERE.parent / "artifacts" / "holoio1.onnx").exists():
    BASE_DIR = HERE.parent
MODEL_PATH = BASE_DIR / "holoio1.onnx" if (BASE_DIR / "holoio1.onnx").exists() else HERE / "holoio1.onnx"
MANIFEST_PATH = BASE_DIR / "holoio1_onnx_manifest.json" if (BASE_DIR / "holoio1_onnx_manifest.json").exists() else HERE / "results" / "holoio1_onnx_manifest.json"
SESS = ort.InferenceSession(str(MODEL_PATH), providers=["CPUExecutionProvider"])
MANIFEST = json.loads(MANIFEST_PATH.read_text()) if MANIFEST_PATH.exists() else {}


def sign_headers(path: str, body: bytes, extra: dict | None = None) -> dict:
    h = dict(extra or {})
    try:
        slot = adapter.finalized_slot()
        if slot > 0:
            hdr, _ = adapter.make_receipt_header(body, adapter.sha256_hex(path), adapter.sha256_hex(body), "holoio-onnx", "HoloIO-1", slot)
            h["X-Holo-Receipt"] = hdr
            h["X-Holoio-Adapter"] = "holoio-onnx"
    except Exception:
        pass
    return h


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, extra: dict | None = None, content_type: str = "application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers", "X-Holo-Receipt, X-Holoio-Adapter")
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_OPTIONS(self):
        return self._send(204, b"")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/holoio/v1/onnx/health":
            obj = {"ok": True, "service": "holoio-onnx/1", "model": "HoloIO-1", "format": "onnx", "opset": 18,
                   "onnxruntime": ort.__version__, "providers": SESS.get_providers()}
            body = json.dumps(obj, separators=(",", ":")).encode()
            return self._send(200, body, sign_headers(path, body))
        if path == "/holoio/v1/onnx/manifest":
            obj = dict(MANIFEST)
            obj["runtime_live"] = {"onnxruntime": ort.__version__, "providers": SESS.get_providers()}
            body = json.dumps(obj, separators=(",", ":")).encode()
            return self._send(200, body, sign_headers(path, body))
        return self._send(404, json.dumps({"error": {"message": "not found", "type": "not_found"}}).encode())

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/holoio/v1/onnx/run":
            return self._send(404, json.dumps({"error": {"message": "not found", "type": "not_found"}}).encode())
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 100_000:
                raise ValueError("invalid content length")
            req = json.loads(self.rfile.read(n))
            ids = req.get("ids")
            if not isinstance(ids, list) or not (1 <= len(ids) <= 128):
                raise ValueError("ids must be a list of 1..128 ints")
            if not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 272 for x in ids):
                raise ValueError("ids must be ints in 0..271")
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": str(e)[:200], "type": "invalid_request_error"}}).encode())
        t0 = time.time()
        arr = np.array(ids, dtype=np.int64)
        logits = SESS.run(None, {"ids": arr})[0]
        ms = round((time.time() - t0) * 1000, 3)
        last = logits[-1].astype(np.float64)
        last_rounded = [round(float(v), 5) for v in last]
        top_idx = np.argsort(-last)[:5]
        logits_hash = adapter.sha256_hex(json.dumps(last_rounded, separators=(",", ":")).encode())
        obj = {
            "ok": True, "model": "HoloIO-1", "format": "onnx", "opset": 18, "runtime": "onnxruntime " + ort.__version__,
            "input_len": len(ids), "logits_shape": [int(logits.shape[0]), int(logits.shape[1])],
            "argmax_last": int(np.argmax(last)),
            "top5_last": [{"id": int(i), "value": round(float(last[i]), 5)} for i in top_idx],
            "last_logits": last_rounded,
            "logits_sha256": logits_hash,
            "run_ms": ms,
        }
        body = json.dumps(obj, separators=(",", ":")).encode()
        return self._send(200, body, sign_headers(path, body))


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(json.dumps({"service": "holoio-onnx/1", "host": HOST, "port": PORT, "model": str(MODEL_PATH), "onnxruntime": ort.__version__}), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
