#!/usr/bin/env python3
"""HoloIO OpenAI-compatible adapter with Ed25519 hr1 receipts.

Endpoints on 127.0.0.1:17430 (Caddy exposes /v1/chat/completions, /v1/completions):
  GET  /health
  GET  /v1/models
  POST /v1/chat/completions   (JSON and SSE streaming)
  POST /v1/completions        (legacy completions, JSON and SSE streaming)

Callers supply a HoloSol prepaid key via Authorization: Bearer hs_... or
X-Holosol-Session. The adapter forwards to the routed aichat.fyi swarm and signs
the exact returned response bytes with the node's Ed25519 key (same key pinned in
Solana memo for HoloIO-1), emitting X-Holo-Receipt:
  hr1.holo-gw.<b64url(canonical receipt)>.<b64url(ed25519 signature)>
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PUBLIC = "https://rpc.holosol.xyz"
AICHAT = "https://aichat.fyi/v1/chat/completions"
KEYFILE = pathlib.Path(os.environ.get("HOLOIO_ADAPTER_KEYFILE", "/etc/holoio/keys/holoio1_ed25519.json"))
HOST = os.environ.get("HOLOIO_ADAPTER_HOST", "127.0.0.1")
PORT = int(os.environ.get("HOLOIO_ADAPTER_PORT", "17430"))
DEFAULT_MODEL = os.environ.get("HOLOIO_ADAPTER_DEFAULT_MODEL", "holowire-qwen3.5-9b")
SESSION_RE = re.compile(r"^hs_[A-Za-z0-9_-]{8,80}$")
RPC_URLS = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com", "https://solana.drpc.org"]

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

_CACHE = {"key": None, "key_mtime": 0.0, "models": None, "models_ts": 0.0, "slot": 0, "slot_ts": 0.0}


def canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def load_key():
    now = time.time()
    try:
        mt = KEYFILE.stat().st_mtime
    except Exception:
        mt = 0.0
    if _CACHE["key"] is not None and _CACHE["key_mtime"] == mt:
        return _CACHE["key"]
    d = json.loads(KEYFILE.read_text())
    seed = bytes.fromhex(d["seed_hex"])
    key = Ed25519PrivateKey.from_private_bytes(seed)
    kid = str(d.get("key_id") or "holo-gw")
    _CACHE["key"] = (key, kid, d.get("public_key_hex"))
    _CACHE["key_mtime"] = mt
    return _CACHE["key"]


def finalized_slot() -> int:
    now = time.time()
    if _CACHE["slot"] > 0 and now - _CACHE["slot_ts"] < 4.0:
        return _CACHE["slot"]
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode()
    for attempt in range(3):
        for url in RPC_URLS:
            try:
                req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "holoio-openai-adapter/1"})
                with urllib.request.urlopen(req, timeout=2.5) as r:
                    j = json.loads(r.read())
                    if isinstance(j.get("result"), int) and j["result"] > 0:
                        _CACHE["slot"] = j["result"]
                        _CACHE["slot_ts"] = now
                        return j["result"]
            except Exception:
                continue
    return _CACHE["slot"]


def model_catalog():
    now = time.time()
    if _CACHE["models"] is not None and now - _CACHE["models_ts"] < 10.0:
        return _CACHE["models"]
    try:
        req = urllib.request.Request(PUBLIC + "/v1/models", headers={"Accept": "application/json", "User-Agent": "holoio-openai-adapter/1"})
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read())
        _CACHE["models"] = d
        _CACHE["models_ts"] = now
        return d
    except Exception:
        return _CACHE["models"] or {"data": []}


def model_sha_for(model_id: str, resolved: str | None = None) -> str:
    data = (model_catalog() or {}).get("data") or []
    names = {model_id, resolved or ""}
    for m in data:
        if not isinstance(m, dict):
            continue
        if m.get("id") in names or m.get("model") in names or m.get("holoio_id") in names:
            if m.get("model_sha"):
                return str(m["model_sha"])
    # fallback: commitment to the resolved model id when no registry sha exists
    return sha256_hex("holoio-model-id:" + (resolved or model_id))


def make_receipt_header(body: bytes, input_sha: str, output_sha: str, model_id: str, resolved: str | None, slot: int) -> tuple[str, dict]:
    key, kid, _pub = load_key()
    rc = {
        "body": sha256_hex(body),
        "f": "holo-f/1",
        "id": sha256_hex(os.urandom(32)),
        "input_sha": input_sha,
        "kind": "inference",
        "model_sha": model_sha_for(model_id, resolved),
        "output_sha": output_sha,
        "payment": None,
        "sig_alg": "ed25519",
        "slot": int(slot),
        "ts": int(time.time() * 1000),
        "v": "holo/receipt/1",
        "verification": {"ref": None, "status": "unverified"},
    }
    payload_b64 = b64u(canonical_json(rc))
    signing_input = f"hr1.{kid}.{payload_b64}".encode("ascii")
    sig_b64 = b64u(key.sign(signing_input))
    return f"hr1.{kid}.{payload_b64}.{sig_b64}", rc


def extract_session(headers) -> str:
    auth = headers.get("Authorization") or headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if SESSION_RE.match(tok):
            return tok
    tok = (headers.get("X-Holosol-Session") or headers.get("x-holosol-session") or "").strip()
    if SESSION_RE.match(tok):
        return tok
    return ""


def upstream_chat(session: str, model: str, messages: list, max_tokens: int | None, extra: dict | None = None) -> dict:
    body = {"model": model or DEFAULT_MODEL, "messages": messages, "max_tokens": int(max_tokens or 512), "stream": False}
    if extra:
        for k in ("temperature", "top_p", "stop", "presence_penalty", "frequency_penalty", "seed"):
            if k in extra and extra[k] is not None:
                body[k] = extra[k]
    data = json.dumps(body).encode()
    req = urllib.request.Request(AICHAT, data=data, method="POST", headers={
        "User-Agent": "Mozilla/5.0",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Holosol-Session": session,
    })
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            raw = r.read()
            hdrs = {k.lower(): v for k, v in r.headers.items()}
            return {"status": r.status, "json": json.loads(raw), "headers": hdrs, "raw": raw}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"error": {"message": raw.decode("utf-8", "replace")[:400], "type": "upstream_error"}}
        return {"status": e.code, "json": parsed, "headers": {k.lower(): v for k, v in e.headers.items()}, "raw": raw}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, content_type: str = "application/json; charset=utf-8", extra_headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Holosol-Session")
        self.send_header("Access-Control-Expose-Headers", "X-Holo-Receipt, X-Holoio-Adapter, X-Aichat-Resolved-Model, X-Holoio-Upstream-Receipt-Sha256")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _error(self, status: int, message: str, code: str = "invalid_request_error", type_: str = "invalid_request_error"):
        body = json.dumps({"error": {"message": message, "type": type_, "param": None, "code": code}}).encode()
        self._send(status, body)

    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self._send(200, json.dumps({"ok": True, "service": "holoio-openai-adapter/1", "kid": load_key()[1]}).encode())
        if path == "/v1/models":
            cat = model_catalog()
            data = []
            for m in (cat.get("data") or []):
                if isinstance(m, dict) and m.get("id"):
                    created = int((m.get("created") or 0)) if isinstance(m.get("created"), (int, float)) else 0
                    entry = {"id": m["id"], "object": "model", "created": created, "owned_by": m.get("owned_by") or "holoio"}
                    data.append(entry)
            return self._send(200, json.dumps({"object": "list", "data": data}).encode())
        return self._error(404, "Not found", "not_found")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/v1/chat/completions", "/v1/completions"):
            return self._error(404, "Not found", "not_found")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 2_000_000:
                raise ValueError("invalid content length")
            req = json.loads(self.rfile.read(n))
        except Exception as e:
            return self._error(400, "Invalid JSON body: " + str(e)[:120])
        session = extract_session(self.headers)
        if not session:
            return self._error(401, "Provide a HoloSol prepaid key: Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
        model = str(req.get("model") or DEFAULT_MODEL).strip()
        if path == "/v1/chat/completions":
            messages = req.get("messages")
            if not isinstance(messages, list) or not messages:
                return self._error(400, "messages must be a non-empty list", "invalid_messages")
            output_kind = "chat"
            input_obj = {"model": model, "messages": messages}
        else:
            prompt = req.get("prompt")
            if isinstance(prompt, list):
                prompt = "".join(str(x) for x in prompt)
            if not isinstance(prompt, str):
                return self._error(400, "prompt is required", "invalid_prompt")
            messages = [{"role": "user", "content": prompt}]
            output_kind = "completion"
            input_obj = {"model": model, "prompt": prompt}
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable; retry", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, messages, req.get("max_tokens") or req.get("max_completion_tokens"), req)
        if up["status"] != 200:
            err = up["json"]
            if not isinstance(err, dict) or "error" not in err:
                err = {"error": {"message": "Upstream error", "type": "upstream_error"}}
            body = json.dumps(err).encode()
            return self._send(up["status"], body)
        uj = up["json"]
        choice = (uj.get("choices") or [{}])[0]
        content = ((choice.get("message") or {}).get("content") if output_kind == "chat" else None)
        if content is None:
            content = ((choice.get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": max(1, sum(len(json.dumps(m)) for m in messages) // 4), "completion_tokens": max(1, len(content) // 4), "total_tokens": 0}
        if not usage.get("total_tokens"):
            usage["total_tokens"] = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
        created = int(time.time())
        input_sha = sha256_hex(canonical_json(input_obj))
        output_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "openai-chat" if output_kind == "chat" else "openai-completions", "X-Aichat-Resolved-Model": resolved}
        if up["headers"].get("x-holo-receipt"):
            extra["X-Holoio-Upstream-Receipt-Sha256"] = sha256_hex(up["headers"]["x-holo-receipt"])
        stream = bool(req.get("stream"))
        if output_kind == "chat":
            cid = "chatcmpl-" + uuid.uuid4().hex[:24]
            base = {"id": cid, "object": "chat.completion", "created": created, "model": resolved}
            if not stream:
                obj = dict(base, choices=[{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}], usage=usage)
                body = json.dumps(obj, separators=(",", ":")).encode()
                hdr, rc = make_receipt_header(body, input_sha, output_sha, model, resolved, slot)
                extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, extra_headers=extra)
            c1 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": None}]}
            c2 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}
            body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
            hdr, rc = make_receipt_header(body, input_sha, output_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        cid = "cmpl-" + uuid.uuid4().hex[:24]
        if not stream:
            obj = {"id": cid, "object": "text_completion", "created": created, "model": resolved,
                   "choices": [{"text": content, "index": 0, "logprobs": None, "finish_reason": "stop"}], "usage": usage}
            body = json.dumps(obj, separators=(",", ":")).encode()
            hdr, rc = make_receipt_header(body, input_sha, output_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        c1 = {"id": cid, "object": "text_completion", "created": created, "model": resolved, "choices": [{"text": content, "index": 0, "logprobs": None, "finish_reason": None}]}
        c2 = {"id": cid, "object": "text_completion", "created": created, "model": resolved, "choices": [{"text": "", "index": 0, "logprobs": None, "finish_reason": "stop"}], "usage": usage}
        body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
        hdr, rc = make_receipt_header(body, input_sha, output_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(json.dumps({"service": "holoio-openai-adapter/1", "host": HOST, "port": PORT, "kid": load_key()[1]}), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
