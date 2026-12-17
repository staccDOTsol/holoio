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

try:
    import holoio_mcp
except Exception:
    holoio_mcp = None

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
    tok = (headers.get("x-api-key") or headers.get("X-Api-Key") or headers.get("x-goog-api-key") or "").strip()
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


_MCP = {"server": None}


def mcp_server():
    if holoio_mcp is None:
        return None
    if _MCP["server"] is None:
        _MCP["server"] = holoio_mcp.McpServer(chat_fn=upstream_chat)
    return _MCP["server"]


_BATCHES: dict[str, dict] = {}


def anthropic_to_openai(body: dict) -> tuple[list, str, int]:
    msgs = []
    sys_prompt = body.get("system")
    if isinstance(sys_prompt, list):
        sys_prompt = " ".join(str(b.get("text") or "") for b in sys_prompt if isinstance(b, dict))
    if isinstance(sys_prompt, str) and sys_prompt.strip():
        msgs.append({"role": "system", "content": sys_prompt})
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        if role not in ("user", "assistant", "system"):
            role = "user"
        c = m.get("content")
        if isinstance(c, list):
            parts = []
            for blk in c:
                if isinstance(blk, dict) and blk.get("type") in ("text", "input_text") and isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
                elif isinstance(blk, str):
                    parts.append(blk)
            c = " ".join(parts)
        if not isinstance(c, str):
            c = str(c or "")
        msgs.append({"role": role, "content": c})
    model = str(body.get("model") or DEFAULT_MODEL)
    max_tokens = int(body.get("max_tokens") or 512)
    return msgs, model, max_tokens


def anthropic_message_obj(msg_id: str, resolved: str, content: str, usage: dict) -> dict:
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    return {
        "id": msg_id, "type": "message", "role": "assistant", "model": resolved,
        "content": [{"type": "text", "text": content}],
        "stop_reason": "end_turn", "stop_sequence": None,
        "usage": {"input_tokens": in_tok, "output_tokens": out_tok},
    }


def anthropic_sse_body(msg_id: str, resolved: str, content: str, usage: dict) -> bytes:
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    msg0 = {"id": msg_id, "type": "message", "role": "assistant", "model": resolved, "content": [], "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": in_tok, "output_tokens": 0}}
    events = [
        ("message_start", {"type": "message_start", "message": msg0}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("ping", {"type": "ping"}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": content}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": out_tok}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    out = []
    for ev, payload in events:
        out.append(f"event: {ev}\ndata: " + json.dumps(payload, separators=(",", ":")) + "\n\n")
    return "".join(out).encode()


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def gemini_to_openai(body: dict) -> tuple[list, str, int]:
    msgs = []
    sysi = body.get("systemInstruction") or body.get("system_instruction")
    if isinstance(sysi, dict):
        parts = sysi.get("parts") or []
        sp = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
    elif isinstance(sysi, str):
        sp = sysi.strip()
    else:
        sp = ""
    if sp:
        msgs.append({"role": "system", "content": sp})
    for c in body.get("contents") or []:
        if not isinstance(c, dict):
            continue
        role = "assistant" if str(c.get("role") or "user") in ("model", "assistant") else "user"
        parts = c.get("parts") or []
        txt = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str))
        if txt.strip():
            msgs.append({"role": role, "content": txt})
    gc = body.get("generationConfig") or body.get("generation_config") or {}
    max_tokens = int(gc.get("maxOutputTokens") or gc.get("max_output_tokens") or body.get("max_tokens") or 512)
    return msgs, max_tokens


def gemini_response(content: str, resolved: str, usage: dict, finish: str | None = "STOP") -> dict:
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    return {
        "candidates": [{"content": {"parts": [{"text": content}], "role": "model"}, "finishReason": finish, "index": 0}],
        "usageMetadata": {"promptTokenCount": in_tok, "candidatesTokenCount": out_tok, "totalTokenCount": in_tok + out_tok},
        "modelVersion": resolved, "responseId": "resp_" + uuid.uuid4().hex[:20],
    }


_RESPONSES: dict[str, dict] = {}


