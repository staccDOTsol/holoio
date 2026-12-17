#!/usr/bin/env python3
"""Lightweight local OpenAI-compatible chat server for free/cheap serving on nodes.

Serves a local Hugging Face checkpoint with transformers on CPU (no per-token cost).
Used to keep base chat models live in HoloWire/aichat without renting GPU pods.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import holoio_openai_adapter as _adapter
except Exception:
    if "/opt/holoio-decision" not in sys.path:
        sys.path.insert(0, "/opt/holoio-decision")
    try:
        import holoio_openai_adapter as _adapter
    except Exception:
        _adapter = None

LOCK = threading.Lock()
STATE = {"model": None, "tok": None, "model_id": "local", "base_model_id": "", "t0": time.time(), "device": "cpu", "max_new": 128}
_SIGN = {"slot": 0, "started": False}


def _start_signer():
    if _adapter is None or _SIGN["started"]:
        return
    _SIGN["started"] = True
    def _loop():
        while True:
            try:
                s = _adapter.finalized_slot()
                if s and int(s) > 0:
                    _SIGN["slot"] = int(s)
            except Exception:
                pass
            try:
                _adapter.current_manifest_slot()
            except Exception:
                pass
            try:
                _adapter.model_catalog()
            except Exception:
                pass
            time.sleep(8)
    threading.Thread(target=_loop, daemon=True).start()


def _receipt_header(raw: bytes, input_sha: str, model_id: str):
    if _adapter is None or int(_SIGN.get("slot") or 0) <= 0:
        return None
    try:
        base_id = STATE.get("base_model_id") or model_id
        hdr, _rc = _adapter.make_receipt_header(raw, input_sha, _adapter.sha256_hex(raw), model_id, model_id, int(_SIGN["slot"]),
                                                extra_fields={"base": base_id})
        return hdr
    except Exception:
        return None


def _generate(messages: list, max_new_tokens: int) -> tuple[str, int, int]:
    tok = STATE["tok"]; model = STATE["model"]
    text = None
    try:
        text = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    except TypeError:
        text = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    except Exception:
        text = "\n".join(f"{m.get('role')}: {m.get('content')}" for m in messages) + "\nassistant:"
    enc = tok(text, return_tensors="pt", truncation=True, max_length=4096)
    import torch
    with LOCK, torch.inference_mode():
        out = model.generate(**enc, max_new_tokens=max(1, min(1024, max_new_tokens)), do_sample=False,
                             pad_token_id=tok.eos_token_id)
    gen = out[0][enc["input_ids"].shape[1]:]
    reply = tok.decode(gen, skip_special_tokens=True).strip()
    return reply, int(enc["input_ids"].shape[1]), int(gen.shape[0])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code: int, obj: dict, input_sha: str | None = None, sign: bool = False):
        raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
        hdrs = {"Content-Type": "application/json", "Content-Length": str(len(raw)), "Access-Control-Allow-Origin": "*"}
        if sign and input_sha:
            hdr = _receipt_header(raw, input_sha, STATE["model_id"])
            hdrs["Access-Control-Expose-Headers"] = "X-Holo-Receipt, X-Holoio-Adapter"
            hdrs["X-Holoio-Adapter"] = "holoio-local-chat"
            hdrs["Cache-Control"] = "no-store"
            if hdr:
                hdrs["X-Holo-Receipt"] = hdr
        self.send_response(code)
        for k, v in hdrs.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self):
        self.send_response(204); self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Holosol-Session")
        self.send_header("Content-Length", "0"); self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send(200, {"ok": STATE["model"] is not None, "service": "holoio-local-chat/1", "model": STATE["model_id"],
                             "device": STATE["device"], "uptime_s": round(time.time() - STATE["t0"], 1), "canonical": False})
            return
        if path in ("/v1/models", "/models"):
            self._send(200, {"object": "list", "data": [{"id": STATE["model_id"], "object": "model", "owned_by": "local",
                                                           "created": int(STATE["t0"]), "source": "local-cpu",
                                                           "capabilities": {"completion": True, "chat": True}}]})
            return
        self._send(404, {"error": {"message": "not found", "type": "not_found"}})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/v1/chat/completions", "/chat/completions"):
            self._send(404, {"error": {"message": "not found", "type": "not_found"}}); return
        req_raw = b""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req_raw = self.rfile.read(n) if 0 < n <= 2_000_000 else b""
            req = json.loads(req_raw) if req_raw else {}
            if not isinstance(req, dict):
                raise ValueError("JSON object required")
            msgs = req.get("messages")
            if not isinstance(msgs, list) or not msgs:
                raise ValueError("messages list required")
            max_tokens = int(req.get("max_tokens") or STATE["max_new"])
            reply, pt, ct = _generate(msgs, max_tokens)
        except Exception as e:
            self._send(400, {"error": {"message": str(e)[:300], "type": "invalid_request_error"}}); return
        self._send(200, {
            "id": "chatcmpl-local-" + uuid.uuid4().hex[:20], "object": "chat.completion", "created": int(time.time()),
            "model": STATE["model_id"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct},
            "holoio": {"source": "local-cpu", "self_run": True, "canonical": False},
        }, input_sha=hashlib.sha256(req_raw).hexdigest(), sign=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-path", required=True)
    ap.add_argument("--model-id", required=True)
    ap.add_argument("--base-model-id", default="")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=19125)
    ap.add_argument("--threads", type=int, default=int(os.environ.get("HOLOIO_LOCAL_THREADS", "8")))
    ap.add_argument("--dtype", default=os.environ.get("HOLOIO_LOCAL_DTYPE", "float32"))
    ap.add_argument("--max-new", type=int, default=128)
    a = ap.parse_args()
    os.environ.setdefault("USE_HUB_KERNELS", "0")
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    torch.set_num_threads(a.threads)
    tok = AutoTokenizer.from_pretrained(a.model_path, trust_remote_code=True)
    dtype = torch.bfloat16 if a.dtype == "bfloat16" else torch.float32
    model = AutoModelForCausalLM.from_pretrained(a.model_path, torch_dtype=dtype, trust_remote_code=True)
    model.eval()
    STATE.update({"model": model, "tok": tok, "model_id": a.model_id, "base_model_id": (a.base_model_id or a.model_id), "max_new": a.max_new})
    _start_signer()
    print(json.dumps({"event": "loaded", "model_id": a.model_id, "base_model_id": STATE["base_model_id"], "path": a.model_path, "dtype": a.dtype, "threads": a.threads}), flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
