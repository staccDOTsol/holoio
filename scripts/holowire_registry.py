#!/usr/bin/env python3
"""Availability-driven HoloWire registry.

Probes configured live serving sources and emits /v1/models + manifest from
whatever actually answers. Nothing is listed unless its probe passes. Source
list comes from /etc/holowire/sources.json when present (or HOLOWIRE_SOURCES).
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, time, urllib.request, urllib.error, hashlib, socket, pathlib, sys

SLOT = 482468394
LOCAL_DEFAULT = ["tcp://127.0.0.1:17420"]
SOURCES_DEFAULT = [
    "https://n3vx92vid6irhx-19123.proxy.runpod.net",
    "https://eeh7waiwnanwy6-19123.proxy.runpod.net",
    "https://d6swtcwpgwqnpl-19123.proxy.runpod.net",
    "https://mytprwc3gqtgzc-19123.proxy.runpod.net",
]
SOURCES_FILE = pathlib.Path("/etc/holowire/sources.json")

def load_sources():
    src = list(SOURCES_DEFAULT); local = list(LOCAL_DEFAULT)
    if SOURCES_FILE.exists():
        try:
            d = json.loads(SOURCES_FILE.read_text())
            src = d.get("sources", src); local = d.get("local", local)
        except Exception:
            pass
    env = os.environ.get("HOLOWIRE_SOURCES")
    if env:
        src = [s.strip() for s in env.split(",") if s.strip()]
    return src, local

def fetch(url, timeout=3.5):
    req = urllib.request.Request(url, headers={"user-agent": "holowire-registry/2", "accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if not (200 <= r.status < 300):
            raise RuntimeError(f"HTTP {r.status}")
        return json.loads(r.read().decode("utf-8", "replace"))

def probe_tcp(url, timeout=2.5):
    try:
        u = url.replace("tcp://", "").split("/")[0]
        host, port = u.rsplit(":", 1)
        s = socket.create_connection((host, int(port)), timeout=timeout); s.close(); return True
    except Exception:
        return False

def short_base(base):
    return str(base or "").split("/")[-1].lower()

def build():
    sources, local = load_sources()
    experts = {}; probes = []; served = []
    def add(entry, replica=None):
        eid = entry["holoio_id"]
        if eid in experts:
            if replica and replica not in experts[eid].setdefault("replicas", []):
                experts[eid]["replicas"].append(replica)
            return
        entry = dict(entry)
        if replica:
            entry["replicas"] = [replica]
        experts[eid] = entry
    for base in sources:
        base = base.rstrip("/")
        rec = {"source": base, "live": False, "kinds": []}
        # ladder worker: /models -> holoio + specialists
        try:
            d = fetch(base + "/models")
            if isinstance(d, dict) and ("holoio" in d or "specialists" in d):
                rec["live"] = True; rec["kinds"].append("ladder")
                for h in d.get("holoio", []) or []:
                    name = h.get("name") or h.get("model")
                    if not name: continue
                    rung = str(h.get("rung") or "holoio")
                    add({
                        "id": name, "holoio_id": name, "model": name, "object": "model",
                        "owned_by": "holoio", "domain": "byte-" + rung.replace("holoio-", "v") if rung.startswith("holoio-") else "byte-protocol",
                        "endpoint": base + "/run", "model_sha": h.get("model_sha"),
                        "params": h.get("params"), "rung": rung, "step": h.get("step"),
                        "listed": True, "canonical": False, "served": True, "self_run": True,
                        "listed_reason": "live ladder /models probe passed; availability-driven registry",
                        "note": f"{name} served live at {base} (params={h.get('params')})",
                    }, replica=base)
                for s in d.get("specialists", []) or []:
                    cat = s.get("category"); b = s.get("base"); bid = s.get("id")
                    if not cat or not b: continue
                    base_short = short_base(b)
                    eid = f"{base_short}/{cat}"
                    add({
                        "id": eid, "holoio_id": eid, "model": b, "category": cat,
                        "object": "model", "owned_by": "holoio",
                        "domain": f"specialist:{cat}",
                        "endpoint": base + "/specialist",
                        "model_sha": s.get("adapter_sha256"),
                        "adapter_sha256": s.get("adapter_sha256"),
                        "params": None, "eval_base": s.get("eval_base"), "eval_after": s.get("eval_after"),
                        "improved": s.get("improved"), "rank": s.get("rank"), "steps": s.get("steps"),
                        "hfindex_specialized_count": s.get("hfindex_specialized_count"),
                        "listed": True, "canonical": False, "served": True, "self_run": True,
                        "listed_reason": "live specialist fleet probe passed; availability-driven registry",
                        "note": f"{b} specialist LoRA for {cat}; served live at {base}",
                    }, replica=base)
        except Exception:
            pass
        # OpenAI-style /v1/models (vLLM, llama.cpp)
        try:
            d = fetch(base + "/v1/models")
            items = None
            if isinstance(d, dict):
                if isinstance(d.get("data"), list): items = d["data"]
                elif isinstance(d.get("models"), list): items = d["models"]
            if items is not None:
                rec["live"] = True; rec["kinds"].append("openai-models")
                for m in items:
                    mid = m.get("id") or m.get("model") or m.get("name")
                    if not mid: continue
                    root = m.get("root") or (m.get("details") or {}).get("parent_model") or mid
                    add({
                        "id": mid, "holoio_id": mid, "model": root, "object": "model",
                        "owned_by": m.get("owned_by") or "holowire",
                        "domain": "chat", "endpoint": base + "/v1/chat/completions",
                        "model_sha": None, "context_len": m.get("max_model_len") or m.get("context_length"),
                        "capabilities": m.get("capabilities"),
                        "listed": True, "canonical": False, "served": True, "self_run": True,
                        "listed_reason": "live OpenAI-compatible /v1/models probe passed; availability-driven registry",
                        "note": f"{mid} served live at {base}",
                    }, replica=base)
        except Exception:
            pass
        probes.append(rec)
    for url in local:
        ok = probe_tcp(url)
        probes.append({"source": url, "live": ok, "kinds": ["tcp"] if ok else []})
        if not ok: continue
        for name, domain, ep, sha in [
            ("holoio-1", "exact-codec", "/holoio/v1/run", "4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f"),
            ("holoio-2", "byte-v2", "/holoio/v2/run", "a25e76defa24ef5ab4e678c726c262b7fcf8f97a281f52bc1fe0baa123434890"),
        ]:
            add({"id": name, "holoio_id": name, "model": name, "object": "model", "owned_by": "holoio",
                 "domain": domain, "endpoint": ep, "model_sha": sha, "listed": True, "canonical": False,
                 "served": True, "self_run": True,
                 "listed_reason": "live local worker probe passed; availability-driven registry",
                 "note": f"{name} served locally ({url})"}, replica=url)
    ordered = sorted(experts.values(), key=lambda e: (e.get("domain", ""), e["holoio_id"]))
    served = [e["holoio_id"] for e in ordered]
    canon = json.dumps({"experts": ordered, "f": "holo-f/1", "rule": "availability-driven dynamic manifest; entries appear only after live probe; canonical=false for all",
                        "schema": "holo/manifest/1", "served_models": served, "slot": SLOT}, sort_keys=True, separators=(",", ":"))
    sha = hashlib.sha256(canon.encode()).hexdigest()
    data = []
    for e in ordered:
        data.append({"id": e["id"], "holoio_id": e["holoio_id"], "object": "model", "owned_by": e.get("owned_by", "holoio"),
                     "model": e.get("model"), "domain": e.get("domain"), "endpoint": e.get("endpoint"),
                     "model_sha": e.get("model_sha"), "category": e.get("category"),
                     "listed": True, "canonical": False, "available": True, "self_run": True,
                     "manifest_slot": SLOT, "f": "holo-f/1"})
    manifest = {"f": "holo-f/1", "schema": "holo/manifest/1", "slot": SLOT, "sha256": sha,
                "served_models": served, "canonical": False, "dynamic": True,
                "generated_unix": int(time.time()), "probes": probes,
                "specialists": [{"id": e["holoio_id"], "category": e.get("category"), "base": e.get("model"),
                                 "model_sha": e.get("model_sha"), "endpoint": e.get("endpoint"),
                                 "domain": e.get("domain"), "improved": e.get("improved"), "replicas": e.get("replicas", [])}
                                for e in ordered if e.get("category")],
                "counts": {"total": len(ordered), "specialists": sum(1 for e in ordered if e.get("category")),
                           "by_domain": {}}}
    for e in ordered:
        dom = e.get("domain", "")
        manifest["counts"]["by_domain"][dom] = manifest["counts"]["by_domain"].get(dom, 0) + 1
    return {"object": "list", "data": data, "manifest": manifest, "experts": ordered}

def _pricing_payload():
    """Live scoped realtime pricing derived from paid-obligation events (demand signal)."""
    try:
        obs = fetch("https://rpc.holosol.xyz/holoio/v1/obligations", timeout=4.0).get("data", [])
    except Exception:
        obs = []
    now = int(time.time())
    events = {"global": [], "base": [], "variant": [], "node": []}
    models = {}
    for o in obs:
        if not o or not o.get("paid_usd"):
            continue
        ref = str(o.get("rail_ref") or "")
        kv = {}
        for part in ref.split(";"):
            if "=" in part:
                k, v = part.split("=", 1); kv[k.strip()] = v.strip()
        model = kv.get("model") or "unknown"
        node = kv.get("node") or "unknown"
        ts = int(o.get("created_unix") or now)
        models.setdefault(model, {"variant": model, "base": str(model).split("/")[0], "node": node, "events": []})
        models[model]["events"].append((ts, 1))
        events["global"].append((ts, 1))
        events["base"].append((ts, 1))
        events["variant"].append((ts, 1))
        events["node"].append((ts, 1))
    try:
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        try:
            from realtime_pricing import RateScope, ScopedPricingProfile, pricing_trace, effective_price_micro_usd, credits_to_micro_usd, micro_usd_to_credits_str
        except Exception:
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
            from swarm.realtime_pricing import RateScope, ScopedPricingProfile, pricing_trace, effective_price_micro_usd, credits_to_micro_usd, micro_usd_to_credits_str
        profile = ScopedPricingProfile(
            floor_micro_usd=2, base_micro_usd=100, ceiling_micro_usd=5000,
            scopes={
                "global": RateScope(bump_bps=50, half_life_seconds=180, ceiling_bps=15000),
                "base": RateScope(bump_bps=100, half_life_seconds=120, ceiling_bps=20000),
                "variant": RateScope(bump_bps=300, half_life_seconds=60, ceiling_bps=30000),
                "node": RateScope(bump_bps=700, half_life_seconds=30, ceiling_bps=50000),
            },
        )
        per_model = {}
        for m, info in sorted(models.items()):
            evs = {"global": events["global"][-200:], "base": info["events"][-200:], "variant": info["events"][-200:], "node": info["events"][-200:]}
            tr = pricing_trace(profile, profile.base_micro_usd, evs, now)
            per_model[m] = {"model": m, "paid_events": len(info["events"]), "effective_price_micro_usd": tr["price_micro_usd"],
                            "credits_equiv": micro_usd_to_credits_str(tr["price_micro_usd"]),
                            "surges_bps": {k: v["surge_bps"] for k, v in tr["scopes"].items()}}
        return {"service": "holoio-pricing/1", "mode": "scoped_bonding_curve", "deterministic": "Q32 integer micro-USD",
                "scope_rates": {"global": {"bump_bps": 50, "half_life_s": 180, "ceiling_bps": 15000},
                                "base": {"bump_bps": 100, "half_life_s": 120, "ceiling_bps": 20000},
                                "variant": {"bump_bps": 300, "half_life_s": 60, "ceiling_bps": 30000},
                                "node": {"bump_bps": 700, "half_life_s": 30, "ceiling_bps": 50000}},
                "base_micro_usd": 100, "floor_micro_usd": 2, "ceiling_micro_usd": 5000,
                "micro_usd_per_credit": 50, "paid_obligation_events": len(obs), "models": per_model,
                "live_billing": "aichat charges flat 2 credits ($0.0001); scoped quotes are live here and exposed for metering",
                "generated_unix": now}
    except Exception as e:
        return {"service": "holoio-pricing/1", "error": type(e).__name__ + ": " + str(e)[:200], "paid_obligation_events": len(obs), "generated_unix": now}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self._send(200, {"ok": True, "service": "holowire-registry/2", "dynamic": True})
        if path == "/holoio/v1/pricing":
            return self._send(200, _pricing_payload())
        if path not in ("/v1/models", "/holoio/v1/manifest", "/holoio/manifest", "/manifest"):
            return self._send(404, {"error": "not found"})
        return self._send(200, build())
    def _send(self, code, obj):
        raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("cache-control", "no-store")
        self.send_header("access-control-allow-origin", "*")
        self.send_header("content-length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)

if __name__ == "__main__":
    port = int(os.environ.get("HOLOWIRE_REGISTRY_PORT", "17423"))
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
