#!/usr/bin/env python3
"""Combined RunPod serving worker: HoloIO ladder byte models + hfindex specialist LoRAs.

Serves HoloIO-3/4 (and any other --model name=path checkpoints) through the
same /run protocol as the HoloIO-2 worker, and serves Qwen/Qwen3.5-0.8B
hfindex LoRA specialists through /specialist. Uses only torch + transformers,
no peft dependency, and reports model/adapter sha256 in every response.
"""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, sys, threading, time
import numpy as np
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
STATE = {"holoio": {}, "specialists": {}, "specialist_base": None, "tok": None, "active_store": None, "specialist_index": {}, "pending_models": {}, "arrow_router": None, "arrow_modules": {}, "arrow_info": {}}

try:
    import holoio_openai_adapter as _adapter
except Exception:
    if "/opt/holoio-decision" not in sys.path:
        sys.path.insert(0, "/opt/holoio-decision")
    try:
        import holoio_openai_adapter as _adapter
    except Exception:
        _adapter = None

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


def _receipt_header(raw: bytes, input_sha: str, model_id: str, resolved: str):
    if _adapter is None or int(_SIGN.get("slot") or 0) <= 0:
        return None
    try:
        hdr, _rc = _adapter.make_receipt_header(raw, input_sha, _adapter.sha256_hex(raw), model_id, resolved, int(_SIGN["slot"]))
        return hdr
    except Exception:
        return None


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
        cap = self.store.get("capture")
        if cap is not None:
            try:
                with torch.no_grad():
                    cap[self.module_name] = x.detach().float().reshape(-1, x.shape[-1]).cpu().numpy()
            except Exception:
                pass
        y = torch.nn.functional.linear(x, self.weight, self.bias)
        active = self.store.get("active")
        if active and active in self.store["adapters"]:
            ent = self.store["adapters"][active].get(self.module_name)
            if ent is not None:
                a, b, scale = ent
                delta = (x.float() @ a.T @ b.T) * scale
                y = y + delta.to(y.dtype)
        return y


