#!/usr/bin/env python3
"""Serve Qwen4-35B-A3B PEFT category specialists (availability registry compatible /models)."""
from __future__ import annotations

import argparse, hashlib, json, os, pathlib, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("USE_HUB_KERNELS", "0")
import torch

_orig_props = torch.cuda.get_device_properties
class _PropsShim:
    def __init__(self, p): self._p = p
    def __getattr__(self, k):
        if k == "memory_clock_rate":
            return 1_500_000
        if k == "memory_bus_width":
            return 512
        return getattr(self._p, k)
if os.environ.get("HOLO_QWEN4_SHIM", "1") == "1":
    torch.cuda.get_device_properties = lambda device=None: _PropsShim(_orig_props(device))

LOCK = threading.Lock()
T0 = time.time()
STATE = {"model": None, "tok": None, "index": {}, "base": "", "device": None}

class Handler(BaseHTTPRequestHandler):
    server_version = "holoio-qwen4-specialists/1"
    def log_message(self, *a): pass
    def _send(self, code, obj):
        raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("access-control-allow-origin", "*")
        self.send_header("content-length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("access-control-allow-origin", "*")
        self.send_header("access-control-allow-methods", "GET, POST, OPTIONS")
        self.send_header("access-control-allow-headers", "content-type")
        self.end_headers()
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send(200, {"ok": True, "service": "holoio-qwen4-specialists", "uptime_s": round(time.time() - T0, 1),
                             "specialist_base": STATE["base"], "specialists": sorted(STATE["index"]),
                             "arrow": {"ready": False, "note": "Qwen4 fleet serves explicit category specialists; Arrow router currently runs on Qwen3.5 serve-b"}})
        elif path in ("/models", "/specialists"):
            self._send(200, {"holoio": [], "base": STATE["base"],
                             "specialists": [STATE["index"][k] for k in sorted(STATE["index"])]})
        else:
            self._send(404, {"error": "not found"})
    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/specialist", "/route"):
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("content-length", "0"))
            if n <= 0 or n > 262144: raise ValueError("bad content length")
            req = json.loads(self.rfile.read(n))
        except Exception as e:
            return self._send(400, {"error": f"bad request: {e}"})
        try:
            category = str(req.get("specialist") or req.get("category") or "").split("/")[-1]
            prompt = str(req["prompt"])
            max_new = max(1, min(256, int(req.get("max_new_tokens", 128))))
            if path == "/route":
                if not category:
                    raise ValueError("category required for /route")
                self._send(200, {"chosen": category, "method": "explicit-specialist", "gks": False,
                                 "scores": {category: 1.0}, "gated": [], "base": STATE["base"]})
                return
            if category not in STATE["index"]:
                raise ValueError(f"unknown specialist {category!r}; loaded: {sorted(STATE['index'])}")
            tok = STATE["tok"]; model = STATE["model"]; device = STATE["device"]
            if getattr(tok, "chat_template", None):
                text = tok.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True)
            else:
                text = prompt + "\n"
            enc = tok(text, return_tensors="pt", truncation=True, max_length=1024).to(device)
            with LOCK:
                try:
                    model.set_adapter(category)
                except Exception:
                    pass
                with torch.inference_mode():
                    out = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id)
            got = tok.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()
            if got:
                got = got.splitlines()[0].strip()
            idx = STATE["index"][category]
            self._send(200, {"specialist": f"{STATE['base']}/{category}", "category": category,
                             "output": got, "base": STATE["base"],
                             "adapter_sha256": idx.get("adapter_sha256"),
                             "eval_base": idx.get("eval_base"), "eval_after": idx.get("eval_after"),
                             "improved": idx.get("improved"),
                             "routed_by": "explicit-specialist"})
        except Exception as e:
            import traceback; traceback.print_exc()
            self._send(400, {"error": f"{type(e).__name__}: {e}"})

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=19123)
    ap.add_argument("--base", default="Qwen/Qwen4-35B-A3B")
    ap.add_argument("--adapters", default="/workspace/specialists/qwen4-35b-a3b")
    ap.add_argument("--load-4bit", action="store_true")
    ap.add_argument("--max-gpu-gib", type=float, default=0)
    ap.add_argument("--cpu-offload-gib", type=float, default=0)
    ap.add_argument("--unsloth", action="store_true")
    ap.add_argument("--base-id", default="")
    a = ap.parse_args()
    display_base = a.base_id or a.base
    from transformers import AutoTokenizer, AutoModelForImageTextToText
    from peft import PeftModel
    root = pathlib.Path(a.adapters)
    dirs = []
    for d in sorted(root.iterdir()) if root.exists() else []:
        if d.is_dir() and (d / "manifest.json").exists() and (d / "adapter_config.json").exists():
            dirs.append(d)
    print(json.dumps({"event": "load_base", "base": a.base, "adapters": [d.name for d in dirs]}), flush=True)
    t = time.time()
    tok = None
    if not a.unsloth:
        tok = AutoTokenizer.from_pretrained(a.base, trust_remote_code=True)
        if tok.pad_token is None: tok.pad_token = tok.eos_token
    if a.unsloth:
        from unsloth import FastLanguageModel
        base, raw_tok = FastLanguageModel.from_pretrained(a.base, load_in_4bit=True, max_seq_length=2048, offload_layers="auto")
        tok = getattr(raw_tok, "tokenizer", raw_tok)
        if tok.pad_token is None: tok.pad_token = tok.eos_token
        print(json.dumps({"event": "base_loaded_unsloth", "raw_tok": type(raw_tok).__name__, "tok": type(tok).__name__}), flush=True)
    elif a.load_4bit:
        # bitsandbytes allows CPU/disk dispatch only when llm_int8_enable_fp32_cpu_offload is set;
        # force it on the live quantizer config before transformers validates the device map.
        try:
            from transformers.quantizers.quantizer_bnb_4bit import Bnb4BitHfQuantizer
            _orig_validate = Bnb4BitHfQuantizer.validate_environment
            def _validate_allow_cpu(self, *args, **kwargs):
                try:
                    self.quantization_config.llm_int8_enable_fp32_cpu_offload = True
                except Exception:
                    pass
                return _orig_validate(self, *args, **kwargs)
            Bnb4BitHfQuantizer.validate_environment = _validate_allow_cpu
        except Exception:
            pass
        from transformers import AutoConfig, BitsAndBytesConfig
        bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16,
                                 bnb_4bit_use_double_quant=True, llm_int8_enable_fp32_cpu_offload=bool(a.cpu_offload_gib))
        qd = dict(bnb.to_dict()); qd["quant_method"] = "bitsandbytes"
        cfg = AutoConfig.from_pretrained(a.base, trust_remote_code=True)
        cfg.quantization_config = qd
        mm = None
        dm = {"": "cuda:0"}
        if a.cpu_offload_gib:
            mm = {0: f"{a.max_gpu_gib or 40}GiB", "cpu": f"{a.cpu_offload_gib}GiB"}
            dm = "auto"
        elif a.max_gpu_gib:
            mm = {0: f"{a.max_gpu_gib}GiB"}
            dm = "auto"
        os.makedirs("/workspace/offload", exist_ok=True)
        base = AutoModelForImageTextToText.from_pretrained(a.base, config=cfg, trust_remote_code=True, device_map=dm, max_memory=mm, low_cpu_mem_usage=True, offload_folder="/workspace/offload" if a.cpu_offload_gib else None)
        print(json.dumps({"event": "base_loaded_4bit", "device_map": str(getattr(base, "hf_device_map", None))[:400]}), flush=True)
    else:
        base = AutoModelForImageTextToText.from_pretrained(a.base, trust_remote_code=True, device_map="balanced", dtype=torch.bfloat16)
    model = None
    index = {}
    for d in dirs:
        man = json.loads((d / "manifest.json").read_text())
        cat = man.get("hfindex_category") or d.name
        if model is None:
            model = PeftModel.from_pretrained(base, str(d), adapter_name=cat)
        else:
            model.load_adapter(str(d), adapter_name=cat)
        sf = d / "adapter_model.safetensors"
        sha = hashlib.sha256(sf.read_bytes()).hexdigest() if sf.exists() else man.get("adapter_sha256")
        index[cat] = {"id": f"{display_base}/{cat}", "category": cat, "base": display_base,
                      "adapter_sha256": sha, "eval_base": man.get("eval_base"), "eval_after": man.get("eval_after"),
                      "improved": man.get("improved"), "rank": man.get("rank"), "steps": man.get("steps"),
                      "hfindex_specialized_count": man.get("hfindex_specialized_count")}
        print(json.dumps({"event": "adapter_loaded", "category": cat, "adapter_sha256": (sha or "")[:16]}), flush=True)
    if model is None:
        raise SystemExit("no adapters found under " + str(root))
    STATE.update({"model": model, "tok": tok, "index": index, "base": display_base, "device": next(model.parameters()).device})
    print(json.dumps({"event": "ready", "base": display_base, "specialists": sorted(index), "elapsed_s": round(time.time() - t, 1)}), flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()

if __name__ == "__main__":
    main()
