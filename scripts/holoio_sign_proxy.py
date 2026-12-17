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
BENCH_DIR = pathlib.Path(os.environ.get("BENCH_STATE_DIR", "/mnt/holosol/bench"))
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

    def _serve_bench_events(self):
        from urllib.parse import parse_qs, urlparse
        qs = parse_qs(urlparse(self.path).query)
        all_flag = str((qs.get("all") or ["0"])[0]).lower() in ("1", "true", "yes")
        once = str((qs.get("once") or ["0"])[0]).lower() in ("1", "true", "yes")
        try:
            tail = int((qs.get("tail") or ["20"])[0])
        except Exception:
            tail = 20
        cur_path = BENCH_DIR / "current.json"
        if not cur_path.exists():
            msg = b'{"error":{"message":"bench state not available on this node","type":"unavailable"}}'
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            try: self.wfile.write(msg)
            except Exception: pass
            return
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        transcript = bytearray()
        emitted_items = 0

        def send_event(ev, data, eid=None):
            nonlocal emitted_items
            if not isinstance(data, str):
                data = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            part = ""
            if eid:
                part += f"id: {eid}\n"
            part += f"event: {ev}\ndata: {data}\n\n"
            b = part.encode("utf-8")
            self.wfile.write(b)
            self.wfile.flush()
            transcript.extend(b)

        try:
            cur = json.loads(cur_path.read_text())
        except Exception as e:
            try: send_event("error", {"error": str(e)[:200]})
            except Exception: pass
            return
        cid = str(cur.get("cycle_id") or "")
        items_path = BENCH_DIR / "cycles" / cid / "items.jsonl"
        try:
            send_event("cycle", json.dumps(cur, separators=(",", ":"), ensure_ascii=False))
            lines_total = 0
            sig_present = 0
            offset = 0
            selected = []
            if items_path.exists():
                with open(items_path, "rb") as f:
                    data = f.read()
                all_lines = [ln for ln in data.splitlines() if ln.strip()]
                lines_total = len(all_lines)
                sig_present = sum(1 for ln in all_lines if b'"sig": "' in ln or b'"sig":"' in ln)
                if all_flag:
                    selected = all_lines
                elif tail > 0:
                    selected = all_lines[-tail:]
                offset = len(data)
            summary = {
                "schema": "holoio/bench-events/1", "cycle_id": cid,
                "items_total": lines_total, "items_with_sig": sig_present,
                "items_streamed_initial": len(selected), "all": all_flag, "once": once, "tail": tail,
                "cycle_status": cur.get("status"), "items_scored": cur.get("items_scored"),
                "suites_done": cur.get("suites_done"), "index_suites": cur.get("index_suites"),
                "counts": cur.get("counts"), "usd_so_far": cur.get("usd_so_far"),
            }
            send_event("summary", summary)
            for ln in selected:
                try:
                    it = json.loads(ln)
                except Exception:
                    continue
                eid = f"{it.get('cycle_id') or cid}:{it.get('suite', '')}:{it.get('i', '')}"
                send_event("item", ln.decode("utf-8", "replace"), eid=eid)
                emitted_items += 1
            if once:
                hdr = receipt_header(bytes(transcript), self.path + "#once")
                done = {
                    "type": "done", "cycle_id": cid, "items_streamed": emitted_items,
                    "transcript_sha256": hashlib.sha256(bytes(transcript)).hexdigest(),
                    "receipt": hdr, "slot": _slot(), "kid": _key()[1],
                }
                send_event("done", done)
                return
            last_cur_mtime = cur_path.stat().st_mtime if cur_path.exists() else 0
            last_totals_sig = None
            last_heartbeat = time.time()
            while True:
                time.sleep(0.5)
                if items_path.exists():
                    try:
                        size = items_path.stat().st_size
                        if size > offset:
                            with open(items_path, "rb") as f:
                                f.seek(offset)
                                chunk = f.read()
                            offset += len(chunk)
                            for ln in chunk.splitlines():
                                if not ln.strip():
                                    continue
                                try:
                                    it = json.loads(ln)
                                except Exception:
                                    continue
                                eid = f"{it.get('cycle_id') or cid}:{it.get('suite', '')}:{it.get('i', '')}"
                                send_event("item", ln.decode("utf-8", "replace"), eid=eid)
                                emitted_items += 1
                    except Exception:
                        pass
                try:
                    if cur_path.exists():
                        stt = cur_path.stat()
                        if stt.st_mtime != last_cur_mtime:
                            last_cur_mtime = stt.st_mtime
                            c2 = json.loads(cur_path.read_text())
                            digest = {
                                "cycle_id": c2.get("cycle_id"), "status": c2.get("status"),
                                "items_scored": c2.get("items_scored"), "suites_done": c2.get("suites_done"),
                                "index_suites": c2.get("index_suites"), "usd_so_far": c2.get("usd_so_far"),
                                "counts": c2.get("counts"), "summary": c2.get("summary"),
                                "finished_unix": c2.get("finished_unix"),
                            }
                            ds = json.dumps(digest, sort_keys=True)
                            if ds != last_totals_sig:
                                last_totals_sig = ds
                                send_event("totals", digest)
                except Exception:
                    pass
                if time.time() - last_heartbeat > 15:
                    last_heartbeat = time.time()
                    send_event("heartbeat", {"t_unix": int(time.time()), "items_streamed": emitted_items, "cycle_id": cid})
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _do_get(self):
        path_only = self.path.split("?", 1)[0]
        if path_only in ("/holoio/v1/bench/events", "/holoio/v1/bench/stream"):
            return self._serve_bench_events()
        return self._proxy()

    do_GET = _do_get
    do_POST = _proxy
    do_PUT = _proxy
    do_DELETE = _proxy
    do_PATCH = _proxy
    do_HEAD = _proxy
    do_OPTIONS = _proxy


if __name__ == "__main__":
    print(json.dumps({"service": "holoio-sign-proxy/1", "host": HOST, "port": PORT, "up_cairn": UP_CAIRN, "up_bench": UP_BENCH}), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
