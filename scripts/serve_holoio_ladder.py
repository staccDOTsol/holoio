#!/usr/bin/env python3
"""Combined RunPod serving worker: HoloIO ladder byte models + hfindex specialist LoRAs.

Serves HoloIO-3/4 (and any other --model name=path checkpoints) through the
same /run protocol as the HoloIO-2 worker, and serves Qwen/Qwen3.5-0.8B
hfindex LoRA specialists through /specialist. Uses only torch + transformers,
no peft dependency, and reports model/adapter sha256 in every response.
"""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import torch

from holoio.torch_model import TorchByteLlama
from holoio.st import load_file, load_metadata
from holoio.vocab import TASKS_V2, EOS
from holoio.corpus import prompt_for

LOCK = threading.Lock()
T0 = time.time()
STATE = {"holoio": {}, "specialists": {}, "specialist_base": None, "tok": None, "active_store": None, "specialist_index": {}, "pending_models": {}}


def file_sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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


def load_holoio_model(name: str, path: str, device: torch.device):
    tensors = load_file(path)
    meta = load_metadata(path)
    cfg = json.loads(meta["config"])
    model = TorchByteLlama(cfg).to(device)
    model.load_holoio_tensors(tensors)
    model.eval()
    nparams = sum(p.numel() for p in model.parameters())
    sha = file_sha(path)
    rec = {
        "name": name, "path": path, "model_sha": sha, "params": nparams,
        "rung": meta.get("rung"), "step": meta.get("step"), "meta": dict(meta),
        "device": str(device),
    }
    print(json.dumps({"event": "holoio_loaded", **{k: rec[k] for k in ("name", "model_sha", "params", "rung", "step", "device")}}), flush=True)
    return {"model": model, "meta": rec, "cfg": cfg}


def run_holoio(rec, task: str, src: bytes) -> bytes:
    if task not in TASKS_V2:
        raise ValueError(f"unknown task {task!r}; supported: {sorted(TASKS_V2)}")
    if len(src) > 1024:
        raise ValueError("src too large")
    model = rec["model"]
    device = next(model.parameters()).device
    prompt = prompt_for(TASKS_V2[task], src)
    max_new = max_new_for(task, src)
    x = torch.tensor([prompt], dtype=torch.long, device=device)
    out = bytearray()
    with torch.inference_mode():
        for _ in range(max_new):
            logits = model(x)
            nxt = int(logits[0, -1].argmax().item())
            if nxt == EOS:
                break
            out.append(nxt)
            x = torch.cat([x, torch.tensor([[nxt]], dtype=torch.long, device=device)], dim=1)
    return bytes(out)


class MultiLoRALinear(torch.nn.Module):
    """Linear layer whose adapter is chosen from a shared per-request store."""
    def __init__(self, base, store, module_name):
        super().__init__()
        self.in_features = base.in_features
        self.out_features = base.out_features
        self.weight = base.weight
        self.bias = base.bias
        self.store = store
        self.module_name = module_name

    def forward(self, x):
        y = torch.nn.functional.linear(x, self.weight, self.bias)
        active = self.store.get("active")
        if active and active in self.store["adapters"]:
            ent = self.store["adapters"][active].get(self.module_name)
            if ent is not None:
                a, b, scale = ent
                delta = (x.float() @ a.T @ b.T) * scale
                y = y + delta.to(y.dtype)
        return y