def responses_to_openai(body: dict):
    sys_msgs = []
    msgs = []
    instr = body.get("instructions")
    if isinstance(instr, str) and instr.strip():
        sys_msgs.append({"role": "system", "content": instr})
    inp = body.get("input")
    if isinstance(inp, str):
        msgs.append({"role": "user", "content": inp})
    elif isinstance(inp, list):
        for item in inp:
            if not isinstance(item, dict):
                continue
            typ = item.get("type")
            if typ == "function_call_output":
                msgs.append({"role": "user", "content": f"Tool output for call {item.get('call_id')}: {item.get('output')}"})
                continue
            role = str(item.get("role") or "user")
            if role == "developer":
                role = "system"
            if role not in ("user", "assistant", "system"):
                role = "user"
            c = item.get("content")
            if isinstance(c, list):
                parts = []
                for blk in c:
                    if isinstance(blk, dict):
                        if isinstance(blk.get("text"), str):
                            parts.append(blk["text"])
                    elif isinstance(blk, str):
                        parts.append(blk)
                c = " ".join(parts)
            if not isinstance(c, str):
                c = str(c or "")
            if c.strip():
                msgs.append({"role": role, "content": c})
    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        names = []
        for t in tools:
            if isinstance(t, dict):
                nm = t.get("name") or (t.get("function") or {}).get("name")
                if nm:
                    names.append(str(nm))
        if names:
            sys_msgs.append({"role": "system", "content": "Available tools for this response: " + ", ".join(names) + ". If a tool call is required, state the tool and arguments clearly."})
    max_tokens = int(body.get("max_output_tokens") or body.get("max_tokens") or 512)
    if sys_msgs:
        merged = "\n".join(str(x.get("content") or "").strip() for x in sys_msgs if str(x.get("content") or "").strip())
        msgs = ([{"role": "system", "content": merged}] if merged else []) + [m for m in msgs if m.get("role") != "system"]
    return msgs, max_tokens


