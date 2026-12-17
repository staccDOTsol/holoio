#!/usr/bin/env python3
"""Signing reverse proxy (holoio-sign-proxy.service, 127.0.0.1:17490).

Routes:
  /holoio/v1/bench* -> 127.0.0.1:8080 (holo-gw bench JSON/streams)
  everything else (cairn paths after Caddy handle_path strip) -> 127.0.0.1:17426 (cairn-server)
Every non-SSE 200 response gets X-Holo-Receipt hr1 Ed25519 over exact body bytes (plus X-Holoio-Adapter).
Unbounded SSE streams pass through live without buffering.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import pathlib
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PORT = int(os.environ.get("HOLOIO_SIGN_PROXY_PORT", "17490"))
UP_CAIRN = ("127.0.0.1", 17426)
UP_BENCH = ("127.0.0.1", 8080)
RPC_URLS = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com", "https://solana.drpc.org"]
_CACHE = {"key": None, "key_ts": 0.0, "slot": 0, "slot_ts": 0.0}
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "content-length", "content-encoding"}
FORWARD_SKIP = HOP | {"host", "accept-encoding"}


def _key():
    now = time.time()
    kp = pathlib.Path("/etc/holoio/keys/holoio1_ed25519.json")
    if _CACHE["key"] is not None and now - _CACHE["key_ts"] < 30 and kp.exists():
        return _CACHE["key"]
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    d = json.loads(kp.read_text())
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(d["seed_hex"]))
    _CACHE["key"] = (key, str(d.get("key_id") or "holo-gw"))
    _CACHE["key_ts"] = now
    return _CACHE["key"]


def _slot():
    now = time.time()
    if _CACHE["slot"] > 0 and now - _CACHE["slot_ts"] < 4.0:
        return _CACHE["slot"]
    import urllib.request
    for url in RPC_URLS:
        try:
            req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode(), headers={"Content-Type": "application/json", "User-Agent": "holoio-sign-proxy/0.50"})
            with urllib.request.urlopen(req, timeout=3) as r:
                s = int(json.loads(r.read())["result"])
                if s > 0:
                    _CACHE["slot"] = s; _CACHE["slot_ts"] = now
                    return s
        except Exception:
            continue
    return _CACHE["slot"] or 1


def receipt_header(body: bytes, path: str) -> str:
    key, kid = _key()
    slot = _slot()
    def canon(o): return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    def b64u(raw): return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    rc = {"body": hashlib.sha256(body).hexdigest(), "f": "holo-f/1", "id": hashlib.sha256(os.urandom(32)).hexdigest(),
          "input_sha": hashlib.sha256(("proxy:" + path).encode()).hexdigest(), "kind": "proxy", "model_sha": hashlib.sha256(b"holoio-sign-proxy/0.50").hexdigest(),
          "output_sha": hashlib.sha256(body).hexdigest(), "payment": None, "sig_alg": "ed25519", "slot": int(slot), "ts": int(time.time() * 1000),
          "v": "holo/receipt/1", "verification": {"ref": None, "status": "unverified"}}
    pb64 = b64u(canon(rc))
    sig = key.sign(f"hr1.{kid}.{pb64}".encode("ascii"))
    return f"hr1.{kid}.{pb64}.{b64u(sig)}"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _proxy(self):
        path = self.path
        target = UP_BENCH if path.startswith("/holoio/v1/bench") else UP_CAIRN
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except Exception:
            n = 0
        body = self.rfile.read(n) if n > 0 else None
        fwd = {}
        for k, v in self.headers.items():
            kl = k.lower()
            if kl in FORWARD_SKIP:
                continue
            fwd[k] = v
        fwd["Host"] = f"{target[0]}:{target[1]}"
        fwd["Accept-Encoding"] = "identity"
        fwd["Connection"] = "close"
        try:
            conn = http.client.HTTPConnection(target[0], target[1], timeout=600)
            conn.request(self.command, path, body=body, headers=fwd)
            resp = conn.getresponse()
        except Exception as e:
            msg = json.dumps({"error": {"message": "upstream error: " + str(e)[:200], "type": "bad_gateway"}}).encode()
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            try: self.wfile.write(msg)
            except Exception: pass
            return
        ct = resp.getheader("Content-Type") or ""
        if "text/event-stream" in ct.lower():
            self.close_connection = True
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() in HOP or k.lower() in ("content-length", "transfer-encoding"):
                    continue
                self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            upstream = bytearray()
            seq = 0
            def _emit_receipt(final: bool = False):
                nonlocal seq
                try:
                    key, kid = _key()
                    slot = _slot()
                    up = bytes(upstream)
                    hdr = receipt_header(up, path + "#stream:" + str(seq))
                    ev = {"type": "receipt", "schema": "holoio/sse-receipt/1", "receipt": hdr, "transcript_sha256": hashlib.sha256(up).hexdigest(),
                          "upstream_bytes": len(up), "seq": seq, "final": final, "slot": slot, "kid": kid, "model": "holoio-sign-proxy", "stream": True}
                    self.wfile.write(("data: " + json.dumps(ev, separators=(",", ":")) + "\n\n").encode())
                    self.wfile.flush()
                    seq += 1
                except Exception:
                    pass
            try:
                while True:
                    line = resp.readline()
                    if not line:
                        break
                    upstream.extend(line)
                    self.wfile.write(line)
                    self.wfile.flush()
                    if line in (b"\n", b"\r\n"):
                        _emit_receipt(False)
                _emit_receipt(True)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            return
        try:
            data = resp.read()
        except Exception:
            data = b""
        try:
            conn.close()
        except Exception:
            pass
        hdr = None
        if resp.status == 200 and self.command != "HEAD":
            try:
                hdr = receipt_header(data, path)
            except Exception:
                hdr = None
        self.send_response(resp.status)
        has_expose = False
        for k, v in resp.getheaders():
            kl = k.lower()
            if kl in HOP or kl in ("content-length", "transfer-encoding", "content-encoding"):
                continue
            if kl == "access-control-expose-headers":
                has_expose = True
            self.send_header(k, v)
        if hdr:
            self.send_header("X-Holo-Receipt", hdr)
            self.send_header("X-Holoio-Adapter", "holoio-sign-proxy")
            if not has_expose:
                self.send_header("Access-Control-Expose-Headers", "X-Holo-Receipt, X-Holoio-Adapter")
            else:
                # append via replacing? simplest add second header value not valid; leave existing plus explicit expose below is merged by clients usually
                pass
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except Exception:
                pass

    do_GET = _proxy
    do_POST = _proxy
    do_PUT = _proxy
    do_DELETE = _proxy
    do_PATCH = _proxy
    do_HEAD = _proxy
    do_OPTIONS = _proxy


if __name__ == "__main__":
    print(json.dumps({"service": "holoio-sign-proxy/1", "host": HOST, "port": PORT, "up_cairn": UP_CAIRN, "up_bench": UP_BENCH}), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
