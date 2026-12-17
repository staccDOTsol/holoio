#!/usr/bin/env python3
"""HoloIO chat failover proxy: primary RunPod GPU llama.cpp (HoloIO abliterated GGUF), fallback local lt-1 llama.cpp (19126).
Listens on 127.0.0.1:19128 (Caddy /holoio/local-chat-abliterated/* -> here)."""
from __future__ import annotations
import http.server, json, os, socketserver, time, urllib.request, urllib.error

PRIMARY = os.environ.get("HOLOIO_CHAT_PRIMARY", "https://hxlef2epufoq2s-19123.proxy.runpod.net").rstrip("/")
FALLBACK = os.environ.get("HOLOIO_CHAT_FALLBACK", "http://127.0.0.1:19126").rstrip("/")
PORT = int(os.environ.get("HOLOIO_CHAT_FAILOVER_PORT", "19128"))
HEALTH_CACHE_S = 10.0
_state = {"primary_ok": None, "checked": 0.0, "last_primary_err": "", "last_route": "none"}


def primary_ok(force: bool = False) -> bool:
    now = time.time()
    if not force and _state["primary_ok"] is not None and now - _state["checked"] < HEALTH_CACHE_S:
        return bool(_state["primary_ok"])
    ok = False
    try:
        req = urllib.request.Request(PRIMARY + "/health", headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            ok = 200 <= r.status < 300
    except Exception as e:
        _state["last_primary_err"] = str(e)[:160]
        ok = False
    _state["primary_ok"] = ok
    _state["checked"] = now
    return ok


def forward(base: str, method: str, path: str, headers: dict, body: bytes | None, timeout: int):
    hdrs = {"User-Agent": "Mozilla/5.0", "Accept": headers.get("Accept", "application/json")}
    if headers.get("Content-Type"):
        hdrs["Content-Type"] = headers["Content-Type"]
    req = urllib.request.Request(base + path, data=body if method == "POST" else None, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _do(self, method: str):
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if method == "POST" and 0 < length <= 4_000_000 else None
        hdrs_in = {k: v for k, v in self.headers.items()}
        timeout = 180 if path.endswith("/chat/completions") else 20
        route = "primary"
        status, hdrs, raw = 0, {}, b""
        if primary_ok():
            try:
                status, hdrs, raw = forward(PRIMARY, method, self.path, hdrs_in, body, timeout)
                if status in (403, 502, 503, 504) or status == 0:
                    _state["primary_ok"] = False
                    _state["checked"] = time.time()
                    raise RuntimeError("primary_http_%s" % status)
            except Exception as e:
                _state["last_primary_err"] = str(e)[:160]
                status = 0
        if status == 0 or not primary_ok():
            route = "fallback"
            try:
                status, hdrs, raw = forward(FALLBACK, method, self.path, hdrs_in, body, timeout)
            except Exception as e:
                status, raw = 502, json.dumps({"error": {"message": "HoloIO chat upstream unavailable: " + str(e)[:200], "type": "upstream_error"}}).encode()
                hdrs = {"content-type": "application/json"}
        _state["last_route"] = route
        self.send_response(status or 502)
        self.send_header("Content-Type", hdrs.get("content-type", "application/json"))
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Holoio-Chat-Route", route)
        self.send_header("X-Holoio-Chat-Primary", "runpod-gpu" if route == "primary" else "local-fallback")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except BrokenPipeError:
            pass

    def do_GET(self):
        if self.path.split("?", 1)[0] == "/_failover":
            obj = json.dumps({"primary": PRIMARY, "fallback": FALLBACK, "primary_ok": primary_ok(), "last_route": _state["last_route"], "last_primary_err": _state["last_primary_err"]}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(obj))); self.end_headers(); self.wfile.write(obj); return
        self._do("GET")

    def do_POST(self):
        self._do("POST")


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    print(f"holoio-chat-failover listening 127.0.0.1:{PORT} primary={PRIMARY} fallback={FALLBACK}", flush=True)
    Server(("127.0.0.1", PORT), Handler).serve_forever()
