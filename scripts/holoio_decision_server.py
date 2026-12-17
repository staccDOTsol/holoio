#!/usr/bin/env python3
"""HoloIO decision specialist service (holoio-decision.service, 127.0.0.1:17427).

Wraps local llama.cpp native System One API (llama-server 127.0.0.1:17425) running
NVIDIA-Nemotron-3.5-Decision-8B Q5_K_M GGUF. Exposes:
  GET  /holoio/v1/decision/health
  GET  /holoio/v1/decision/specialists
  POST /holoio/v1/decision          body: System One request {state, questions, ...}
  POST /holoio/v1/decision/route    body: {state, candidates: {name: description}} -> choice+probabilities
Every success response carries an hr1 Ed25519 receipt (X-Holo-Receipt) over the exact body bytes.
This model is a bidirectional decision scorer, not a chat-completion model.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
for p in (str(HERE), "/opt/holoio-decision/lib", "/opt/holoio-mime/lib", "/opt/holoio-webrtc/lib"):
    if p not in sys.path and pathlib.Path(p).is_dir():
        sys.path.insert(0, p)

import holoio_openai_adapter as adapter  # noqa: E402
import holowire_nvidia as nvidia  # noqa: E402

# Keep receipt signing fully local/non-blocking (no PUBLIC /v1/models or /manifest fetch from
# inside the health path, which would deadlock the registry probing this endpoint).
_DECISION_MODEL_SHA = adapter.sha256_hex("holoio-model-id:nemotron-3.5-decision-8b-q5_k_m")
adapter.model_catalog = lambda: {"data": [{"id": "nvidia/NVIDIA-Nemotron-3.5-Decision-8B", "model_sha": _DECISION_MODEL_SHA}]}
adapter.current_manifest_slot = lambda: 482468394

HOST = "127.0.0.1"
PORT = int(os.environ.get("HOLOIO_DECISION_PORT", "17427"))
LLAMA = os.environ.get("HOLOIO_DECISION_LLAMA_URL", "http://127.0.0.1:17425")
ARTIFACT_PATH = pathlib.Path("/opt/holoio-decision/artifact.json")
HEALTH_CACHE = {"ts": 0.0, "ok": True, "json": None, "refreshing": False}
_SLOT = {"v": 0, "started": False}


def _slot_loop():
    while True:
        try:
            s = adapter.finalized_slot()
            if s and int(s) > 0:
                _SLOT["v"] = int(s)
        except Exception:
            pass
        time.sleep(8)


def _ensure_slot_thread():
    if not _SLOT["started"]:
        _SLOT["started"] = True
        threading.Thread(target=_slot_loop, daemon=True).start()


def _fast_slot() -> int:
    _ensure_slot_thread()
    if _SLOT["v"] > 0:
        return int(_SLOT["v"])
    try:
        return int(getattr(adapter, "_CACHE", {}).get("slot") or 0)
    except Exception:
        return 0


def _artifact() -> dict:
    try:
        return json.loads(ARTIFACT_PATH.read_text())
    except Exception:
        return {}


def _llama(path: str, payload: dict | None = None, timeout: float = 120.0) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(LLAMA + path, data=data, method="POST" if data is not None else "GET",
                                 headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "holoio-decision/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            j = json.loads(raw)
        except Exception:
            j = {"error": {"message": raw.decode("utf-8", "replace")[:300], "type": "upstream_error"}}
        return e.code, j


def _refresh_health() -> None:
    try:
        now = time.time()
        st, j = _llama("/health", None, timeout=4.0)
        ok = st == 200 and str(j.get("status") or "").lower() in ("ok", "no slot available", "loading model")
        HEALTH_CACHE.update({"ts": now, "ok": ok, "json": j, "refreshing": False})
    except Exception as e:
        HEALTH_CACHE.update({"ts": time.time(), "ok": False, "json": {"error": str(e)[:160]}, "refreshing": False})


def _llama_health() -> tuple[bool, dict]:
    now = time.time()
    if now - HEALTH_CACHE["ts"] >= 10.0 and not HEALTH_CACHE.get("refreshing"):
        HEALTH_CACHE["refreshing"] = True
        threading.Thread(target=_refresh_health, daemon=True).start()
    return bool(HEALTH_CACHE["ok"]), HEALTH_CACHE["json"] or {}


def _session(headers) -> str:
    return adapter.extract_session(headers)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, obj: dict, input_sha: str, sign: bool = True, extra_headers: dict | None = None):
        body = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8", "Content-Length": str(len(body)),
                   "Access-Control-Allow-Origin": "*", "Access-Control-Expose-Headers": "X-Holo-Receipt, X-Holoio-Adapter",
                   "X-Holoio-Adapter": "holoio-decision", "Cache-Control": "no-store"}
        if sign:
            slot = _fast_slot()
            if slot > 0:
                hdr, _rc = adapter.make_receipt_header(body, input_sha, adapter.sha256_hex(body),
                                                       "nvidia/NVIDIA-Nemotron-3.5-Decision-8B", "nemotron-3.5-decision-8b-q5_k_m", slot)
                headers["X-Holo-Receipt"] = hdr
        if extra_headers:
            headers.update(extra_headers)
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _err(self, status: int, code: str, message: str, input_sha: str):
        self._send(status, {"error": {"message": message[:300], "type": "decision_error", "code": code}}, input_sha, sign=True)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Holosol-Session")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/holoio/v1/decision/health", "/health"):
            ok, lh = _llama_health()
            art = _artifact()
            obj = {"ok": ok, "service": "holoio-decision/1", "model": "nvidia/NVIDIA-Nemotron-3.5-Decision-8B",
                   "serving": "llama.cpp System One API (/v1/systemone)", "artifact": art, "llama_health": lh,
                   "specialists": nvidia.DECISION_INFO["specialists"], "canonical": False}
            self._send(200 if ok else 503, obj, adapter.sha256_hex("GET " + path), sign=True)
            return
        if path == "/holoio/v1/decision/specialists":
            art = _artifact()
            obj = {"schema": "holoio/decision-specialists/1", "model": nvidia.DECISION_INFO["holoio_id"],
                   "roles": nvidia.DECISION_INFO["specialists"], "source_url": nvidia.DECISION_INFO["source_url"],
                   "license": nvidia.DECISION_INFO["license"], "artifact": art,
                   "endpoints": {"decision": "/holoio/v1/decision", "route": "/holoio/v1/decision/route",
                                 "health": "/holoio/v1/decision/health"},
                   "note": "bidirectional per-question decision scorer; not a chat model", "canonical": False}
            self._send(200, obj, adapter.sha256_hex("GET " + path), sign=True)
            return
        self._err(404, "not_found", "not found", adapter.sha256_hex("GET " + path))

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if 0 < n <= 2_000_000 else b""
        input_sha = adapter.sha256_hex(raw)
        if not _session(self.headers):
            self._err(401, "missing_api_key", "Provide Authorization: Bearer hs_... or X-Holosol-Session", input_sha)
            return
        try:
            req = json.loads(raw) if raw else {}
            if not isinstance(req, dict):
                raise ValueError("JSON object required")
        except Exception as e:
            self._err(400, "invalid_json", str(e)[:200], input_sha)
            return
        if path == "/holoio/v1/decision":
            ok, _lh = _llama_health()
            if not ok:
                self._err(503, "decision_unavailable", "local decision model is not ready", input_sha)
                return
            state = req.get("state")
            questions = req.get("questions")
            if state is None or not isinstance(questions, dict) or not (1 <= len(questions) <= 128):
                self._err(400, "invalid_request", "state and non-empty questions object (1..128) required", input_sha)
                return
            payload = {k: v for k, v in req.items() if k not in ("model",)}
            payload["model"] = "nvidia/NVIDIA-Nemotron-3.5-Decision-8B"
            try:
                st, j = _llama("/v1/systemone", payload, timeout=120.0)
            except Exception as e:
                self._err(502, "upstream_error", "decision forward failed: " + str(e)[:200], input_sha)
                return
            if st != 200 or not isinstance(j, dict) or "answers" not in j:
                self._err(st if st >= 400 else 502, "upstream_error", json.dumps(j)[:260], input_sha)
                return
            art = _artifact()
            out = dict(j)
            out["x_holoio"] = {
                "model_id": nvidia.DECISION_INFO["id"], "holoio_id": nvidia.DECISION_INFO["holoio_id"],
                "f_version": "holo-f/1", "manifest_slot": adapter.current_manifest_slot(),
                "artifact_sha256": art.get("gguf_sha256"), "gguf": art.get("gguf_path"),
                "specialists": nvidia.DECISION_INFO["specialists"], "source_url": nvidia.DECISION_INFO["source_url"],
                "license": nvidia.DECISION_INFO["license"], "canonical": False,
                "note": "one bidirectional forward pass per question; probabilities are confidence scores, not calibrated correctness",
            }
            self._send(200, out, input_sha, sign=True)
            return
        if path == "/holoio/v1/decision/route":
            ok, _lh = _llama_health()
            if not ok:
                self._err(503, "decision_unavailable", "local decision model is not ready", input_sha)
                return
            state = req.get("state")
            cands = req.get("candidates")
            criteria: dict[str, str] = {}
            if isinstance(cands, dict):
                criteria = {str(k): str(v) for k, v in cands.items()}
            elif isinstance(cands, list):
                criteria = {str(k): str(k) for k in cands}
            if state is None or len(criteria) < 2 or len(criteria) > 64:
                self._err(400, "invalid_request", "state and 2..64 candidates {name: description} required", input_sha)
                return
            question = str(req.get("instructions") or "Which candidate is the best choice for this task?")
            qname = str(req.get("question_name") or "route")
            payload = {"model": "nvidia/NVIDIA-Nemotron-3.5-Decision-8B", "state": state,
                       "questions": {qname: {"type": "choice", "instructions": question, "criteria": criteria}}}
            try:
                st, j = _llama("/v1/systemone", payload, timeout=120.0)
            except Exception as e:
                self._err(502, "upstream_error", "decision forward failed: " + str(e)[:200], input_sha)
                return
            if st != 200 or not isinstance(j, dict) or "answers" not in j:
                self._err(st if st >= 400 else 502, "upstream_error", json.dumps(j)[:260], input_sha)
                return
            ans = (j.get("answers") or {}).get(qname) or {}
            art = _artifact()
            out = {"schema": "holoio/decision-route/1", "question": qname, "decision": ans,
                   "choice": ans.get("choice") or ans.get("label") or ans.get("answer"),
                   "probabilities": ans.get("probabilities") or ans.get("probability"), "answers": j.get("answers"),
                   "usage": j.get("usage"), "model": j.get("model") or "nvidia/NVIDIA-Nemotron-3.5-Decision-8B",
                   "candidate_count": len(criteria),
                   "x_holoio": {"artifact_sha256": art.get("gguf_sha256"), "specialists": ["model-router", "decision-router", "tool-selector"],
                                "f_version": "holo-f/1", "manifest_slot": adapter.current_manifest_slot(), "canonical": False}}
            self._send(200, out, input_sha, sign=True)
            return
        self._err(404, "not_found", "not found", input_sha)


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    main()