def load_specialists(base_id: str, adapter_root: str, device: torch.device, general_root: str = ""):
    os.environ.setdefault("USE_HUB_KERNELS", "0")
    from transformers import AutoTokenizer, AutoModelForCausalLM
    root = pathlib.Path(adapter_root)
    manifests = {}
    if root.exists():
        for mf in sorted(root.glob("*/manifest.json")):
            try:
                m = json.loads(mf.read_text())
                cat = m.get("hfindex_category") or mf.parent.name
                if cat in manifests:
                    cat = f"{cat}@s{m.get('seed', mf.parent.name)}"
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
    raw_ab = {}
    for cat, (cdir, man) in manifests.items():
        sf = cdir / "adapter.safetensors"
        if not sf.exists():
            continue
        tensors = st_load(str(sf))
        entries = {}
        raw_ab[cat] = {}
        for n in man.get("modules", []):
            key = n.replace(".", "/")
            ka, kb = key + ".a", key + ".b"
            if ka in tensors and kb in tensors:
                raw_ab[cat][n] = (tensors[ka].astype(np.float64), tensors[kb].astype(np.float64))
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
    # ---- Arrow router prototypes from real adapter A/B (with optional GenKnowSub) ----
    try:
        from swarm.router import Expert, ArrowRouter
        modules = sorted(wrap_names)
        midx = {n: i for i, n in enumerate(modules)}
        gen_layers = None; used_gks = False
        if general_root:
            gp = pathlib.Path(general_root)
            gman_p = gp / "manifest.json"; gsf = gp / "adapter.safetensors"
            if gman_p.exists() and gsf.exists():
                gman = json.loads(gman_p.read_text()); gt = st_load(str(gsf))
                gen_layers = {}
                for n in gman.get("modules", []):
                    if n not in midx: continue
                    key = n.replace(".", "/"); ka, kb = key + ".a", key + ".b"
                    if ka in gt and kb in gt:
                        gen_layers[midx[n]] = (gt[ka].astype(np.float64), gt[kb].astype(np.float64))
                used_gks = bool(gen_layers)
                print(json.dumps({"event": "arrow_general_loaded", "modules": len(gen_layers or {}), "sha": gman.get("adapter_sha256")}), flush=True)
        exps = []
        for cat, (cdir, man) in manifests.items():
            if "@" in str(cat):
                continue
            ab = raw_ab.get(cat, {})
            layers = {}
            for n, (A, B) in ab.items():
                if n in midx: layers[midx[n]] = (A, B)
            if not layers: continue
            verified = bool(man.get("verified", man.get("improved", True)))
            trust = float(man.get("trust", 1.0))
            exps.append(Expert(id=cat, layers=layers, verified=verified, trust=max(0.0, trust), domain=cat))
        router = ArrowRouter(exps, general_layers=gen_layers if used_gks else None, gks=used_gks, top_k=1, temperature=0.25, use_trust=True)
        STATE["arrow_router"] = router
        STATE["arrow_modules"] = midx
        STATE["arrow_info"] = {"ready": bool(router.active_ids), "method": "arrow+genknowsub+trust" if used_gks else "arrow+trust",
                               "gks": used_gks, "experts": list(router.active_ids), "gated": list(router.gated_ids),
                               "modules": len(modules), "general_root": general_root}
        print(json.dumps({"event": "arrow_router_ready", **STATE["arrow_info"]}), flush=True)
        # Two-hop hop-1 request classifier: Ridge over hashed prompt word/bigram features.
        try:
            import hashlib as _hl, random as _rnd, re as _re
            from swarm.router import RidgeClassifier
            import train_hfindex_specialists as _TH
            _DIM = 512
            def _pf(text):
                v = np.zeros(_DIM)
                toks = _re.findall(r"[a-z0-9]+", str(text).lower())
                for w in toks:
                    v[int(_hl.sha256(w.encode()).hexdigest()[:8], 16) % _DIM] += 1.0
                for a, b in zip(toks, toks[1:]):
                    v[int(_hl.sha256((a + "_" + b).encode()).hexdigest()[:8], 16) % _DIM] += 1.0
                nn = float(np.linalg.norm(v))
                return v / nn if nn > 0 else v
            _X = []; _y = []
            for _c in manifests:
                if "@" in str(_c):
                    continue
                _r = _rnd.Random(8401 + sum(map(ord, _c)) * 1009)
                for _ in range(120):
                    _p, _a = _TH.gen_example(_r, _c)
                    _X.append(_pf(_p)); _y.append(_c)
            STATE["arrow_clf"] = RidgeClassifier(alpha=1.0).fit(np.asarray(_X), _y)
            STATE["arrow_pf"] = _pf
            STATE["arrow_info"]["two_hop"] = {"classifier": "ridge-text-hash", "features": _DIM, "train_n": len(_X), "clf_ready": bool(STATE.get("arrow_clf") is not None and STATE.get("arrow_pf") is not None)}
            print(json.dumps({"event": "arrow_two_hop_ready", "train_n": len(_X)}), flush=True)
        except Exception as _e:
            STATE["arrow_clf"] = None
            print(json.dumps({"event": "arrow_two_hop_err", "err": type(_e).__name__ + ": " + str(_e)[:200]}), flush=True)
    except Exception as e:
        STATE["arrow_info"] = {"ready": False, "error": type(e).__name__ + ": " + str(e)[:240]}
        print(json.dumps({"event": "arrow_router_err", **STATE["arrow_info"]}), flush=True)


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