def responses_object(resp_id: str, model: str, resolved: str, content: str, usage: dict, created_at: int, instructions=None, max_output_tokens=None, tools=None, reasoning=None, background=False) -> dict:
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    mid = "msg_" + uuid.uuid4().hex[:24]
    msg_item = {"id": mid, "type": "message", "status": "completed", "role": "assistant",
                "content": [{"type": "output_text", "text": content, "annotations": []}]}
    return {
        "id": resp_id, "object": "response", "created_at": created_at, "status": "completed", "error": None, "incomplete_details": None,
        "instructions": instructions, "max_output_tokens": max_output_tokens, "model": resolved,
        "output": [msg_item], "parallel_tool_calls": True, "previous_response_id": None,
        "reasoning": {"effort": (reasoning or {}).get("effort") if isinstance(reasoning, dict) else None, "summary": None},
        "store": True, "temperature": 1.0, "text": {"format": {"type": "text"}}, "tool_choice": "auto", "tools": tools or [],
        "top_p": 1.0, "truncation": "disabled",
        "usage": {"input_tokens": in_tok, "output_tokens": out_tok, "total_tokens": in_tok + out_tok,
                  "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
        "user": None, "metadata": {}, "background": bool(background),
    }


def responses_sse(resp_id: str, created_at: int, model: str, resolved: str, content: str, usage: dict, instructions=None, max_output_tokens=None, tools=None, reasoning=None, background=False):
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    mid = "msg_" + uuid.uuid4().hex[:24]
    seq = 0
    def ev(name, obj):
        nonlocal seq
        obj = dict(obj); obj["sequence_number"] = seq; seq += 1
        return f"event: {name}\ndata: " + json.dumps(obj, separators=(",", ":")) + "\n\n"
    base_resp = responses_object(resp_id, model, resolved, content, usage, created_at, instructions, max_output_tokens, tools, reasoning, background)
    inprog = dict(base_resp, status="in_progress", output=[])
    out = []
    out.append(ev("response.created", {"type": "response.created", "response": inprog}))
    out.append(ev("response.in_progress", {"type": "response.in_progress", "response": inprog}))
    out.append(ev("response.output_item.added", {"type": "response.output_item.added", "output_index": 0,
                                                "item": {"id": mid, "type": "message", "status": "in_progress", "role": "assistant", "content": []}}))
    out.append(ev("response.content_part.added", {"type": "response.content_part.added", "item_id": mid, "output_index": 0, "content_index": 0,
                                                  "part": {"type": "output_text", "text": "", "annotations": []}}))
    out.append(ev("response.output_text.delta", {"type": "response.output_text.delta", "item_id": mid, "output_index": 0, "content_index": 0, "delta": content}))
    out.append(ev("response.output_text.done", {"type": "response.output_text.done", "item_id": mid, "output_index": 0, "content_index": 0, "text": content}))
    part = {"type": "output_text", "text": content, "annotations": []}
    out.append(ev("response.content_part.done", {"type": "response.content_part.done", "item_id": mid, "output_index": 0, "content_index": 0, "part": part}))
    item = {"id": mid, "type": "message", "status": "completed", "role": "assistant", "content": [part]}
    out.append(ev("response.output_item.done", {"type": "response.output_item.done", "output_index": 0, "item": item}))
    done_resp = dict(base_resp, output=[item])
    out.append(ev("response.completed", {"type": "response.completed", "response": done_resp}))
    return "".join(out).encode(), done_resp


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

    def _anthropic_error(self, status: int, message: str, type_: str = "invalid_request_error"):
        body = json.dumps({"type": "error", "error": {"type": type_, "message": message}}).encode()
        self._send(status, body)

    def _handle_anthropic_post(self, path: str, req: dict, session: str):
        if path == "/v1/messages/count_tokens":
            msgs, model, _ = anthropic_to_openai(req)
            text = " ".join(str(m.get("content") or "") for m in msgs)
            n = max(1, (len(text) + 3) // 4)
            body = json.dumps({"input_tokens": n}).encode()
            in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs}))
            slot = finalized_slot()
            if slot > 0:
                hdr, _rc = make_receipt_header(body, in_sha, sha256_hex(body), model, model, slot)
                return self._send(200, body, extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "anthropic-messages"})
            return self._send(200, body)
        if path == "/v1/messages/batches":
            requests = req.get("requests")
            if not isinstance(requests, list) or not requests:
                return self._anthropic_error(400, "requests must be a non-empty list")
            bid = "msgbatch_" + uuid.uuid4().hex[:24]
            results = []
            succeeded = 0
            created = int(time.time())
            for item in requests[:50]:
                cid = str(item.get("custom_id") or uuid.uuid4().hex[:12])
                params = item.get("params") or {}
                msgs, model, max_tokens = anthropic_to_openai(params)
                up = upstream_chat(session, model, msgs, max_tokens, params)
                if up["status"] == 200:
                    uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
                    resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
                    usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
                    msg = anthropic_message_obj("msg_" + uuid.uuid4().hex[:24], resolved, content, usage)
                    results.append({"custom_id": cid, "result": {"type": "succeeded", "message": msg}})
                    succeeded += 1
                else:
                    results.append({"custom_id": cid, "result": {"type": "errored", "error": {"type": "api_error", "message": "upstream error"}}})
            meta = {"id": bid, "type": "message_batch", "processing_status": "ended",
                    "request_counts": {"processing": 0, "succeeded": succeeded, "errored": len(requests) - succeeded, "canceled": 0, "expired": 0},
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created)),
                    "expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created + 86400)),
                    "results_url": f"/v1/messages/batches/{bid}/results", "archived_at": None}
            _BATCHES[bid] = {"meta": meta, "results": results}
            body = json.dumps(meta).encode()
            return self._send(200, body)
        # /v1/messages
        msgs, model, max_tokens = anthropic_to_openai(req)
        if not msgs:
            return self._anthropic_error(400, "messages required")
        slot = finalized_slot()
        if slot <= 0:
            return self._anthropic_error(503, "Finalized Solana slot unavailable; retry", "overloaded_error")
        up = upstream_chat(session, model, msgs, max_tokens, req)
        if up["status"] != 200:
            err = up["json"]; msg = (err.get("error") or {}).get("message") if isinstance(err, dict) else "upstream error"
            return self._anthropic_error(up["status"], str(msg or "upstream error"), "api_error")
        uj = up["json"]; choice = (uj.get("choices") or [{}])[0]
        content = ((choice.get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        mid = "msg_" + uuid.uuid4().hex[:24]
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs}))
        out_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "anthropic-messages", "X-Aichat-Resolved-Model": resolved}
        if req.get("stream"):
            body = anthropic_sse_body(mid, resolved, content, usage)
            hdr, _rc = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = anthropic_message_obj(mid, resolved, content, usage)
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _rc = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    def do_DELETE(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/holoio/mcp"):
            return self._send(405, json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Method not allowed: use POST on the MCP endpoint"}}).encode(), extra_headers={"Allow": "POST"})
        return self._error(404, "Not found", "not_found")

    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/holoio/mcp", "/holoio/mcp/server-card.json", "/holoio/mcp/spans"):
            srv = mcp_server()
            if srv is None:
                return self._error(404, "MCP not available", "not_found")
            status, hdrs, body = srv.handle_http("GET", path, {k.lower(): v for k, v in self.headers.items()}, b"")
            hdrs = dict(hdrs)
            ct = hdrs.pop("Content-Type", "application/json; charset=utf-8")
            if body and status == 200 and path != "/holoio/mcp/spans":
                try:
                    slot = finalized_slot()
                    if slot > 0:
                        hdr, _ = make_receipt_header(body, sha256_hex(path), sha256_hex(body), "mcp:2026-07-28", "holoio-mcp", slot)
                        hdrs["X-Holo-Receipt"] = hdr
                        hdrs["X-Holoio-Adapter"] = "mcp-2026-07-28"
                except Exception:
                    pass
            return self._send(status, body, content_type=ct, extra_headers=hdrs)
        if path == "/health":
            return self._send(200, json.dumps({"ok": True, "service": "holoio-openai-adapter/1", "kid": load_key()[1]}).encode())
        if path == "/v1/messages/batches" or path.startswith("/v1/messages/batches/"):
            data = list(_BATCHES.values())
            if path == "/v1/messages/batches":
                return self._send(200, json.dumps({"data": [b["meta"] for b in data], "has_more": False, "first_id": data[0]["meta"]["id"] if data else None, "last_id": data[-1]["meta"]["id"] if data else None}).encode())
            rest = path[len("/v1/messages/batches/"):]
            if rest.endswith("/results"):
                bid = rest[:-len("/results")].strip("/")
                b = _BATCHES.get(bid)
                if not b:
                    return self._anthropic_error(404, "Batch not found", "not_found_error")
                lines = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in b["results"])
                return self._send(200, lines.encode(), content_type="application/x-ndjson")
            bid = rest.strip("/")
            b = _BATCHES.get(bid)
            if not b:
                return self._anthropic_error(404, "Batch not found", "not_found_error")
            return self._send(200, json.dumps(b["meta"]).encode())
        if path.startswith("/v1/responses/"):
            rid = path[len("/v1/responses/"):].strip("/")
            r = _RESPONSES.get(rid)
            if not r:
                return self._error(404, "Response not found", "not_found")
            return self._send(200, json.dumps(r).encode())
        if path == "/api/tags":
            cat = model_catalog()
            models = []
            for m in (cat.get("data") or []):
                if isinstance(m, dict) and m.get("id"):
                    mid = m["id"]
                    models.append({"name": mid, "model": mid, "modified_at": iso_now(), "size": 0,
                                   "digest": sha256_hex("holoio-ollama:" + mid),
                                   "details": {"format": "holoio", "family": "holoio", "parameter_size": "", "quantization_level": ""}})
            return self._send(200, json.dumps({"models": models}).encode())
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

    def _handle_gemini_post(self, path: str, query: str, req: dict, session: str):
        from urllib.parse import parse_qs, unquote
        m = re.match(r"^/v1beta/models/(.+?):(generateContent|streamGenerateContent|countTokens)$", path)
        if not m:
            return self._error(404, "Not found", "not_found")
        model = unquote(m.group(1))
        action = m.group(2)
        msgs, max_tokens = gemini_to_openai(req)
        if action == "countTokens":
            text = " ".join(str(x.get("content") or "") for x in msgs)
            n = max(1, (len(text) + 3) // 4)
            body = json.dumps({"totalTokens": n}).encode()
            slot = finalized_slot()
            extra = {"X-Holoio-Adapter": "google-gemini"}
            if slot > 0:
                hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"model": model, "messages": msgs})), sha256_hex(body), model, model, slot)
                extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        if not msgs:
            return self._error(400, "contents required")
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, msgs, max_tokens, req)
        if up["status"] != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs})); out_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "google-gemini", "X-Aichat-Resolved-Model": resolved}
        if action == "streamGenerateContent":
            c1 = gemini_response(content, resolved, usage, finish=None)
            c2 = gemini_response("", resolved, usage, finish="STOP")
            body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\n").encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = gemini_response(content, resolved, usage)
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    def _handle_ollama_or_llama(self, path: str, req: dict, session: str):
        if path == "/api/chat":
            model = str(req.get("model") or DEFAULT_MODEL)
            raw_msgs = req.get("messages") or []
            msgs = []
            for m in raw_msgs:
                if isinstance(m, dict):
                    role = str(m.get("role") or "user")
                    if role not in ("user", "assistant", "system"):
                        role = "user"
                    c = m.get("content")
                    msgs.append({"role": role, "content": c if isinstance(c, str) else str(c or "")})
            if not msgs:
                return self._error(400, "messages required")
            max_tokens = int(req.get("options", {}).get("num_predict") or req.get("max_tokens") or 512) if isinstance(req.get("options"), dict) else int(req.get("max_tokens") or 512)
            stream = bool(req.get("stream", False))
            slot = finalized_slot()
            up = upstream_chat(session, model, msgs, max_tokens, req)
            if up["status"] != 200:
                return self._send(up["status"], json.dumps(up["json"]).encode())
            uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
            resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
            usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
            in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs})); out_sha = sha256_hex(content)
            extra = {"X-Holoio-Adapter": "ollama-chat", "X-Aichat-Resolved-Model": resolved}
            if stream:
                l1 = {"model": resolved, "created_at": iso_now(), "message": {"role": "assistant", "content": content}, "done": False}
                l2 = {"model": resolved, "created_at": iso_now(), "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop",
                      "prompt_eval_count": int(usage.get("prompt_tokens", 0) or 0), "eval_count": int(usage.get("completion_tokens", 0) or 0)}
                body = (json.dumps(l1, separators=(",", ":")) + "\n" + json.dumps(l2, separators=(",", ":")) + "\n").encode()
                if slot > 0:
                    hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, content_type="application/x-ndjson", extra_headers=extra)
            obj = {"model": resolved, "created_at": iso_now(), "message": {"role": "assistant", "content": content}, "done": True, "done_reason": "stop",
                   "prompt_eval_count": int(usage.get("prompt_tokens", 0) or 0), "eval_count": int(usage.get("completion_tokens", 0) or 0)}
            body = json.dumps(obj, separators=(",", ":")).encode()
            if slot > 0:
                hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        if path in ("/api/generate", "/completion"):
            model = str(req.get("model") or DEFAULT_MODEL)
            prompt = req.get("prompt") if path == "/completion" else (req.get("prompt") or req.get("input") or "")
            if not isinstance(prompt, str):
                return self._error(400, "prompt required")
            msgs = []
            if req.get("system"):
                msgs.append({"role": "system", "content": str(req["system"])})
            msgs.append({"role": "user", "content": prompt})
            opts = req.get("options") if isinstance(req.get("options"), dict) else {}
            max_tokens = int(req.get("n_predict") or opts.get("num_predict") or req.get("max_tokens") or 512)
            stream = bool(req.get("stream", False))
            slot = finalized_slot()
            up = upstream_chat(session, model, msgs, max_tokens, req)
            if up["status"] != 200:
                return self._send(up["status"], json.dumps(up["json"]).encode())
            uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
            resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
            usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
            in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs})); out_sha = sha256_hex(content)
            extra = {"X-Holoio-Adapter": "ollama-generate" if path == "/api/generate" else "llama-cpp-completion", "X-Aichat-Resolved-Model": resolved}
            if path == "/completion":
                obj = {"content": content, "stop": True, "model": resolved, "tokens_predicted": int(usage.get("completion_tokens", 0) or 0),
                       "tokens_evaluated": int(usage.get("prompt_tokens", 0) or 0), "truncated": False, "stopped_eos": True, "stopped_limit": False,
                       "stopped_word": False, "stopping_word": "", "timings": {"predicted_per_second": 0}}
                if stream:
                    body = ("data: " + json.dumps({"content": content, "stop": False}, separators=(",", ":")) + "\n\ndata: " + json.dumps({"content": "", "stop": True}, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
                    if slot > 0:
                        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
                    return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
                body = json.dumps(obj, separators=(",", ":")).encode()
                if slot > 0:
                    hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, extra_headers=extra)
            if stream:
                l1 = {"model": resolved, "created_at": iso_now(), "response": content, "done": False}
                l2 = {"model": resolved, "created_at": iso_now(), "response": "", "done": True, "done_reason": "stop",
                      "prompt_eval_count": int(usage.get("prompt_tokens", 0) or 0), "eval_count": int(usage.get("completion_tokens", 0) or 0)}
                body = (json.dumps(l1, separators=(",", ":")) + "\n" + json.dumps(l2, separators=(",", ":")) + "\n").encode()
                if slot > 0:
                    hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, content_type="application/x-ndjson", extra_headers=extra)
            obj = {"model": resolved, "created_at": iso_now(), "response": content, "done": True, "done_reason": "stop",
                   "prompt_eval_count": int(usage.get("prompt_tokens", 0) or 0), "eval_count": int(usage.get("completion_tokens", 0) or 0)}
            body = json.dumps(obj, separators=(",", ":")).encode()
            if slot > 0:
                hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        return self._error(404, "Not found", "not_found")

    def _handle_responses_post(self, req: dict, session: str):
        msgs, max_tokens = responses_to_openai(req)
        if not msgs:
            return self._error(400, "input required", "invalid_input")
        model = str(req.get("model") or DEFAULT_MODEL)
        stream = bool(req.get("stream"))
        background = bool(req.get("background"))
        instructions = req.get("instructions")
        tools = req.get("tools") if isinstance(req.get("tools"), list) else []
        reasoning = req.get("reasoning") if isinstance(req.get("reasoning"), dict) else None
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, msgs, max_tokens, req)
        if up["status"] != 200:
            err = up["json"]
            body = json.dumps(err).encode()
            return self._send(up["status"], body)
        uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        rid = "resp_" + uuid.uuid4().hex[:24]
        created = int(time.time())
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs})); out_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "openai-responses", "X-Aichat-Resolved-Model": resolved}
        if stream:
            body, final_resp = responses_sse(rid, created, model, resolved, content, usage, instructions, req.get("max_output_tokens"), tools, reasoning, background)
            _RESPONSES[rid] = final_resp
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = responses_object(rid, model, resolved, content, usage, created, instructions, req.get("max_output_tokens"), tools, reasoning, background)
        _RESPONSES[rid] = obj
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    def do_POST(self):
        raw_path = self.path
        path = self.path.split("?", 1)[0]
        query = self.path.split("?", 1)[1] if "?" in self.path else ""
        if path.startswith("/holoio/mcp"):
            srv = mcp_server()
            if srv is None:
                return self._error(404, "MCP not available", "not_found")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(max(n, 0), 2_000_000)) if n > 0 else b""
            except Exception:
                raw = b""
            status, hdrs, body = srv.handle_http("POST", path, {k.lower(): v for k, v in self.headers.items()}, raw)
            hdrs = dict(hdrs)
            ct = hdrs.pop("Content-Type", "application/json; charset=utf-8")
            if body and status == 200:
                try:
                    slot = finalized_slot()
                    if slot > 0:
                        hdr, _ = make_receipt_header(body, sha256_hex(raw), sha256_hex(body), "mcp:2026-07-28", "holoio-mcp", slot)
                        hdrs["X-Holo-Receipt"] = hdr
                        hdrs["X-Holoio-Adapter"] = "mcp-2026-07-28"
                except Exception:
                    pass
            return self._send(status, body if body else b"", content_type=ct, extra_headers=hdrs)
        is_gemini = path.startswith("/v1beta/models/")
        if path not in ("/v1/chat/completions", "/v1/completions", "/v1/messages", "/v1/messages/count_tokens", "/v1/messages/batches", "/api/chat", "/api/generate", "/completion", "/v1/responses") and not is_gemini:
            return self._error(404, "Not found", "not_found")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 2_000_000:
                raise ValueError("invalid content length")
            req = json.loads(self.rfile.read(n))
        except Exception as e:
            return self._error(400, "Invalid JSON body: " + str(e)[:120])
        session = extract_session(self.headers)
        if is_gemini and not session:
            from urllib.parse import parse_qs
            qk = (parse_qs(query).get("key") or [""])[0].strip()
            if SESSION_RE.match(qk):
                session = qk
        if path == "/v1/responses":
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            return self._handle_responses_post(req, session)
        if is_gemini and not session:
            return self._error(401, "Provide key query or x-goog-api-key", "missing_api_key")
        if is_gemini:
            return self._handle_gemini_post(path, query, req, session)
        if path in ("/api/chat", "/api/generate", "/completion"):
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            return self._handle_ollama_or_llama(path, req, session)
        if path.startswith("/v1/messages") and not session:
            return self._anthropic_error(401, "Provide a HoloSol prepaid key via x-api-key or Authorization: Bearer hs_...", "authentication_error")
        if not session:
            return self._error(401, "Provide a HoloSol prepaid key: Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
        if path.startswith("/v1/messages"):
            return self._handle_anthropic_post(path, req, session)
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
