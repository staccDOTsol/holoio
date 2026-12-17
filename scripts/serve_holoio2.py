#!/usr/bin/env python3
"""HoloIO-2 local serving worker (NumPy reference kernel, greedy bytes).

Runs on existing chi-1 / lt-1 nodes behind holo-gw `/holoio/v2/run`.
Loads /opt/holoio-bench/hf_upload/HoloIO-2/model.safetensors, serves real
protocol-generation outputs and reports the checkpoint sha256 in every reply.
"""
from __future__ import annotations
import hashlib, json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from holoio.st import load_file, load_metadata
from holoio.model_np import NumpyByteLlama
from holoio.vocab import TASKS_V2, DEFAULT_CFG, EOS
from holoio.corpus import prompt_for

CHECKPOINT = os.environ.get("HOLOIO2_CHECKPOINT", "/opt/holoio-bench/hf_upload/HoloIO-2/model.safetensors")
PORT = int(os.environ.get("HOLOIO2_PORT", "17420"))
HOST = os.environ.get("HOLOIO2_HOST", "127.0.0.1")

def file_sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

T0 = time.time()
MODEL_SHA = file_sha(CHECKPOINT)
tensors = load_file(CHECKPOINT)
meta = load_metadata(CHECKPOINT)
cfg = json.loads(meta["config"]) if meta.get("config") else DEFAULT_CFG
MODEL = NumpyByteLlama(cfg, tensors)
NPARAMS = MODEL.nparams()
LOCK = threading.Lock()

def max_new_for(task: str, src: bytes) -> int:
    if task in ("echo", "frame"):
        return len(src) + 4
    if task == "bt_hs":
        return 72
    if task == "bt_msg":
        return len(src) + 8
    if task == "tracker":
        return 40
    if task == "ctx":
        return 8
    if task == "ack":
        return len(src) + 8
    if task == "dns_q":
        return len(src) + 8
    if task == "http_req":
        return len(src) + 64
    if task == "http_resp":
        return len(src) + 80
    if task == "bt_ext":
        return 64
    raise ValueError(f"unknown task {task!r}")

def run_task(task: str, src: bytes) -> bytes:
    if task not in TASKS_V2:
        raise ValueError(f"unknown task {task!r}; supported: {sorted(TASKS_V2)}")
    if len(src) > 1024:
        raise ValueError("src too large")
    prompt = prompt_for(TASKS_V2[task], src)
    with LOCK:
        return MODEL.generate(prompt, max_new=max_new_for(task, src), eos=EOS)

class Handler(BaseHTTPRequestHandler):
    server_version = "holoio2-serve/1"
    def log_message(self, fmt, *args):
        pass
    def _send(self, status: int, body: dict):
        raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        if self.path.split("?", 1)[0] == "/health":
            self._send(200, {
                "ok": True, "model": "holoio-2", "model_sha": MODEL_SHA,
                "params": NPARAMS, "backend": "numpy-reference", "uptime_s": round(time.time() - T0, 1),
                "tasks": sorted(TASKS_V2),
            })
        else:
            self._send(404, {"error": "not found"})
    def do_POST(self):
        if self.path.split("?", 1)[0] != "/run":
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("content-length", "0"))
            if n <= 0 or n > 65536:
                raise ValueError("bad content length")
            req = json.loads(self.rfile.read(n))
            task = str(req["task"])
            src = bytes.fromhex(str(req["src_hex"]).strip())
            out = run_task(task, src)
        except Exception as e:
            return self._send(400, {"error": f"{type(e).__name__}: {e}"})
        self._send(200, {
            "model": "holoio-2", "model_sha": MODEL_SHA, "task": task,
            "input_sha": hashlib.sha256(src).hexdigest(),
            "output_sha": hashlib.sha256(out).hexdigest(),
            "output_hex": out.hex(), "output_len": len(out),
            "verification": {"status": "unverified", "ref": None},
        })

if __name__ == "__main__":
    print(json.dumps({"event": "loaded", "checkpoint": CHECKPOINT, "model_sha": MODEL_SHA,
                      "params": NPARAMS, "listen": f"{HOST}:{PORT}"}), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