def arrow_route(prompt: str, top_k: int = 1) -> dict:
    router = STATE.get("arrow_router")
    if router is None or not router.active_ids:
        raise ValueError("arrow router not ready: " + json.dumps(STATE.get("arrow_info", {}))[:200])
    tok = STATE["tok"]; model = STATE["specialist_base"]; store = STATE["active_store"]
    if getattr(tok, "chat_template", None):
        text = tok.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True)
    else:
        text = prompt + "\n"
    device = next(model.parameters()).device
    enc = tok(text, return_tensors="pt", truncation=True, max_length=1024).to(device)
    # Hop 1: request classifier narrows to top verified candidates.
    cand_ids = list(router.active_ids)
    hop1 = None
    clf = STATE.get("arrow_clf"); pf = STATE.get("arrow_pf")
    if clf is not None and pf is not None:
        try:
            scores = np.asarray(clf.decision_function(np.asarray([pf(prompt)], dtype=np.float64))[0], dtype=np.float64)
            classes = np.array(clf.classes_)
            order = [str(c) for c in classes[np.argsort(-scores)]]
            ranked = [(c, float(scores[list(classes).index(c)])) for c in order if c in router.active_ids]
            if ranked:
                gap = (ranked[0][1] - ranked[1][1]) if len(ranked) > 1 else 99.0
                # Classifier narrows to a 1-2 candidate bucket: confident -> singleton;
                # ambiguous margin < 0.35 -> top-2 so Arrow arbitrates inside the bucket.
                bucket_n = 1 if gap >= 0.35 else min(2, len(ranked))
                cand_ids = [c for c, _ in ranked[:bucket_n]]
                hop1 = {"method": "ridge-text-hash", "candidates": cand_ids,
                        "margin": round(gap, 6), "bucket_size": bucket_n,
                        "top": [{"id": c, "score": round(sc, 6)} for c, sc in ranked[:5]]}
        except Exception as e:
            hop1 = {"method": "ridge-text-hash", "error": str(e)[:160], "candidates": cand_ids}
    cand_idx = [router._index[c] for c in cand_ids]
    cap = {}
    with LOCK:
        prev = store.get("capture"); store["capture"] = cap
        try:
            with torch.inference_mode():
                model(**enc)
        finally:
            store["capture"] = prev
    mods = STATE.get("arrow_modules", {})
    votes = {c: 0 for c in cand_ids}
    z_sum = {c: 0.0 for c in cand_ids}
    score_sum = {c: 0.0 for c in cand_ids}
    modules_used = 0
    layer_decisions = {}
    for name, layer_idx in mods.items():
        x = cap.get(name)
        if x is None:
            continue
        modules_used += 1
        P = router.prototypes[layer_idx]
        Pc = P[cand_idx]  # candidates x d_in
        S = np.abs(np.asarray(x, dtype=np.float64) @ Pc.T)  # tokens x candidates
        tok_sc = S.max(axis=0)  # Arrow score per candidate: max over tokens |x.v|
        if len(cand_ids) > 1:
            mu = float(tok_sc.mean()); sd = float(tok_sc.std())
            z = (tok_sc - mu) / (sd if sd > 1e-12 else 1.0)
        else:
            z = np.zeros_like(tok_sc)
        winner = int(np.argmax(tok_sc))
        votes[cand_ids[winner]] += 1
        for c, sc, zz in zip(cand_ids, tok_sc, z):
            score_sum[c] += float(sc); z_sum[c] += float(zz)
        layer_decisions[name] = {"expert": cand_ids[winner]}
    raw_scores = {c: (score_sum[c] / modules_used if modules_used else 0.0) for c in cand_ids}
    z_scores = {c: (z_sum[c] / modules_used if modules_used else 0.0) for c in cand_ids}
    trust = {c: float(router.trust_vector[router._index[c]]) for c in cand_ids}
    # Final selection inside the top-2 bucket: mean per-module z-scored Arrow score * trust.
    ordered = sorted(cand_ids, key=lambda c: (-(z_scores[c] * trust[c]), -(raw_scores[c] * trust[c]), c))
    k = max(1, min(int(top_k), len(ordered)))
    sel = ordered[:k]
    tot_votes = sum(votes.values()) or 1
    weights = {sel[0]: 1.0} if k == 1 else {c: votes[c] / float(tot_votes) for c in sel}
    if sum(weights.values()) == 0:
        weights = {sel[0]: 1.0}
    all_scores = {c: round(raw_scores[c] * trust[c], 8) for c in ordered}
    return {
        "chosen": ordered[0],
        "weights": weights,
        "votes": {c: votes[c] for c in ordered},
        "z_scores": {c: round(z_scores[c] * trust[c], 8) for c in ordered},
        "scores": all_scores,
        "raw_arrow_scores": {c: round(raw_scores[c], 8) for c in cand_ids},
        "trust": trust,
        "gated": list(router.gated_ids),
        "modules_used": modules_used,
        "method": ("arrow+genknowsub+trust" if router.gks else "arrow+trust") + "+two-hop",
        "gks": bool(router.gks),
        "two_hop": hop1,
        "token_agg": "max",
        "inside_bucket": "mean_per_module_z_arrow",
        "base": STATE.get("specialist_base_id"),
        "layer_choices": layer_decisions,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "holoio-ladder-serve/1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: dict, input_sha: str | None = None, model_id: str | None = None, resolved: str | None = None, sign: bool = False):
        raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        hdrs = {"content-type": "application/json", "access-control-allow-origin": "*", "content-length": str(len(raw))}
        if sign and status == 200 and input_sha and model_id:
            hdr = _receipt_header(raw, input_sha, model_id, resolved or model_id)
            hdrs["access-control-expose-headers"] = "X-Holo-Receipt, X-Holoio-Adapter"
            hdrs["X-Holoio-Adapter"] = "holoio-ladder"
            hdrs["cache-control"] = "no-store"
            if hdr:
                hdrs["X-Holo-Receipt"] = hdr
        self.send_response(status)
        for k, v in hdrs.items():
            self.send_header(k, v)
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
                "arrow": STATE.get("arrow_info"),
            })
        elif path == "/models":
            self._send(200, {
                "holoio": [STATE["holoio"][k]["meta"] for k in sorted(STATE["holoio"])],
                "specialists": [STATE["specialist_index"][k] for k in sorted(STATE["specialist_index"])],
            })
        elif path == "/specialists":
            self._send(200, {"base": STATE.get("specialist_base_id"), "specialists": [STATE["specialist_index"][k] for k in sorted(STATE["specialist_index"])], "arrow": STATE.get("arrow_info")})
        elif path == "/route":
            try:
                from urllib.parse import parse_qs, urlparse
                qs = parse_qs(urlparse(self.path).query)
                prompt = (qs.get("prompt") or [""])[0]
                if not prompt:
                    raise ValueError("prompt query required; POST JSON {prompt}")
                res = arrow_route(prompt, top_k=int((qs.get("top_k") or [1])[0]))
                self._send(200, res)
            except Exception as e:
                self._send(400, {"error": f"{type(e).__name__}: {e}"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/run", "/specialist", "/route"):
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("content-length", "0"))
            if n <= 0 or n > 262144:
                raise ValueError("bad content length")
            req_raw = self.rfile.read(n)
            req = json.loads(req_raw)
            req_sha = hashlib.sha256(req_raw).hexdigest()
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
                }, input_sha=req_sha, model_id=name, resolved=name, sign=True)
            except Exception as e:
                self._send(400, {"error": f"{type(e).__name__}: {e}"})
        elif path == "/route":
            try:
                prompt = str(req.get("prompt") or "")
                if not prompt:
                    raise ValueError("prompt required")
                res = arrow_route(prompt, top_k=int(req.get("top_k", 1)))
                self._send(200, res, input_sha=req_sha, model_id="holoio-arrow-router", resolved="qwen3.5-0.8b/arrow-router", sign=True)
            except Exception as e:
                self._send(400, {"error": f"{type(e).__name__}: {e}"})
        else:
            try:
                category = str(req.get("specialist") or req.get("category") or "").split("/")[-1]
                prompt = str(req["prompt"])
                max_new = int(req.get("max_new_tokens", 32))
                route_res = None
                if category in ("", "auto", "arrow", "auto:arrow", "any"):
                    route_res = arrow_route(prompt, top_k=1)
                    category = route_res["chosen"]
                    if not category:
                        raise ValueError("arrow routed no category")
                with LOCK:
                    res = gen_specialist(category, prompt, max_new)
                if route_res is not None:
                    res = dict(res); res["routed_by"] = "arrow"; res["route"] = route_res
                cat_label = str(res.get("category") or category)
                mdl = "qwen3.5-0.8b/" + cat_label
                self._send(200, res, input_sha=req_sha, model_id=mdl, resolved=mdl, sign=True)
            except Exception as e:
                self._send(400, {"error": f"{type(e).__name__}: {e}"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "19123")))
    ap.add_argument("--model", action="append", default=[], help="name=path checkpoint")
    ap.add_argument("--specialist-base", default="")
    ap.add_argument("--specialist-adapters", default="")
    ap.add_argument("--general-adapter", default="")
    a = ap.parse_args()
    _start_signer()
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
            load_specialists(a.specialist_base, a.specialist_adapters, device, general_root=a.general_adapter)
        except Exception as e:
            print(json.dumps({"event": "specialist_load_err", "err": type(e).__name__ + ": " + str(e)[:300]}), flush=True)
    print(json.dumps({"event": "ready", "port": a.port, "holoio": sorted(STATE["holoio"]), "specialists": sorted(STATE["specialist_index"])}), flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