def load_specialists(base_id: str, adapter_root: str, device: torch.device):
    os.environ.setdefault("USE_HUB_KERNELS", "0")
    from transformers import AutoTokenizer, AutoModelForCausalLM
    root = pathlib.Path(adapter_root)
    manifests = {}
    if root.exists():
        for mf in sorted(root.glob("*/manifest.json")):
            try:
                m = json.loads(mf.read_text())
                cat = m.get("hfindex_category") or mf.parent.name
                manifests[cat] = (mf.parent, m)
            except Exception as e:
                print(json.dumps({"event": "manifest_err", "path": str(mf), "err": str(e)[:120]}), flush=True)
    if not manifests:
        print(json.dumps({"event": "no_specialists", "root": str(root)}), flush=True)
        return
    print(json.dumps({"event": "loading_specialist_base", "base": base_id, "specialists": sorted(manifests)}), flush=True)
    tok = AutoTokenizer.from_pretrained(base_id, trust_remote_code=True)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(base_id, torch_dtype=torch.float32, trust_remote_code=True)
    model.to(device).eval()
    store = {"active": None, "adapters": {}}
    wrap_names = set()
    for cat, (cdir, man) in manifests.items():
        for n in man.get("modules", []):
            wrap_names.add(n)
    # Wrap only modules listed in manifests. Store keys use per-module names.
    for name in sorted(wrap_names):
        try:
            parent = model.get_submodule(name.rsplit(".", 1)[0])
            child = name.rsplit(".", 1)[1]
            orig = getattr(parent, child)
        except Exception:
            continue
        if isinstance(orig, torch.nn.Linear):
            setattr(parent, child, MultiLoRALinear(orig, store, name))
    from safetensors.numpy import load_file as st_load
    for cat, (cdir, man) in manifests.items():
        sf = cdir / "adapter.safetensors"
        if not sf.exists():
            continue
        tensors = st_load(str(sf))
        entries = {}
        for n in man.get("modules", []):
            key = n.replace(".", "/")
            ka, kb = key + ".a", key + ".b"
            if ka in tensors and kb in tensors:
                a = torch.from_numpy(tensors[ka]).float().to(device); b = torch.from_numpy(tensors[kb]).float().to(device)
                entries[n] = (a, b, float(man.get("scale", 2.0)))
        store["adapters"][cat] = entries
        STATE["specialist_index"][cat] = {
            "id": f"{base_id}/{cat}", "category": cat, "base": base_id,
            "hfindex_specialized_count": man.get("hfindex_specialized_count"),
            "eval_base": man.get("eval_base"), "eval_after": man.get("eval_after"),
            "improved": man.get("improved"), "adapter_sha256": man.get("adapter_sha256"),
            "steps": man.get("steps"), "rank": man.get("rank"),
        }
        print(json.dumps({"event": "specialist_loaded", "category": cat, "modules": len(entries), "eval_base": man.get("eval_base"), "eval_after": man.get("eval_after")}), flush=True)
    STATE["specialist_base"] = model
    STATE["tok"] = tok
    STATE["active_store"] = store


def gen_specialist(category: str, prompt: str, max_new_tokens: int = 32) -> dict:
    tok = STATE["tok"]; model = STATE["specialist_base"]; store = STATE["active_store"]
    if model is None or store is None:
        raise ValueError("no specialists loaded")
    if category not in store["adapters"]:
        raise ValueError(f"unknown specialist {category!r}; loaded: {sorted(store['adapters'])}")
    device = next(model.parameters()).device
    if getattr(tok, "chat_template", None):
        text = tok.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True)
    else:
        text = prompt + "\n"
    enc = tok(text, return_tensors="pt", truncation=True, max_length=1024).to(device)
    store["active"] = category
    try:
        with torch.inference_mode():
            out = model.generate(**enc, max_new_tokens=int(max_new_tokens), do_sample=False, pad_token_id=tok.pad_token_id)
    finally:
        store["active"] = None
    plen = enc["input_ids"].shape[1]
    return {
        "specialist": f"{STATE['specialist_base_id']}/{category}", "category": category,
        "output": tok.decode(out[0][plen:], skip_special_tokens=True).strip(),
        "base": STATE["specialist_base_id"],
        "adapter_sha256": STATE["specialist_index"][category]["adapter_sha256"],
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "holoio-ladder-serve/1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: dict):
        raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("access-control-allow-origin", "*")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("access-control-allow-origin", "*")
        self.send_header("access-control-allow-methods", "GET, POST, OPTIONS")
        self.send_header("access-control-allow-headers", "content-type")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send(200, {
                "ok": True, "service": "holoio-ladder-serve", "uptime_s": round(time.time() - T0, 1),
                "holoio_models": sorted(STATE["holoio"]), "pending_models": sorted(STATE["pending_models"]),
                "specialists": sorted(STATE["specialist_index"]),
                "specialist_base": STATE.get("specialist_base_id"),
            })
        elif path == "/models":
            self._send(200, {
                "holoio": [STATE["holoio"][k]["meta"] for k in sorted(STATE["holoio"])],
                "specialists": [STATE["specialist_index"][k] for k in sorted(STATE["specialist_index"])],
            })
        elif path == "/specialists":
            self._send(200, {"base": STATE.get("specialist_base_id"), "specialists": [STATE["specialist_index"][k] for k in sorted(STATE["specialist_index"])]})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/run", "/specialist"):
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("content-length", "0"))
            if n <= 0 or n > 262144:
                raise ValueError("bad content length")
            req = json.loads(self.rfile.read(n))
        except Exception as e:
            return self._send(400, {"error": f"bad request: {type(e).__name__}: {e}"})
        if path == "/run":
            try:
                if not STATE["holoio"]:
                    raise ValueError("no holoio models loaded")
                name = req.get("model") or (sorted(STATE["holoio"])[0])
                if name not in STATE["holoio"]:
                    raise ValueError(f"unknown model {name!r}; loaded: {sorted(STATE['holoio'])}")
                task = str(req["task"])
                src = bytes.fromhex(str(req["src_hex"]).strip())
                with LOCK:
                    out = run_holoio(STATE["holoio"][name], task, src)
                rec = STATE["holoio"][name]["meta"]
                self._send(200, {
                    "model": name, "model_sha": rec["model_sha"], "rung": rec["rung"],
                    "params": rec["params"], "task": task,
                    "input_sha": hashlib.sha256(src).hexdigest(),
                    "output_sha": hashlib.sha256(out).hexdigest(),
                    "output_hex": out.hex(), "output_len": len(out),
                    "verification": {"status": "unverified", "ref": None},
                })
            except Exception as e:
                self._send(400, {"error": f"{type(e).__name__}: {e}"})
        else:
            try:
                category = str(req.get("specialist") or req.get("category") or "").split("/")[-1]
                prompt = str(req["prompt"])
                max_new = int(req.get("max_new_tokens", 32))
                with LOCK:
                    res = gen_specialist(category, prompt, max_new)
                self._send(200, res)
            except Exception as e:
                self._send(400, {"error": f"{type(e).__name__}: {e}"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "19123")))
    ap.add_argument("--model", action="append", default=[], help="name=path checkpoint")
    ap.add_argument("--specialist-base", default="")
    ap.add_argument("--specialist-adapters", default="")
    a = ap.parse_args()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(json.dumps({"event": "start", "device": str(device), "models": a.model, "specialist_base": a.specialist_base, "specialist_adapters": a.specialist_adapters}), flush=True)
    for spec in a.model:
        if "=" not in spec:
            continue
        name, path = spec.split("=", 1)
        if pathlib.Path(path).exists():
            STATE["holoio"][name] = load_holoio_model(name, path, device)
        else:
            STATE["pending_models"][name] = path
            print(json.dumps({"event": "model_pending", "name": name, "path": path}), flush=True)
    if STATE["pending_models"]:
        def late_loader():
            while STATE["pending_models"]:
                time.sleep(15)
                for name, path in list(STATE["pending_models"].items()):
                    p = pathlib.Path(path)
                    try:
                        if p.exists() and p.stat().st_size > 100 * 1024 * 1024:
                            with LOCK:
                                STATE["holoio"][name] = load_holoio_model(name, path, device)
                            STATE["pending_models"].pop(name, None)
                            print(json.dumps({"event": "model_late_loaded", "name": name, "model_sha": STATE["holoio"][name]["meta"]["model_sha"]}), flush=True)
                    except Exception as e:
                        print(json.dumps({"event": "model_late_err", "name": name, "err": type(e).__name__ + ": " + str(e)[:200]}), flush=True)
        threading.Thread(target=late_loader, daemon=True).start()
    if a.specialist_base and a.specialist_adapters:
        STATE["specialist_base_id"] = a.specialist_base
        try:
            load_specialists(a.specialist_base, a.specialist_adapters, device)
        except Exception as e:
            print(json.dumps({"event": "specialist_load_err", "err": type(e).__name__ + ": " + str(e)[:300]}), flush=True)
    print(json.dumps({"event": "ready", "port": a.port, "holoio": sorted(STATE["holoio"]), "specialists": sorted(STATE["specialist_index"])}), flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
